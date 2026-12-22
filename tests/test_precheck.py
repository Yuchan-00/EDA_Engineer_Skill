# Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE.
"""scripts/precheck.py: its own readings and refusals everywhere, its run on a real design file where ai-eda, KiCad and ngspice are installed.

CI has none of the three, so there the last class is skipped; what the script calls in ai-eda is compared with the source by
tests/test_contract.py. To run all of it, put the installed ``ai-eda`` on PATH (``ai-eda doctor --strict`` exits 0):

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


def part(ref: str, value: str, device: str = "", *, number: object = None, unit: str | None = None, pins: tuple = (("1", "~"), ("2", "~")), order: tuple = (), model: str | None = None, card: str = "",
         exclude: bool = False, serves: tuple = (), symbol: str = "Device:R") -> SimpleNamespace:
    """A component with the attributes the script reads, named as in ai_eda.ir."""
    spice = SimpleNamespace(exclude=exclude, device=SimpleNamespace(value=device) if device else None, value=None if number is None else SimpleNamespace(value=number, unit=unit),
                            pin_order=list(order), model_name=model, model_card=SimpleNamespace(value=card) if card else None)
    return SimpleNamespace(ref=ref, value=value, spice=spice, pins=[SimpleNamespace(number=n, name=name) for n, name in pins], serves_requirements=list(serves),
                           symbol=SimpleNamespace(**dict(zip(("library", "name"), symbol.split(":")))))


def source(name: str, net: str, reference: str, value: object, *, kind: str = "dc", what: str = "voltage", params: tuple = ()) -> SimpleNamespace:
    return SimpleNamespace(id=name, source=what, net=net, reference_net=reference, kind=SimpleNamespace(value=kind), value=None if value is None else SimpleNamespace(value=value), params=dict.fromkeys(params))


def element(name: str, net: str, reference: str) -> SimpleNamespace:
    """A part of the simulation only: a load, a button's switch."""
    return SimpleNamespace(id=name, net=net, reference_net=reference)


def place(ref: str, number: str) -> tuple:
    """Where a pad is on the board, mm; the script asks ai-eda."""
    return 17.21, 19.5 + int(number)


def design(components: list, nets: dict, expectations: tuple = (), requirements: tuple = (), stimuli: tuple = (), results: tuple = (), texts: tuple = (), swept: str = "",
           elements: tuple = ()) -> SimpleNamespace:
    return SimpleNamespace(
        pcb=SimpleNamespace(outline=SimpleNamespace(width_mm=43.87, height_mm=26.6200001), silkscreen=[SimpleNamespace(kind=kind, component_ref=ref) for kind, ref in texts]),
        validation=SimpleNamespace(latest_by_check=lambda: {r.check_id: r for r in results}),
        components=components,
        nets=[SimpleNamespace(name=n, kind=SimpleNamespace(value="ground" if n == "GND" else "signal"), serves_requirements=[],
                              pins=[SimpleNamespace(component_ref=p.split(".")[0], pin_number=p.split(".")[1]) for p in pins]) for n, pins in nets.items()],
        simulation=SimpleNamespace(expectations=[SimpleNamespace(requirement_id=r) for r in expectations], stimuli=list(stimuli), elements=list(elements),
                                   analyses=[SimpleNamespace(params={}), SimpleNamespace(params={"source": SimpleNamespace(value=swept), "start": SimpleNamespace(value=0.0)})]),
        requirements=SimpleNamespace(requirements=[SimpleNamespace(id=r) for r in requirements]))


def outcome(status: str, message: str = "") -> SimpleNamespace:
    return SimpleNamespace(status=SimpleNamespace(value=status), message=message)


def result(check: str, status: str, message: str = "", **details: object) -> SimpleNamespace:
    return SimpleNamespace(check_id=check, status=SimpleNamespace(value=status), message=message, details=details)


