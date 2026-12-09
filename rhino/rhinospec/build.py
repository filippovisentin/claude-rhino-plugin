# -*- coding: utf-8 -*-
"""Rhino side: turns validated primitives into Breps and adds them to the document.

Only runs inside Rhino 8 (RhinoCommon). Everything it builds lands on a sublayer of
ROOT_LAYER, and "clear" only ever deletes objects on that one sublayer, so a spec can never
touch the user's own layers.
"""
from __future__ import division

import math
import time

import Rhino
import Rhino.Geometry as rg

from .checks import compare, expect_key, expect_keys
from .naming import layer_color, layer_path
from .plan import OPENING_SHAPES, opening_outline
import System
from System.Collections.Generic import List

ROOT_LAYER = "rhinospec"
UNIT_SYSTEMS = {"mm": Rhino.UnitSystem.Millimeters, "cm": Rhino.UnitSystem.Centimeters, "m": Rhino.UnitSystem.Meters}


MAX_UNION = 40   # larger groups (dentil rows, rusticated bases) are appended, not unioned


def _doc(doc=None):
    if doc is not None:
        return doc
    try:
        import scriptcontext
        if scriptcontext.doc is not None and isinstance(scriptcontext.doc, Rhino.RhinoDoc):
            return scriptcontext.doc
    except Exception:
        pass
    return Rhino.RhinoDoc.ActiveDoc


def _net(cls, items):
    # Explicit .NET lists: Python lists don't always convert to IEnumerable under pythonnet.
    out = List[cls]()
    for x in items:
        out.Add(x)
    return out


def _polyline(points):
    return rg.Polyline(_net(rg.Point3d, points)).ToPolylineCurve()


def _closed_polyline(pts, to3d):
    return _polyline([to3d(p) for p in pts] + [to3d(pts[0])])


def _smooth_open(points):
    """A cubic curve through the points (a profile or a path measured at stations)."""
    return rg.Curve.CreateInterpolatedCurve(_net(rg.Point3d, points), 3)


def _smooth_closed(pts, to3d):
    """A closed cubic curve through the points. ChordPeriodic only closes the curve when the
    first point is repeated at the end (measured in Rhino 8)."""
    ps = [to3d(p) for p in pts] + [to3d(pts[0])]
    crv = rg.Curve.CreateInterpolatedCurve(_net(rg.Point3d, ps), 3, rg.CurveKnotStyle.ChordPeriodic)
    if crv is None or not crv.IsClosed:
        return None
    return crv


def _outline(pts, to3d, smooth):
    return _smooth_closed(pts, to3d) if smooth else _closed_polyline(pts, to3d)


def _half_ellipse(cx, cy, a, b, a0, a1):
    """The arc of the ellipse centred at (cx, cy) with semi-axes a (x) and b (y), from angle a0 to a1."""
    arc = rg.Arc(rg.Circle(rg.Plane.WorldXY, a), rg.Interval(a0, a1)).ToNurbsCurve()
    arc.Transform(rg.Transform.Scale(rg.Plane.WorldXY, 1.0, b / a, 1.0))
    arc.Transform(rg.Transform.Translation(cx, cy, 0))
    return arc


def _section_curve(s, tol):
    """A shaped loft section as an exact closed curve in its plane, counter-clockwise, its seam
    at the +x end of the section so that lofted sections do not twist."""
    cx, cy, w, h, z = s["c"][0], s["c"][1], s["w"], s["h"], s["z"]
    shape = s["shape"]
    if shape == "slot" and s["flat"] <= 0:
        shape = "ellipse"
    if shape == "ellipse":
        crv = rg.Ellipse(rg.Plane(rg.Point3d(cx, cy, 0), rg.Vector3d.ZAxis), w / 2.0, h / 2.0).ToNurbsCurve()
    elif shape == "rect":
        crv = rg.Rectangle3d(rg.Plane.WorldXY, rg.Interval(cx - w / 2.0, cx + w / 2.0),
                             rg.Interval(cy - h / 2.0, cy + h / 2.0)).ToNurbsCurve()
        if s["r"] > 0:
            crv = rg.Curve.CreateFilletCornersCurve(crv, s["r"], tol, math.radians(1.0))
    else:   # slot: straight sides along x, half-ellipse ends tangent to them
        f, a, b = s["flat"] / 2.0, (w - s["flat"]) / 2.0, h / 2.0
        pieces = [_half_ellipse(cx + f, cy, a, b, -math.pi / 2, math.pi / 2),
                  rg.LineCurve(rg.Point3d(cx + f, cy + b, 0), rg.Point3d(cx - f, cy + b, 0)),
                  _half_ellipse(cx - f, cy, a, b, math.pi / 2, 3 * math.pi / 2),
                  rg.LineCurve(rg.Point3d(cx - f, cy - b, 0), rg.Point3d(cx + f, cy - b, 0))]
        joined = rg.Curve.JoinCurves(_net(rg.Curve, pieces), tol)
        crv = joined[0] if joined and len(joined) == 1 else None
    if crv is None or not crv.IsClosed:
        return None
    if crv.ClosedCurveOrientation(rg.Vector3d.ZAxis) != rg.CurveOrientation.CounterClockwise:
        crv.Reverse()
    ok, t = crv.ClosestPoint(rg.Point3d(cx + w / 2.0, cy, 0))
    if ok:
        crv.ChangeClosedCurveSeam(t)
    crv.Transform(rg.Transform.Translation(0, 0, z))
    return crv


