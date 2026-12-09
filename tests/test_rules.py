"""The modelling rules the skills teach: present, the same in the plugin and the Agensi pack, and
their JSON examples valid. Each rule here fixed a defect a real test run found (the highlighter
from a reference drawing, the mould sections from STEP files, 2026-12)."""
import json
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "rhino"))

import rhinospec  # noqa: E402
from rhinospec import validate  # noqa: E402

PLUGIN_SKILL = os.path.join(ROOT, "skills", "rhino-model")
PACK = os.path.join(ROOT, "agensi", "rhino-workbench")


def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as fh:
        return fh.read()


def json_specs(text):
    for block in re.findall(r"```json\n(.*?)```", text, re.S):
        if "..." not in block:   # skeletons are not examples
            spec = json.loads(block)
            if "parts" in spec:
                yield spec


class Measured(unittest.TestCase):
    def test_same_rules_in_plugin_and_pack(self):
        self.assertEqual(read(PLUGIN_SKILL, "measured.md"), read(PACK, "shared", "measured.md"))

    def test_skills_send_dimensioned_work_to_the_rules(self):
        self.assertIn("measured.md", read(PLUGIN_SKILL, "SKILL.md"))
        self.assertIn("measured.md", read(PACK, "skills", "rhino-model", "SKILL.md"))
        self.assertIn("expect", read(PACK, "shared", "spec.md"))
        self.assertIn("expect_fail", read(PACK, "shared", "acceptance.md"))

    def test_lessons_stay_in_the_rules(self):
        text = read(PLUGIN_SKILL, "measured.md")
        for lesson in ("never default to linear interpolation",   # body profile read as a straight taper
                       "three or more intermediate stations",
                       "tangent blend, not two arcs",              # section with a crease
                       "wireframe",                                # capture that showed nothing
                       "interference",
                       "clearance",
                       "from its shank, not its head",             # pins named D7 instead of D4
                       "Objects.Count",                            # import counted deleted objects
                       "second, empty Rhino",                      # state assumed after a restart
                       "Put every question in one message",
                       "Interpret before building",
                       '"shape":"slot"',                           # sections tangent to flat sides
                       "can bulge past its points",                # smooth vase 61.1 instead of 60
                       'at:{"x":80}',                              # sizes at the drawing's stations
                       "world coordinates",                        # cutter written in the part's frame
                       "several Rhino windows",                    # work landing in another document
                       "naked",
                       "`hollow`",                                 # shells derived from the section
                       "`apart`",                                  # interference checked, not eyeballed
                       "0.002 mm or finer",                        # press fit below the doc tolerance
                       "RH-97145",
                       "cuts_unchecked",
                       "holes stay sharp"):                        # fillet before the cuts                          # cuts past the check budget                                # Rhino 8 booleans wrong at doc tolerance
            self.assertIn(lesson, text)

    def test_doctor_knows_rhino_9_and_the_wrong_window(self):
        for text in (read(ROOT, "skills", "rhino-doctor", "SKILL.md"), read(PACK, "skills", "rhino-doctor", "doctor.md")):
            self.assertIn("RHINO_MCP_VERSION=9", text)
            self.assertIn("list_slots", text)

    def test_update_procedure_names_every_place_a_rule_lives(self):
        text = read(ROOT, "docs", "updating.md")
        for place in ("measured.md", "facades.md", "rhino-doctor", "spec-tool.mjs", "test_rules.py", "fuzz_specs.py",
                      "Commit only when the user asks"):
            self.assertIn(place, text)

    def test_examples_validate_and_meet_their_expectations(self):
        n = 0
        for name in ("measured.md", "SKILL.md"):
            for spec in json_specs(read(PLUGIN_SKILL, name)):
                validate(spec)
                n += 1
                if "expect" in spec:
                    out = json.loads(rhinospec.check(spec))
                    self.assertNotIn("expect_fail", out["expect_planned"], name)
        self.assertGreaterEqual(n, 4)

    def test_tool_description_names_expect(self):
        self.assertIn("expect", read(ROOT, "scripts", "spec-tool.mjs"))


if __name__ == "__main__":
    unittest.main()
