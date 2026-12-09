# -*- coding: utf-8 -*-
"""Cheap sanity checks on planned parts, before any geometry exists (pure Python).

The idea, borrowed from how agent tools verify their own builds: a number in the summary
("2 floating parts: gamba 3, ...") catches most modelling slips without a screenshot.
Bounding boxes are exact for boxes and panels and conservative for the other primitives.
"""
from __future__ import division

import math

TOL_M = 0.01          # parts closer than 1 cm count as touching
PER_M = {"mm": 1000.0, "cm": 100.0, "m": 1.0}
MAX_PAIRS = 2000000   # skip the pairwise test on huge models rather than stall


def _transformed(p, xs, ys, zs):
    """World box of the local box xs x ys x zs after tilt (x then y), rot (z) and at."""
    at, rot = p["at"], p.get("rot", 0.0)
    tx, ty = p.get("tilt", [0.0, 0.0])
    cx, sx = math.cos(math.radians(tx)), math.sin(math.radians(tx))
    cy, sy = math.cos(math.radians(ty)), math.sin(math.radians(ty))
    cz, sz = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    pts = []
    for x in xs:
        for y in ys:
            for z in zs:
                y1, z1 = cx * y - sx * z, sx * y + cx * z          # about x
                x2, z2 = cy * x + sy * z1, -sy * x + cy * z1       # about y
                x3, y3 = cz * x2 - sz * y1, sz * x2 + cz * y1      # about z
                pts.append((at[0] + x3, at[1] + y3, at[2] + z2))
    return [min(q[0] for q in pts), min(q[1] for q in pts), min(q[2] for q in pts),
            max(q[0] for q in pts), max(q[1] for q in pts), max(q[2] for q in pts)]


def bbox(p):
    """[x0, y0, z0, x1, y1, z1] in spec units for one validated primitive."""
    t = p["type"]
    _rotated = lambda at, rot, xs, ys, zs: _transformed(p, xs, ys, zs)
    at, rot = p["at"], p.get("rot", 0.0)
    if t == "box":
        sx, sy, sz = p["size"]
        return _rotated(at, rot, (0, sx), (0, sy), (0, sz))
    if t == "panel":
        w, h = p["size"]
        return _rotated(at, rot, (0, w), (0, p["t"]), (0, h))
    if t in ("cyl", "cone"):
        r = max(p["r"], p.get("r2", 0))
        return _rotated(at, rot, (-r, r), (-r, r), (0, p["h"]))
    if t == "sphere":
        r = p["r"]
        return _rotated(at, rot, (-r, r), (-r, r), (-r, r))
    if t == "torus":
        R = p["R"] + p["r"]
        return _rotated(at, rot, (-R, R), (-R, R), (-p["r"], p["r"]))
    if t == "revolve":
        r = max(q[0] for q in p["profile"])
        zs = [q[1] for q in p["profile"]]
        return _rotated(at, rot, (-r, r), (-r, r), (min(zs), max(zs)))
    if t == "extrude":
        xs, ys = [q[0] for q in p["pts"]], [q[1] for q in p["pts"]]
        return _rotated(at, rot, (min(xs), max(xs)), (min(ys), max(ys)), (0, p["h"]))
    if t == "prism":
        xs, zs = [q[0] for q in p["pts"]], [q[1] for q in p["pts"]]
        return _rotated(at, rot, (min(xs), max(xs)), (0, p["len"]), (min(zs), max(zs)))
    if t == "loft":
        xs, ys = [], []
        for s in p["sections"]:
            if "pts" in s:
                xs += [q[0] for q in s["pts"]]
                ys += [q[1] for q in s["pts"]]
            else:   # shaped: exact extents of the section
                xs += [s["c"][0] - s["w"] / 2.0, s["c"][0] + s["w"] / 2.0]
                ys += [s["c"][1] - s["h"] / 2.0, s["c"][1] + s["h"] / 2.0]
        zs = [s["z"] for s in p["sections"]]
        return _rotated(at, rot, (min(xs), max(xs)), (min(ys), max(ys)), (min(zs), max(zs)))
    if t == "pipe":
        # the path is relative to at, like every other local frame (the builder moves it by at)
        xs, ys, zs = zip(*p["path"])
        r = p["r"]
        return _rotated(at, rot, (min(xs) - r, max(xs) + r), (min(ys) - r, max(ys) + r), (min(zs) - r, max(zs) + r))
    raise ValueError("no bbox for %s" % t)


def _touch(a, b, tol):
    return all(a[i] <= b[i + 3] + tol and b[i] <= a[i + 3] + tol for i in range(3))