def _ccw(pts):
    a = 0.0
    for i in range(len(pts)):
        a += pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
    return pts if a > 0 else list(reversed(pts))


def _outward(brep):
    """A closed brep with its normals pointing out. Extrusions and lofts come out inside-out for
    some windings, and an inside-out solid turns a boolean difference into a union."""
    if brep is not None and brep.IsSolid and brep.SolidOrientation == rg.BrepSolidOrientation.Inward:
        brep.Flip()
    return brep


def _samples(brep):
    """Points on a brep's surface: its vertices and the middle of every face."""
    pts = [v.Location for v in brep.Vertices]
    for f in brep.Faces:
        u, v = f.Domain(0), f.Domain(1)
        pts.append(f.PointAt(u.Mid, v.Mid))
    return pts


def _inside(brep, other, tol):
    """brep lies wholly inside (or on) the closed brep other."""
    return all(other.IsPointInside(pt, tol, False) for pt in _samples(brep))


def _intersect(brep, keep, tol):
    """The intersection of brep and keep, or None when they do not overlap. Rhino's boolean returns nothing in two
    common cases, both handled here: one solid wholly inside the other (no surfaces cross), and
    faces shared by both (two views of one building share its depth and ground): then keep is
    retried enlarged by 10x the tolerance about its centre, which moves the shared faces off the
    plane at the cost of that much accuracy."""
    res = rg.Brep.CreateBooleanIntersection(brep, keep, tol)
    if not res:
        if _inside(brep, keep, tol):
            return brep
        if _inside(keep, brep, tol):
            return keep
        # Solids that only touch (or miss) share no volume: growing keep would invent a sliver
        # as thick as the growth, with no warning. Only overlapping solids get the retry.
        a, k = brep.GetBoundingBox(True), keep.GetBoundingBox(True)
        if min(min(a.Max.X, k.Max.X) - max(a.Min.X, k.Min.X), min(a.Max.Y, k.Max.Y) - max(a.Min.Y, k.Min.Y),
               min(a.Max.Z, k.Max.Z) - max(a.Min.Z, k.Min.Z)) <= 2.0 * tol:
            return None
        box = keep.GetBoundingBox(True)
        size = max(box.Max.X - box.Min.X, box.Max.Y - box.Min.Y, box.Max.Z - box.Min.Z)
        if size > 0:
            grown = keep.DuplicateBrep()
            grown.Transform(rg.Transform.Scale(box.Center, 1.0 + 20.0 * tol / size))
            res = rg.Brep.CreateBooleanIntersection(brep, grown, tol)
    if not res:
        return None
    return res[0] if len(res) == 1 else max(res, key=lambda b: b.GetVolume())


def _extrude(curve, vec, tol):
    srf = rg.Surface.CreateExtrusion(curve, vec)
    if srf is None:
        return None
    brep = srf.ToBrep()
    # A polyline extrudes to one kinked face. Booleans on kinked faces can leave the cutter's faces
    # unflipped: an arched frame (outline minus inner outline) came out with an undefined
    # orientation and points outside it reading as inside. Planar faces boolean cleanly.
    brep.Faces.SplitKinkyFaces(Rhino.RhinoMath.DefaultAngleTolerance, True)
    capped = brep.CapPlanarHoles(tol)
    return _outward(capped or brep)


def _cap(loft, sections, tol):
    """Caps a loft's open ends. A section edge about as short as the document tolerance (the 1 cm
    ridge of a hip roof in a metre document with 0.01 tolerance) makes CapPlanarHoles return an
    invalid brep, so it is retried with a tolerance well below the shortest edge."""
    capped = loft.CapPlanarHoles(tol)
    if capped is not None and capped.IsValid:
        return capped
    if any("pts" not in s for s in sections):
        return loft
    shortest = min(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
                   for s in sections for a, b in zip(s["pts"], s["pts"][1:] + s["pts"][:1]))
    if shortest > 0 and shortest / 4.0 < tol:
        capped = loft.CapPlanarHoles(shortest / 4.0)
        if capped is not None and capped.IsValid:
            return capped
    return loft


def _revolve(profile, tol, smooth=False):
    pts = [rg.Point3d(r, 0, z) for r, z in profile]
    if smooth:
        # the segments that close the profile on the axis (bottom and lid) stay straight: an
        # interpolated curve would bulge past them (a vase 60 high came out 61.1, measured)
        head = 1 if profile[0][0] == 0 else 0
        tail = len(pts) - 1 if profile[-1][0] == 0 else len(pts)
        mid = pts[head:tail]
        pieces = [_smooth_open(mid) if len(mid) >= 3 else _polyline(mid)]
        if head:
            pieces.insert(0, rg.LineCurve(pts[0], pts[1]))
        if tail < len(pts):
            pieces.append(rg.LineCurve(pts[-2], pts[-1]))
        joined = rg.Curve.JoinCurves(_net(rg.Curve, pieces), tol)
        curve = joined[0] if joined and len(joined) == 1 else None
    else:
        curve = _polyline(pts)
    if curve is None:
        return None
    rs = rg.RevSurface.Create(curve, rg.Line(rg.Point3d(0, 0, 0), rg.Point3d(0, 0, 1)))
    if rs is None:
        return None
    brep = rg.Brep.CreateFromRevSurface(rs, False, False)
    if brep is not None and not brep.IsSolid:
        brep = brep.CapPlanarHoles(tol) or brep
    return _outward(brep)


