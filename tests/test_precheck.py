# Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE.
"""scripts/precheck.py: its own readings and refusals everywhere, its run on a real design file where ai-eda, KiCad and ngspice are installed.

CI has none of the three, so there the last class is skipped; what the script calls in ai-eda is compared with the source by
tests/test_contract.py. To run all of it, put the installed ``ai-eda`` on PATH:

    python -m unittest tests.test_precheck -v
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / ".agents" / "skills" / "eda-engineer"
SCRIPT = SKILL / "scripts" / "precheck.py"
SPEC = importlib.util.spec_from_file_location("precheck", SCRIPT)
precheck = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(precheck)


def part(ref: str, value: str, device: str = "", *, number: object = None, pins: tuple = (("1", "~"), ("2", "~")), order: tuple = (), card: str = "", exclude: bool = False, serves: tuple = ()) -> SimpleNamespace:
    """A component with the attributes the script reads, named as in ai_eda.ir."""
    spice = SimpleNamespace(exclude=exclude, device=SimpleNamespace(value=device) if device else None, value=None if number is None else SimpleNamespace(value=number, unit=None),
                            pin_order=list(order), model_card=SimpleNamespace(value=card) if card else None)
    return SimpleNamespace(ref=ref, value=value, spice=spice, pins=[SimpleNamespace(number=n, name=name) for n, name in pins], serves_requirements=list(serves))


def source(name: str, net: str, reference: str, value: object, *, kind: str = "dc", what: str = "voltage", params: tuple = ()) -> SimpleNamespace:
    return SimpleNamespace(id=name, source=what, net=net, reference_net=reference, kind=SimpleNamespace(value=kind), value=None if value is None else SimpleNamespace(value=value), params=dict.fromkeys(params))


def design(components: list, nets: dict, expectations: tuple = (), requirements: tuple = (), stimuli: tuple = ()) -> SimpleNamespace:
    return SimpleNamespace(
        components=components,
        nets=[SimpleNamespace(name=n, kind=SimpleNamespace(value="ground" if n == "GND" else "signal"), serves_requirements=[],
                              pins=[SimpleNamespace(component_ref=p.split(".")[0], pin_number=p.split(".")[1]) for p in pins]) for n, pins in nets.items()],
        simulation=SimpleNamespace(expectations=[SimpleNamespace(requirement_id=r) for r in expectations], stimuli=list(stimuli)),
        requirements=SimpleNamespace(requirements=[SimpleNamespace(id=r) for r in requirements]))


class ReadingTest(unittest.TestCase):
    """What the script itself reads from a design; everything else it prints is ai-eda's."""

    def test_the_number_in_a_value_text(self) -> None:
        for device, text, number in (
            ("R", "10k", 1e4), ("R", "8.2k 1%", 8200.0), ("R", "4k7", 4700.0), ("R", "0R1", 0.1), ("R", "0", 0.0), ("R", "100", 100.0), ("R", "100R", 100.0), ("R", "1M", 1e6),
            ("R", "10 kohm", 1e4), ("R", "2.2kΩ 0.1W", 2200.0), ("R", "47 ohm", 47.0), ("C", "100n 50V", 1e-7), ("C", "100nF/50V", 1e-7), ("C", "0.1uF", 1e-7), ("C", "2n2", 2.2e-9),
            ("C", "10µ 16V", 1e-5), ("C", "22 pF", 2.2e-11), ("L", "10mH", 0.01), ("L", "4u7", 4.7e-6), ("L", "10 uH 1A", 1e-5), ("R", "10 1%", 10.0),
        ):
            with self.subTest(device=device, text=text):
                self.assertAlmostEqual(precheck.printed_value(device, text), number, delta=1e-9 * number)
        for device, text in (("L", "600R@100MHz"), ("L", "4R7"), ("R", "NTC 10k"), ("C", "4k7x"), ("R", "MF52-103"), ("R", ""), ("C", "50V 100n"), ("R", "10V"), ("R", "10nF")):
            with self.subTest(device=device, text=text):
                self.assertIsNone(precheck.printed_value(device, text))

    def test_a_value_text_that_is_not_simulated_is_said(self) -> None:
        ir = design([part("R1", "10k", "R", number=1000), part("R2", "10k 1%", "R", number=1e4), part("C1", "100n 50V", "C", number=1e-7), part("R3", "10k", "R", number=1000, exclude=True),
                     part("L1", "600R@100MHz", "L", number=1e-6), part("C2", "1u", "C", number=1e-7), part("R4", "10k", "R", number="10k"), part("R5", "0", "R", number=0.001)], {})
        self.assertEqual(precheck.value_differences(ir), ["R1: value '10k' is 10000, but 1000 is simulated", "C2: value '1u' is 1e-06, but 1e-07 is simulated"])

    def test_the_wiring_names_the_pin_its_net_and_what_the_model_takes_it_for(self) -> None:
        card = "* open collector\n.subckt CMP inp inn\n+ vcc vee out params: gain=1k\nR1 inp inn 1\n.ends"
        ir = design([
            part("U1", "TL331", "X", pins=(("1", "-"), ("2", "V-"), ("3", "+"), ("4", "~"), ("5", "V+")), order=("3", "1", "5", "2", "4"), card=card),
            part("D1", "1N4148W", "D", pins=(("1", "K"), ("2", "A")), order=("1", "2")),  # the wrong order: the library's cathode is read as the anode
            part("R1", "10k", "R", number=1e4), part("J1", "IN", pins=(("1", "Pin_1"), ("2", "Pin_2")), exclude=True),
            part("U2", "AP2112K-3.3", pins=(("10", "VOUT"), ("2", "GND")), exclude=True),
        ], {"REF": ["U1.3", "R1.1"], "SENSE": ["U1.1"], "GND": ["U1.2", "D1.1", "U2.2"], "OUT": ["U1.4", "D1.2"], "VCC": ["U1.5"]})
        self.assertEqual(precheck.wiring(ir), [
            "U1 TL331: 1 (-) on SENSE as inn, 2 (V-) on GND as vee, 3 (+) on REF as inp, 4 on OUT as out, 5 (V+) on VCC as vcc",
            "D1 1N4148W: 1 (K) on GND as anode, 2 (A) on OUT as cathode",
            "U2 AP2112K-3.3: 2 (GND) on GND, 10 (VOUT) on NO NET",
        ])

    def test_a_subcircuits_parameters_are_no_ports(self) -> None:
        for line in ("params: gain=1k", "PARAMS: gain = 1k", "gain=1k", "gain = 1k", ""):
            with self.subTest(line):
                self.assertEqual(precheck.ports(f"* model\n.SUBCKT AMP in vcc\n+ out {line}\nR1 in out 1\n.ends AMP"), ["in", "vcc", "out"])
        self.assertEqual(precheck.ports(".model D1 D(IS=1n)"), [])

    def test_requirements_no_answer_gave(self) -> None:
        ir = design([part("R1", "10k", serves=("req.gain", "req.supply"))], {}, expectations=("req.gain", None, "req.level"), requirements=("req.supply",))
        self.assertEqual(precheck.requirements_not_given(ir), ["req.gain", "req.level"])

    def test_nets_that_only_the_simulation_joins(self) -> None:
        nets = {"VIN": ["J1.1"], "VLED": ["R1.1"], "GND": ["J1.2"]}
        for stimulus, found in (
            (source("AM", "VIN", "VLED", 0), 1), (source("AM", "VLED", "VIN", 0.0), 1),  # an ammeter between two halves of a net: the board stays open
            (source("AM", "VIN", "NA", 0), 0), (source("LOW", "VIN", "GND", 0), 0),  # to a simulation node; an input held at 0 V
            (source("BAT", "VIN", "VLED", 5), 0), (source("DIFF", "VIN", "VLED", 0, params=("ac",)), 0), (source("IL", "VIN", "VLED", 0, what="current"), 0), (source("P", "VIN", "VLED", None, kind="pulse"), 0),
        ):
            with self.subTest(stimulus):
                lines = precheck.joined_in_simulation_only(design([], nets, stimuli=(stimulus,)))
                self.assertEqual(len(lines), found)
                self.assertTrue(all(line.startswith(f"the 0 V stimulus AM joins the nets {stimulus.net} and {stimulus.reference_net} in the simulation only") for line in lines))
        self.assertEqual(precheck.joined_in_simulation_only(SimpleNamespace(nets=[], simulation=None)), [])

    def test_what_was_not_placed_or_routed_is_picked_out_of_the_long_line(self) -> None:
        said = "2 proposal(s) applied, nothing verified; C2: unassociated; shared power/ground rails do not identify the served IC pin; routing.maze 0.2: 6 net(s) routed on F.Cu/B.Cu, 124 track(s); 0 left as routed, 21 skipped"
        self.assertEqual(precheck.placement_notes(said), ["C2: unassociated"])
        self.assertEqual(precheck.placement_notes("nothing verified; not placed: unknown pcb.placement_policy='x'; choose legacy or functional"), ["not placed: unknown pcb.placement_policy='x'"])
        self.assertEqual(precheck.placement_notes("placed; unrouted: DRC will report unconnected_items until routed; not routed: no path"), ["unrouted: DRC will report unconnected_items until routed", "not routed: no path"])

    def test_a_violation_is_one_line_with_its_places(self) -> None:
        found = SimpleNamespace(details={"errors": [], "warnings": [{"type": "net_conflict", "description": "Pad missing net", "items": [{"description": "Pad 4 of U1"}, {"description": "Pad 5 of U1"}]}]})
        self.assertEqual(precheck.violations(found), ["net_conflict: Pad missing net [Pad 4 of U1; Pad 5 of U1]"])


