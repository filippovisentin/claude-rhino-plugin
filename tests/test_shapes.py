"""Smooth and shaped geometry for measured objects (pure-Python part).

A highlighter read from a dimensioned drawing (2026-12) needed sections with flat sides and
half-ellipse ends tangent to them, and a silhouette that curves between the stations: polygons
could not hold either, so the model went to hand-written RhinoCommon. Built in Rhino 8 with these
keys: 9 of 9 expected sizes within 0.02 mm, closed solids, a slot cut of exactly the analytic volume.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "rhino"))

import rhinospec  # noqa: E402
from rhinospec import SpecError, validate  # noqa: E402
from rhinospec.checks import bbox, compare, expect_key  # noqa: E402


def one(part, **top):
    spec = {"units": "mm", "parts": [part]}
    spec.update(top)
    return validate(spec)


def loft(*sections, **kw):
    p = {"type": "loft", "name": "L", "sections": list(sections)}
    p.update(kw)
    return p


SLOT = {"z": 0, "shape": "slot", "w": 27, "h": 17, "flat": 15}


class Sections(unittest.TestCase):
    def test_shapes_normalised(self):
        out = one(loft(SLOT, dict(SLOT, z=75, w=18, h=12, flat=12),
                       {"z": 80, "shape": "ellipse", "w": 10, "h": 6},
                       {"z": 90, "shape": "rect", "w": 10, "h": 6, "r": 1, "c": [2, -1]}))["parts"][0]
        self.assertEqual(out["sections"][0], {"shape": "slot", "z": 0, "w": 27, "h": 17, "c": [0, 0], "flat": 15})
        self.assertEqual(out["sections"][3]["r"], 1)
        self.assertEqual(out["sections"][3]["c"], [2, -1])

    def test_rejections(self):
        bad = [
            (loft(SLOT, {"z": 5, "pts": [[0, 0], [1, 0], [1, 1]]}), "do not mix"),
            (loft({"z": -5, "pts": [[0, 0], [1, 0], [1, 1]]}, SLOT), "do not mix"),
            (loft(SLOT, dict(SLOT, z=5, shape="star")), ".shape"),
            (loft(SLOT, dict(SLOT, z=5, flat=27)), "shorter than w"),
            (loft(SLOT, {"z": 5, "shape": "rect", "w": 10, "h": 6, "r": 3}), "under half"),
            (loft(SLOT, {"z": 5, "shape": "ellipse", "w": 10, "h": 6, "r": 1}), "only rect"),
            (loft(SLOT, {"z": 5, "shape": "rect", "w": 10, "h": 6, "flat": 1}), "only slot"),
            (loft(SLOT, dict(SLOT, z=5, w=0)), ".w"),
            (loft(SLOT, dict(SLOT, z=5), smooth=True), "already smooth"),
        ]
        for part, msg in bad:
            with self.assertRaises(SpecError) as cm:
                one(part)
            self.assertIn(msg, str(cm.exception), part)

    def test_bbox_of_shaped_sections_is_exact(self):
        p = one(loft(SLOT, {"z": 30, "shape": "ellipse", "w": 30, "h": 10, "c": [5, 0]}))["parts"][0]
        self.assertEqual(bbox(p), [-13.5, -8.5, 0, 20, 8.5, 30])

    def test_tilted_loft_lies_along_x(self):
        # tilt [0, 90]: the loft's z becomes +x, its section x becomes -z (the highlighter's frame)
        p = one(loft(SLOT, dict(SLOT, z=75), tilt=[0, 90]))["parts"][0]
        b = bbox(p)
        for got, want in zip(b, [0, -8.5, -13.5, 75, 8.5, 13.5]):
            self.assertAlmostEqual(got, want, places=9)


class Smooth(unittest.TestCase):
    PTS = [[0, 0], [40, 0], [35, 15], [10, 20]]

    def test_accepted_where_it_means_something(self):
        for part in ({"type": "extrude", "pts": self.PTS, "h": 5, "smooth": True},
                     {"type": "prism", "pts": self.PTS, "len": 5, "smooth": True},
                     {"type": "revolve", "profile": [[0, 0], [20, 0], [28, 20], [0, 60]], "smooth": True},
                     {"type": "pipe", "path": [[0, 0, 0], [20, 0, 20], [40, 0, 0]], "r": 3, "smooth": True},
                     loft({"z": 0, "pts": self.PTS}, {"z": 9, "pts": self.PTS}, smooth=True)):
            self.assertTrue(one(part)["parts"][0]["smooth"], part["type"])

    def test_false_is_dropped_and_junk_rejected(self):
        self.assertNotIn("smooth", one({"type": "extrude", "pts": self.PTS, "h": 5, "smooth": False})["parts"][0])
        with self.assertRaises(SpecError):
            one({"type": "extrude", "pts": self.PTS, "h": 5, "smooth": 1})
        with self.assertRaises(SpecError):
            one({"type": "box", "size": [1, 1, 1], "smooth": True})

    def test_needs_three_points(self):
        with self.assertRaises(SpecError) as cm:
            one({"type": "pipe", "path": [[0, 0, 0], [1, 0, 0]], "r": 0.1, "smooth": True})
        self.assertIn("at least 3 points", str(cm.exception))


class Stations(unittest.TestCase):
    def test_at_is_one_plane(self):
        part = loft(SLOT, dict(SLOT, z=75), tilt=[0, 90])
        out = one(part, expect=[{"name": "L", "at": {"x": 40}, "size": [None, None, 26.86], "tol": 0.02}])
        self.assertEqual(out["expect"][0]["at"], {"x": 40})
        for at in ({"x": 1, "y": 2}, {"u": 1}, [40], {"x": "a"}):
            with self.assertRaises(SpecError):
                one(part, expect=[{"name": "L", "at": at, "size": [None, None, 1]}])

    def test_key_and_failures_name_the_station(self):
        e = {"name": "Body", "at": {"x": 80}, "size": [None, None, 23.15], "tol": 0.02}
        self.assertEqual(expect_key(e), "Body@x=80")
        out = compare([e], {"Body@x=80": [80, -6, -11, 80, 6, 11.9]}, "mm")
        self.assertEqual(out["expect_fail"][0]["name"], "Body@x=80")
        self.assertEqual(out["expect_fail"][0]["check"], "size.z")
        self.assertIn("does not cut", compare([e], {}, "mm")["expect_fail"][0]["error"])

    def test_check_leaves_stations_to_the_build(self):
        spec = {"units": "mm", "parts": [loft(SLOT, dict(SLOT, z=75))],
                "expect": [{"name": "L", "at": {"z": 10}, "size": [27, None, None]}]}
        self.assertEqual(json.loads(rhinospec.check(spec))["expect_planned"], {"stations_at_build": 1})

    def test_failure_names_the_part_not_the_key(self):
        # regression: the loop variable shadowed the key, so a failure was named "max"
        out = compare([{"name": "Vase", "max": [None, None, 60]}], {"Vase": [0, 0, 0, 1, 1, 61.1]}, "mm")
        self.assertEqual(out["expect_fail"][0]["name"], "Vase")


class StrayCuts(unittest.TestCase):
    def test_cutter_in_the_parts_own_frame_is_noted(self):
        part = {"type": "box", "name": "B", "at": [60, -20, 0], "size": [20, 20, 20],
                "cut": [{"type": "cyl", "at": [10, 10, -1], "r": 3, "h": 22}]}
        notes = one(part).get("notes", [])
        self.assertTrue(any("cut[0]" in n and "world coordinates" in n for n in notes), notes)

    def test_cutter_in_world_coordinates_is_silent(self):
        part = {"type": "box", "name": "B", "at": [60, -20, 0], "size": [20, 20, 20],
                "cut": [{"type": "cyl", "at": [70, -10, -1], "r": 3, "h": 22}]}
        self.assertNotIn("notes", one(part))

    def test_planner_parts_are_not_checked(self):
        # buildings cut slab voids that may miss on purpose: no note for generated parts
        out = validate({"units": "m", "parts": [{"type": "building", "footprint": [[0, 0], [10, 0], [10, 6], [0, 6]],
                                                 "floors": 2, "openings": [{"wall": 0, "offset": 1, "width": 1,
                                                                            "height": 1.4, "sill": 0.9}]}]})
        self.assertNotIn("notes", out)


class Hollow(unittest.TestCase):
    """hollow: a shell whose inner sections are the outer ones offset inward (the highlighter's
    1.2 mm cap and body). Built in Rhino 8: walls 1.197-1.200 mm, closed ends 1.2 mm on the axis."""

    END = dict(SLOT, z=75, w=18, h=12, flat=12)

    def test_normalised(self):
        p = one(loft(SLOT, self.END, hollow=1.2, open="start"))["parts"][0]
        self.assertEqual((p["hollow"], p["open"]), (1.2, "start"))
        self.assertEqual(one(loft(SLOT, self.END, hollow=1))["parts"][0]["open"], "none")

    def test_errors(self):
        cases = [
            (loft(SLOT, self.END, hollow=0), "hollow"),
            (loft(SLOT, self.END, hollow=6), "sections[1]"),          # h 12 needs a wall under 6
            (loft(SLOT, self.END, hollow=1, open="top"), ".open"),
            (loft(SLOT, self.END, open="end"), "open needs hollow"),
            (loft(SLOT, dict(self.END, z=1), hollow=1.2), "second section"),
            (loft(SLOT, dict(self.END, z=1), hollow=1.2, open="both"), None),  # both ends open: allowed
        ]
        for part, msg in cases:
            if msg is None:
                one(part)
                continue
            with self.assertRaises(SpecError) as cm:
                one(part)
            self.assertIn(msg, str(cm.exception))

    def test_planned_box_is_the_outside(self):
        p = one(loft(SLOT, self.END, hollow=1.2))["parts"][0]
        self.assertEqual(bbox(p), [-13.5, -8.5, 0, 13.5, 8.5, 75])


class Round(unittest.TestCase):
    """round: filleted edges on box, cyl and extrude (built in Rhino 8: sides-only and rim volumes
    equal the analytic ones to 0.01 mm3, all edges within 0.01 %)."""

    def test_normalised(self):
        p = one({"type": "box", "size": [40, 30, 20], "round": 3})["parts"][0]
        self.assertEqual((p["round"], p["edges"]), (3, ["sides", "top", "bottom"]))
        p = one({"type": "cyl", "r": 15, "h": 20, "round": 2})["parts"][0]
        self.assertEqual(p["edges"], ["top", "bottom"])   # a cylinder has no side edges
        p = one({"type": "box", "size": [4, 4, 4], "round": 1, "edges": "top"})["parts"][0]
        self.assertEqual(p["edges"], ["top"])

    def test_errors(self):
        L = [[0, 0], [30, 0], [30, 10], [10, 10], [10, 30], [0, 30]]
        cases = [
            ({"type": "box", "size": [40, 30, 20], "round": 15}, "under half the shortest side"),
            ({"type": "box", "size": [40, 30, 4], "round": 2}, "under half the height"),
            ({"type": "box", "size": [40, 30, 4], "round": 2, "edges": "top"}, None),        # one end: r < h
            ({"type": "box", "size": [40, 30, 20], "round": 3, "edges": "corners"}, ".edges"),
            ({"type": "box", "size": [40, 30, 20], "edges": "top"}, "edges needs round"),
            ({"type": "cyl", "r": 5, "h": 9, "round": 1, "edges": "sides"}, "only top and bottom"),
            ({"type": "extrude", "pts": L, "h": 8, "round": 5}, "shortest side (10)"),
            ({"type": "sphere", "r": 5, "round": 1}, "round"),                               # not on spheres
        ]
        for part, msg in cases:
            if msg is None:
                one(part)
                continue
            with self.assertRaises(SpecError) as cm:
                one(part)
            self.assertIn(msg, str(cm.exception))

    def test_box_unchanged(self):
        p = one({"type": "box", "size": [40, 30, 20], "round": 3})["parts"][0]
        self.assertEqual(bbox(p), [0, 0, 0, 40, 30, 20])


if __name__ == "__main__":
    unittest.main()