def _solid_loft(curves, sections, tol):
    lofts = rg.Brep.CreateFromLoft(_net(rg.Curve, curves), rg.Point3d.Unset, rg.Point3d.Unset, rg.LoftType.Normal, False)
    if not lofts:
        return None
    return _outward(_cap(lofts[0], sections, tol))


def _inward(curve, t, tol):
    """The closed planar curve offset inward by t: exact (Rhino's offset, not a scaled section),
    so the wall keeps its thickness around ellipse and slot ends too. The inward side is the one
    with the smaller area."""
    plane = rg.Plane(rg.Point3d(0, 0, curve.PointAtStart.Z), rg.Vector3d.ZAxis)
    best = None
    for d in (t, -t):
        offs = curve.Offset(plane, d, tol, rg.CurveOffsetCornerStyle.Sharp)
        if not offs or len(offs) != 1 or not offs[0].IsClosed:
            continue
        amp = rg.AreaMassProperties.Compute(offs[0])
        if amp is not None and (best is None or amp.Area < best[0]):
            best = (amp.Area, offs[0])
    outer = rg.AreaMassProperties.Compute(curve)
    if best is None or outer is None or best[0] >= outer.Area:
        return None
    return best[1]


def _shrunk(s, t, tol):
    """The inner section when the exact offset fails: a flat ellipse whose end radius (h^2/2w)
    is under the wall has no clean offset (it would cusp). The same shape t smaller on every
    side keeps the wall exact on the axes and on straight sides. Point sections have none."""
    if "shape" not in s:
        return None
    inner = dict(s, w=s["w"] - 2 * t, h=s["h"] - 2 * t)
    if s["shape"] == "rect":
        inner["r"] = max(0.0, s["r"] - t)
    if s["shape"] == "slot":
        inner["flat"] = s["flat"] if s["flat"] < inner["w"] else inner["w"] * 0.9   # ends thinner than the wall
    return _section_curve(inner, tol)


def _hollow_loft(curves, p, tol):
    """A loft shell `hollow` thick. Each section is offset inward; a closed end keeps a wall as
    thick as the sides (the first or last inner section moves in by t), an open end is cut
    through (the inner section moves out by t)."""
    t, ends = p["hollow"], p.get("open", "none")
    outer = _solid_loft(curves, p["sections"], tol)
    inner = [_inward(c, t, tol) or _shrunk(s, t, tol) for c, s in zip(curves, p["sections"])]
    if outer is None or any(c is None for c in inner):
        return None
    first = -t if ends in ("start", "both") else t
    last = t if ends in ("end", "both") else -t
    inner[0].Transform(rg.Transform.Translation(0, 0, first))
    inner[-1].Transform(rg.Transform.Translation(0, 0, last))
    core = _solid_loft(inner, p["sections"], tol)
    if core is None or not core.IsSolid:
        return None
    if ends == "none":
        # a sealed cavity touches nothing, and a boolean difference returns nothing for it:
        # the cavity becomes an inward-facing inner shell of the same solid instead
        hit, crossing, _ = rg.Intersect.Intersection.BrepBrep(outer, core, tol)
        if not hit or len(crossing) or not outer.IsPointInside(core.GetBoundingBox(True).Center, tol, False):
            return None
        sealed = outer.DuplicateBrep()
        core.Flip()
        sealed.Append(core)
        return _sound(sealed, outer)
    shell = rg.Brep.CreateBooleanDifference(_net(rg.Brep, [outer]), _net(rg.Brep, [core]), tol)
    if not shell:
        return None
    return _sound(_outward(max(shell, key=lambda b: b.GetVolume())), outer)


def _sound(shell, outer):
    """The shell, or None when it is not a real one. The document splits faces at kinks when a
    brep is added, and a difference can come back valid and closed yet lose all its volume in
    that split (measured on a fuzzed loft): split here, then the shell must still be a valid
    solid holding material, and less of it than the outside."""
    shell.Faces.SplitKinkyFaces(Rhino.RhinoMath.DefaultAngleTolerance, True)
    vol = shell.GetVolume()
    return shell if shell.IsValid and shell.IsSolid and 0 < vol < outer.GetVolume() else None


