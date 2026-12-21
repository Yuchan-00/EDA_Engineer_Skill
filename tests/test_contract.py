# Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE.
"""The skill's facts against the AI EDA Engineer source they were read from, stdlib only.

Point ``AI_EDA_ENGINEER_SRC`` at a checkout of the reference system (CI checks out the commit named in
references/pipeline.md); without it every test here is skipped. The source is read as text, never imported, so
this runs on any Python the other tests run on.

    AI_EDA_ENGINEER_SRC=../AI_EDA_Engineer python -m unittest tests.test_contract -v
"""

from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / ".agents" / "skills" / "eda-engineer"
DOCS = [SKILL / "SKILL.md", *sorted((SKILL / "references").glob("*.md"))]
DELIVER = SKILL / "scripts" / "deliver.py"
SRC = Path(os.environ["AI_EDA_ENGINEER_SRC"]).resolve() if os.environ.get("AI_EDA_ENGINEER_SRC") else None


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def docs_text() -> str:
    return "\n".join(read(p) for p in DOCS)


def enum_values(path: Path, cls: str) -> list[str]:
    """The string values of ``class <cls>(StrEnum)`` in ``path``, in order."""
    text = read(path)
    body = text[text.index(f"class {cls}("):].split("\n\n\n", 1)[0]
    return re.findall(r'^\s+[A-Z_]+ = "([a-z_]+)"', body, re.M)


def set_literal(path: Path, name: str) -> set[str]:
    """The strings of ``<name>: frozenset[str] = frozenset({...})`` in ``path``."""
    text = read(path)
    m = re.search(rf"^{name}\b[^=]*=\s*frozenset\(\{{(.*?)\}}\)", text, re.M | re.S)
    if m is None:
        raise AssertionError(f"{name} not found in {path}")
    return set(re.findall(r'"([^"]*)"', m.group(1)))


def design_example() -> dict:
    """The complete design file of references/design-file.md (its one ```json block)."""
    import json
    text = read(SKILL / "references" / "design-file.md")
    blocks = re.findall(r"```json\n(.*?)```", text, re.S)
    if len(blocks) != 1:
        raise AssertionError(f"design-file.md holds {len(blocks)} json blocks, expected 1")
    return json.loads(blocks[0])


def keys_of(value: object) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in keys_of(v)}
    if isinstance(value, list):
        return {k for v in value for k in keys_of(v)}
    return set()


class DesignFileReference(unittest.TestCase):
    """What holds without a reference checkout: the example is a file, and it leaves the drawing policy alone."""

    def test_the_example_is_json_in_the_format(self) -> None:
        example = design_example()
        self.assertEqual(example["format"], "ai-eda-design/1")
        self.assertTrue(example["components"] and example["nets"])

    def test_the_example_sets_no_schematic_layout(self) -> None:
        self.assertNotIn("schematic_layout", keys_of(design_example()))
        self.assertIn("never write `topology.schematic_layout`", read(SKILL / "references" / "design-file.md"))
        self.assertIn("Never write `topology.schematic_layout`", read(SKILL / "SKILL.md"))


