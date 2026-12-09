"""`expect`: the dimensions a model must have, checked after the build (pure-Python part).

The highlighter test (2026-12) showed that a build can be valid and still miss a given size;
`expect` turns every dimension the user gave into a number the reply has to account for.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "rhino"))

import rhinospec  # noqa: E402
from rhinospec import SpecError, validate  # noqa: E402
from rhinospec.checks import compare, planned_boxes  # noqa: E402

CAP = {"type": "box", "name": "Cap", "group": "Highlighter", "size": [31, 17, 27]}
BODY = {"type": "box", "name": "Body", "group": "Highlighter", "at": [31, 0, 0], "size": [75, 17, 27]}


def spec(expect, *parts, units="mm"):
    return {"units": units, "parts": list(parts) or [CAP, BODY], "expect": expect}


class Validation(unittest.TestCase):
    def test_normalised(self):
        out = validate(spec([{"name": "Body", "size": [75, None, 27], "tol": 0.05}]))
        self.assertEqual(out["expect"], [{"name": "Body", "size": [75, None, 27], "tol": 0.05}])

    def test_name_defaults_to_whole_model(self):
        self.assertEqual(validate(spec([{"size": [106, 17, 27]}]))["expect"][0]["name"], "*")

    def test_group_and_join_are_names(self):
        validate(spec([{"name": "Highlighter", "max": [106, None, None]}]))
        part = dict(CAP, join="Shell")
        validate(spec([{"name": "Shell", "size": [31, 17, 27]}], part))

    def test_rejections(self):
        bad = [
            ([{"name": "Nib", "size": [1, 1, 1]}], "no part has this name"),
            ([{"name": "Body"}], "at least one value"),
            ([{"name": "Body", "size": [75, 17]}], "expected [x, y, z]"),
            ([{"name": "Body", "size": [0, None, None]}], "size[0]"),
            ([{"name": "Body", "size": [75, None, None], "tol": 0}], ".tol"),
            ([{"name": "Body", "size": [75, None, None], "w": 1}], "w"),
            ([], "non-empty list"),
        ]
        for exp, msg in bad:
            with self.assertRaises(SpecError) as cm:
                validate(spec(exp))
            self.assertIn(msg, str(cm.exception), exp)

    def test_min_and_max_may_be_negative(self):
        validate(spec([{"name": "Body", "min": [31, -1, None]}]))


class Compare(unittest.TestCase):
    BOXES = {"Body": [31, 0, 0, 106, 17, 26.4], "*": [0, 0, 0, 106, 17, 27]}

    def test_pass(self):
        out = compare([{"name": "*", "size": [106, 17, 27]}], self.BOXES, "mm")
        self.assertEqual(out, {"expect_ok": 1})

    def test_reports_each_axis_off(self):
        out = compare([{"name": "Body", "size": [75, None, 27], "min": [31, None, None]}], self.BOXES, "mm")
        self.assertEqual(out["expect_ok"], 0)
        self.assertEqual(out["expect_fail"], [{"name": "Body", "check": "size.z", "want": 27, "got": 26.4, "off": -0.6}])

    def test_default_tolerance_is_a_tenth_of_a_millimetre_in_any_units(self):
        e = [{"name": "*", "size": [0.106, None, None]}]
        self.assertEqual(compare(e, {"*": [0, 0, 0, 0.10605, 1, 1]}, "m"), {"expect_ok": 1})
        self.assertIn("expect_fail", compare(e, {"*": [0, 0, 0, 0.1062, 1, 1]}, "m"))

    def test_own_tolerance(self):
        e = [{"name": "Body", "size": [None, None, 27], "tol": 1}]
        self.assertEqual(compare(e, self.BOXES, "mm"), {"expect_ok": 1})

    def test_missing_geometry_is_a_failure(self):
        out = compare([{"name": "Nib", "size": [1, None, None]}], self.BOXES, "mm")
        self.assertIn("no built part", out["expect_fail"][0]["error"])


class Planned(unittest.TestCase):
    def test_boxes_by_name_group_and_whole(self):
        b = planned_boxes(validate(spec([{"size": [1, 1, 1]}]))["parts"])
        self.assertEqual(b["Body"], [31, 0, 0, 106, 17, 27])
        self.assertEqual(b["Highlighter"], [0, 0, 0, 106, 17, 27])
        self.assertEqual(b["*"], b["Highlighter"])

    def test_check_reports_planned_deviations(self):
        out = json.loads(rhinospec.check(spec([{"name": "Cap", "size": [31, 17, 27]},
                                                {"name": "*", "size": [105, None, None]}])))
        self.assertTrue(out["ok"])
        self.assertEqual(out["expect_planned"]["expect_ok"], 1)
        self.assertEqual(out["expect_planned"]["expect_fail"][0]["check"], "size.x")

    def test_without_expect_nothing_changes(self):
        out = json.loads(rhinospec.check({"units": "mm", "parts": [CAP]}))
        self.assertNotIn("expect_planned", out)
        self.assertNotIn("expect", validate({"units": "mm", "parts": [CAP]}))


if __name__ == "__main__":
    unittest.main()
