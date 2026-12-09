# Models from dimensions, drawings and measured parts

Read this before modelling anything the user gave sizes for: a dimensioned drawing, a sketch with numbers, a product with stated measurements, a STEP or an existing model to check. The rules come from real test runs in Rhino 8 (a highlighter from a reference drawing, injection moulds from STEP files) and from the working loop McNeel's own Rhino 9 agent uses. Each one fixed a defect that a valid, closed model still had.

## 1. Pull the state, never assume it

- Before touching existing geometry, read the document once: units, tolerance, what is open and on which layers (`get_context`, or `list_objects`). Rhino can restart with an empty document, or the MCP server can start a second, empty Rhino after `_-Open`: a script that assumes the old document writes empty reports.
- Note the document units and the spec units; give every size with its unit in the reply. The builder converts between them (a spec in mm built into a document in cm measures back in mm).
- With several Rhino windows open, the work can land in the wrong one: check which document `get_context` describes (object count, layers) before building, and use the slot of the right one.
- Count objects with `doc.Objects.GetObjectList(settings)` or compare object ids before and after an import. `doc.Objects.Count` also counts deleted objects kept for undo.

## 2. Interpret before building

When the input is a drawing or a sketch, write a short interpretation first, and build only after it (ask when a missing value changes the design):
- the axes (which view is the front, the plan, the side; X = length, Y = width, Z = height) and the origin;
- every given dimension, as a list of stations: position along the main axis and the sizes there (W x H, flat height, radius);
- which annotations are dimensions and which are labels;
- what the drawing does not define (internal parts, wall thickness, clearances): mark each one as an assumption.

Put every question in one message; do not ask one at a time.

## 3. Read the shape, not only the numbers

- Read every view for the shape: where the silhouette is flat, where it drops, whether it is straight or curved, where a curve is tangent to a flat, and whether there is a crease line. A rounded section without a drawn line is a tangent blend, not two arcs meeting at a crease.
- Between two dimensioned stations, never default to linear interpolation. Measure the silhouette in pixels at three or more intermediate stations (scale from a known dimension of the same view) and fit the profile to those points (for example W = W0 - a*u^2 when the edge leaves the joint horizontal and drops progressively).
- At a joint between two parts, check whether the drawing shows a tangent (no kink) or a step, and model the same.
- Model the shape with the keys that hold it, not with polygons that approximate it:
  - a section with flat sides and rounded ends tangent to them: a `loft` of shaped sections, `{"z", "shape":"slot", "w", "h", "flat"}` (two straight sides along x, `flat` long, at y = +-h/2, closed by half-ellipses); `"ellipse"` and `"rect"` (corner radius `r`) for the others; `c:[x,y]` moves a section off the axis. Sections are exact curves, so tangency is exact.
  - a silhouette measured at stations: one shaped section per station (every 5-10 % of the length, closer where the curve turns), with `w`, `h` and `flat` from the fitted profile.
  - a profile, outline or path through measured points: `smooth:true` on `revolve`, `prism`, `extrude`, `pipe` or a point `loft`. A smooth curve can bulge past its points (a vase 60 mm high once came out 61.1): put the extremes in `expect` and add a point where it overshoots.
  - rounded edges of a box, a cylinder or an extruded outline: `round` (the fillet radius from the drawing) with `edges` when only some are rounded (`["sides"]` for rounded corners in plan, `["top"]` for a softened top). Cuts come after the fillet, so holes stay sharp.
  - A loft runs along z: `tilt:[0,90]` lays it along +x (its section x becomes -z, its y stays y).
- Name parts from their functional size, not from their bounding box: a pin is named from its shank, not its head (D4, not D7); a prefix rule must not catch other names (`PART` also matches `PARTING_LOCK`): use exact names or a separator.

## 4. Build in small steps and read every result back