@unittest.skipIf(SRC is None, "AI_EDA_ENGINEER_SRC is not set: no reference checkout to compare with")
class SkillMatchesTheReferenceSource(unittest.TestCase):
    def test_external_actions_are_the_tools_enum(self) -> None:
        actions = enum_values(SRC / "ai_eda" / "security" / "approval.py", "ExternalAction")
        self.assertGreater(len(actions), 10)
        skill = read(SKILL / "SKILL.md")
        top = "\n".join(skill.splitlines()[:40])
        pipeline = read(SKILL / "references" / "pipeline.md")
        for action in actions:
            with self.subTest(action):
                self.assertIn(action, top, "named in SKILL.md's safety block")
                self.assertIn(f"`{action}`", pipeline, "named in pipeline.md's External actions")
        words = {10: "ten", 11: "eleven", 12: "twelve", 13: "thirteen", 14: "fourteen", 15: "fifteen"}
        count = words.get(len(actions), str(len(actions)))
        self.assertIn(f"The {count} actions", skill)
        self.assertIn(f"{count.capitalize()} actions the tool models", pipeline)

    def test_the_stages_are_the_tools_stages_in_order(self) -> None:
        stages = enum_values(SRC / "ai_eda" / "workflow" / "stages.py", "Stage")
        table = re.findall(r"^\| \d+ \| ([a-z_]+) \|", read(SKILL / "references" / "pipeline.md"), re.M)
        self.assertEqual(table, stages)
        self.assertIn(f"{len(stages)} stages", read(SKILL / "SKILL.md"))

    def test_every_llm_provider_is_named(self) -> None:
        m = re.search(r"LLM_PROVIDER_CHOICES\s*=\s*\(([^)]*)\)", read(SRC / "ai_eda" / "cli.py"))
        self.assertIsNotNone(m)
        providers = re.findall(r'"([a-z_]+)"', m.group(1))
        text = docs_text()
        for provider in providers:
            with self.subTest(provider):
                self.assertRegex(text, rf"--llm [a-z_|]*\b{provider}\b")

    def test_confirmation_words_are_the_tools(self) -> None:
        extraction = SRC / "ai_eda" / "llm" / "extraction.py"
        answers = read(SKILL / "references" / "answers.md")
        block = answers[answers.index("Accepted confirmations"):].split("\n\n", 1)[0]
        listed = {w.strip(" .`") for w in re.split(r"[,;:\n]|\. ", block)}
        for name in ("CONFIRM_ANSWERS", "NEGATIVE_ANSWERS"):
            for word in sorted(set_literal(extraction, name)):
                with self.subTest(f"{name}: {word}"):
                    self.assertIn(word, listed)

    def test_subcommands_named_in_the_skill_exist(self) -> None:
        commands = set(re.findall(r'sub\.add_parser\(\s*"([a-z-]+)"', read(SRC / "ai_eda" / "cli.py")))
        self.assertIn("run", commands)
        used = set(re.findall(r"`ai-eda ([a-z][a-z-]*)", docs_text())) | set(re.findall(r"^ai-eda ([a-z][a-z-]*)", docs_text(), re.M))
        self.assertEqual(sorted(used - commands), [])

    def test_flags_named_in_the_skill_exist(self) -> None:
        reference = "\n".join(read(p) for p in [*sorted((SRC / "ai_eda").rglob("*.py")), *sorted(SRC.glob("install.*"))])
        # a flag the tool defines, or one its own help and hints print (the doctor's install hints quote other programs' flags)
        known = set(re.findall(r"(?<![\w-])(--[a-z][a-z0-9-]*)", reference))
        own = {"--lang", "--no-pdf"}  # scripts/deliver.py's own flags
        missing = set()
        for line in docs_text().splitlines():
            if "kicad-cli" in line:  # KiCad's own flags
                continue
            for flag in re.findall(r"(?<![\w-])(--[a-z][a-z0-9-]*)", line):
                if flag not in known and flag not in own:
                    missing.add(flag)
        self.assertEqual(sorted(missing), [])

    def test_template_ids_exist(self) -> None:
        design = "\n".join(read(p) for p in sorted((SRC / "ai_eda" / "design").rglob("*.py")))
        rows = re.findall(r"^\| ([a-z0-9_]+) \| ", read(SKILL / "references" / "answers.md"), re.M)
        ids = [r for r in rows if r != "id"]
        self.assertEqual(len(ids), 13)
        for ident in ids:
            with self.subTest(ident):
                self.assertIn(f'"{ident}"', design)

    def test_figure_titles_deliver_py_matches_are_written_by_the_tool(self) -> None:
        """deliver.py repeats the stage reports' figures by words in their titles: those words must still be the tool's."""
        report = "\n".join(read(p) for p in sorted((SRC / "ai_eda" / "report").rglob("*.py")))
        text = read(DELIVER)
        titles = []
        for name in ("SIM_FIGURES", "NET_FIGURES", "BOARD_FIGURES"):
            m = re.search(rf"^{name} = \(([^)]*(?:\([^)]*\)[^)]*)*)\)", text, re.M)
            self.assertIsNotNone(m, name)
            titles += re.findall(r'"([^"]+)"', m.group(1))
        titles += re.findall(r'^WAVE_TITLE = "([^"]+)"', text, re.M)
        titles += re.findall(r'"(0\d_[^"]+)"', re.search(r"^STAGE_REPORTS = \(.*\)$", text, re.M).group(0))
        self.assertGreaterEqual(len(titles), 9)
        for title in titles:
            with self.subTest(title):
                self.assertIn(title, report)


    def test_every_key_of_the_design_file_example_is_a_field_of_the_format(self) -> None:
        source = read(SRC / "ai_eda" / "design" / "design_file.py")
        fields = set(re.findall(r"^    ([a-z_]+): ", source, re.M))
        self.assertIn("serves_requirements", fields)
        self.assertEqual(sorted(keys_of(design_example()) - fields - {"params"} - set(self._param_names())), [])

    def _param_names(self) -> list[str]:
        """Analysis and stimulus params are ngspice's own names, not fields of the format."""
        example = design_example()
        sim = example.get("simulation") or {}
        return [k for x in [*sim.get("analyses", []), *sim.get("stimuli", [])] for k in (x.get("params") or {})]

    def test_the_reductions_and_devices_named_are_the_tools(self) -> None:
        text = read(SKILL / "references" / "design-file.md")
        source = read(SRC / "ai_eda" / "ir" / "simulation.py")

        def members(cls: str) -> set[str]:
            body = source[source.index(f"class {cls}("):]
            body = body[: body.index("\nclass ", 1)]
            return set(re.findall(r'^    [A-Z_]+ = "([A-Za-z_]+)"', body, re.M))

        line = text[text.index("- `reduce`:"):].split("\n- ", 1)[0]
        named = set(re.findall(r"`([a-z_]+)`", line)) - {"reduce", "bound", "at_most", "at_least"}
        self.assertEqual(sorted(named), sorted(members("Reduce")))
        line = text[text.index("- `spice.device` is"):].split(". ", 1)[0]
        devices = set(re.findall(r"\b([A-Z])\b", line))
        self.assertEqual(sorted(devices | {"S"}), sorted(members("SpiceDevice")))  # S: simulation elements only

    def test_the_layout_policy_the_skill_leaves_alone_still_exists(self) -> None:
        self.assertIn("schematic_layout", read(SRC / "ai_eda" / "ir" / "topology.py"))
        self.assertIn("schematic.layout", read(SRC / "docs" / "SCHEMATIC_LAYOUT.md"))

if __name__ == "__main__":
    unittest.main()