class ReadingTest(unittest.TestCase):
    """What the script itself reads from a design; everything else it prints is ai-eda's."""

    def test_the_number_in_a_value_text(self) -> None:
        for device, text, number in (
            ("R", "10k", 1e4), ("R", "8.2k 1%", 8200.0), ("R", "4k7", 4700.0), ("R", "0R1", 0.1), ("R", "0", 0.0), ("R", "100", 100.0), ("R", "100R", 100.0), ("R", "1M", 1e6),
            ("R", "10 kohm", 1e4), ("R", "2.2kΩ 0.1W", 2200.0), ("R", "47 ohm", 47.0), ("C", "100n 50V", 1e-7), ("C", "100nF/50V", 1e-7), ("C", "0.1uF", 1e-7), ("C", "2n2", 2.2e-9),
            ("C", "10µ 16V", 1e-5), ("C", "22 pF", 2.2e-11), ("L", "10mH", 0.01), ("L", "4u7", 4.7e-6), ("L", "10 uH 1A", 1e-5), ("R", "10 1%", 10.0),
            ("R", "1,6k", 1600.0), ("C", "0,1uF", 1e-7), ("C", "100n,50V", 1e-7), ("R", "10k, 1%", 1e4), ("R", "8.2 kohms", 8200.0), ("R", "100 (thin film)", 100.0), ("R", "10k thin film", 1e4),
        ):
            with self.subTest(device=device, text=text):
                self.assertAlmostEqual(precheck.printed_value(device, text), number, delta=1e-9 * number)
        for device, text in (("L", "600R@100MHz"), ("L", "4R7"), ("R", "NTC 10k"), ("C", "4k7x"), ("R", "MF52-103"), ("R", ""), ("C", "50V 100n"), ("R", "10V"), ("R", "10nF"), ("R", "1Meg"), ("C", "10UF"),
                             ("C", "100 nf"), ("R", "1.6 Kilo"), ("R", "1,600"), ("C", "10,16V")):
            with self.subTest(device=device, text=text):
                self.assertIsNone(precheck.printed_value(device, text))

    def test_a_value_text_that_is_not_simulated_is_said(self) -> None:
        ir = design([part("R1", "10k", "R", number=1000), part("R2", "10k 1%", "R", number=1e4), part("C1", "100n 50V", "C", number=1e-7), part("R3", "10k", "R", number=1000, exclude=True),
                     part("L1", "600R@100MHz", "L", number=1e-6), part("C2", "1u", "C", number=1e-7, unit="F"), part("R4", "10k", "R", number="10k"), part("R5", "0", "R", number=0.001),
                     part("R6", "1Meg", "R", number=1600, unit="ohm"), part("D1", "LED", "D"), part("U1", "555", "X", number=1.0)], {})
        self.assertEqual(precheck.value_texts(ir), (
            ["R1: value '10k' is 10000, but 1000 is simulated", "C2: value '1u' is 1e-06, but 1e-07 F is simulated"],
            ["L1: value '600R@100MHz' is not read as a number; 1e-06 is simulated, compare the two yourself", "R6: value '1Meg' is not read as a number; 1600 ohm is simulated, compare the two yourself"]))

    def test_the_wiring_names_the_pin_its_net_and_what_the_model_takes_it_for(self) -> None:
        card = "* open collector\n.subckt CMP inp inn\n+ vcc vee out params: gain=1k\nR1 inp inn 1\n.ends"
        ir = design([
            part("U1", "TL331", "X", pins=(("1", "-"), ("2", "V-"), ("3", "+"), ("4", "~"), ("5", "V+")), order=("3", "1", "5", "2", "4"), model="CMP", card=card),
            part("D1", "1N4148W", "D", pins=(("1", "K"), ("2", "A")), order=("1", "2")),  # the wrong order: the library's cathode is read as the anode
            part("R1", "10k", "R", number=1e4), part("J1", "IN", pins=(("1", "Pin_1"), ("2", "Pin_2")), exclude=True),
            part("U2", "AP2112K-3.3", pins=(("10", "VOUT"), ("2", "GND")), exclude=True),
            part("C1", "100u 16V", "C", number=1e-4, pins=(("1", ""), ("2", "")), symbol="Device:C_Polarized_Small"), part("C2", "100n", "C", number=1e-7, pins=(("1", ""), ("2", "")), symbol="Device:C"),
            part("H1", "MountingHole", exclude=True, pins=()), part("C3", "2x 100u", exclude=True, pins=(("1", ""), ("2", ""), ("3", "")), symbol="Device:C_Polarized_Series_2C"),
        ], {"REF": ["U1.3", "R1.1", "J1.1"], "SENSE": ["U1.1"], "GND": ["U1.2", "D1.1", "U2.2", "C1.1", "J1.2"], "OUT": ["U1.4", "D1.2"], "VCC": ["U1.5", "C1.2", "C3.1"]})
        self.assertEqual(precheck.wiring(ir), [
            "U1 TL331: 1 (-) on SENSE as inn, 2 (V-) on GND as vee, 3 (+) on REF as inp, 4 on OUT as out, 5 (V+) on VCC as vcc",
            "D1 1N4148W: 1 (K) on GND as anode, 2 (A) on OUT as cathode",
            "J1 IN: 1 on REF, 2 on GND",  # left out of the simulation: nothing else shows how it is wired
            "U2 AP2112K-3.3: 2 (GND) on GND, 10 (VOUT) on NO NET",
            "C1 100u 16V: 1 (+) on GND, 2 (-) on VCC",  # KiCad's symbol names no pin of it: a reversed one passes every check
            "C3 2x 100u: 1 (+) on VCC, 2 on NO NET, 3 (-) on NO NET",
        ])

    def test_the_roles_are_those_of_the_named_subcircuit(self) -> None:
        """A card may define helpers before the part's own subcircuit, and one part's card serves the others of its kind."""
        card = ".subckt HELP a b\nR1 a b 1\n.ends\n.subckt OPAMP2 x y\n.ends\n.subckt opamp in+ in- out\nX1 in+ out HELP\n.ends"
        pins = (("1", "OUT"), ("2", "-"), ("3", "+"))
        ir = design([part("U1", "A", "X", pins=pins, order=("3", "2", "1"), model="OPAMP", card=card), part("U2", "B", "X", pins=pins, order=("3", "2", "1"), model="OPAMP"),
                     part("U3", "C", "X", pins=pins, order=("3", "2", "1"), model="NOWHERE"),
                     part("U4", "D", "X", pins=pins, order=("3", "2", "1"), model="MACRO", card="* 1 = +in, 2 = -in, 3 = out\n.subckt MACRO 1 2 3\n.ends"),
                     part("U5", "E", "X", pins=(("1", "GND"), ("2", "~")), order=("1", "2"), model="T555", card=".subckt T555 GND 0\n.ends")], {"N": ["U1.1", "U2.1", "U3.1", "U4.1", "U5.1", "U5.2"]})
        self.assertEqual(precheck.wiring(ir), [
            *(f"{ref}: 1 (OUT) on N as out, 2 (-) on NO NET as in-, 3 (+) on NO NET as in+" for ref in ("U1 A", "U2 B")),
            "U3 C: 1 (OUT) on N, 2 (-) on NO NET, 3 (+) on NO NET",
            "U4 D: 1 (OUT) on N as node 3, 2 (-) on NO NET as node 2, 3 (+) on NO NET as node 1",  # the card's numbers, not the part's pins
            "U5 E: 1 (GND) on N as GND, 2 on N as node 0",
        ])

    def test_a_subcircuits_parameters_are_no_ports(self) -> None:
        for line in ("params: gain=1k", "PARAMS: gain = 1k", "gain=1k", "gain = 1k", ""):
            with self.subTest(line):
                self.assertEqual(precheck.ports(f"* model\n.SUBCKT AMP in vcc\n+ out {line}\nR1 in out 1\n.ends AMP", "AMP"), ["in", "vcc", "out"])
        self.assertEqual(precheck.ports(".model D1 D(IS=1n)", "D1"), [])
        self.assertEqual(precheck.ports(".subckt EMPTY\nR1 a b 1\n.ends", "EMPTY"), [])

    def test_requirements_no_answer_gave(self) -> None:
        ir = design([part("R1", "10k", serves=("req.gain", "req.supply"))], {}, expectations=("req.gain", None, "req.level"), requirements=("req.supply",))
        self.assertEqual(precheck.requirements_not_given(ir), ["req.gain", "req.level"])

    def test_nets_that_only_the_simulation_joins(self) -> None:
        parts = [part(ref, "", exclude=ref != "R1", symbol="Connector_Generic:Conn_01x03" if ref[0] == "J" else "Device:R") for ref in ("J1", "J2", "J3", "F1", "SW1", "U1", "R1")]
        nets = {"VIN": ["J1.1", "F1.1", "J3.1"], "VLED": ["R1.1"], "GND": ["J1.2", "U1.1", "J2.3"], "FUSED": ["F1.2", "U1.2"], "AVCC": ["U1.3"], "VCC": ["U1.4", "J1.3"], "RET": ["R1.2"],
                "A": ["J2.1"], "B": ["J2.2", "J3.2"], "COM": ["SW1.1"], "ON": ["SW1.2"], "OFF": ["SW1.3"]}
        said = "the 0 V stimulus AM joins the nets {} and {} in the simulation"
        for stimulus, words in (
            (source("AM", "VIN", "VLED", 0), " only; no copper joins them"), (source("AM", "VLED", "VIN", 0.0), " only; no copper joins them"),  # an ammeter between two halves of a net: the board stays open
            (source("AM", "RET", "GND", 0), " only; no copper joins them"), (source("AM", "GND", "RET", 0), " only; no copper joins them"),  # and in the way back to the ground
            (source("AM", "VCC", "AVCC", 0), " only; no copper joins them"), (source("AM", "A", "B", 0), " only; no copper joins them"),  # a part of many pins left out joins nothing, nor does a connector
            (source("AM", "VIN", "GND", 0), "; on the board only F1 or J1 or J3 can"), (source("AM", "GND", "AVCC", 0), "; on the board only U1 can"),  # an input held at 0 V, at a connector and by the MCU: right, or a way back that is open
            (source("AM", "VIN", "FUSED", 0), None), (source("AM", "COM", "ON", 0), None), (source("AM", "VIN", "B", 0), None),  # stands for the part between the two: a fuse, a closed switch, a jumper on a 2-pin header
            (source("AM", "VIN", "NA", 0), None),  # to a node of the simulation alone
            (source("AM", "A", "B", 5), None), (source("AM", "A", "B", 0, params=("ac",)), None), (source("AM", "A", "B", 0, what="current"), None), (source("AM", "A", "B", None, kind="pulse"), None),
        ):
            with self.subTest(stimulus):
                apart, held = precheck.joined_in_simulation_only(design(parts, nets, stimuli=(stimulus,)))
                self.assertEqual(apart + held, [said.format(stimulus.net, stimulus.reference_net) + words] if words else [])
                self.assertEqual(bool(apart), bool(words) and "only; " in words)
        self.assertEqual(precheck.joined_in_simulation_only(design(parts, nets, stimuli=(source("VB", "A", "B", 0),), swept="VB")), ([], []))  # its 0 V is only the sweep's start
        self.assertEqual(precheck.joined_in_simulation_only(SimpleNamespace(components=[], nets=[], simulation=None)), ([], []))

    def test_what_the_simulation_adds_stands_for_a_part_with_pins_there(self) -> None:
        """A button, a load, a supply: SPICE, ERC and DRC PASS as well when the part is wired elsewhere, or is not on the board at all."""
        parts = [part(ref, "", exclude=ref[0] != "R") for ref in ("J1", "J2", "J3", "J4", "SW1", "R1", "R2")]
        nets = {"V12": ["J1.1", "J2.1", "SW1.1"], "SW": ["SW1.2", "R1.1"], "GND": ["J1.2", "J2.3", "J4.2", "R2.2"], "COIL": ["J2.2"], "OUT": ["J3.1", "R1.2", "R2.1"], "GATE": ["R1.3"], "MID": ["R2.3"],
                "MIC": ["J4.1"]}
        press = source("PRESS", "NP", "GND", None, kind="pwl")
        chain = (source("AM", "V12", "NA", 0), press), (element("RCOIL", "NA", "NB"), element("LCOIL", "NB", "COIL"))
        only = "{} is in the simulation only: {}"
        for stimuli, elements, apart, look in (
            ((source("VSUP", "V12", "GND", 12), press), (element("SBTN", "V12", "SW"), element("RLOAD", "COIL", "GND")), [], []),  # a supply and a load at a connector, a button
            (*chain, [], []),  # through private nodes, in any order
            (chain[0][::-1], chain[1][::-1], [], []),
            ((source("VP", "N1", "GND", 5),), (element("RP1", "N1", "COIL"), element("RP2", "N1", "MIC")), [], []),  # each against the ground at its own connector
            ((source("VP", "N1", "GND", 5),), (element("RP1", "N1", "COIL"), element("RP2", "N1", "OUT")),
             [], [only.format("VP + RP1 + RP2 between COIL and GND and OUT", "no single part left out of it has pins on all of them (COIL: J2; GND: J1, J2, J4; OUT: J3)")]),
            ((source("VX", "NX", "GATE", 5),), (element("RN", "NY", "NZ"),), [], []),  # they join no two nets of the board
            ((), (element("RA", "NA", "V12"), element("RB", "NA", "GATE"), element("RC", "NA", "GND")),  # said once
             [only.format("RA + RB + RC between GATE and GND and V12", "no part left out of it (a connector, a button) has a pin on GATE")], []),
            ((), (element("SBTN", "V12", "GATE"),), [only.format("SBTN between GATE and V12", "no part left out of it (a connector, a button) has a pin on GATE")], []),  # the button is wired to another net
            ((source("VSUP", "MID", "GND", 5),), (), [], [only.format("VSUP between GND and MID", "right if it belongs to R2, which has pins there; a load or a supply needs a connector")]),
            ((source("VSUP", "GATE", "GND", 5),), (), [only.format("VSUP between GATE and GND", "no part left out of it (a connector, a button) has a pin on GATE")], []),  # the supply has no connector
            ((source("AM", "V12", "NA", 0),), (element("RX", "NA", "GATE"),), [only.format("AM + RX between GATE and V12", "no part left out of it (a connector, a button) has a pin on GATE")], []),
            ((), (element("RX", "OUT", "GND"),), [], [only.format("RX between GND and OUT", "right if it belongs to R2, which has pins there; a load or a supply needs a connector")]),
            ((), (element("RX", "OUT", "COIL"),), [], [only.format("RX between COIL and OUT", "no single part left out of it has pins on all of them (COIL: J2; OUT: J3)")]),
        ):
            with self.subTest(stimuli=[s.id for s in stimuli], elements=[e.id for e in elements]):
                self.assertEqual(precheck.joined_in_simulation_only(design(parts, nets, stimuli=stimuli, elements=elements)), (apart, look))

    def test_a_model_port_named_as_the_ground_is_on_the_ground_net(self) -> None:
        """ngspice joins it to the ground whatever the netlist says, so an IC with its ground pin on the supply PASSes."""
        nets = {"GND": ["U1.1", "U2.3"], "VCC": ["U1.2", "U2.1"], "OUT": ["U1.3"]}
        for port, order, said in (
            ("gnd", ("1", "2"), None), ("0", ("1", "2"), None), ("vss", ("2", "1"), None),
            ("gnd", ("2", "1"), "U1.2 is on VCC, but the model's port gnd is the ground in the simulation, whatever the net"),
            ("GND", ("4", "2"), "U1.4 is on NO NET, but the model's port GND is the ground in the simulation, whatever the net"),
            ("0", ("3", "2"), "U1.3 is on OUT, but the model's port 0 is the ground in the simulation, whatever the net"),
        ):
            with self.subTest(port=port, order=order):
                chip = part("U1", "555", "X", pins=tuple((n, "") for n in "1234"), order=order, model="T", card=f".subckt T {port} vcc\n.ends")
                left_out = part("U2", "MCU", "X", order=("1",), model="T", exclude=True)  # its card is not simulated
                self.assertEqual(precheck.joined_in_simulation_only(design([chip, left_out], nets)), ([said] if said else [], []))

    def test_what_was_not_placed_or_routed_is_picked_out_of_the_long_line(self) -> None:
        said = "2 proposal(s) applied, nothing verified; C2: unassociated; shared power/ground rails do not identify the served IC pin; routing.maze 0.2: 6 net(s) routed on F.Cu/B.Cu, 124 track(s); 0 left as routed, 21 skipped"
        self.assertEqual(precheck.placement_notes(said), ["C2: unassociated"])
        self.assertEqual(precheck.placement_notes("nothing verified; not placed: unknown pcb.placement_policy='x'; choose legacy or functional"), ["not placed: unknown pcb.placement_policy='x'"])
        self.assertEqual(precheck.placement_notes("placed; unrouted: DRC will report unconnected_items until routed; not routed: no path"), ["unrouted: DRC will report unconnected_items until routed", "not routed: no path"])
        missed = "constraint not met: C3 3.682 mm > 3 mm (FANOUT reservation, anchor extents or spacing; C3.2->U1.1)"
        self.assertEqual(precheck.placement_notes(f"placed; {missed}; placement.functional 1: 15 footprints"), [missed])  # whole, with the pins it is about
        opening = "UNVERIFIED: J1 mating direction requires mechanical intent; edge placement alone does not establish the opening"
        self.assertEqual(precheck.placement_notes(f"placed; {opening}; UNVERIFIED: oscillator routed lengths"), [opening.partition(";")[0]])

    def test_what_the_silkscreen_says_about_the_users_board(self) -> None:
        said = ("1 proposal(s) applied; silkscreen.place 0.1: 7 reference(s) on the silkscreen, 2 connector pin label(s) placed, 3 skipped, no title; silkscreen title not placed: no board corner has room for the box"
                "; silkscreen: pin label(s) skipped (never overlapped): TB1.1 V+: within 0.3 mm of the board edge; TB1.2 GND: within 0.3 mm of silk TB1; TB2.10 COIL_SW: within 0.3 mm of the board edge")
        self.assertEqual(precheck.placement_notes(said), [])  # the title is the temporary project's
        board = "on the 43.87 x 26.62 mm board: print it with board.silk_texts, or tell the user which pad is which"
        pads = "TB1.1 V+ (pad at 17.21, 20.5 mm), TB1.2 GND (pad at 17.21, 21.5 mm)", "TB2.10 COIL_SW (pad at 17.21, 29.5 mm)"
        self.assertEqual(precheck.unlabelled_pins(said, design([], {}), place), [f"no printed label at {', '.join(pads)} {board}"])
        labelled = design([], {}, texts=(("user", "TB1"), ("reference", "TB2"), ("user", None)))
        self.assertEqual(precheck.unlabelled_pins(said, labelled, place), [f"no printed label at {pads[1]} {board}"])  # the file's own texts name the pads of TB1
        self.assertEqual(precheck.unlabelled_pins(said, design([], {}, texts=(("user", "TB1"), ("user", "TB2"))), place), [])
        self.assertEqual(precheck.unlabelled_pins(said.partition("; silkscreen: pin")[0], design([], {}), place), [])

    def test_a_violation_is_one_line_with_its_places(self) -> None:
        found = SimpleNamespace(details={"errors": [], "warnings": [{"type": "net_conflict", "description": "Pad missing net", "items": [{"description": "Pad 4 of U1"}, {"description": "Pad 5 of U1"}]}]})
        self.assertEqual(precheck.violations(found), ["net_conflict: Pad missing net [Pad 4 of U1; Pad 5 of U1]"])


