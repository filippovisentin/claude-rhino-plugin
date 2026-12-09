# Updating the plugin after a test

Every real test (a model built for a user, a benchmark, a study like the highlighter or the mould sections) ends with this procedure, so that what it taught reaches the next session instead of staying in its notes.

## 1. Collect the lessons

- Read the test's notes and its handoff file. Keep only what generalises: a defect a valid, closed model still had, a step that was skipped, a reading that went wrong, a tool behaviour that surprised. Leave out what only concerns that object.
- For each lesson write one line: the defect, how it was found, the rule that prevents it.

## 2. Put each lesson where it acts

| The lesson is about | It goes into |
|---|---|
| reading a drawing, given sizes, measured parts, verification | `skills/rhino-model/measured.md` (copied unchanged to `agensi/rhino-workbench/shared/measured.md`) |
| reading facade photos | `skills/rhino-model/facades.md` and the pack's `rhino-facade/facades.md` |
| hand-written RhinoCommon | the `run_python` section of `skills/rhino-model/SKILL.md` and the pack's `rhino-model/SKILL.md` |
| connection, Rhino windows, versions | `skills/rhino-doctor/SKILL.md` and the pack's `doctor.md` |
| something the builder could check or build itself | code in `rhino/rhinospec` (a key, a check, a note in the reply), documented in `SKILL.md`, the pack's `spec.md` and the tool description in `scripts/spec-tool.mjs` (keep `build_model` under 2600 characters: longer key docs go to `check_model`) |

Prefer a check in the builder to a rule in prose: a number in the reply (`expect_fail`, `floating`, a note) is read every time, a sentence in a skill only when the model remembers it.

## 3. Prove it

- A regression test for every code change, and one line in `tests/test_rules.py` for every new rule, quoting the phrase that must stay.
- Run `npm test` (JS and Python).
- When the change touches geometry, build it in Rhino: one spec that shows the defect fixed, read with `expect`, then `IsSolid`, `IsValid` and naked edges on every object, and the document left as it was found. For new keys, add them to `tools/dev/fuzz_specs.py` and build a few hundred fuzzed parts (200 of 200 shaped and smooth parts closed, 2026-12-09).

## 4. Record it

- `docs/fidelity-gaps.md` for facade fidelity, a dated line in the project note for everything else.
- A new pack version when the pack's files changed (`version` in each pack `SKILL.md`, then a `skills-x.y.z` release).
- Commit only when the user asks.