def _local_brep(p, tol):
    t = p["type"]
    if t == "box":
        sx, sy, sz = p["size"]
        return rg.Box(rg.Plane.WorldXY, rg.Interval(0, sx), rg.Interval(0, sy), rg.Interval(0, sz)).ToBrep()
    if t == "cyl":
        return rg.Cylinder(rg.Circle(rg.Plane.WorldXY, p["r"]), p["h"]).ToBrep(True, True)
    if t == "cone":
        prof = [[0, 0], [p["r"], 0], [p["r2"], p["h"]], [0, p["h"]]]
        if p["r2"] == 0:
            prof = [[0, 0], [p["r"], 0], [0, p["h"]]]
        return _revolve(prof, tol)
    if t == "sphere":
        return rg.Sphere(rg.Point3d(0, 0, 0), p["r"]).ToBrep()
    if t == "torus":
        rs = rg.Torus(rg.Plane.WorldXY, p["R"], p["r"]).ToRevSurface()
        return rg.Brep.CreateFromRevSurface(rs, False, False)
    smooth = p.get("smooth", False)
    if t == "extrude":
        crv = _outline(_ccw(p["pts"]), lambda q: rg.Point3d(q[0], q[1], 0), smooth)
        return _extrude(crv, rg.Vector3d(0, 0, p["h"]), tol) if crv else None
    if t == "prism":
        crv = _outline(p["pts"], lambda q: rg.Point3d(q[0], 0, q[1]), smooth)
        return _extrude(crv, rg.Vector3d(0, p["len"], 0), tol) if crv else None
    if t == "revolve":
        return _revolve(p["profile"], tol, smooth)
    if t == "loft":
        if "pts" in p["sections"][0]:
            curves = [_outline(_ccw(s["pts"]), lambda q, z=s["z"]: rg.Point3d(q[0], q[1], z), smooth)
                      for s in p["sections"]]
        else:
            curves = [_section_curve(s, tol) for s in p["sections"]]
        if any(c is None for c in curves):
            return None
        if p.get("hollow"):
            return _hollow_loft(curves, p, tol)
        lofts = rg.Brep.CreateFromLoft(_net(rg.Curve, curves), rg.Point3d.Unset, rg.Point3d.Unset, rg.LoftType.Normal, False)
        if not lofts:
            return None
        return _outward(_cap(lofts[0], p["sections"], tol))
    if t == "panel":
        # One planar face with hole loops, extruded: far faster and sturdier than boolean cuts.
        w, h = p["size"]
        xz = lambda q: rg.Point3d(q[0], 0, q[1])
        loops = [_closed_polyline([[0, 0], [w, 0], [w, h], [0, h]], xz)]
        gap = 2.0 * tol   # a hole closer to the edge than the tolerance makes CreatePlanarBreps fail
        for hole in p["holes"]:
            shape = OPENING_SHAPES[hole[4]] if len(hole) == 5 else "rect"
            u0, v0 = max(hole[0], gap), max(hole[1], gap)
            u1, v1 = min(hole[0] + hole[2], w - gap), min(hole[1] + hole[3], h - gap)
            if u1 - u0 <= gap or v1 - v0 <= gap:
                continue
            loops.append(_closed_polyline(opening_outline(u0, v0, u1 - u0, v1 - v0, shape), xz))
        faces = rg.Brep.CreatePlanarBreps(_net(rg.Curve, loops), tol)
        if not faces or len(faces) != 1:
            return None
        path = rg.LineCurve(rg.Point3d(0, 0, 0), rg.Point3d(0, p["t"], 0))
        return faces[0].Faces[0].CreateExtrusion(path, True)
    if t == "pipe":
        pts = [rg.Point3d(q[0], q[1], q[2]) for q in p["path"]]
        crv = _smooth_open(pts) if smooth else _polyline(pts)
        if crv is None:
            return None
        pipes = rg.Brep.CreatePipe(crv, p["r"], False, rg.PipeCapMode.Round, True, tol, math.radians(1.0))
        return pipes[0] if pipes else None
    return None


def _rounded(brep, p, tol):
    """The part with its chosen edges filleted (`round`), or None when the fillet fails. Edges are
    picked in the part's own frame: top and bottom lie in the highest and lowest face, sides run
    between them. Seams and edges between tangent faces are left alone."""
    box = brep.GetBoundingBox(True)
    picked = []
    for e in brep.Edges:
        faces = e.AdjacentFaces()
        if len(faces) != 2 or faces[0] == faces[1]:
            continue   # a seam
        mid = e.PointAt(e.Domain.Mid)
        na = brep.Faces[faces[0]].NormalAt(*brep.Faces[faces[0]].ClosestPoint(mid)[1:3])
        nb = brep.Faces[faces[1]].NormalAt(*brep.Faces[faces[1]].ClosestPoint(mid)[1:3])
        if rg.Vector3d.VectorAngle(na, nb) < math.radians(1.0):
            continue   # tangent faces: nothing to round
        ends = [e.PointAtStart, e.PointAtEnd, mid]
        if all(abs(q.Z - box.Max.Z) <= tol for q in ends):
            kind = "top"
        elif all(abs(q.Z - box.Min.Z) <= tol for q in ends):
            kind = "bottom"
        else:
            kind = "sides"
        if kind in p["edges"]:
            picked.append(e.EdgeIndex)
    if not picked:
        return brep
    r = p["round"]
    out = rg.Brep.CreateFilletEdges(brep, _net(int, picked), _net(float, [r] * len(picked)),
                                    _net(float, [r] * len(picked)), rg.BlendType.Fillet, rg.RailType.RollingBall, tol)
    if not out or len(out) != 1:
        return None
    b = _outward(out[0])
    vol = b.GetVolume() if b.IsSolid else 0
    return b if b.IsValid and 0 < vol < brep.GetVolume() else None