class FindingsTest(unittest.TestCase):
    """What is printed about the outcomes, what of it counts as not passed, and the exit code: without ai-eda, so CI holds it too."""

    def look(self, ir: SimpleNamespace, **changed: SimpleNamespace) -> tuple:
        outcomes = {"PLACEMENT": outcome("NOT_VERIFIED", "placed"), "SPICE": outcome("PASS", "ran"), "ERC": outcome("PASS", "0"), "DRC": outcome("PASS", "0"), **changed}
        return precheck.findings(ir, outcomes, place)

    def test_a_file_that_passes(self) -> None:
        ir = design([part("R1", "10k", "R", number=1e4)], {}, results=(result("spice", "PASS"), result("spice.gain", "PASS", "2.0"), result("component.fit", "NOT_VERIFIED"), result("kicad.erc", "PASS")))
        self.assertEqual(self.look(ir), (["SPICE PASS: ran", "  PASS         gain: 2.0", "ERC PASS: 0", "DRC PASS: 0"], []))

    def test_every_kind_of_finding_is_printed_and_counts(self) -> None:
        for changed, line, bad in (
            ({"SPICE": outcome("FAIL", "1 of 2")}, "SPICE FAIL: 1 of 2", "SPICE FAIL"),
            ({"SPICE": outcome("NOT_VERIFIED", "no engine")}, "SPICE NOT_VERIFIED: no engine", "SPICE NOT_VERIFIED"),
            ({"SPICE": outcome("UNRESOLVED", "coarse")}, "SPICE UNRESOLVED: coarse", "SPICE UNRESOLVED"),
            ({"ERC": outcome("FAIL", "1 error")}, "ERC FAIL: 1 error", "ERC FAIL"),
            ({"DRC": outcome("NOT_VERIFIED", "kicad-cli not available")}, "DRC NOT_VERIFIED: kicad-cli not available", "DRC NOT_VERIFIED"),
        ):
            with self.subTest(line):
                lines, found = self.look(design([], {}), **changed)
                self.assertIn(line, lines)
                self.assertEqual(found, [bad])
        for ir, line, bad in (
            (design([], {}, results=(result("review.spice_vs_requirements", "FAIL", "1 failed"), result("compile.bom", "PASS"))), "FAIL review.spice_vs_requirements: 1 failed", "review.spice_vs_requirements"),
            (design([part("R1", "10k", "R", number=1000)], {}), "VALUE R1: value '10k' is 10000, but 1000 is simulated", "value texts"),
            (design([], {"A": ["R1.1"], "B": ["R1.2"]}, stimuli=(source("AM", "A", "B", 0),)), "OPEN the 0 V stimulus AM joins the nets A and B in the simulation only; no copper joins them", "open on the board"),
            (design([part("R1", "", serves=("req.gain",))], {}), "REQUIREMENTS the file names and no --answer gave here: req.gain. Give the answers the project's run gets.", "requirements not given"),
        ):
            with self.subTest(line):
                lines, found = self.look(ir)
                self.assertIn(line, lines)
                self.assertEqual(found, [bad])

    def test_what_is_printed_to_look_at_does_not_fail_the_file(self) -> None:
        ir = design([part("L1", "600R@100MHz", "L", number=1e-6), part("J1", "", exclude=True)], {"EN": ["J1.1"], "GND": ["J1.2", "J1.3"], "V": ["J1.4"], "W": ["J1.5"]}, stimuli=(source("LOW", "EN", "GND", 0),))
        lines, bad = self.look(ir, PLACEMENT=outcome("NOT_VERIFIED", "placed; C2: unassociated; silkscreen: pin label(s) skipped (never overlapped): J1.1 VIN: within 0.3 mm of the board edge"))
        self.assertEqual((lines[0], lines[-2:], bad), ("PLACEMENT C2: unassociated", [
            "VALUE L1: value '600R@100MHz' is not read as a number; 1e-06 is simulated, compare the two yourself",
            "OPEN? the 0 V stimulus LOW joins the nets EN and GND in the simulation; on the board only J1 can"], []))
        self.assertTrue(lines[1].startswith("PLACEMENT no printed label at J1.1 VIN (pad at 17.21, 20.5 mm) on the "), lines[1])

    def test_a_violation_is_shown_under_its_check(self) -> None:
        erc = result("kicad.erc", "FAIL", errors=[{"type": "pin_not_driven", "description": "Input Power pin not driven", "items": [{"description": "Pin 5 of U1"}]}])
        lines, _ = self.look(design([], {}, results=(erc,)), ERC=outcome("FAIL", "1 error(s)"))
        self.assertEqual(lines[1:3], ["ERC FAIL: 1 error(s)", "  pin_not_driven: Input Power pin not driven [Pin 5 of U1]"])
        self.assertFalse(any(line.startswith("FAIL kicad.erc") for line in lines))  # said once

    def test_every_stage_that_can_fail_after_the_confirmation_is_run(self) -> None:
        self.assertEqual(precheck.STAGES, ("PLACEMENT", "FAB_CAPABILITY", "IR_BUILD", "CALCULATION", "SPICE", "SCHEMATIC", "ERC", "PCB", "DRC", "MANUFACTURABILITY", "MANUFACTURING_OUTPUTS", "INDEPENDENT_REVIEW"))

    def test_the_exit_code_and_the_last_line(self) -> None:
        code, last = precheck.verdict([], {"gain": "2"})
        self.assertEqual((code, last.endswith("wait for the answer.")), (0, True))
        code, last = precheck.verdict([], {"gain": "2", "pcb.placement_policy": "functional"})
        self.assertEqual(code, 0)
        self.assertTrue(last.endswith("The run that confirms it needs --answer pcb.placement_policy=functional again, else it builds another board."), last)
        code, last = precheck.verdict(["ERC FAIL", "value texts"], {"pcb.placement_policy": "functional"})
        self.assertEqual((code, last.startswith("RESULT: not passed (ERC FAIL, value texts). ")), (1, True))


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

    def test_a_program_lying_in_the_current_folder_is_not_taken(self) -> None:
        """Windows looks there first, and a project folder may hold a file of that name."""
        folder = str(Path(tempfile.gettempdir()).resolve())
        with mock.patch.dict(os.environ, {"PATH": os.pathsep.join([".", "", "bin", folder])}):
            for hit, taken in ((os.path.join(".", "ai-eda.cmd"), None), (None, None), (os.path.join(folder, "ai-eda"), os.path.join(folder, "ai-eda"))):
                with mock.patch.object(precheck.shutil, "which", return_value=hit) as which:
                    self.assertEqual(precheck.on_path("ai-eda"), taken)
                which.assert_called_once_with("ai-eda", path=folder)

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

    @classmethod
    def setUpClass(cls) -> None:
        doctor = subprocess.run(["ai-eda", "doctor", "--strict"], capture_output=True, text=True, encoding="utf-8", errors="replace", shell=os.name == "nt")
        if doctor.returncode:  # KiCad or ngspice is missing: the pre-check can only say NOT_VERIFIED there
            raise unittest.SkipTest("`ai-eda doctor --strict` finds a tool missing: " + doctor.stdout.strip().rpartition("\n")[2])

    def example(self) -> dict:
        return json.loads(re.search(r"```json\n(.*?)```", (SKILL / "references" / "design-file.md").read_text(encoding="utf-8"), re.S).group(1))

    def check(self, tmp: str, data: dict, *args: str, name: str = "design.json", python: str = sys.executable, **env: str) -> tuple:
        file = Path(tmp) / name
        file.write_text(json.dumps(data), encoding="utf-8")
        done = subprocess.run([python, str(SCRIPT), str(file), "--answer", "highpass_cutoff=1 kHz", *args], capture_output=True, text=True, encoding="utf-8", cwd=tmp,
                              env={**os.environ, "PYTHONUTF8": "1", "TMPDIR": tmp, "TEMP": tmp, "TMP": tmp, **env})
        return done.returncode, done.stdout, done.stderr

    def test_the_example_passes_and_nothing_is_left_behind(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = self.check(tmp, self.example(), "--pictures", str(Path(tmp) / "look"))
            self.assertEqual((code, err), (0, ""), out)
            for line in ("SPICE PASS: ", "ERC PASS: ", "DRC PASS: ", "RESULT: simulation, ERC and DRC PASS and nothing FAILs. This is not the project's verdict"):
                self.assertIn("\n" + line, out)
            self.assertNotIn(tmp + os.sep + "precheck_", out)
            self.assertEqual({p.name for p in Path(tmp).iterdir()} - {"org.kicad.kicad"}, {"design.json", "look"})  # the first is kicad-cli's own
            drawn = ["board_bottom.png", "board_bottom.svg", "board_top.png", "board_top.svg", "schematic.png", "schematic.svg"]
            if "\nno PNG of the schematic: no Chromium-family browser found" in out:
                drawn.remove("schematic.png")
            self.assertEqual(sorted(p.name for p in (Path(tmp) / "look").iterdir()), drawn)
            (Path(tmp) / "a file").write_text("", encoding="utf-8")
            code, out, err = self.check(tmp, self.example(), "--pictures", str(Path(tmp) / "a file"))
            self.assertEqual((code, out), (2, ""))  # before anything runs, not after all of it
            self.assertIn("a file", err)

    def test_a_wrong_file_is_found_before_anyone_confirms_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wrong = self.example()
            resistor = next(c for c in wrong["components"] if c["spice"].get("device") == "R")
            resistor["spice"]["value"]["value"] *= 10  # simulated ten times the resistor the BOM would order
            wrong["components"][0]["description"] = "two\nlines"  # the BOM refuses it, after everything else
            wrong["simulation"]["analyses"].append({"id": "sweep", "kind": "dc", "params": {"source": "VIN", "start": 0, "stop": 1, "step": 0.5}})
            # by ai-eda's own Python, on a console that cannot print the file's name
            code, out, _ = self.check(tmp, wrong, name="고역 필터.json", python=precheck.ai_eda_python(precheck.on_path("ai-eda")), PYTHONUTF8="0", PYTHONIOENCODING="cp1252")
            self.assertEqual(code, 1)
            self.assertIn("\\uace0\\uc5ed", out)
            self.assertIn("\nFAIL compile.bom: ", out)
            self.assertIn("\nSPICE FAIL: ", out)
            self.assertRegex(out, r"\n  FAIL +\w+: v\(OUT\)")
            self.assertRegex(out, rf"\nVALUE {resistor['ref']}: value '[^']+' is [\d.]+, but [\d.]+ .*is simulated")
            wrong["nets"][0]["pins"].append("X9.1")
            code, out, err = self.check(tmp, wrong)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("X9.1", err)


if __name__ == "__main__":
    unittest.main()