class StartTest(unittest.TestCase):
    """Which Python does the work, and what is refused before any of it."""

    def start(self, *args: str, **env: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1", **env})

    def test_the_python_behind_the_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            venv, local = home / "repo" / ".venv" / "bin", home / ".local" / "bin"
            for folder in (venv, local):
                folder.mkdir(parents=True)
            for name in ("ai-eda.exe", "ai-eda", "python3"):
                (venv / name).write_text("", encoding="utf-8")
            shim = local / "ai-eda.cmd"  # what ai-eda's installer writes on Windows
            for target in (str(venv / "ai-eda.exe"), "%EDA_TEST_HOME%" + str(venv / "ai-eda.exe")[len(str(home)):]):
                shim.write_text(f'@"{target}" %*\r\n', encoding="utf-8")
                with mock.patch.dict(os.environ, {"EDA_TEST_HOME": str(home)}):
                    self.assertEqual(precheck.ai_eda_python(str(shim)), str(venv / "python3"))
            (venv / "python.exe").write_text("", encoding="utf-8")
            shim.write_text(f'@"{venv / "ai-eda.exe"}" %*\r\n', encoding="utf-8")
            self.assertEqual(precheck.ai_eda_python(str(shim)), str(venv / "python.exe"))
            shim.write_text("@echo off\r\n", encoding="utf-8")
            self.assertIsNone(precheck.ai_eda_python(str(shim)))
            if os.name == "posix":
                (venv / "python.exe").unlink()
                (local / "ai-eda").symlink_to(venv / "ai-eda")
                self.assertEqual(precheck.ai_eda_python(str(local / "ai-eda")), str(venv / "python3"))
                (local / "lone").write_text("", encoding="utf-8")
                self.assertIsNone(precheck.ai_eda_python(str(local / "lone")))
        self.assertIsNone(precheck.ai_eda_python(None))

    def test_a_confirmation_is_never_taken(self) -> None:
        for item, words in (("confirm_design=yes", "only the user confirms"), (" confirm_parts=yes", "only the user confirms"), ("accept_implicit=x", "only the user confirms"), ("gain", "is not KEY=VALUE"), ("=x", "is not KEY=VALUE")):
            with self.subTest(item):
                done = self.start("d.json", "--answer", item)
                self.assertEqual((done.returncode, done.stdout), (2, ""))
                self.assertIn(words, done.stderr)
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("confirm_design", text)  # nor does it type one itself

    @unittest.skipIf(importlib.util.find_spec("ai_eda"), "this Python has ai-eda")
    def test_without_ai_eda_it_says_so(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            done = self.start("d.json", PATH=tmp)
            self.assertEqual((done.returncode, done.stdout), (3, ""))
            self.assertIn("name that one with --python", done.stderr)
            done = self.start("d.json", "--python", str(Path(tmp) / "no-python"))
            self.assertEqual(done.returncode, 3)
            self.assertIn("does not start", done.stderr)
        done = self.start("d.json", "--python", sys.executable)  # it starts once, not for ever
        self.assertEqual(done.returncode, 3)
        self.assertIn("no pre-check: stopped by ModuleNotFoundError", done.stderr)

    def test_a_stop_of_the_other_python_is_no_result(self) -> None:
        for code, expected in ((0, 0), (1, 1), (2, 2), (3, 3), (-11, 3), (9, 3)):
            with mock.patch.object(precheck.subprocess, "run", return_value=SimpleNamespace(returncode=code)) as started, contextlib.redirect_stderr(io.StringIO()) as said:
                self.assertEqual(precheck.main(["d.json", "--python", "py", "--answer", "gain=2 x"]), expected)
            self.assertEqual(started.call_args[0][0], ["py", str(SCRIPT), "d.json", "--python", "py", "--answer", "gain=2 x"])
            self.assertEqual(f"ended with code {code}" in said.getvalue(), code not in (0, 1, 2, 3))


@unittest.skipUnless(shutil.which("ai-eda"), "no `ai-eda` on PATH")
class RealRunTest(unittest.TestCase):
    """The example of references/design-file.md through the installed ai-eda, KiCad and ngspice."""

    def example(self) -> dict:
        return json.loads(re.search(r"```json\n(.*?)```", (SKILL / "references" / "design-file.md").read_text(encoding="utf-8"), re.S).group(1))

    def check(self, tmp: str, data: dict, *args: str) -> tuple:
        file = Path(tmp) / "design.json"
        file.write_text(json.dumps(data), encoding="utf-8")
        done = subprocess.run([sys.executable, str(SCRIPT), str(file), "--answer", "highpass_cutoff=1 kHz", *args], capture_output=True, text=True, encoding="utf-8", cwd=tmp,
                              env={**os.environ, "PYTHONUTF8": "1", "TMPDIR": tmp, "TEMP": tmp, "TMP": tmp})
        return done.returncode, done.stdout, done.stderr

    def test_the_example_passes_and_nothing_is_left_behind(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = self.check(tmp, self.example(), "--pictures", str(Path(tmp) / "look"))
            self.assertEqual((code, err), (0, ""), out)
            for line in ("SPICE PASS: ", "ERC PASS: ", "DRC PASS: ", "RESULT: simulation, ERC and DRC PASS and nothing FAILs. This is not the project's verdict"):
                self.assertIn("\n" + line, out)
            self.assertNotIn(tmp + os.sep + "precheck_", out)
            self.assertEqual({p.name for p in Path(tmp).iterdir()} - {"org.kicad.kicad"}, {"design.json", "look"})  # the first is kicad-cli's own
            self.assertEqual(sorted(p.name for p in (Path(tmp) / "look").iterdir()), ["board_bottom.png", "board_bottom.svg", "board_top.png", "board_top.svg", "schematic.svg"])

    def test_a_wrong_file_is_found_before_anyone_confirms_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wrong = self.example()
            resistor = next(c for c in wrong["components"] if c["spice"].get("device") == "R")
            resistor["spice"]["value"]["value"] *= 10  # simulated ten times the resistor the BOM would order
            code, out, _ = self.check(tmp, wrong)
            self.assertEqual(code, 1)
            self.assertIn("\nSPICE FAIL: ", out)
            self.assertRegex(out, r"\n  FAIL +\w+: v\(OUT\)")
            self.assertRegex(out, rf"\nVALUE {resistor['ref']}: value '[^']+' is [\d.]+, but [\d.]+ .*is simulated")
            wrong["nets"][0]["pins"].append("X9.1")
            code, out, err = self.check(tmp, wrong)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("X9.1", err)


if __name__ == "__main__":
    unittest.main()