def floating(parts, tol=TOL_M):
    """Names (or indices) of parts that neither rest on the model's lowest level nor touch any
    other part. Returns (labels, skipped) where skipped is True on models too large to check."""
    n = len(parts)
    if n < 2 or n * n > MAX_PAIRS:
        return [], n * n > MAX_PAIRS
    boxes = [bbox(p) for p in parts]
    ground = min(b[2] for b in boxes)
    # Sweep along x: only parts whose x ranges overlap can touch.
    order = sorted(range(n), key=lambda i: boxes[i][0])
    touched = [boxes[i][2] <= ground + tol for i in range(n)]
    for a_pos, i in enumerate(order):
        bi = boxes[i]
        for j in order[a_pos + 1:]:
            bj = boxes[j]
            if bj[0] > bi[3] + tol:
                break
            if _touch(bi, bj, tol):
                touched[i] = touched[j] = True
    return [parts[i].get("name") or "parts[%d] %s" % (i, parts[i]["type"]) for i in range(n) if not touched[i]], False


EXPECT_TOL_M = 0.0001   # default tolerance of an expected size: 0.1 mm, in any spec units
MAX_EXPECT = 200
MAX_APART_PAIRS = 100   # each pair costs a boolean intersection in Rhino


def expect_keys(p):
    """The names an expectation can use for one part: its name, join and group."""
    return [k for k in (p.get("name"), p.get("join"), p.get("group")) if k]


def expect_key(e):
    """Where an expectation's box is found: the name, or name@x=80 for a station."""
    if "at" not in e:
        return e["name"]
    (axis, v), = e["at"].items()
    return "%s@%s=%g" % (e["name"], axis, v)


def compare(expect, boxes, units="m"):
    """Checks measured boxes against the spec's `expect` list (pure Python).

    boxes: {key: [x0, y0, z0, x1, y1, z1]} in spec units, keyed by expect_key ("*" for the
    whole model, "Body@x=80" for the section of Body at x = 80).
    Returns {"expect_ok": n} or {"expect_ok": n, "expect_fail": [...]}: one entry per value
    outside its tolerance, with the wanted and the measured value.
    """
    default = EXPECT_TOL_M * PER_M.get(units, 1.0)
    ok, fails = 0, []
    for e in expect:
        key = expect_key(e)
        b = boxes.get(key)
        if b is None:
            fails.append({"name": key, "error": "the plane does not cut this part" if "at" in e
                          else "no built part has this name, join or group"})
            continue
        tol = e.get("tol", default)
        got = {"size": [b[3] - b[0], b[4] - b[1], b[5] - b[2]], "min": b[:3], "max": b[3:]}
        good = True
        for what in ("size", "min", "max"):
            for axis, want in zip("xyz", e.get(what) or [None, None, None]):
                if want is None:
                    continue
                g = got[what]["xyz".index(axis)]
                if abs(g - want) > tol:
                    good = False
                    fails.append({"name": key, "check": "%s.%s" % (what, axis),
                                  "want": want, "got": round(g, 4), "off": round(g - want, 4)})
        ok += good
    out = {"expect_ok": ok}
    if fails:
        out["expect_fail"] = fails[:20]
        if len(fails) > 20:
            out["expect_fail"].append("... %d more" % (len(fails) - 20))
    return out


def planned_boxes(parts):
    """{name: box} from the planned parts (exact for boxes and panels, conservative otherwise)."""
    boxes = {}
    for p in parts:
        b = bbox(p)
        for k in expect_keys(p) + ["*"]:
            o = boxes.get(k)
            boxes[k] = b if o is None else [min(o[i], b[i]) for i in range(3)] + [max(o[i], b[i]) for i in range(3, 6)]
    return boxes


def stray_cuts(p):
    """The cut and keep parts of one hand-written part whose box misses it, as "cut[0]": cut parts
    are in world coordinates, and a cutter written in the part's own frame silently cuts nothing.
    Boxes are conservative, so a stray reported here really misses."""
    pb = bbox(p)
    return ["%s[%d]" % (key, j) for key in ("cut", "keep") for j, c in enumerate(p.get(key, []))
            if not _touch(pb, bbox(c), 0.0)]


def report(parts, units="m"):
    """Summary fields for run()/check(): {} when everything touches."""
    out = {}
    labels, skipped = floating(parts, TOL_M * PER_M.get(units, 1.0))
    if skipped:
        out["checks"] = "skipped (too many parts)"
    elif labels:
        out.update({"floating": len(labels), "floating_examples": labels[:3]})
    return out
