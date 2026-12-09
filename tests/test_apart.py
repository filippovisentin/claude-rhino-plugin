"""`apart`: parts that must not overlap, checked on the built geometry (pure-Python part).

The measured-object rules ask for an interference check between parts that only touch (a cap on
a body, a pin in its hole with clearance). Done by hand it was skipped or done by eye; `apart`
puts it in the build reply as `apart_ok` and `overlap`.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "rhino"))

import rhinospec  # noqa: E402
from rhinospec import SpecError, validate  # noqa: E402

PARTS = [
    {"type": "box", "name": "Cap", "size": [10, 10, 10]},
    {"type": "box", "name": "Body", "at": [10, 0, 0], "size": [10, 10, 10], "group": "Pen"},
    {"type": "cyl", "name": "Pin", "join": "Clip", "r": 1, "h": 5},
]


def spec(apart):
    return {"units": "mm", "parts": PARTS, "apart": apart}


class Validation(unittest.TestCase):
    def test_names_resolve_to_name_join_or_group(self):
        self.assertEqual(validate(spec([["Cap", "Pen", "Clip"]]))["apart"], [["Cap", "Pen", "Clip"]])

    def test_errors(self):
        cases = [
            ([], "non-empty"),
            ([["Cap"]], "at least two"),
            ([["Cap", "Nope"]], "apart[0][1]: no part"),
            ([["Cap", "Cap"]], "named twice"),
            ([["Cap", 3]], "apart[0][1]"),
            ("Cap", "non-empty"),
        ]
        for apart, msg in cases:
            with self.assertRaises(SpecError) as cm:
                validate(spec(apart))
            self.assertIn(msg, str(cm.exception))

    def test_pair_limit(self):
        many = [{"type": "box", "name": "B%d" % i, "at": [i * 2, 0, 0], "size": [1, 1, 1]} for i in range(16)]
        with self.assertRaises(SpecError) as cm:   # 16 names: 120 pairs
            validate({"units": "mm", "parts": many, "apart": [[p["name"] for p in many]]})
        self.assertIn("at most 100 pairs", str(cm.exception))

    def test_check_counts_pairs_left_to_the_build(self):
        out = json.loads(rhinospec.check(json.dumps(spec([["Cap", "Pen", "Clip"], ["Cap", "Clip"]]))))
        self.assertTrue(out["ok"])
        self.assertEqual(out["apart_at_build"], 4)


if __name__ == "__main__":
    unittest.main()