- Work the loop: build one part or one group, read the reply (warnings, notes, floating, `expect_fail`), fix, and only then add the next. A failure is far easier to find in a small step.
- Put every given dimension into the spec's `expect` list (spec units; `null` skips an axis): the overall size as `"*"`, each part's length, width and height, its position as `min`/`max`, and every dimensioned or measured station as `at:{"x":80}` (the size of the part's section by that plane). `check_model` reports the planned values (`expect_planned`; stations are left to the build), `build_model` measures the real geometry after cuts. Fix every `expect_fail` before reporting; never round it away in the reply.
  ```json
  {"units":"mm","layer":"Highlighter","clear":true,"parts":[
   {"type":"loft","name":"Cap","tilt":[0,90],"sections":[
    {"z":1,"shape":"slot","w":18,"h":12,"flat":12},{"z":16,"shape":"slot","w":24.75,"h":15.75,"flat":13.5},
    {"z":31,"shape":"slot","w":27,"h":17,"flat":15}]},
   {"type":"loft","name":"Body","tilt":[0,90],"sections":[
    {"z":31,"shape":"slot","w":27,"h":17,"flat":15},{"z":68.5,"shape":"slot","w":24.75,"h":15.75,"flat":13.5},
    {"z":106,"shape":"slot","w":18,"h":12,"flat":12}]}],
   "expect":[{"name":"*","size":[105,17,27]},{"name":"Cap","max":[31,null,null]},
    {"name":"Body","at":{"x":106},"size":[null,12,18]},{"name":"Body","at":{"x":31},"size":[null,17,27]}]}
  ```
  Built this way with eleven sections per part, the highlighter met all nine expected sizes, six measured body heights included, within 0.02 mm.
- `cut` and `keep` parts are in world coordinates, not in the part's frame: a cutter written relative to its part cuts nothing, and the reply's `notes` say so.
- Default tolerance is 0.1 mm in any units. Give `tol` per entry for sizes read from a photo or a scaled drawing (about 1-2 px of the scale), never to hide a modelling error.
- Derive internal cavities and shells from the same section function as the exterior, so walls stay even: a shell of a shaped loft is `hollow` (wall thickness) with `open` for the open end (`"end"` for a cap open at the joint, `"start"` for a body open toward it). The wall is the thickness in the section plane; where the outside tapers fast the wall measured square to the surface is thinner (t times the cosine of the slope), and next to a closed end it grows slightly (1.2 became 1.24-1.28 mm in the last 6 mm of the highlighter body): check a section there with `expect`. A shell needs sections that change gradually: where they jump (a width doubling within a few walls of length) the inside crosses the outside and the build answers `hollow failed`: add sections between the two or ease the change. Give fitted parts a stated clearance (about 0.02 mm press fit, 0.1-0.2 mm sliding), and list it.

## 5. Verify before saying it matches

After the last build, and before the reply:
1. Dimensions at every dimensioned station (`expect` passes).
2. The silhouette at the intermediate stations against the measured points of the drawing.
3. Sections: no kink where the drawing shows a tangent (compare the tangent directions on both sides of the joint).
4. Every solid closed, valid and without naked edges (`IsSolid`, `IsValid`, no edge with naked valence); pairwise interference between parts that must not overlap is zero: list them in the spec's `apart` (`[["Cap", "Body"], ["Pin", "Block"]]`, every pair inside a group). The build answers `apart_ok`, `overlap` (`a`, `b`, `volume` in spec units, `at`) and `apart_unsure` for pairs no boolean could settle (check those by hand). Touching is allowed. Overlaps thinner than the document tolerance (`apart_tol`) are not seen: for a 0.02 mm press fit set the absolute tolerance to 0.002 mm or finer before building (a 0.01 cm document saw a 0.02 mm fit only by luck). In Rhino 8 a boolean at the document tolerance can return a wrong result with no error (RH-97145): `apart` retries at ten times the tolerance and keeps a volume only when it fits inside the smaller part. Cuts are checked the same way: every `cut` is compared with an inside test in each cutter's reach; a wrong result is redone at ten times the tolerance (`cuts_redone`), one that stays wrong is a `cut may be wrong` warning, and after 4 s of checking the rest are counted as `cuts_unchecked`: check those volumes by hand when the cuts matter.
5. One shaded image per reference view (front, top, side), framed like the drawing, compared with it. Viewport captures can come back as wireframe or with stale meshes: switch the display mode or regenerate the meshes and capture again before claiming a visual check.

Treat a small residual as a fact to report, not to hide: give the measured value and the drawing's value.

## 6. Report

Two to five lines: what was built and in which units; the dimensions checked and how many passed; every assumption the drawing does not define (and the question to confirm it); any open point. Never call a model faithful, printable or watertight unless the checks above ran and support it.
