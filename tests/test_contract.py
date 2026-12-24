# Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE.
"""The skill's facts against the AI EDA Engineer source they were read from, stdlib only.

Point ``AI_EDA_ENGINEER_SRC`` at a checkout of the reference system (CI checks out the commit named in
references/pipeline.md); without it every test here is skipped. The source is read as text and never imported; only
hash_file_set is compiled and run, so ir/project.py must parse on the running Python.

    AI_EDA_ENGINEER_SRC=../AI_EDA_Engineer python -m unittest tests.test_contract -v
"""

from __future__ import annotations

import importlib.util
import os
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / ".agents" / "skills" / "eda-engineer"
DOCS = [SKILL / "SKILL.md", *sorted((SKILL / "references").glob("*.md"))]
DELIVER = SKILL / "scripts" / "deliver.py"
PRECHECK = SKILL / "scripts" / "precheck.py"
DRAW = SKILL / "scripts" / "draw_schematic.py"
SRC = Path(os.environ["AI_EDA_ENGINEER_SRC"]).resolve() if os.environ.get("AI_EDA_ENGINEER_SRC") else None


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def script(path: Path):
    """One of the skill's own scripts as a module."""
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
        own = set(re.findall(r'add_argument\("(--[a-z-]+)"', read(DELIVER) + read(PRECHECK) + read(DRAW)))  # the flags of the skill's own scripts
        self.assertGreaterEqual(own, {"--lang", "--pictures", "--blocks"})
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

        line = re.split(r"\n- |\n\n", text[text.index("- `reduce`:"):], maxsplit=1)[0]
        named = set(re.findall(r"`([a-z_]+)`", line)) - {"reduce", "bound", "at_most", "at_least"}
        self.assertEqual(sorted(named), sorted(members("Reduce")))
        line = text[text.index("- `spice.device` is"):].split(". ", 1)[0]
        devices = set(re.findall(r"\b([A-Z])\b", line))
        self.assertEqual(sorted(devices | {"S"}), sorted(members("SpiceDevice")))  # S: simulation elements only

    def test_the_layout_policy_the_skill_leaves_alone_still_exists(self) -> None:
        self.assertIn("schematic_layout", read(SRC / "ai_eda" / "ir" / "topology.py"))
        self.assertIn("schematic.layout", read(SRC / "docs" / "SCHEMATIC_LAYOUT.md"))

    # --- the grammar tables of design-file.md, which the tool itself checks only after the user confirmed

    def _simulation_table(self, name: str, enum: str) -> dict:
        """``{enum value: [names]}`` of ``<name>: dict[...] = {<enum>.X: ("a", "b"), ...}`` in ir/simulation.py (nested tuples flattened)."""
        source = read(SRC / "ai_eda" / "ir" / "simulation.py")
        body = re.search(rf"^{name}: [^\n]*= \{{\n(.*?)^\}}", source, re.M | re.S).group(1)
        defined = next(text for text in map(read, sorted((SRC / "ai_eda").rglob("*.py"))) if f"class {enum}(" in text)
        values = dict(re.findall(r'^    ([A-Z_]+) = "([A-Za-z_]+)"', defined[defined.index(f"class {enum}("):].split("\n\n\n", 1)[0], re.M))
        return {values[key]: re.findall(r'"([a-z0-9_]+)"', rest) for key, rest in re.findall(rf"^    {enum}\.([A-Z_]+): (.*?)(?=^    {enum}\.|\Z)", body, re.M | re.S)}

    def _tuple(self, name: str) -> list:
        """The names in ``<name>: ... = ("a", "b", ...)`` or ``= frozenset({<enum>.X, ...})`` of ir/simulation.py."""
        text = re.search(rf"^{name}: [^\n=]*= ([^\n]*)", read(SRC / "ai_eda" / "ir" / "simulation.py"), re.M).group(1)
        return re.findall(r'"([a-z_]+)"', text) or [n.lower() for n in re.findall(r"Reduce\.([A-Z_]+)", text)]

    def _rows(self, first: str) -> dict:
        """``{first cell: other cells}`` of the table in design-file.md whose first header cell is ``first``."""
        table = re.search(rf"^\| {re.escape(first)} \|.*\n\|[-|: ]+\n((?:\|.*\n)+)", read(SKILL / "references" / "design-file.md"), re.M).group(1)
        cells = [[c.strip() for c in row.strip("|").split(" | ")] for row in table.splitlines()]
        return {re.match(r"`?([a-z_, ]+)", c[0]).group(1).strip(): c[1:] for c in cells}

    def test_stimulus_params(self) -> None:
        tool = self._simulation_table("STIMULUS_PARAMS", "StimulusKind")
        rows = self._rows("stimulus `kind`")
        self.assertEqual(sorted(rows), sorted(tool))
        for kind, params in tool.items():
            with self.subTest(kind):
                required, _, rest = rows[kind][-1].partition(";")
                named = [n for n in re.findall(r"`([a-z0-9]+)`", required) if n != "params"]
                self.assertEqual(named, params or ["value"])
                if kind == "sine":
                    self.assertEqual(re.findall(r"`([a-z0-9]+)`", rest), self._tuple("SINE_OPTIONAL_PARAMS"))

    def test_analysis_params(self) -> None:
        tool = self._simulation_table("ANALYSIS_PARAMS", "SpiceAnalysis")
        optional = self._simulation_table("ANALYSIS_OPTIONAL_PARAMS", "SpiceAnalysis")
        rows = self._rows("analysis `kind`")
        self.assertEqual(sorted(rows), sorted(tool))
        for kind, params in tool.items():
            with self.subTest(kind):
                needed, _, rest = (set(re.findall(r"`([a-z]+)`", part)) - {"true", "false"} for part in rows[kind][-1].partition("optional"))
                self.assertEqual(sorted(rest), sorted(optional[kind]))
                self.assertEqual(sorted(needed), sorted({*params, *(self._tuple("AC_VARIATIONS") if kind == "ac" else ())} - rest))

    def test_reduction_params(self) -> None:
        tool = self._simulation_table("REDUCE_PARAMS", "Reduce")
        rows = {name.strip(): cells for names, cells in self._rows("reduction").items() for name in names.split(",")}
        self.assertEqual(sorted(rows), sorted(tool))
        for kind, params in tool.items():
            with self.subTest(kind):
                on, needs = rows[kind]
                named = set(re.findall(r"`([a-z0-9_]+)`", needs)) - {"params", "ref", "reference_vector"}
                self.assertEqual(sorted(named), sorted((set(params) | ({"at"} if kind in ("at", "db_at") else set())) - {"ref"}))
                self.assertEqual("reference" in needs, "ref" in params)
                self.assertEqual("optional" in needs, kind in self._tuple("OPTIONAL_WINDOW_REDUCES"))
                if kind in self._tuple("WINDOW_REDUCES") + self._tuple("OPTIONAL_WINDOW_REDUCES"):
                    self.assertEqual(on, "tran")

    def test_every_object_of_the_example_has_only_the_keys_of_its_model(self) -> None:
        source = read(SRC / "ai_eda" / "design" / "design_file.py")

        def fields(cls: str) -> set:
            body = source[source.index(f"class {cls}("):].split("\n\n\n", 1)[0]
            return set(re.findall(r"^    ([a-z_]+): ", body, re.M))

        example = design_example()
        simulation = example["simulation"]
        pairs = [("DesignFile", [example]), ("DesignTopology", [example["topology"]]), ("DesignPart", example["components"]),
                 ("DesignSpice", [c["spice"] for c in example["components"]]), ("DesignNet", example["nets"]), ("DesignSimulation", [simulation]),
                 ("DesignStimulus", simulation["stimuli"]), ("DesignAnalysis", simulation["analyses"]), ("DesignExpectation", simulation["expectations"])]
        for cls, objects in pairs:
            for item in objects:
                with self.subTest(cls):
                    self.assertEqual(sorted(set(item) - fields(cls)), [])

    def test_what_the_skill_says_of_the_board_is_the_tools(self) -> None:
        """Clearance, track width, layers and edges: no check of the tool looks at them, so the texts are all the user hears of it."""
        maze, functional, layers = (read(SRC / "ai_eda" / p) for p in ("tools/routing/maze.py", "tools/placement/functional.py", "design/package_layers.py"))

        def number(pattern: str, text: str) -> str:
            found = re.search(pattern, text, re.M)
            self.assertIsNotNone(found, pattern)
            return f"{float(found.group(1)):g}"

        fine = maze.split("FINE_RULES: dict", 1)[1].split("}", 1)[0]
        pitch = number(r"^FINE_PITCH_MM = ([\d.]+)", maze)
        width, gap, edge = (number(rf"^    {name}: float = ([\d.]+)", maze) for name in ("track_width_mm", "clearance_mm", "edge_clearance_mm"))
        fine_width, fine_gap = (number(rf'"{name}": ([\d.]+)', fine) for name in ("track_width_mm", "clearance_mm"))
        guide = " ".join(read(SKILL / "references" / "design-file.md").split())
        self.assertIn(f"Any two nets are {gap} mm apart ({fine_gap} mm on a board with a pad pitch below {pitch} mm)", guide)
        precheck, deliver = script(PRECHECK), script(DELIVER)
        self.assertIn(f"Every track is {width} mm wide ({fine_width} mm on a board with such a pitch), supply and load tracks too, and the file cannot change it: "
                      f"good for about {precheck.carries(float(width)):.1f} A ({precheck.carries(float(fine_width)):.1f} A) at 10 degC rise. 3 A takes 1.4 mm, 5 A 2.8 mm", guide)
        self.assertIn(f"one of {width} mm has about {0.01724 / float(width) / 0.035:.1f} mohm per mm, so 0.5 A over 40 mm and back loses about 50 mV.", guide)  # copper: 0.01724 ohm mm2/m
        self.assertIn(f"Every net gets {gap} mm of space and tracks {width} mm wide (about 1.2 A), on a board with a pad pitch below {pitch} mm {fine_gap} mm and {fine_width} mm (about 0.9 A)", read(ROOT / "README.md"))
        self.assertIn(f"모든 넷의 간격은 {gap} mm, 배선 폭은 {width} mm(약 1.2 A)입니다. 패드 간격이 {pitch} mm보다 좁은 부품이 있는 보드에서는 {fine_gap} mm와 {fine_width} mm(약 0.9 A)입니다.", read(ROOT / "README.ko.md"))
        report = read(SRC / "ai_eda" / "report" / "stages.py")
        k, exponent, area, rise, copper = (float(number(rf"^{name} = ([\d.]+)", report)) for name in ("IPC2221_K_OUTER", "IPC2221_DT_EXP", "IPC2221_AREA_EXP", "IPC2221_DELTA_T_C", "COPPER_THICKNESS_UM"))
        for mm, ampere in ((0.25, 0.8), (0.4, 1.2), (1.4, 3), (2.8, 5)):
            for made in (precheck, deliver):  # each has the formula: neither needs the other to start
                self.assertAlmostEqual(made.carries(mm), k * rise ** exponent * (mm / 0.0254 * copper / 1000 / 0.0254) ** area, places=6)
            self.assertTrue(ampere <= precheck.carries(mm) < 1.1 * ampere, mm)
        for page, words in (("SKILL.md", f"every net gets {gap} mm of space and tracks good for about 1.2 A."), ("references/design-file.md", f"it keeps {edge} mm, DRC asks 0.5 mm")):
            self.assertIn(words, " ".join(read(SKILL / page).split()))
        self.assertIn('r.startswith(("J", "P"))', functional)
        self.assertIn("HOLE_MIN_AREA_MM2 = 400\n", functional)
        for part in ("LMR33610", "STM32F4"):
            self.assertRegex(layers, rf'start=4, floor=4,[^@]*?prefixes=\("{part}",\)')
            self.assertIn(part, guide)
        self.assertIn("LAYER_ESCALATION: tuple[int, ...] = (2, 4, 6, 8, 10, 12)", read(SRC / "ai_eda" / "design" / "stackup.py"))
        self.assertIn("CORE_MIN_PADS = 32\n", read(SRC / "ai_eda" / "tools" / "placement" / "core_ring.py"))
        self.assertIn("quote/backtick characters are forbidden", read(SRC / "ai_eda" / "tools" / "spice" / "ngspice_shared.py"))

    def test_multi_unit_symbols_are_still_refused(self) -> None:
        phrase = "multi-unit symbols are not supported yet"
        self.assertIn(phrase, read(SRC / "ai_eda" / "compilers" / "pins.py"))
        self.assertIn(phrase, read(SKILL / "references" / "design-file.md"))

    def test_what_deliver_py_says_of_the_stages_and_the_simulation_is_in_the_records(self) -> None:
        stages = re.findall(r'^    [A-Z_]+ = "([a-z_]+)"', read(SRC / "ai_eda" / "workflow" / "stages.py").split("class Stage(", 1)[1].split("\n\n\n", 1)[0], re.M)
        self.assertEqual({key[2:] for key in script(DELIVER).TEXT["ko"] if key.startswith("w_")}, set(stages))  # a sentence for every stage, and for no other
        for path, wanted in {
            "tools/spice/stage.py": ['"corners": "not simulated",', '"temperature_c": NGSPICE_DEFAULT_TEMP_C if ', '"conditions": conditions,', '"model_cards": report["model_cards"],', '"excluded": report["excluded"],'],
            "compilers/spice.py": ['"of": ', '"note": '],
            "design/design_file.py": ['f"{self.note}; model card {sha256} " + (f"from {source}" if source else MODEL_CARD_NO_SOURCE)'],
            "tools/placement/functional.py": ['exclude_reason="mechanical mounting hole"'],
        }.items():
            for text in wanted:
                self.assertIn(text, read(SRC / "ai_eda" / path), path)

    def test_deliver_py_hashes_a_file_set_as_the_tool_does(self) -> None:
        import ast
        import hashlib
        import tempfile
        source = read(SRC / "ai_eda" / "ir" / "project.py")
        node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == "hash_file_set")
        node.returns, node.args.args[0].annotation = None, None
        scope = {"hashlib": hashlib, "Path": Path}
        exec(compile(ast.Module(body=[node], type_ignores=[]), "project.py", "exec"), scope)
        deliver = script(DELIVER)
        self.assertEqual(set(deliver.CHECKED_KINDS) - set(re.findall(r'^    [A-Z_]+ = "([a-z_]+)"', source[source.index("class ArtifactKind("):].split("\n\n\n", 1)[0], re.M)), set())
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / name for name in ("b.gbr", "a.drl", "보드.gbr")]
            for path in paths:
                path.write_bytes(path.name.encode("utf-8") * 3)
            self.assertEqual("sha256:" + deliver.file_set_sha256(paths), scope["hash_file_set"](paths))

    def test_the_rawfile_name_deliver_py_reads_is_the_tools(self) -> None:
        self.assertIn('{name}.{kind}.raw', read(DELIVER))
        self.assertIn('workdir / f"{netlist_path.stem}.{analysis.value}.raw"', read(SRC / "ai_eda" / "tools" / "spice" / "runner.py"))

    def test_what_precheck_py_calls_in_the_tool_exists(self) -> None:
        import ast

        def bound(module: str) -> set[str]:
            """The names at the top of a module of the source, imported ones included, and of a package its modules."""
            path = SRC.joinpath(*module.split("."))
            names: set[str] = {file.stem for file in path.glob("*.py")}
            for node in ast.parse(read(path / "__init__.py" if path.is_dir() else path.with_suffix(".py"))).body:
                if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                    names.add(node.name)
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    names |= {(a.asname or a.name).split(".")[0] for a in node.names}
                elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                    names |= {t.id for t in (node.targets if isinstance(node, ast.Assign) else [node.target]) if isinstance(t, ast.Name)}
            return names

        tree = ast.parse(read(PRECHECK))
        imports = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or "").startswith("ai_eda")]
        self.assertGreater(len(imports), 5)
        for node in imports:
            self.assertEqual({a.name for a in node.names} - bound(node.module), set(), node.module)
        constant = {n.targets[0].id: ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in ("STAGES", "FIRST", "CANNOT")}
        stages = re.findall(r'^    ([A-Z_]+) = "', read(SRC / "ai_eda" / "workflow" / "stages.py").split("class Stage(", 1)[1].split("\n\n\n", 1)[0], re.M)
        for used in (constant["STAGES"], constant["FIRST"]):
            self.assertEqual([s for s in stages if s in used], list(used))  # the tool's names, in the tool's order
        types = read(SRC / "ai_eda" / "ir" / "components.py").split("class PinElectricalType(StrEnum):", 1)[1].split("\n\n\n", 1)[0]
        self.assertEqual(set().union(*constant["CANNOT"].values(), {"power_in", "power_out"}) - set(re.findall(r'^    [A-Z_]+ = "([a-z_]+)"', types, re.M)), set())
        agents, base, orchestrator = (read(SRC / "ai_eda" / p) for p in ("agents/base.py", "design/base.py", "workflow/orchestrator.py"))
        for field in ("workdir: Path", "tools: dict[str, Any]", "answers: dict[str, str]", "description: str", "target: str", "operation: str", "payload: Any", "rationale: str"):
            self.assertIn(f"    {field}", agents)
        self.assertRegex(base, r"(?s)class DesignChange\(.*?    description: str\n    target: str\n    operation: str\n    payload: Any.*?    rationale: str")
        self.assertIn("    def apply_proposals(ir: CircuitIR, proposals: list[IRProposal]) -> None:", orchestrator)
        self.assertIn("self.stages: dict[Stage, StageFn] = {", orchestrator)
        self.assertIn("outcome = self.stages[stage](ir, self.ctx)", orchestrator)
        self.assertIn("    def latest_by_check(self) -> dict[str, ValidationResult]:", read(SRC / "ai_eda" / "ir" / "validation.py"))
        cli = read(SRC / "ai_eda" / "cli.py")
        for key in re.findall(r'"(\w+)": \w+(?:\(\))?[,}]', read(PRECHECK).split("tools={", 1)[1].split("},", 1)[0] + "}"):
            self.assertIn(f'"{key}"', cli)
        for path, wanted in {
            "design/design_file.py": ["def load_design_file(", "    def for_board(self, pcb: PCBDesign | None) -> DesignFilePlan:", '    sha256: str = ""'],
            "ir/project.py": ["    def load(cls, path: str | Path) -> "],
            "ir/pcb.py": ["    def placement(self, ref: str) -> Placement | None:", "    outline: BoardOutline | None = None", "    silkscreen: list[SilkText] = ", "    kind: SilkKind = ",
                          "    component_ref: str | None = None", '    USER = "user"', "    width_mm: float", "    height_mm: float", "    origin_x_mm: float = 0.0", "    origin_y_mm: float = 0.0",
                          "    x_mm: float", "    y_mm: float", "    rotation_deg: float = 0.0", "    side: BoardSide = ", '    TOP = "top"', "    layers: list[Layer] = ", "    placements: list[Placement] = ",
                          "    tracks: list[Track] = ", "    vias: list[Via] = ", '    kind: Literal["blind", "buried", "micro"] | None = '],
            "ir/components.py": ["    electrical_type: PinElectricalType = ", "    footprint: LibraryRef | None = None", "    library: str", "    name: str"],
            "ir/nets.py": ['    GROUND = "ground"', '    POWER = "power"'],
            "ir/simulation.py": ["    params: dict[str, Traced] = ", "    elements: list[SimElement] = ", "    reference_net: str", "    pin_order: list[str]", "    model_name: str | None", "    model_card: ", "    exclude: bool", "    value: ",
                                 "    ignored_pins: dict[str, str] = ", "    device: SpiceDevice", '    source: Literal["voltage", "current"]', '    DC = "dc"', '    S = "S"'],
            "tools/kicad/library.py": ["    def load_footprint(self, ref: LibraryRef) -> FootprintDef:", "    def pad(self, number: str) -> Pad | None:", "    lib_id: str", "    descr: str", "    node: list\n", "    pads: list[Pad]",
                                       "    courtyard: BBox | None", "    number: str", "    pad_type: str", "    x: float", "    y: float", "    x1: float", "    y1: float", "    x2: float", "    y2: float"],
            "tools/kicad/geometry.py": ["def pad_copper_center(placement: Placement, pad: Pad) -> tuple[float, float]:", "def footprint_bbox(placement: Placement, fp: FootprintDef) -> BBox | None:",
                                        "def to_board(placement: Placement, px: float, py: float) -> tuple[float, float]:"],
            # the distances board.json keeps, and the rule by which the board is refused for a part's pins and pads
            "tools/placement/grid.py": ["SPACING_MM = 1.0\n", "MARGIN_MM = 2.0\n"],
            "compilers/pcb.py": ['electrical = {p.number for p in fp.pads if p.number and p.pad_type != "np_thru_hole"}', "without_pad = sorted(ir_pins - pad_numbers)", "extra = sorted(electrical - ir_pins)"],
        }.items():
            for text in wanted:
                self.assertIn(text, read(SRC / "ai_eda" / path), path)
        written = read(SRC / "ai_eda" / "design" / "design_file.py")
        for section, fields in (("DesignOutline", ("width_mm", "height_mm", "origin_x_mm", "origin_y_mm")), ("DesignFixed", ("ref", "x_mm", "y_mm", "rotation_deg", "side")), ("DesignBoard", ("outline", "fixed"))):
            body = written.split(f"class {section}(_Strict):", 1)[1].split("\n\n\n", 1)[0]
            for field in fields:  # what board.json holds is a `board` section
                self.assertRegex(body, rf"(?m)^    {field}: ", section)
        self.assertRegex(read(SRC / "ai_eda" / "tools" / "kicad" / "cli.py"), r"def render\(\s*self,\s*pcb: Path,\s*out_png: Path,\s*side: ")

    def test_the_messages_precheck_py_reads_are_the_tools(self) -> None:
        """What it picks out of a stage's line, spelled as the source spells it: a changed wording would make it silent, not fail."""
        for path, wanted in {
            "agents/pcb.py": ['"unrouted: DRC will report', 'f"not placed: ', 'f"not routed: ', "={answer!r} not understood (the only answer"],
            "tools/functional_intent.py": [": unassociated"],
            "tools/placement/fixed.py": ['raise CompileError(f"fixed part(s) {outside} lie outside {size} '],  # quoted in design-file.md, "The board"
            "tools/placement/functional.py": ['f"constraint not met: {ref} {distance:.3f} mm > {limit:g} mm "', 'f"UNVERIFIED: {ref} mating direction requires mechanical intent; ',
                                              "import CompileError", "def association_limit(a) -> tuple[float, bool]:",  # measured with these two, in the words of the first
                                              "def connection_distance(p: Placement, fp: FootprintDef, number: str, target: Placement, target_fp: FootprintDef,\n" + 24 * " " + "target_number: str) -> float:"],
            "tools/silkscreen/place.py": ['"silkscreen title not placed: ', '"silkscreen: pin label(s) skipped (never overlapped): " + "; ".join(f"{label}: {why}"', 'label = f"{comp.ref}.{number} {net}"'],
            "tools/spice/stage.py": ['CHECK_ID = "spice"', 'f"{CHECK_ID}.{'],
            "tools/kicad/cli.py": ['"errors": errors,', '"warnings": ', '"other_severity": ', '"kicad.erc"', '"kicad.drc"'],
        }.items():
            for text in wanted:
                self.assertIn(text, read(SRC / "ai_eda" / path), path)


if __name__ == "__main__":
    unittest.main()