def _placed(p, scale, tol):
    brep = _local_brep(p, tol / scale)
    if brep is not None and p.get("round"):
        brep = _rounded(brep, p, tol / scale)
    if brep is None:
        return None
    xf = rg.Transform.Scale(rg.Point3d.Origin, scale)
    xf = xf * rg.Transform.Translation(rg.Vector3d(p["at"][0], p["at"][1], p["at"][2]))
    if p["rot"]:
        xf = xf * rg.Transform.Rotation(math.radians(p["rot"]), rg.Vector3d.ZAxis, rg.Point3d.Origin)
    tilt = p.get("tilt")
    if tilt:   # about local x, then local y, before rot: stand a torus up, lay a cylinder down
        if tilt[1]:
            xf = xf * rg.Transform.Rotation(math.radians(tilt[1]), rg.Vector3d.YAxis, rg.Point3d.Origin)
        if tilt[0]:
            xf = xf * rg.Transform.Rotation(math.radians(tilt[0]), rg.Vector3d.XAxis, rg.Point3d.Origin)
    brep.Transform(xf)
    return brep


CUT_GRID = 6          # lattice points per axis in each cutter's reach
CUT_CHECK_S = 4.0     # seconds of cut checking per build; the rest are counted, not checked


def _cut_mismatch(brep, cutters, pieces, tol):
    """The worst share, over the cutters, of a lattice in the cutter's reach (its box within the
    part's) where the result disagrees with what the cut must leave: inside the part and outside
    every cutter. One lattice per cutter, so a small window dropped from a long wall is seen. In
    Rhino 8 a boolean difference at the document tolerance can drop part of the cut and still
    return a valid closed solid (RH-97145, still open in 8.35); this check needs no boolean."""
    part, n, worst = brep.GetBoundingBox(True), CUT_GRID, 0.0
    for cutter in cutters:
        region = rg.BoundingBox.Intersection(cutter.GetBoundingBox(True), part)
        if not region.IsValid:
            continue
        d, bad = region.Max - region.Min, 0
        for i in range(n):
            for j in range(n):
                for k in range(n):
                    q = rg.Point3d(region.Min.X + d.X * (i + 0.5) / n, region.Min.Y + d.Y * (j + 0.5) / n,
                                   region.Min.Z + d.Z * (k + 0.5) / n)
                    want = brep.IsPointInside(q, tol, True) and not any(c.IsPointInside(q, tol, False) for c in cutters)
                    if want != any(r.IsPointInside(q, tol, True) for r in pieces):
                        bad += 1
        worst = max(worst, bad / float(n ** 3))
    return worst


def _cut(brep, cutters, tol, check):
    """The boolean difference, checked. Returns (pieces or None, how): how is "" for a clean cut,
    "redone" when the first result disagreed with the lattice (or failed) and ten times the
    tolerance, the published workaround, gave one that agrees, "unsure" when no result agrees.
    The raw result of the first try is what an unchecked cut gets."""
    first = None
    for t in (tol, tol * 10):
        diff = rg.Brep.CreateBooleanDifference(_net(rg.Brep, [brep]), _net(rg.Brep, cutters), t)
        if not diff:
            if diff is not None and first is None:
                return diff, ""   # empty: the cut takes everything (the caller checks)
            continue
        pieces = list(diff)
        if not check:
            return pieces, ""
        # a lattice point on a face can fall either side: allow a few
        if _cut_mismatch(brep, cutters, pieces, tol) <= 0.01:
            return pieces, ("" if t == tol else "redone")
        first = first or pieces
    return (first, "unsure") if first else (None, "")


def _engulfed(brep, cutters):
    """True when one cutter's bounding box contains the part's: the cut leaves nothing."""
    bb = brep.GetBoundingBox(True)
    for c in cutters:
        cb = c.GetBoundingBox(True)
        if cb.Contains(bb.Min) and cb.Contains(bb.Max):
            return True
    return False


def _material(doc, color, glass=False, cache=None):
    """The shared render material for a colour (transparent for glass), made once per document:
    Rendered views and renders show the model's colours, not plain white. A RenderMaterial, so
    every object and layer uses the same one (per-object legacy material indices get copied)."""
    name = "rhinospec %s%s" % (color.lower(), " glass" if glass else "")
    if cache is not None and name in cache:
        return cache[name]
    rm = next((m for m in doc.RenderMaterials if m.Name == name), None)
    if rm is None:
        mat = Rhino.DocObjects.Material()
        mat.Name = name
        mat.DiffuseColor = _color(color)
        if glass:
            mat.Transparency = 0.55
            mat.Reflectivity = 0.25
        rm = Rhino.Render.RenderMaterial.CreateBasicMaterial(mat, doc)
        rm.Name = name
        doc.RenderMaterials.Add(rm)
    if cache is not None:
        cache[name] = rm
    return rm


def _purge_materials(doc):
    """Rhino mirrors every object's render material in the legacy material table and keeps the
    copies after the object is deleted: drop the rhinospec ones nothing uses any more, so
    rebuilding does not grow the document."""
    used = set(o.Attributes.MaterialIndex for o in doc.Objects)
    used.update(l.RenderMaterialIndex for l in doc.Layers if not l.IsDeleted)
    for i in range(doc.Materials.Count - 1, -1, -1):
        m = doc.Materials[i]
        if not m.IsDeleted and i not in used and m.Name.startswith("rhinospec "):
            doc.Materials.DeleteAt(i)


def _layer(doc, segments, color=None, cache=None, glass=False):
    """Index of rhinospec::seg1::seg2..., creating missing levels. The deepest layer gets color and a
    render material of that colour (unless it already has a material, e.g. set by the user)."""
    full = ROOT_LAYER
    parent = None
    idx = -1
    path = [ROOT_LAYER] + list(segments)
    for depth, seg in enumerate(path):
        full = seg if depth == 0 else full + "::" + seg
        if cache is not None and full in cache:
            idx = cache[full]
        else:
            idx = doc.Layers.FindByFullPath(full, -1)
            if idx < 0:
                layer = Rhino.DocObjects.Layer()
                layer.Name = seg
                if parent is not None:
                    layer.ParentLayerId = doc.Layers[parent].Id
                if color and depth == len(path) - 1:
                    layer.Color = _color(color)
                idx = doc.Layers.Add(layer)
                if color and depth == len(path) - 1:
                    doc.Layers[idx].RenderMaterial = _material(doc, color, glass, cache)
            elif color and depth == len(path) - 1 and doc.Layers[idx].RenderMaterial is None:
                # a layer from a build before materials existed
                doc.Layers[idx].RenderMaterial = _material(doc, color, glass, cache)
            if cache is not None:
                cache[full] = idx
        parent = idx
    return idx, full


def _tree_layers(doc, full):
    """Indices of the layer full and every layer below it."""
    prefix = full + "::"
    return [l.Index for l in doc.Layers if not l.IsDeleted and (l.FullPath == full or l.FullPath.startswith(prefix))]


def _color(hexstr):
    return System.Drawing.Color.FromArgb(int(hexstr[1:3], 16), int(hexstr[3:5], 16), int(hexstr[5:7], 16))


def _clean(b):
    """A closed, manifold, valid solid: what Rhino can edit and boolean again."""
    return b is not None and b.IsValid and b.IsSolid and b.IsManifold


def _join(breps, tol):
    """Pieces of one element: one solid when their boolean union is a clean solid (no inner faces),
    else the clean solids the union gives (pieces that do not touch), else the pieces as they are.
    Never one brep holding several shells, nor an open or non-manifold union: the caller groups
    the pieces when there are several, so the element still selects as one."""
    if len(breps) == 1:
        return breps
    if len(breps) <= MAX_UNION:
        u = rg.Brep.CreateBooleanUnion(_net(rg.Brep, breps), tol)
        if u and all(_clean(b) for b in u):
            return list(u)
    return breps


def _measure(expect, measured, scale, tol):
    """{expect_key: box in spec units}: the bounding box of each expected part, or of its section
    by the plane of a station (`at`), measured on the built breps."""
    boxes = {}
    for e in expect:
        key = expect_key(e)
        if key in boxes or e["name"] not in measured:
            continue
        box = rg.BoundingBox.Empty
        if "at" not in e:
            for b in measured[e["name"]]:
                box = rg.BoundingBox.Union(box, b.GetBoundingBox(True))
        else:
            (axis, v), = e["at"].items()
            normal = {"x": rg.Vector3d.XAxis, "y": rg.Vector3d.YAxis, "z": rg.Vector3d.ZAxis}[axis]
            origin = rg.Point3d(v * scale if axis == "x" else 0, v * scale if axis == "y" else 0,
                                v * scale if axis == "z" else 0)
            plane = rg.Plane(origin, normal)
            for b in measured[e["name"]]:
                ok, curves, _ = rg.Intersect.Intersection.BrepPlane(b, plane, tol)
                for c in (curves or []) if ok else []:
                    box = rg.BoundingBox.Union(box, c.GetBoundingBox(True))
        if box.IsValid:
            # back to spec units, so the reply compares like with like
            boxes[key] = [c / scale for c in (box.Min.X, box.Min.Y, box.Min.Z, box.Max.X, box.Max.Y, box.Max.Z)]
    return boxes


GRID = 14   # points per axis of the inside test over the boxes' overlap


def _inside_share(a, b, box, tol):
    """The share of a GRID^3 lattice over `box` that lies inside both solids: an estimate of the
    overlap that needs no boolean. Points on a shared face do not count, so parts that only touch
    give 0."""
    n, hit = GRID, 0
    d = box.Max - box.Min
    for i in range(n):
        for j in range(n):
            for k in range(n):
                q = rg.Point3d(box.Min.X + d.X * (i + 0.5) / n, box.Min.Y + d.Y * (j + 0.5) / n,
                               box.Min.Z + d.Z * (k + 0.5) / n)
                if any(s.IsPointInside(q, tol, True) for s in a) and any(s.IsPointInside(q, tol, True) for s in b):
                    hit += 1
    return hit / float(n ** 3)


def _shared_volume(a, b, tol, limit):
    """The volume the two sets share, from a boolean intersection, or None when no boolean gives
    a believable one. In Rhino 8 a boolean at the document tolerance can return a wrong result
    with no error (RH-97145, still open in 8.35), and null below it; ten times the tolerance is
    the published workaround, so both are tried and a volume is kept only when it fits inside
    the smaller part."""
    for t in (tol, tol * 10):
        res = rg.Brep.CreateBooleanIntersection(_net(rg.Brep, a), _net(rg.Brep, b), t)
        if res is None:
            continue
        vol = sum(abs(r.GetVolume()) for r in res)
        if vol <= limit * 1.001:
            return vol
    return None


def _overlaps(groups, measured, scale, tol):
    """`apart`: every pair in a group must not share volume. Answers apart_ok and overlap
    [{a, b, volume, at}] in spec units; touching is fine."""
    ok, bad, unsure, seen = 0, [], [], set()
    for g in groups:
        for i in range(len(g)):
            for j in range(i + 1, len(g)):
                na, nb = g[i], g[j]
                if (na, nb) in seen:
                    continue
                seen.add((na, nb))
                a, b = measured.get(na, []), measured.get(nb, [])
                if not a or not b:
                    bad.append({"a": na, "b": nb, "error": "not built"})
                    continue
                ba, bb = rg.BoundingBox.Empty, rg.BoundingBox.Empty
                for s in a:
                    ba = rg.BoundingBox.Union(ba, s.GetBoundingBox(True))
                for s in b:
                    bb = rg.BoundingBox.Union(bb, s.GetBoundingBox(True))
                box = rg.BoundingBox.Intersection(ba, bb)
                d = box.Max - box.Min if box.IsValid else None
                if d is None or min(d.X, d.Y, d.Z) <= tol:   # apart, or touching on a face
                    ok += 1
                    continue
                limit = min(sum(abs(s.GetVolume()) for s in a), sum(abs(s.GetVolume()) for s in b))
                share = _inside_share(a, b, box, tol)
                vol = _shared_volume(a, b, tol, limit)
                if share == 0 and vol is None:   # no boolean worked and the lattice saw nothing
                    unsure.append([na, nb])
                    continue
                if share == 0 and vol <= limit * 1e-9:
                    ok += 1   # touching parts give nothing, or a numerical speck
                    continue
                c = box.Center
                entry = {"a": na, "b": nb, "at": [round(v / scale, 3) for v in (c.X, c.Y, c.Z)]}
                if vol:
                    entry["volume"] = round(vol / scale ** 3, 4)
                else:   # no believable boolean: the lattice estimate
                    entry["volume_about"] = round(share * d.X * d.Y * d.Z / scale ** 3, 4)
                bad.append(entry)
    # overlaps thinner than the document tolerance are not seen: say how fine the check was
    out = {"apart_ok": ok, "apart_tol": round(tol / scale, 6)}
    if bad:
        out["overlap"] = bad[:20]
    if unsure:   # thin overlaps can hide from the lattice: check these by hand
        out["apart_unsure"] = unsure[:20]
    return out


def build(spec, doc=None, redraw=True):
    """Builds a spec already normalised by spec.validate. Returns a small summary dict.

    Pass the MCP script's __rhino_doc__ as doc: scriptcontext.doc may point elsewhere there.
    """
    doc = _doc(doc)
    if doc is None:
        return {"ok": False, "error": "no active Rhino document"}
    tol = doc.ModelAbsoluteTolerance
    scale = Rhino.RhinoMath.UnitScale(UNIT_SYSTEMS[spec["units"]], doc.ModelUnitSystem)
    warnings = []
    cuts = {"checked": 0, "unchecked": 0, "redone": 0, "s": 0.0}   # s: seconds spent checking
    cache = {}
    layer_idx, layer_name = _layer(doc, [spec["layer"]], cache=cache)
    lang = spec.get("lang", "en")
    used = set()
    expect_names = set(e["name"] for e in spec.get("expect", []))
    expect_names.update(n for g in spec.get("apart", []) for n in g)   # parts measured after the build
    measured = {}   # expected name -> the breps built for it, in document units

    undo = doc.BeginUndoRecord("rhinospec build")
    try:
        removed = 0
        if spec["clear"]:
            # The spec's whole layer tree, and nothing outside it.
            groups = set()
            for li in _tree_layers(doc, layer_name):
                for obj in list(doc.Objects.FindByLayer(doc.Layers[li]) or []):
                    groups.update(obj.Attributes.GetGroupList() or [])
                    if doc.Objects.Delete(obj, True):
                        removed += 1
            for gi in groups:   # the groups of the previous build, now empty
                if not doc.Groups.GroupMembers(gi):
                    doc.Groups.Delete(gi)
            _purge_materials(doc)

        bbox = rg.BoundingBox.Empty
        ids = []
        joined = {}   # (join, layer, colour) -> [attrs, breps]: one solid per element and layer
        order = []
        for i, p in enumerate(spec["parts"]):
            label = p.get("name") or "parts[%d] %s" % (i, p["type"])
            brep = _placed(p, scale, tol)
            if (brep is None or not brep.IsValid) and p.get("round"):
                sharp = _placed(dict(p, round=None), scale, tol)
                if sharp is not None and sharp.IsValid:   # a missing part is worse than a sharp one
                    warnings.append("%s: round failed, kept sharp: Rhino could not fillet these edges with r %g "
                                    "(a curve in the outline tighter than r?); try a smaller radius or fewer edges"
                                    % (label, p["round"]))
                    brep = sharp
            if brep is None or not brep.IsValid:
                if p.get("hollow") and _placed(dict(p, hollow=None), scale, tol) is not None:
                    warnings.append("%s: hollow failed, skipped: the inside crosses the outside between "
                                    "sections that change too fast for a %g wall; add sections, ease the "
                                    "change or thin the wall" % (label, p["hollow"]))
                else:
                    warnings.append("%s: geometry failed, skipped" % label)
                continue
            if p.get("keep"):
                # intersection, one keep part at a time: a volume read from several views
                # (an elevation extruded through a side profile and a plan) is what they share
                for k in p["keep"]:
                    kb = _placed(k, scale, tol)
                    res = _intersect(brep, kb, tol) if kb is not None else None
                    if res is None:
                        warnings.append("%s: keep failed, kept whole" % label)
                        break
                    brep = res
            pieces = [brep]
            if p.get("cut"):
                cutters = [c for c in ((_placed(c, scale, tol) or (_placed(dict(c, round=None), scale, tol)
                                                                     if c.get("round") else None))
                                       for c in p["cut"]) if c is not None]   # a cutter whose fillet fails cuts sharp
                diff, how = None, ""
                if cutters:
                    check, t0 = cuts["s"] < CUT_CHECK_S, time.time()
                    diff, how = _cut(brep, cutters, tol, check)
                    cuts["checked" if check else "unchecked"] += 1
                    if check:
                        cuts["s"] += time.time() - t0
                if diff:
                    pieces = list(diff)  # a cut can split a part: keep every piece
                    if how == "redone":
                        cuts["redone"] += 1
                    elif how == "unsure":
                        warnings.append("%s: cut may be wrong (Rhino's boolean disagrees with an inside test "
                                        "at two tolerances): check its volume" % label)
                elif diff is not None and cutters and _engulfed(brep, cutters):
                    warnings.append("%s: cut removes the whole part, skipped" % label)
                    continue
                elif cutters and not any(rg.BoundingBox.Intersection(brep.GetBoundingBox(True), c.GetBoundingBox(True)).IsValid
                                         for c in cutters):
                    warnings.append("%s: no cutter reaches the part (cut parts use world coordinates), kept uncut" % label)
                else:
                    warnings.append("%s: cut failed, kept uncut" % label)
            for k in expect_names.intersection(expect_keys(p) + ["*"]):
                measured.setdefault(k, []).extend(pieces)   # the real geometry, after cuts and keeps
            attrs = Rhino.DocObjects.ObjectAttributes()
            glass = p.get("cat", "").endswith("glass")
            li, lname = _layer(doc, layer_path(spec["layer"], p, lang), layer_color(p), cache, glass)
            attrs.LayerIndex = li
            used.add(lname)
            if p.get("name"):
                attrs.Name = p["name"]
            if p.get("color"):
                attrs.ColorSource = Rhino.DocObjects.ObjectColorSource.ColorFromObject
                attrs.ObjectColor = _color(p["color"])
                attrs.RenderMaterial = _material(doc, p["color"], glass, cache)
            if p.get("join"):
                key = (p["join"], li, p.get("color"))
                if key not in joined:
                    attrs.Name = p["join"]
                    joined[key] = [attrs, []]
                    order.append(key)
                joined[key][1].extend(pieces)
                continue
            for piece in pieces:
                oid = doc.Objects.AddBrep(piece, attrs)
                if oid == System.Guid.Empty:
                    warnings.append("%s: could not be added" % label)
                    continue
                ids.append(oid)
                # BoundingBox is a .NET struct: an instance Union() would update a copy.
                bbox = rg.BoundingBox.Union(bbox, piece.GetBoundingBox(True))

        for key in order:
            attrs, breps = joined[key]
            mine = []
            for piece in _join(breps, tol):
                oid = doc.Objects.AddBrep(piece, attrs)
                if oid == System.Guid.Empty:
                    warnings.append("%s: could not be added" % key[0])
                    continue
                mine.append(oid)
                bbox = rg.BoundingBox.Union(bbox, piece.GetBoundingBox(True))
            if len(mine) > 1:   # one element, several solids: a group selects them together
                doc.Groups.Add(_net(System.Guid, mine))
            ids.extend(mine)

        # Redrawing makes Rhino mesh everything and print "Creating meshes...": skip it in batches.
        if redraw:
            view = doc.Views.ActiveView
            if ids and view is not None:
                view.ActiveViewport.ZoomBoundingBox(bbox)
            doc.Views.Redraw()
    finally:
        doc.EndUndoRecord(undo)

    r3 = lambda pt: [round(pt.X, 3), round(pt.Y, 3), round(pt.Z, 3)]
    out = {"ok": True, "layer": layer_name, "added": len(ids), "removed": removed,
           "layers": len(used), "units": str(doc.ModelUnitSystem)}
    if cuts["checked"] or cuts["unchecked"]:
        # each cut is checked against an inside test (Rhino 8 booleans can be silently wrong)
        out["cuts_checked"] = cuts["checked"]
        for k in ("redone", "unchecked"):
            if cuts[k]:
                out["cuts_" + k] = cuts[k]
    if ids:
        out["bbox"] = [r3(bbox.Min), r3(bbox.Max)]
    if spec.get("expect"):
        out.update(compare(spec["expect"], _measure(spec["expect"], measured, scale, tol), spec["units"]))
    if spec.get("apart"):
        out.update(_overlaps(spec["apart"], measured, scale, tol))
    if warnings:
        out["warnings"] = warnings[:20]
        if len(warnings) > 20:
            out["warnings"].append("... %d more" % (len(warnings) - 20))
    return out
