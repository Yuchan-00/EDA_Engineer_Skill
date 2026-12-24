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
import math
import os
import random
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
         exclude: bool = False, serves: tuple = (), symbol: str = "Device:R", ignored: tuple = ()) -> SimpleNamespace:
    """A component with the attributes the script reads, named as in ai_eda.ir; a pin is its number, its name and its type (passive)."""
    spice = SimpleNamespace(exclude=exclude, device=SimpleNamespace(value=device) if device else None, value=None if number is None else SimpleNamespace(value=number, unit=unit),
                            pin_order=list(order), model_name=model, model_card=SimpleNamespace(value=card) if card else None, ignored_pins=dict.fromkeys(ignored, "why"))
    return SimpleNamespace(ref=ref, value=value, spice=spice, pins=[SimpleNamespace(number=n, name=name, electrical_type=(*kind, "passive")[0]) for n, name, *kind in pins], serves_requirements=list(serves),
                           symbol=SimpleNamespace(**dict(zip(("library", "name"), symbol.split(":")))))


def source(name: str, net: str, reference: str, value: object, *, kind: str = "dc", what: str = "voltage", params: tuple = ()) -> SimpleNamespace:
    return SimpleNamespace(id=name, source=what, net=net, reference_net=reference, kind=SimpleNamespace(value=kind), value=None if value is None else SimpleNamespace(value=value), params=dict.fromkeys(params))


def element(name: str, net: str, reference: str, device: str = "R", value: float | None = 100.0) -> SimpleNamespace:
    """A part of the simulation only: a load, a button's switch."""
    return SimpleNamespace(id=name, net=net, reference_net=reference, device=SimpleNamespace(value=device), value=None if value is None else SimpleNamespace(value=value))


def place(ref: str, number: str) -> tuple:
    """Where a pad is on the board, mm; the script asks ai-eda."""
    return 17.21, 19.5 + int(number)


def board(**items: list) -> SimpleNamespace:
    """The layout, with the lists that are given."""
    pcb = SimpleNamespace(outline=SimpleNamespace(width_mm=43.87, height_mm=26.6200001, origin_x_mm=0.0, origin_y_mm=0.0), layers=["F.Cu", "B.Cu"],
                          **{key: items.get(key, []) for key in ("placements", "tracks", "vias", "silkscreen")})
    pcb.placement = lambda ref: next((p for p in pcb.placements if p.component_ref == ref), None)
    return pcb


def placed(ref: str, x: float, y: float, rotation: float = 0.0, side: str = "top") -> SimpleNamespace:
    return SimpleNamespace(component_ref=ref, x_mm=x, y_mm=y, rotation_deg=rotation, side=SimpleNamespace(value=side))


def footprint(name: str, contacts: tuple, body: tuple | None, *extra: tuple, node: tuple = (), descr: str = "") -> SimpleNamespace:
    """A library footprint: the places of its contacts, its courtyard (left, upper, right, lower), further pads (number, x, y), its drawing, its description."""
    pads = [(str(number), *at) for number, at in enumerate(contacts, 1)] + list(extra)
    return SimpleNamespace(lib_id=name, descr=descr, node=["footprint", name.partition(":")[2], *node], pads=[SimpleNamespace(number=n, x=x, y=y, pad_type="np_thru_hole" if n == "NP" else "smd") for n, x, y in pads],
                           courtyard=None if body is None else SimpleNamespace(**dict(zip(("x1", "y1", "x2", "y2"), body))))


def polygon(*points: tuple, layer: str = "F.SilkS", kind: str = "fp_poly") -> list:
    return [kind, ["pts", *(["xy", str(x), str(y)] for x, y in points)], ["layer", layer]]


def ruled(x1: float, y1: float, x2: float, y2: float, layer: str = "Dwgs.User") -> list:
    return ["fp_line", ["start", str(x1), str(y1)], ["end", str(x2), str(y2)], ["stroke", ["width", "0.1"], ["type", "solid"]], ["layer", layer]]


def written(text: str, x: float, y: float) -> list:
    return ["fp_text", "user", text, ["at", str(x), str(y), "0"], ["layer", "Cmts.User"]]


#: a screw terminal, wired at the side of the triangle; its body lies more to the other side. A socket with its shield's pads in front. A pin header.
TERMINAL = footprint("TerminalBlock_X:T_1x02_Horizontal", ((0, 0), (5, 0)), (-3, -6, 8, 5), node=(polygon((0, 5.1), (0.4, 5.7), (-0.4, 5.7)),))
SOCKET = footprint("Connector_USB:USB_C", ((-1, -3), (1, -3)), (-5, -4, 5, 4), ("SH", -4, 3.5), ("SH", 4, 3.5), ("MP", 0, 3), ("", 0, 3.5))
HEADER = footprint("Connector_X:H_1x02_Horizontal", ((0, 0), (0, 2.5)), (-2, -2, 11, 4.5))
#: the libraries of sockets lower than their plugs
LOW = ("Connector_USB", "Connector_Audio", "Connector_Video", "Connector_Card", "Connector_Coaxial")


def to_board(at: SimpleNamespace, x: float, y: float) -> tuple:
    """Where a point of a footprint is on the board, as ai_eda.tools.kicad.geometry has it: a quarter turn takes the right side up."""
    y, angle = -y if at.side.value == "bottom" else y, math.radians(at.rotation_deg)
    return at.x_mm + x * math.cos(angle) + y * math.sin(angle), at.y_mm - x * math.sin(angle) + y * math.cos(angle)


def box_of(at: SimpleNamespace, shape: SimpleNamespace) -> SimpleNamespace:
    corners = [to_board(at, x, y) for x in (shape.courtyard.x1, shape.courtyard.x2) for y in (shape.courtyard.y1, shape.courtyard.y2)]
    xs, ys = zip(*corners)
    return SimpleNamespace(x1=min(xs), y1=min(ys), x2=max(xs), y2=max(ys))


def pads_of(at: SimpleNamespace, shape: SimpleNamespace) -> SimpleNamespace:
    """The box of the copper; each pad here is 0.2 mm wide and high."""
    xs, ys = zip(*(to_board(at, pad.x, pad.y) for pad in shape.pads))
    return SimpleNamespace(x1=min(xs) - 0.1, y1=min(ys) - 0.1, x2=max(xs) + 0.1, y2=max(ys) + 0.1)


def design(components: list, nets: dict, expectations: tuple = (), requirements: tuple = (), stimuli: tuple = (), results: tuple = (), texts: tuple = (), swept: str = "",
           elements: tuple = ()) -> SimpleNamespace:
    return SimpleNamespace(
        pcb=board(silkscreen=[SimpleNamespace(kind=kind, component_ref=ref, text=text) for kind, ref, text in texts]),
        validation=SimpleNamespace(latest_by_check=lambda: {r.check_id: r for r in results}),
        components=components,
        nets=[SimpleNamespace(name=n, kind=SimpleNamespace(value="ground" if n.endswith("GND") else "power" if n[0] in "+V" else "signal"), serves_requirements=[],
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
        near = [part("R1", "4.7k", "R", number=5100), part("R2", "0R", "R", number=1), part("R3", "0R", "R", number=1.1), part("R4", "10k", "R", number=10010.1), part("R5", "10k", "R", number=9990.1)]
        self.assertEqual([line.partition(":")[0] for line in precheck.value_texts(design(near, {}))[0]], ["R1", "R3", "R4"])  # a 0 ohm link may stand for up to 1 ohm
        for symbol, counts in (("Device:R_Potentiometer_Trim", False), ("Device:Thermistor_NTC", False), ("Device:FerriteBead_Small", False), ("Sensor_Optical:LDR03", False), ("Device:R_Small", True), ("Device:Resonator", True)):
            with self.subTest(symbol):  # the printed value is that of one position, temperature or frequency
                said = "RV1: value '10k' is 10000, but 5000 is simulated"
                found = precheck.value_texts(design([part("RV1", "10k", "R", number=5000, symbol=symbol)], {}))
                self.assertEqual(found, ([said], []) if counts else ([], [f"{said}; right for a position, a temperature or a DC resistance"]))

    def test_the_wiring_names_the_pin_its_net_and_what_the_model_takes_it_for(self) -> None:
        card = "* open collector\n.subckt CMP inp inn\n+ vcc vee out params: gain=1k\nR1 inp inn 1\n.ends"
        ir = design([
            part("U1", "TL331", "X", pins=(("1", "-"), ("2", "V-"), ("3", "+"), ("4", "~"), ("5", "V+")), order=("3", "1", "5", "2", "4"), model="CMP", card=card),
            part("D1", "1N4148W", "D", pins=(("1", "K"), ("2", "A")), order=("1", "2")),  # the wrong order: the library's cathode is read as the anode
            part("R1", "10k", "R", number=1e4), part("J1", "IN", pins=(("1", "Pin_1"), ("2", "Pin_2")), exclude=True),
            part("U2", "AP2112K-3.3", pins=(("10", "VOUT"), ("2", "GND")), exclude=True),
            part("C1", "100u 16V", "C", number=1e-4, pins=(("1", ""), ("2", "")), symbol="Device:C_Polarized_Small"), part("C2", "100n", "C", number=1e-7, pins=(("1", ""), ("2", "")), symbol="Device:C"),
            part("RV1", "10k", "R", number=5e3, pins=(("1", "1"), ("2", "2"), ("3", "3")), symbol="Device:R_Potentiometer", order=("1", "2"), ignored=("3",)),
            part("H1", "MountingHole", exclude=True, pins=()), part("C3", "2x 100u", exclude=True, pins=(("1", ""), ("2", ""), ("3", "")), symbol="Device:C_Polarized_Series_2C"),
        ], {"REF": ["U1.3", "R1.1", "J1.1"], "SENSE": ["U1.1"], "GND": ["U1.2", "D1.1", "U2.2", "C1.1", "J1.2"], "OUT": ["U1.4", "D1.2", "RV1.1", "RV1.2"], "VCC": ["U1.5", "C1.2", "C3.1", "RV1.3"]})
        self.assertEqual(precheck.wiring(ir), [
            "U1 TL331: 1 (-) on SENSE as inn, 2 (V-) on GND as vee, 3 (+) on REF as inp, 4 on OUT as out, 5 (V+) on VCC as vcc",
            "D1 1N4148W: 1 (K) on GND as anode, 2 (A) on OUT as cathode",
            "J1 IN: 1 on REF, 2 on GND",  # left out of the simulation: nothing else shows how it is wired
            "U2 AP2112K-3.3: 2 (GND) on GND, 10 (VOUT) on NO NET",
            "C1 100u 16V: 1 (+) on GND, 2 (-) on VCC",  # KiCad's symbol names no pin of it: a reversed one passes every check
            "RV1 10k: 1 on OUT, 2 on OUT, 3 on VCC not simulated",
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
        parts = [part(ref, "", exclude=ref != "R1", symbol="Connector_Generic:Conn_01x03" if ref[0] == "J" else "Switch:SW_SPDT" if ref[0] == "S" else "Device:Fuse") for ref in ("J1", "J2", "J3", "F1", "SW1", "R1")]
        parts += [part("C1", "100n", exclude=True, symbol="Device:C"),
                  part("U1", "", exclude=True, symbol="MCU:M", pins=(("1", "GND", "power_in"), ("2", "PB1", "bidirectional"), ("3", "VCC", "power_in"), ("4", "AVCC", "power_in"), ("5", "PB2", "tri_state")))]
        nets = {"IN": ["J1.1", "F1.1", "J3.1", "C1.1"], "LED": ["R1.1"], "GND": ["J1.2", "U1.1", "J2.3", "C1.2"], "PB1": ["U1.2"], "PB2": ["U1.5"], "FUSED": ["F1.2", "U1.9"], "VCC": ["U1.3", "J1.3"], "AVCC": ["U1.4"],
                "RET": ["R1.2"], "A": ["J2.1"], "B": ["J2.2", "J3.2"], "COM": ["SW1.1"], "ON": ["SW1.2"], "OFF": ["SW1.3"]}
        open_, only = " only; no copper joins them", "; on the board only {} can"
        for net, reference, words in (
            ("IN", "LED", open_), ("LED", "IN", open_), ("RET", "GND", open_), ("GND", "RET", open_),  # an ammeter between two halves of a net, and in the way back to the ground: the board stays open
            ("VCC", "AVCC", open_), ("PB1", "PB2", open_), ("GND", "PB2", open_ and only.format("U1")), ("GND", "AVCC", open_),  # an IC joins none of its pins but, as an output, to its ground; no supply pin does
            ("A", "B", only.format("J2")), ("IN", "GND", only.format("J1 or J3")),  # contacts of one connector among others, an input held at 0 V from outside: right, or a way back that is open
            ("IN", "FUSED", None), ("COM", "ON", None), ("IN", "B", None),  # stands for the part between the two: a fuse, a closed switch, a jumper on a 2-pin header
            ("IN", "NA", None),  # to a node of the simulation alone
        ):
            for item, name in ((source("AM", net, reference, 0), "0 V stimulus AM"), (element("RT", net, reference, value=0.01), "element RT of 0.01 ohm"), (element("RT", net, reference, value=1), "element RT of 1 ohm")):
                with self.subTest(f"{name} between {net} and {reference}"):
                    ir = design(parts, nets, stimuli=(item,)) if item.id == "AM" else design(parts, nets, elements=(item,))
                    said = [f"the {name} joins the nets {net} and {reference} in the simulation{words}"] if words else []
                    self.assertEqual(precheck.joined_in_simulation_only(ir), (said, []) if words == open_ else ([], said))
        for stimulus in (source("AM", "A", "LED", 5), source("AM", "A", "LED", 0, params=("ac",)), source("AM", "A", "LED", 0, what="current"), source("AM", "A", "LED", None, kind="pulse"), source("VB", "A", "LED", 0)):
            with self.subTest(stimulus):  # no wire: it is judged as what it stands for
                self.assertNotIn(" joins the nets ", str(precheck.joined_in_simulation_only(design(parts, nets, stimuli=(stimulus,), swept="VB"))))
        self.assertNotIn(" joins the nets ", str(precheck.joined_in_simulation_only(design(parts, nets, elements=(element("RT", "A", "LED", value=1.1), element("CT", "A", "LED", "C", 1e-9))))))
        self.assertEqual(precheck.joined_in_simulation_only(SimpleNamespace(components=[], nets=[], simulation=None)), ([], []))

    def judged(self, said: str | None, counts: bool, parts: list, nets: dict, *items: SimpleNamespace) -> None:
        """What is said of ``items`` that are only in the simulation of the ``parts``, and whether it keeps the file from passing."""
        stimuli, elements = [i for i in items if hasattr(i, "source")], [i for i in items if not hasattr(i, "source")]
        found = precheck.joined_in_simulation_only(design(parts, nets, stimuli=stimuli, elements=elements))
        names = " + ".join(i.id for i in items) + " between " + " and ".join(sorted({n for i in items for n in (i.net, i.reference_net)} & set(nets))) + " is in the simulation only: "
        self.assertEqual(found, ([], []) if said is None else ([names + said], []) if counts else ([], [names + said]))

    def test_a_supply_of_the_simulation_needs_a_source_on_the_board(self) -> None:
        """SPICE, ERC and DRC PASS as well when nothing on the board gives the 5 V."""
        two = {"exclude": True}
        mcu = part("U1", "ATtiny85", **two, symbol="MCU:T", pins=(("1", "PB0", "bidirectional"), ("4", "GND", "power_in"), ("8", "VCC", "power_in")))
        cap = part("C1", "100n", **two, symbol="Device:C")
        jack, cell = part("J1", "12V IN", **two, symbol="Connector_Generic:Conn_01x02"), part("BT1", "CR2032", **two, symbol="Device:Battery_Cell", pins=(("1", "+"), ("2", "-")))
        ldo = part("U2", "L7805", **two, symbol="Regulator_Linear:L7805", pins=(("1", "VI", "power_in"), ("2", "GND", "power_in"), ("3", "VO", "power_out")))
        adjustable = part("U3", "LM317", **two, symbol="Regulator_Linear:LM317", pins=(("1", "ADJ", "input"), ("2", "VO", "power_out"), ("3", "VI", "power_in")))
        buck = part("U4", "BUCK", **two, symbol="Regulator_Switching:X", pins=(("1", "VIN", "power_in"), ("2", "GND", "power_in"), ("3", "SW", "input")))
        coil, simulated_coil = part("L1", "10u", **two, symbol="Device:L"), part("L1", "10u", "L", number=1e-5, symbol="Device:L")
        diode = part("D1", "SS14", **two, symbol="Device:D_Schottky", pins=(("1", "K"), ("2", "A")))
        fuse, button = part("F1", "1A", **two, symbol="Device:Fuse"), part("SW1", "RESET", **two, symbol="Switch:SW_Push")
        relay = part("K1", "G5V", **two, symbol="Relay:G5V-1", pins=(("1", ""), ("2", ""), ("3", "")))
        base = {"+5V": ["U1.8", "C1.1"], "GND": ["U1.4", "C1.2", "J1.2"], "+12V": ["J1.1"], "PB0": ["U1.1"]}
        supply = source("V5", "+5V", "GND", 5)
        none, only = "no source left out of it (a connector, a battery, a regulator) is on {}", "; {} it from there"
        through = "right if {0} gets its voltage through {1}; a source needs a connector, a battery or a regulator"
        for title, said, counts, more, pins in (
            ("an MCU and its capacitor alone", none.format("+5V") + only.format("U1 only takes"), True, [], {}),
            ("a regulator", None, False, [ldo], {"+12V": ["U2.1"], "GND": ["U2.2"], "+5V": ["U2.3"]}),
            ("a regulator without a ground pin", None, False, [adjustable], {"+12V": ["U3.3"], "ADJ": ["U3.1"], "+5V": ["U3.2"]}),
            ("a cell", None, False, [cell], {"+5V": ["BT1.1"], "GND": ["BT1.2"]}),
            ("a connector with the ground", None, False, [], {"+5V": ["J1.3"]}),
            ("a plug-in board", None, False, [part("A1", "Nano", **two, symbol="MCU_Module:Nano", pins=(("1", "+5V", "power_in"), ("2", "GND", "power_in")))], {"+5V": ["A1.1"], "GND": ["A1.2"]}),
            ("a connector without the ground", "no single part left out of it has pins on all of them (+5V: J2, U1; GND: J1, U1)", False, [part("J2", "", **two, symbol="Connector:P")], {"+5V": ["J2.1"]}),
            ("a fuse behind the jack", through.format("+5V", "F1"), False, [fuse], {"+12V": ["F1.1"], "+5V": ["F1.2"]}),
            ("a converter's coil", through.format("+5V", "L1"), False, [buck, coil], {"+12V": ["U4.1"], "GND": ["U4.2"], "SW": ["U4.3", "L1.1"], "+5V": ["L1.2"]}),
            ("the same coil, simulated", through.format("+5V", "L1"), False, [buck, simulated_coil], {"+12V": ["U4.1"], "GND": ["U4.2"], "SW": ["U4.3", "L1.1"], "+5V": ["L1.2"]}),
            ("a coil from nowhere", none.format("+5V") + only.format("L1 and U1 only take"), True, [coil], {"X": ["L1.1"], "+5V": ["L1.2"]}),
            ("a diode in its direction", through.format("+5V", "D1"), False, [diode], {"+12V": ["D1.2"], "+5V": ["D1.1"]}),
            ("a diode against it", none.format("+5V") + only.format("D1 and U1 only take"), True, [diode], {"+12V": ["D1.1"], "+5V": ["D1.2"]}),
            ("a protection diode to the ground", none.format("+5V") + only.format("D1 and U1 only take"), True, [diode], {"GND": ["D1.2"], "+5V": ["D1.1"]}),
            ("a motor from it to the ground", none.format("+5V") + only.format("M1 and U1 only take"), True, [part("M1", "", **two, symbol="Motor:Fan")], {"+5V": ["M1.1"], "GND": ["M1.2"]}),
            ("a button to the MCU's own pin", none.format("+5V") + only.format("SW1 and U1 only take"), True, [button], {"PB0": ["SW1.1"], "+5V": ["SW1.2"]}),
            ("a relay's contact from the jack", through.format("+5V", "K1"), False, [relay], {"+12V": ["K1.1"], "+5V": ["K1.2"]}),
            ("a small resistor from the jack", through.format("+5V", "R1"), False, [part("R1", "10", "R", number=10)], {"+12V": ["R1.1"], "+5V": ["R1.2"]}),
            ("a pull-up from the jack", none.format("+5V") + only.format("U1 only takes"), True, [part("R1", "10k", "R", number=1e4)], {"+12V": ["R1.1"], "+5V": ["R1.2"]}),
            ("a fuse and a coil in a row", through.format("+5V", "L1"), False, [fuse, coil], {"+12V": ["F1.1"], "X": ["F1.2", "L1.1"], "+5V": ["L1.2"]}),
        ):
            with self.subTest(title):
                nets = {net: base.get(net, []) + pins.get(net, []) for net in (*base, *(n for n in pins if n not in base))}
                self.judged(said, counts, [mcu, cap, part("J1", "12V IN", **two, symbol="Connector_Generic:Conn_01x03"), *more], nets, supply)
        # on a net that is no supply an IC gives the voltage with its output, not with its input; a sensor of the board may stand there simulated
        chip = part("U5", "REF", **two, symbol="IC:X", pins=(("1", "OUT", "output"), ("2", "GND", "power_in"), ("3", "IN", "input"), ("4", "IO", "bidirectional")))
        for pin, said in (("1", None), ("4", None), ("3", none.format("SENSE") + only.format("U5 only takes"))):
            with self.subTest(f"a signal at pin {pin}"):
                self.judged(said, True, [chip, jack], {"SENSE": [f"U5.{pin}"], "GND": ["U5.2", "J1.2"]}, source("VS", "SENSE", "GND", 1))
        self.judged(none.format("+5V or GND") + only.format("U1 only takes"), True, [mcu], {"+5V": ["U1.8"], "GND": ["U1.4"]}, supply)  # nor is there anything at the ground
        self.judged(none.format("OUT"), True, [jack], {"OUT": ["R9.1"], "GND": ["J1.2"]}, source("VS", "OUT", "GND", 1))  # nobody takes it either

    def test_a_button_or_a_load_of_the_simulation_needs_a_part(self) -> None:
        two = {"exclude": True}
        io = ("7", "PB1", "bidirectional"), ("4", "GND", "power_in"), ("5", "OUT", "output"), ("6", "OD", "open_collector"), ("8", "VCC", "power_in")
        mcu, jack = part("U1", "MCU", **two, symbol="MCU:T", pins=io), part("J1", "", **two, symbol="Connector_Generic:Conn_01x02")
        button, motor = part("SW1", "", **two, symbol="Switch:SW_Push"), part("M1", "", **two, symbol="Motor:Fan")
        amplifier = part("U2", "LM358", "X", symbol="Amplifier:X", pins=(("1", "OUT", "output"), ("2", "GND", "power_in"), ("3", "V+", "power_in"), ("4", "IN", "input")))
        resistor, cap, photo = part("R1", "1k", "R", number=1000), part("C1", "1u", **two, symbol="Device:C"), part("R2", "LDR", "R", number=1e4, symbol="Sensor_Optical:LDR03")
        press, load = (element("SB", "KEY", "GND", "S", None),), element("RL", "OUT", "GND")
        apart, load_missing = "no button, switch or relay left out of it has pins on all of them ({})", "no load left out of it (a connector, a motor) is on {}"
        several, inside, there = "no single part left out of it has pins on all of them ({})", "right if it is inside {}; a load needs a connector", "right if {} switches there; a button needs a part of its own"
        for title, said, counts, parts, nets, items in (
            ("a button", None, False, [button], {"KEY": ["SW1.1"], "GND": ["SW1.2"]}, press),
            ("a button wired elsewhere", apart.format("GND: SW1; KEY: none"), True, [button, resistor], {"KEY": ["R1.1"], "GND": ["SW1.2"], "X": ["SW1.1"]}, press),
            ("a capacitor is no button", apart.format("GND: none; KEY: none"), True, [cap], {"KEY": ["C1.1"], "GND": ["C1.2"]}, press),
            ("an open collector output", None, False, [mcu], {"KEY": ["U1.6"], "GND": ["U1.4"]}, press),
            ("a pin that may switch or only read", there.format("U1"), False, [mcu], {"KEY": ["U1.7"], "GND": ["U1.4"]}, press),
            ("such a pin with a ground of its own", there.format("U1"), False, [mcu, jack], {"KEY": ["U1.7"], "AGND": ["U1.4", "J1.2"], "GND": ["J1.1"]}, press),
            ("that pin to the supply", there.format("U1"), False, [mcu], {"KEY": ["U1.7"], "VCC": ["U1.8"]}, (element("SB", "KEY", "VCC", "S", None),)),
            ("a button outside, at two connectors", several.format("KEY: J1; VCC: J2"), False, [jack, part("J2", "", **two, symbol="Connector:P")], {"KEY": ["J1.1"], "VCC": ["J2.1"]}, (element("SB", "KEY", "VCC", "S", None),)),
            ("a photoresistor", there.format("R2"), False, [photo], {"KEY": ["R2.1"], "GND": ["R2.2"]}, press),
            ("a plain resistor is none", apart.format("GND: none; KEY: none"), True, [resistor], {"KEY": ["R1.1"], "GND": ["R1.2"]}, press),
            ("a load at a connector", None, False, [jack], {"OUT": ["J1.1"], "GND": ["J1.2"]}, (load,)),
            ("a load at one connector, the ground at another", None, False, [jack, motor], {"OUT": ["M1.1"], "GND": ["J1.2", "M1.2"]}, (load,)),
            ("a load nowhere", load_missing.format("OUT"), True, [jack, resistor], {"OUT": ["R1.1"], "GND": ["J1.2", "R1.2"]}, (load,)),
            ("an IC's supply current", inside.format("U2"), False, [amplifier, jack], {"V+": ["U2.3"], "GND": ["U2.2", "J1.2"]}, (source("IQ", "V+", "GND", 1e-3, what="current"),)),
            ("its output drives a load, it has none", load_missing.format("OUT"), True, [amplifier, jack], {"OUT": ["U2.1"], "GND": ["U2.2", "J1.2"]}, (load,)),
            ("an output is no load", inside.format("U1"), False, [mcu, jack], {"OUT": ["U1.5"], "GND": ["J1.2"]}, (load,)),
            ("a coil is a part", load_missing.format("OUT"), True, [mcu, jack], {"OUT": ["U1.5"], "GND": ["J1.2"]}, (element("RL", "OUT", "N1"), element("LL", "N1", "GND", "L", 1e-3))),
            ("a load across two connectors", several.format("OUT: J1; VCC: M1"), False, [jack, motor], {"OUT": ["J1.1"], "VCC": ["M1.1"]}, (element("RL", "OUT", "VCC"),)),
            ("a capacitor left out", None, False, [cap], {"OUT": ["C1.1"], "GND": ["C1.2"]}, (element("CL", "OUT", "GND", "C", 1e-6),)),
            ("a capacitor is no other load", load_missing.format("GND or OUT"), True, [cap], {"OUT": ["C1.1"], "GND": ["C1.2"]}, (load,)),
        ):
            with self.subTest(title):
                self.judged(said, counts, parts, nets, *items)
        faint = "right if it is a leakage or a stray capacitance, not a part"
        for item in (element("CS", "OUT", "IN", "C", 1e-9), element("RS", "OUT", "IN", "R", 1e7), source("IL", "OUT", "IN", 1e-6, what="current"), source("IL", "OUT", "IN", -1e-6, what="current")):
            self.judged(faint, False, [amplifier], {"OUT": ["U2.1"], "IN": ["U2.4"]}, item)
        for item in (element("CS", "OUT", "X", "C", 1.1e-9), element("RS", "OUT", "X", "R", 9e6), source("IL", "OUT", "X", 2e-6, what="current")):
            self.judged(load_missing.format("OUT or X"), True, [], {"OUT": ["U2.1"], "X": ["U2.4"]}, item)

    def test_what_meets_at_a_private_node_is_judged_together(self) -> None:
        jack, relay = part("J1", "", exclude=True, symbol="Connector_Generic:Conn_01x02"), part("J2", "", exclude=True, symbol="Connector_Generic:Conn_01x02")
        nets = {"+12V": ["J1.1", "J2.1"], "GND": ["J1.2"], "COIL": ["J2.2"], "GATE": ["R1.1"]}
        ammeter, press = source("AM", "+12V", "NA", 0), source("PRESS", "NP", "GND", None, kind="pwl")  # the button's own signal joins no two nets of the board
        for items in ((ammeter, press, element("RC", "NA", "NB"), element("LC", "NB", "COIL", "L", 1e-3)), (press, element("LC", "NB", "COIL", "L", 1e-3), ammeter, element("RC", "NA", "NB"))):
            stimuli, elements = [i for i in items if hasattr(i, "source")], [i for i in items if not hasattr(i, "source")]
            self.assertEqual(precheck.joined_in_simulation_only(design([jack, relay], nets, stimuli=stimuli, elements=elements)), ([], []))
        self.judged("no load left out of it (a connector, a motor) is on GATE", True, [jack, relay], nets, ammeter, element("RC", "NA", "NB"), element("LC", "NB", "GATE", "L", 1e-3))
        self.judged("no source left out of it (a connector, a battery, a regulator) is on GATE", True, [jack, relay], nets, source("VS", "NA", "GND", 5), element("RS", "NA", "GATE"))  # with its series resistor
        self.judged("no load left out of it (a connector, a motor) is on GATE", True, [jack, relay], nets, element("RA", "NA", "+12V"), element("RB", "NA", "GATE"), element("RC", "NA", "GND"))  # three nets, said once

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
        ignored = "pcb.placement='functional' not understood (the only answer is 'skip'); placing as usual"
        self.assertEqual(precheck.placement_notes(f"placed; {ignored}"), [ignored.partition(";")[0]])
        unprinted = "silkscreen: reference(s) on the fab layer (no free silk position): U1, C5"
        self.assertEqual(precheck.placement_notes(f"placed; {unprinted}; silkscreen: pin label(s) skipped (never overlapped): J1.1 IN: overlaps C1"), [unprinted])

    def test_a_part_too_far_from_its_ic_is_named_also_where_the_file_fixes_the_places(self) -> None:
        class Pin(SimpleNamespace):
            def __str__(self) -> str:
                return f"{self.component_ref}.{self.pin_number}"

        class CompileError(Exception):
            pass

        def distance(at: SimpleNamespace, shape: SimpleNamespace, number: str, to: SimpleNamespace, to_shape: SimpleNamespace, to_number: str) -> float:
            self.assertEqual((shape.lib_id, to_shape.lib_id, to_number), (at.component_ref, "U1", "5"))
            if number == "3":
                raise CompileError("unsupported geometry")
            return abs(at.x_mm - to.x_mm)

        def box(at: SimpleNamespace, shape: SimpleNamespace) -> SimpleNamespace:
            (x, y), = shape.pads[0].at, *shape.pads[1:]  # of one pad each
            return SimpleNamespace(x1=at.x_mm + x - 1, y1=at.y_mm + y - 1, x2=at.x_mm + x + 1, y2=at.y_mm + y + 1)

        def footprint(named: str) -> SimpleNamespace:
            return SimpleNamespace(lib_id=named, pads=[SimpleNamespace(number=number, at=at) for number, at in (("1", (0, 0)), ("3", (0, 0)), ("3", (4, 6)), ("5", (0, 0)))])

        functional = SimpleNamespace(CompileError=CompileError, association_limit=lambda entry: (3.0 if "supply" in entry.role else 10.0, False), connection_distance=distance)
        entries = [SimpleNamespace(terminal=Pin(component_ref=ref, pin_number=number), ic_pin=Pin(component_ref="U1", pin_number="5"), role=role)
                   for ref, number, role in (("C1", "1", "supply decoupling"), ("C2", "1", "supply decoupling"), ("R1", "2", "input"), ("C3", "3", "supply decoupling"), ("C4", "1", "supply decoupling"))]
        ir = SimpleNamespace(components=[SimpleNamespace(ref=ref, footprint=ref) for ref in ("U1", "C1", "C2", "R1", "C3", "C4")], topology=SimpleNamespace(pin_associations=entries),
                             pcb=board(placements=[placed("U1", 20, 5), placed("C1", 17, 5), placed("C2", 9.911, 5), placed("R1", 9, 5), placed("C3", 1, 5)]))  # C4 is nowhere
        missed = ["constraint not met: C2 10.089 mm > 3 mm (C2.1->U1.5)", "constraint not met: R1 11.000 mm > 10 mm (R1.2->U1.5)",
                  "constraint not met: C3 13.601 mm > 3 mm (C3.3->U1.5, by the boxes around the pads)"]  # which ai-eda's own measure refuses
        self.assertEqual(precheck.too_far(ir, footprint, functional, box), missed)
        ir.topology = None
        self.assertEqual(precheck.too_far(ir, None, functional, None), [])

    def test_a_blocks_file_is_checked_before_the_simulation_as_the_drawing_will_read_it(self) -> None:
        spec = importlib.util.spec_from_file_location("draw_schematic", SCRIPT.with_name("draw_schematic.py"))
        draw = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {spec.name: draw}):  # where its dataclasses look themselves up
            spec.loader.exec_module(draw)
        parts = [part("J1", "IN"), part("RV1", "10k", pins=tuple((str(n), "~") for n in range(1, 7))), part("H1", "")]
        for one, shape, only in zip(parts, (None, "Potentiometer_THT:Potentiometer_Alps_RK163_Dual_Horizontal", "MountingHole:MountingHole_3.2mm"), (False, False, True)):
            one.board_only, one.footprint = only, shape and SimpleNamespace(**dict(zip(("library", "name"), shape.split(":"))))
        circuit = precheck.to_divide(SimpleNamespace(components=parts, nets=[SimpleNamespace(name="IN_L")]), "volume", draw.halves_of)
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "blocks.json"
            for named, read in ((["RV1A"], ["RV1A"]), (["RV1"], ["RV1A", "RV1B"])):
                blocks = [{"id": "input", "title": "Input", "parts": ["J1"]}, {"id": "volume", "title": "Volume", "parts": named}]
                file.write_text(json.dumps({"format": draw.FORMAT, "title": "Volume", "blocks": blocks, "meaning": {"IN_L": "left"}, "captions": {"J1": "from the phone"}}), encoding="utf-8")
                if named == read:
                    with self.assertRaisesRegex(ValueError, "in no block are RV1B"):
                        draw.choose(circuit, None, Path(tmp))  # as the one that lies in the folder of the pictures
                else:
                    self.assertEqual(draw.choose(circuit, None, Path(tmp)), (file, []))
                    self.assertEqual([block.parts for block in draw.read_plan(file, circuit).blocks], [["J1"], read])

    def test_the_side_a_connector_opens_to(self) -> None:
        plain = ((0, 0), (5, 0)), (-3, -6, 8, 5)
        for shape, side in (
            (TERMINAL, (0, 1)), (SOCKET, (0, 1)), (HEADER, (1, 0)),
            (footprint("Connector_X:S", ((0, 0),), (-11, -2, 2, 2)), (-1, 0)), (footprint("Connector_X:S", ((0, 0),), (-2, -11, 2, 2)), (0, -1)),
            (footprint("Connector_X:S", ((0, 0),), (-2, -2, 2, 3.9)), None), (footprint("Connector_X:S", ((0, 0),), (-2, -2, 2, 4)), (0, 1)),  # the body 1 mm to one side
            (footprint("Connector_X:S", ((0, 0),), None), None), (footprint("Connector_X:S", (), (0, 0, 9, 1), ("MP", 0, 0)), None),
            (footprint("TerminalBlock_X:T", *plain), None),  # no triangle: a barrier strip
            (footprint("TerminalBlock_X:T", *plain, node=(polygon((0, -5.1), (0.4, -5.7), (-0.4, -5.7)),)), None),
            (footprint("TerminalBlock_X:T", *plain, node=(polygon((0, 5), (1, 6), layer="F.Fab"), polygon((0, 5), (1, 6), kind="fp_line"), ["descr", "wires"])), None),
            (footprint("Connector_Phoenix_SPT:PhoenixContact_SPT_1.5_2-H-3.5_1x02_P3.5mm_Horizontal", *plain), (0, 1)),  # known from its drawing: the body does not show it
            (footprint("Connector_Card:microSD_HC_Molex_104031-0811", ((0, 0),), (-5, -2, 5, 9)), (0, -1)),
        ):
            with self.subTest(shape.lib_id, box=vars(shape.courtyard) if shape.courtyard else None):
                self.assertEqual(precheck.opening(shape), side)

    def test_the_mark_of_the_boards_edge(self) -> None:
        """The line across the opening that the words are beside, as a point on the axis on which the connector opens."""
        across, words = ruled(-5, 3.5, 5, 3.5), written("PCB Edge", 0, 2.2)
        for node, mark in (
            ((across, words), (0, 3.5)), ((words, across), (0, 3.5)), ((ruled(5, 3.5, -5, 3.5, "Cmts.User"), written("Board edge", 9, 4.9)), (0, 3.5)),
            ((ruled(-1.5, 3.5, 1.5, 3.5), written("PCB-EDGE", 0, 3.5)), (0, 3.5)), ((ruled(-1.4, 3.5, 1.5, 3.5), words), None),  # 3 mm long at least
            ((across, written("PCB Edge", 0, 5.1)), None), ((across,), None), ((words,), None), ((across, written("Edge", 0, 3.5)), None),
            ((across, ruled(-5, 3.0, 5, 3.0), words), None), ((across, ruled(-5, 3.501, 5, 3.501), words), (0, 3.5)),  # two of them: which one is not said
            ((across, ruled(-5, 9, 5, 9), ruled(2, 0, 2, 9), ruled(-5, 3, 5, 3.6), words), (0, 3.5)),  # not a line far from the words, along the opening or a slanting one
            ((ruled(-5, 3.5, 5, 3.5, "F.SilkS"), words), None), ((ruled(-5, 3.5, 5, 3.5, "F.Fab"), words), None),
            ((ruled(-5, 3.5, 5, 3.5, "F.Fab"), written("PCB Edge", 0, 3.45)), (0, 3.5)),  # the outline of the body is on this layer too
        ):
            with self.subTest(node):
                self.assertEqual(precheck.edge_mark(footprint("Connector_USB:USB_C", ((-1, -3), (1, -3)), (-5, -4, 5, 4), node=node)), mark)
        self.assertEqual(precheck.edge_mark(footprint("Connector_X:H", ((0, 0), (0, 2.5)), (-2, -2, 11, 4.5), node=(ruled(9, -3, 9, 5), written("PCB Edge", 8, 7)))), (9, 0))
        self.assertIsNone(precheck.edge_mark(footprint("Connector_X:H", ((0, 0),), (-2, -2, 2, 2), node=(across, words))))  # which way it opens is not known

    def layout(self, connectors: dict, parts: dict | None = None, size: tuple = (43.87, 26.62), origin: tuple = (0.0, 0.0)) -> tuple:
        """The board with connectors (reference to footprint, x, y, rotation, side) and other parts (reference to x, y), and what is said of it."""
        shapes = {ref: at[0] for ref, at in connectors.items()}
        shapes.update(dict.fromkeys(parts or {}, footprint("Resistor_SMD:R", ((-1, 0), (1, 0)), (-1.5, -1, 1.5, 1))))
        components = [SimpleNamespace(ref=ref, footprint=SimpleNamespace(**dict(zip(("library", "name"), shape.lib_id.split(":"))))) for ref, shape in shapes.items()]
        pcb = board(placements=[placed(ref, *at[1:]) for ref, at in connectors.items()] + [placed(ref, *at) for ref, at in (parts or {}).items()])
        vars(pcb.outline).update(width_mm=size[0], height_mm=size[1], origin_x_mm=origin[0], origin_y_mm=origin[1])
        by_name = {shape.lib_id: shape for shape in shapes.values()}
        ir = SimpleNamespace(components=components, pcb=pcb)
        said, moved, area = precheck.openings(ir, lambda named: by_name[f"{named.library}:{named.name}"], box_of, pads_of, to_board)
        for ref, (x, y, rotation) in moved.items():  # what is promised: at an edge, open to the outside, 2 mm from it, 1 mm from everything
            old = pcb.placement(ref)
            pcb.placements[pcb.placements.index(old)] = placed(ref, x, y, rotation, old.side.value)
        self.assertTrue(area[2] >= origin[0] + size[0] and area[3] >= origin[1] + size[1], (area, size))  # to the last digit: the other parts stay where they are
        vars(pcb.outline).update(width_mm=area[2] - area[0], height_mm=area[3] - area[1])
        boxes = {ref: vars(box_of(pcb.placement(ref), shape)) for ref, shape in shapes.items()}
        gap = {ref: getattr(shape, "gap", 0.1 if shape.lib_id.partition(":")[0] in LOW else 2.0) for ref, shape in shapes.items()}  # a USB plug is thicker than its socket: it needs the edge
        for ref in moved:
            box = boxes[ref]
            away = [box["x1"] - area[0], box["y1"] - area[1], area[2] - box["x2"], area[3] - box["y2"]]
            self.assertAlmostEqual(min(away), gap[ref], places=6)
            self.assertGreater(sorted(away)[1], 2 - 1e-6)
            for other in set(boxes) - {ref}:
                away = boxes[other]
                self.assertGreater(max(away["x1"] - box["x2"], box["x1"] - away["x2"], away["y1"] - box["y2"], box["y1"] - away["y2"]), 1 - 1e-6, (ref, other))
        again, nothing, same = precheck.openings(ir, lambda named: by_name[f"{named.library}:{named.name}"], box_of, pads_of, to_board)
        self.assertEqual([line for ref, line in again.items() if f"edge, {gap[ref]:.1f} mm of board in front of it" not in line and ref in moved or "board.json" in line], [])
        self.assertEqual((nothing, same[2:]), ({}, area[2:]))
        return said, moved, area

    def test_a_part_whose_pins_are_not_its_pads_is_named_before_anything_is_built(self) -> None:
        jack = footprint("Connector_Audio:J", ((0, 0), (1, 0)), None, ("R1", 2, 0), ("NP", 3, 0), ("", 4, 0))
        for pins, said in ((("1", "2", "R1"), None), (("1", "2", "R1", "NP"), None), (("1", "2", "R"), "R, R1"), (("1", "2"), "R1"), (("1", "2", "R1", "10", "3"), "10, 3")):
            part_ = SimpleNamespace(ref="J1", footprint=SimpleNamespace(library="Connector_Audio", name="J"), pins=[SimpleNamespace(number=n) for n in pins])
            other = SimpleNamespace(ref="H1", footprint=None, pins=[])
            line = f"J1: Connector_Audio:J has the pads 1, 2, NP, R1, the symbol the pins {', '.join(sorted(pins))}; not on both: {said}"
            self.assertEqual(precheck.unfit(SimpleNamespace(components=[other, part_]), lambda named: jack), [line] if said else [], pins)

    def test_where_a_connector_opens_to_is_said_and_board_json_has_it_at_an_edge(self) -> None:
        there = "; the board.json of --pictures DIR has it at an edge, open to the outside"
        said, moved, area = self.layout({"J1": (TERMINAL, 15.0, 8.0), "J2": (TERMINAL, 30.0, 19.62), "J3": (HEADER, 13.0, 15.0)}, {"R1": (30.0, 6.0)})
        self.assertEqual(said, {"J1": "J1 opens to the lower edge, 13.6 mm of board in front of it" + there, "J2": "J2 opens to the lower edge, 2.0 mm of board in front of it",
                                "J3": "J3 opens to the right edge, 19.9 mm of board in front of it" + there})
        self.assertEqual(moved["J1"], (20.0, 7.0, 180.0))  # on its spot, its back was to that edge
        self.assertEqual((area, sorted(moved)), ((0.0, 0.0, 43.87, 26.62), ["J1", "J3"]))
        quoted = re.escape("PLACEMENT " + said["J1"].partition(", open")[0]).replace(re.escape("13.6"), r"[\d.]+")
        self.assertRegex((SKILL / "references" / "design-file.md").read_text(encoding="utf-8"), quoted)

    def test_how_far_the_edge_still_has_to_move_is_said_at_a_socket_that_marks_it(self) -> None:
        def at_the_edge(name: str, mark: float, y: float = 22.52) -> str:
            shape = footprint(name, ((-1, -3), (1, -3)), (-5, -4, 5, 4), node=(ruled(-5, mark, 5, mark), written("PCB Edge", 0, mark)))
            return self.layout({"J1": (shape, 20.0, y)})[0]["J1"]
        ending = "; before ordering, that edge has to move {} mm in, to the PCB Edge mark of its footprint"
        self.assertEqual(at_the_edge("Connector_USB:USB_C", 3.5), "J1 opens to the lower edge, 0.1 mm of board in front of it" + ending.format(0.6))
        self.assertEqual(at_the_edge("Connector_USB:USB_C", 4.1), "J1 opens to the lower edge, 0.1 mm of board in front of it")  # the mark is on the edge
        self.assertEqual(at_the_edge("Connector_USB:USB_C", 4.0, 23.12), "J1 opens to the lower edge, 0.0 mm of board in front of it" + ending.format(-0.5).partition(";")[0])  # beyond it
        self.assertEqual(at_the_edge("Connector_X:X_Horizontal", 2.0, 20.62), "J1 opens to the lower edge, 2.0 mm of board in front of it" + ending.format("4.0"))
        self.assertEqual(at_the_edge("Connector_FFC-FPC:X_Horizontal", 2.0, 20.62), "J1 opens to the lower edge, 2.0 mm of board in front of it")  # a flat cable passes over the board
        self.assertTrue(at_the_edge("Connector_USB:USB_C", 3.5, 12.0).endswith("mm of board in front of it; the board.json of --pictures DIR has it at an edge, open to the outside"))  # one thing after the other

    def test_copper_and_printing_at_a_low_sockets_mouth_keep_it_from_the_edge(self) -> None:
        """DRC wants 0.5 mm between copper and the board's edge, and the printing on the board."""
        front, box = "Connector_Card:DM3D-SF", (-5, -4, 5, 4)  # this name opens to the lower side, whatever lies there
        for gap, shape in (
            (0.1, footprint(front, ((-1, 3.5), (1, -3)), box)), (0.3, footprint(front, ((-1, 3.7), (1, -3)), box)), (0.5, footprint(front, ((-1, -3), (1, -3)), box, ("SH", 0, 3.9))),
            (0.1, footprint(front, ((0, 0),), box, node=(ruled(-5, 4, 5, 4, "F.SilkS"),))), (1.3, footprint(front, ((0, 0),), box, node=(ruled(-5, 5.2, 5, -4, "F.SilkS"),))),
            (1.3, footprint(front, ((0, 0),), box, node=(ruled(-5, 1, 5, 5.2, "F.SilkS"), ruled(-5, 4.4, 5, 4.4, "F.SilkS")))), (0.1, footprint(front, ((0, 0),), box, node=(ruled(-5, 5.2, 5, 5.2, "F.Fab"),))),
            (0.9, footprint(front, ((0, 0),), box, node=(["fp_arc", ["start", "-1", "1"], ["mid", "0", "4.8"], ["end", "1", "1"], ["layer", "F.SilkS"]],))),
            (2.0, footprint("Connector_X:DM3D-SF_Horizontal", ((0, 3.9),), box, node=(ruled(-5, 9, 5, 9, "F.SilkS"),))),  # one that is not low keeps the 2 mm of ai-eda
        ):
            shape.gap = gap
            for rotation in (0.0, 90.0, 180.0, 270.0):
                for side in ("top", "bottom"):
                    with self.subTest(gap=gap, rotation=rotation, side=side):
                        said, moved, area = self.layout({"J1": (shape, 20.0, 15.0, rotation, side)}, size=(40.0, 30.0))
                        self.assertEqual((sorted(moved), area[2:]), (["J1"], (40.0, 30.0)))

    def test_every_way_a_connector_can_stand_ends_open_to_the_outside(self) -> None:
        for shape in (TERMINAL, SOCKET, HEADER):
            for rotation in (0.0, 90.0, 180.0, 270.0):
                for side in ("top", "bottom"):
                    for x, y in ((20.0, 15.0), (30.0, 25.0), (45.0, 20.0), (11.0, 37.0)):  # the last one in a corner
                        with self.subTest(shape.lib_id, rotation=rotation, side=side, at=(x, y)):
                            said, moved, area = self.layout({"J1": (shape, x, y, rotation, side)}, {"R1": (12.0, 8.0)}, size=(60.0, 40.0), origin=(5.0, 3.0))
                            self.assertEqual(area, (5.0, 3.0, 65.0, 43.0))
                            self.assertEqual("J1" in moved, float(re.search(r", ([\d.]+) mm", said["J1"]).group(1)) > (1.1 if shape is SOCKET else 3))

    def test_it_goes_to_the_nearest_free_place(self) -> None:
        for y, rotation, parts, place in (
            (22.0, 0.0, {"R1": (20.0, 5.0)}, (20.0, 35.9, 0.0)), (18.0, 180.0, {"R1": (20.0, 33.0)}, (20.0, 4.1, 180.0)),  # a part at the other end of the board is not in its way
            (22.0, 0.0, {"R1": (19.0, 30.0)}, (26.5, 35.9, 0.0)), (22.0, 0.0, {"R1": (19.0, 29.8)}, (20.0, 35.9, 0.0)),  # 1 mm beside the one that is, by 0.9 mm; 1.1 mm from one above it
            (22.0, 0.0, {"R1": (24.0, 33.0), "R2": (9.0, 33.0)}, (16.5, 35.9, 0.0)),  # between two
        ):
            with self.subTest(y=y, parts=parts):
                _, moved, area = self.layout({"J1": (SOCKET, 20.0, y, rotation)}, parts, size=(60.0, 40.0))
                self.assertEqual(area, (0.0, 0.0, 60.0, 40.0))
                for got, wanted in zip(moved["J1"], place):
                    self.assertAlmostEqual(got, wanted, places=6)

    def test_a_board_without_room_at_its_edges_grows(self) -> None:
        crowd = {f"R{n}": (3.5 + 4 * (n % 5), 3.0 + 3 * (n // 5)) for n in range(25)}  # 21 x 18 mm full of parts
        said, moved, area = self.layout({"J1": (TERMINAL, 9.0, 27.0)}, crowd, size=(23.0, 34.0))
        self.assertEqual(area, (0.0, 0.0, 23.0, 34.0))  # there is room below
        said, moved, area = self.layout({"J1": (TERMINAL, 9.0, 9.0)}, {**crowd, "R9": (3.5, 3.0)}, size=(23.0, 18.0))
        self.assertEqual((area, list(moved)), ((0.0, 0.0, 35.0, 18.0), ["J1"]))  # to the right, by the terminal's depth and a gap: less board than 12 mm more height
        self.assertTrue(said["J1"].endswith("; the board.json of --pictures DIR has it at an edge, open to the outside, on a board of 35 x 18 mm"), said)
        less = {ref: at for ref, at in crowd.items() if at[0] < 11}  # a terminal at the right edge is no longer there on the larger board
        said, moved, area = self.layout({"J1": (TERMINAL, 9.0, 9.0), "J2": (TERMINAL, 18.0, 10.0, 90.0)}, less, size=(25.0, 18.0))
        self.assertEqual((said["J2"], sorted(moved), area), ("J2 opens to the right edge, 2.0 mm of board in front of it; the board.json of --pictures DIR has it at an edge, open to the outside, on a board of 35 x 18 mm",
                                                             ["J1", "J2"], (0.0, 0.0, 35.0, 18.0)))
        long_one = footprint("TerminalBlock_X:T_1x12_Horizontal", ((0, 0), (55, 0)), (-3, -6, 58, 5), node=TERMINAL.node[2:])
        said, moved, area = self.layout({"J1": (long_one, 9.0, 9.0)}, size=(23.0, 18.0))  # longer than every edge
        self.assertEqual((list(moved), area), (["J1"], (0.0, 0.0, 65.0, 18.0)))
        self.assertTrue(said["J1"].endswith(", on a board of 65 x 18 mm"), said)

    def test_two_connectors_never_lie_on_each_other(self) -> None:
        """The one that found no room at first was no obstacle for the other; and two deep ones on a low board made each other's room go away for ever."""
        wide = footprint("TerminalBlock_X:T_1x04_Horizontal", ((0, 0), (15, 0)), (-3, -6, 18, 5), node=TERMINAL.node[2:])
        crowd = {f"R{n}": (9.0 + 4 * (n % 4), 9.0 + 3 * (n // 4)) for n in range(16)}
        said, moved, area = self.layout({"J1": (SOCKET, 15.0, 6.0, 180.0), "J2": (wide, 7.0, 22.0, 180.0)}, crowd, size=(30.0, 30.0))  # `layout` looks at the distances
        self.assertEqual((sorted(moved), area[2] + area[3] > 60), (["J1", "J2"], True), said)
        deep = footprint("Connector_Coaxial:SMA_EdgeMount", ((0, 0), (0, -4), (0, 4)), (-3, -6, 14, 6))
        said, moved, area = self.layout({"J1": (deep, 24.0, 7.58), "J2": (deep, 40.0, 7.58, 180.0)}, {"R1": (32.0, 4.0), "R2": (32.0, 11.0)}, size=(62.0, 15.16))
        self.assertEqual(sorted(moved), ["J1", "J2"])
        self.assertLessEqual(area[2] - 62 + area[3] - 15.16, 6)

    def test_on_any_board_every_connector_ends_open_to_the_outside(self) -> None:
        number, grown = random.Random(5), 0
        for case in range(300):
            size, connectors, parts, taken = (number.uniform(14, 40), number.uniform(14, 40)), {}, {}, []
            for ref in [f"J{n}" for n in range(1, number.randint(3, 9))] + [f"R{n}" for n in range(number.randint(0, 60))]:
                shape = number.choice((TERMINAL, SOCKET, HEADER)) if ref[0] == "J" else footprint("Resistor_SMD:R", ((-1, 0), (1, 0)), (-1.5, -1, 1.5, 1))
                at = number.uniform(0, size[0]), number.uniform(0, size[1]), number.choice((0.0, 90.0, 180.0, 270.0))
                box = box_of(placed(ref, *at), shape)
                if box.x1 < 0 or box.y1 < 0 or box.x2 > size[0] or box.y2 > size[1] or any(max(o.x1 - box.x2, box.x1 - o.x2, o.y1 - box.y2, box.y1 - o.y2) < 1 for o in taken):
                    continue  # ai-eda puts no part there
                taken.append(box)
                (connectors if ref[0] == "J" else parts).update({ref: (shape, *at) if ref[0] == "J" else at})
            with self.subTest(case=case):
                _, _, area = self.layout(connectors, parts, size=size)
                grown += area[2:] != size
        self.assertGreater(grown, 20)

    def test_a_connector_plugged_from_above_or_of_another_kind_is_not_mentioned(self) -> None:
        for name, descr in (("Connector_X:H_1x02_Vertical", ""), ("Connector_USB:USB_A_Vertical", ""), ("TerminalBlock_X:T_Vertical", ""), ("Connector_X:H_1x02", "horizontal"), ("Resistor_THT:R_Horizontal", ""),
                            ("Connector_Wire:W", ""), ("Connector_Coaxial:SMA", ""), ("Connector_USB:USB_C", "USB TYPE C, VERT RCPT"), ("Connector_USB:USB_C", "vertical, SMT"), ("Connector_Card:SIM", "Hinge Type"),
                            ("Connector_Card:SIM_Hinged", ""), ("Connector_Card:SD", "SD card device PCB layout")):
            self.assertEqual(self.layout({"J1": (footprint(name, ((0, 0),), (-2, -2, 9, 2), descr=descr), 15.0, 8.0)}), ({}, {}, (0.0, 0.0, 43.87, 26.62)), (name, descr))
        for name, descr in (("Connector_USB:USB_C", "without a word"), ("Connector_X:H_RightAngle", ""), ("Connector_X:Right_Angle", ""), ("TerminalBlock:T", ""), ("Connector_RJ:RJ45", ""), ("Connector_X:x_horizontal", ""),
                            ("Connector_BarrelJack:B", ""), ("Connector_Audio:J", ""), ("Connector_Card:C", ""), ("Connector_Video:H", ""), ("Connector_Video:H_VerticalRightAngle", "Vertical Right Angle"), ("Connector_Coaxial:SMA_EdgeMount", ""),
                            ("Connector_X:D_Edge_Mount", ""), ("Connector_USB:USB_C", "for convertors")):
            said, moved, _ = self.layout({"J1": (footprint(name, ((0, 0),), (-2, -2, 2, 2), descr=descr), 15.0, 8.0)})
            self.assertEqual((said, moved), ({"J1": "J1: its footprint does not show which way it opens (J1 is at 15, 8 mm, turned 0 degrees, on the 43.87 x 26.62 mm board)"}, {}), name)
            said, moved, _ = self.layout({"J1": (footprint(name, ((0, 0),), (-2, -2, 9, 2), descr=descr), 15.0, 8.0)}, {"R1": (3.0, 3.0)})  # `layout` looks at the distance to the edge, by its library
            self.assertEqual(list(moved), [] if name == "TerminalBlock:T" else ["J1"], (name, said))
        ir = SimpleNamespace(components=[SimpleNamespace(ref="J1", footprint=None), SimpleNamespace(ref="J2", footprint=SimpleNamespace(library="Connector_USB", name="USB_C"))], pcb=board(placements=[placed("J1", 1, 1)]))
        self.assertEqual(precheck.openings(ir, None, None, None, None)[:2], ({}, {}))  # no footprint; not placed
        ir.pcb.placements.append(placed("J2", 1, 1))
        self.assertEqual(precheck.openings(ir, lambda named: SOCKET, lambda at, shape: None, None, None)[:2], ({}, {}))  # nothing of it on the board

    def test_the_tools_note_about_the_opening_is_kept_for_a_part_that_is_not_mentioned(self) -> None:
        note = "UNVERIFIED: J1 mating direction requires mechanical intent"
        self.assertEqual(precheck.where_it_is(note, board(placements=[placed("J11", 1, 1), placed("J1", 17.37, 6.35, 90)])),
                         f"{note} (J1 is at 17.37, 6.35 mm, turned 90 degrees, on the 43.87 x 26.62 mm board)")
        for other in ("C2: unassociated", "UNVERIFIED: J2 mating direction requires mechanical intent"):
            self.assertEqual(precheck.where_it_is(other, board(placements=[placed("J1", 1, 1)])), other)

    def test_the_board_the_tool_chose_is_one_line(self) -> None:
        track, via = (lambda width: SimpleNamespace(width_mm=width)), (lambda kind=None: SimpleNamespace(kind=kind))
        self.assertEqual(precheck.board_line(board(tracks=[track(0.4), track(0.25), track(0.4)], vias=[via("micro"), via(), via()])), "43.87 x 26.62 mm, 2 copper layers, tracks 0.25 and 0.4 mm wide, good for about 0.9 A, vias: 2 through, 1 micro")
        self.assertEqual(precheck.board_line(board(tracks=[track(0.4)], vias=[via("blind")])), "43.87 x 26.62 mm, 2 copper layers, tracks 0.4 mm wide, good for about 1.2 A, vias: 1 blind")
        self.assertEqual(precheck.board_line(board()), "43.87 x 26.62 mm, 2 copper layers, no tracks")

    def test_the_placement_as_a_board_section(self) -> None:
        layout = board(placements=[placed("H1", 6, 6), placed("J1", 17.37, 6.350000001, 90.0), placed("R1", 9, 9, side="bottom")])  # H1: a mounting hole the placement added, no part of the file
        area = (0.0, 0.0, 43.87, 26.6200001)
        text = precheck.board_section(layout, {"J1", "R1", "R2"}, {}, area)
        self.assertEqual(json.loads(text), {"outline": {"width_mm": 43.87, "height_mm": 26.62}, "fixed": [
            {"ref": "J1", "x_mm": 17.37, "y_mm": 6.35, "rotation_deg": 90.0}, {"ref": "R1", "x_mm": 9, "y_mm": 9, "rotation_deg": 0.0, "side": "bottom"}]})
        self.assertEqual(len(text.splitlines()), 5)  # a line per part: easy to change one
        moved = json.loads(precheck.board_section(layout, {"J1", "R1"}, {"R1": (20.00001, 3, 270.0)}, (2.0, 0.0, 52.5, 30.0)))
        self.assertEqual(moved["outline"], {"width_mm": 50.5, "height_mm": 30.0, "origin_x_mm": 2.0})
        self.assertEqual(moved["fixed"][1], {"ref": "R1", "x_mm": 20.0, "y_mm": 3, "rotation_deg": 270.0, "side": "bottom"})

    def test_what_the_silkscreen_says_about_the_users_board(self) -> None:
        said = ("1 proposal(s) applied; silkscreen.place 0.1: 7 reference(s) on the silkscreen, 2 connector pin label(s) placed, 3 skipped, no title; silkscreen title not placed: no board corner has room for the box"
                "; silkscreen: pin label(s) skipped (never overlapped): TB1.1 V+: within 0.3 mm of the board edge; TB1.2 GND: within 0.3 mm of silk TB1; TB2.10 COIL_SW: within 0.3 mm of the board edge")
        self.assertEqual(precheck.placement_notes(said), [])  # the title is the temporary project's
        board = "on the 43.87 x 26.62 mm board: print it with board.silk_texts, or tell the user which pad is which"
        pads = "TB1.1 V+ (pad at 17.21, 20.5 mm), TB1.2 GND (pad at 17.21, 21.5 mm)", "TB2.10 COIL_SW (pad at 17.21, 29.5 mm)"
        self.assertEqual(precheck.unlabelled_pins(said, design([], {}), place), [f"no printed label at {', '.join(pads)} {board}"])
        for texts, left in (((("user", "TB1", "+"), ("user", "TB1", "-"), ("reference", "TB2", "TB2"), ("user", None, "COIL SW")), pads[1]),  # the file's own texts name the pads of TB1
                            ((("user", "TB1", "v +"), ("user", "TB2", "COIL SW")), pads[0].partition("), ")[2]), ((("user", "TB1", "SUPPLY"),), ", ".join(pads)), ((("user", "TB2", "K1"),), pads[0]),
                            ((("user", "TB1", "SUPPLY"), ("user", "TB1", "MAX 24 V")), ", ".join(pads))):  # words, not the names of two poles
            self.assertEqual(precheck.unlabelled_pins(said, design([], {}, texts=texts), place), [f"no printed label at {left} {board}"])
        self.assertEqual(precheck.unlabelled_pins(said, design([], {}, texts=(("user", "TB1", "V+"), ("user", "TB1", "-"), ("user", "TB2", "coil_sw"))), place), [])
        self.assertEqual(precheck.unlabelled_pins(said.partition("; silkscreen: pin")[0], design([], {}), place), [])
        other = said.replace("TB1.1 V+", "J_PWR1.1 V+").replace("TB1.2 GND", "Jx2.2 GND")
        self.assertIn("at J_PWR1.1 V+ (pad at 17.21, 20.5 mm), Jx2.2 GND (pad at 17.21, 21.5 mm), TB2.10 COIL_SW (", precheck.unlabelled_pins(other, design([], {}), place)[0])
        self.assertIn("TB1.1 V+ (pad at 17.21, 20.5 mm), TB1.2 I2C:SDA (pad at 17.21, 21.5 mm), TB2.10 ", precheck.unlabelled_pins(said.replace("TB1.2 GND", "TB1.2 I2C:SDA"), design([], {}), place)[0])
        self.assertIn("at TB1.1 V+ (its footprint has no such pad), TB1.2 GND (pad at ", precheck.unlabelled_pins(said, design([], {}), lambda ref, number: place(ref, number) if number != "1" else None)[0])

    def test_a_violation_is_one_line_with_its_places(self) -> None:
        found = SimpleNamespace(details={"errors": [], "warnings": [{"type": "net_conflict", "description": "Pad missing net", "items": [{"description": "Pad 4 of U1"}, {"description": "Pad 5 of U1"}]}]})
        self.assertEqual(precheck.violations(found), ["net_conflict: Pad missing net [Pad 4 of U1; Pad 5 of U1]"])


class FindingsTest(unittest.TestCase):
    """What is printed about the outcomes, what of it counts as not passed, and the exit code: without ai-eda, so CI holds it too."""

    opens: dict = {}
    far: list = []

    def look(self, ir: SimpleNamespace, **changed: SimpleNamespace) -> tuple:
        outcomes = {"PLACEMENT": outcome("NOT_VERIFIED", "placed"), "SPICE": outcome("PASS", "ran"), "ERC": outcome("PASS", "0"), "DRC": outcome("PASS", "0"), **changed}
        found = precheck.readings(ir), precheck.simulated(ir, outcomes["SPICE"]), precheck.laid_out(ir, outcomes, place, self.opens, self.far)
        return [line for lines, _ in found for line in lines], [item for _, bad in found for item in bad]

    def test_a_file_that_passes(self) -> None:
        ir = design([part("R1", "10k", "R", number=1e4)], {}, results=(result("spice", "PASS"), result("spice.gain", "PASS", "2.0"), result("component.fit", "NOT_VERIFIED"), result("kicad.erc", "PASS")))
        self.assertEqual(self.look(ir), (["SPICE PASS: ran", "  PASS         gain: 2.0", "ERC PASS: 0", "DRC PASS: 0"], []))

    def test_why_the_operating_point_is_not_judged_is_said(self) -> None:
        for status, why, lines in (("NOT_VERIFIED", "it does not cover every net: missing ['USB_D']", ["  NOT_VERIFIED domain.analog.bias: it does not cover every net: missing ['USB_D']"]), ("PASS", "", []), ("NOT_APPLICABLE", "", [])):
            with self.subTest(status):
                ir = design([], {}, results=(result("spice.gain", "PASS", "2.0"), result("domain.analog.bias", status, why)))
                self.assertEqual(self.look(ir), (["SPICE PASS: ran", "  PASS         gain: 2.0", *lines, "ERC PASS: 0", "DRC PASS: 0"], []))

    def test_every_kind_of_finding_is_printed_and_counts(self) -> None:
        for changed, line, bad in (
            ({"SPICE": outcome("FAIL", "1 of 2")}, "SPICE FAIL: 1 of 2", "SPICE FAIL"),
            ({"SPICE": outcome("NOT_VERIFIED", "no engine")}, "SPICE NOT_VERIFIED: no engine", "SPICE NOT_VERIFIED"),
            ({"SPICE": outcome("UNRESOLVED", "coarse")}, "SPICE UNRESOLVED: coarse", "SPICE UNRESOLVED"),
            ({"ERC": outcome("FAIL", "1 error")}, "ERC FAIL: 1 error", "ERC FAIL"),
            ({"DRC": outcome("NOT_VERIFIED", "kicad-cli not available")}, "DRC NOT_VERIFIED: kicad-cli not available", "DRC NOT_VERIFIED"),
            ({"PLACEMENT": outcome("NOT_VERIFIED", "placed; pcb.routing='no' not understood (the only answers are 'skip' and 'partial'); routing as usual")},
             "PLACEMENT pcb.routing='no' not understood (the only answers are 'skip' and 'partial')", "answers not understood"),  # an answer that did nothing: the user would get another board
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
        ir.pcb.placements = [placed("J1", 5, 6)]
        lines, bad = self.look(ir, PLACEMENT=outcome("NOT_VERIFIED", "placed; C2: unassociated; UNVERIFIED: J1 mating direction requires mechanical intent; edge; silkscreen: pin label(s) skipped (never overlapped): J1.1 VIN: within 0.3 mm of the board edge"))
        self.assertEqual((lines[:2], bad), ([
            "VALUE L1: value '600R@100MHz' is not read as a number; 1e-06 is simulated, compare the two yourself",
            "OPEN? the 0 V stimulus LOW joins the nets EN and GND in the simulation; on the board only J1 can"], []))
        self.assertEqual(lines[2:5], ["SPICE PASS: ran", "PLACEMENT C2: unassociated", "PLACEMENT UNVERIFIED: J1 mating direction requires mechanical intent (J1 is at 5, 6 mm, turned 0 degrees, on the 43.87 x 26.62 mm board)"])
        self.assertTrue(lines[5].startswith("PLACEMENT no printed label at J1.1 VIN (pad at 17.21, 20.5 mm) on the "), lines[5])
        self.assertEqual(lines[6:], ["BOARD 43.87 x 26.62 mm, 2 copper layers, no tracks", "ERC PASS: 0", "DRC PASS: 0"])

    def test_a_part_that_feeds_a_net_is_named_for_its_heat(self) -> None:
        """Its dissipation is in no check of ai-eda: the file does not fail for it, and nobody would think of it."""
        regulator = part("U1", "LD1117V33", "X", pins=(("1", "GND", "power_in"), ("2", "VO", "power_out"), ("3", "VI", "power_in"), ("4", "VO", "power_out"), ("5", "NC", "power_out")), symbol="Regulator_Linear:LD1117")
        reference = part("U2", "", "X", pins=(("1", "K", "power_out"), ("2", "A", "passive")), symbol="Reference_Voltage:LM4040")
        socket = part("J1", "USB", pins=(("1", "VBUS", "power_out"),), exclude=True, symbol="Connector:USB_A")
        nets = {"+5V": ["J1.1", "U1.3"], "+3V3": ["U1.2", "U1.4"], "GND": ["U1.1", "U2.2"], "VREF": ["U2.1"]}
        lines, bad = self.look(design([regulator, reference, socket], nets))
        said = "feeds {}: no check computes how hot it gets; work it out and tell the user"
        self.assertEqual(([line for line in lines if line.startswith("HEAT")], bad), ([f"HEAT U1 LD1117V33 {said.format('+3V3 and NO NET')}", f"HEAT U2 {said.format('VREF')}"], []))
        self.assertIn("| `HEAT` |", (SKILL / "references" / "design-file.md").read_text(encoding="utf-8"))

    def test_where_a_connector_opens_to_stands_in_place_of_the_tools_note(self) -> None:
        note = "UNVERIFIED: {} mating direction requires mechanical intent"
        self.opens = {"J1": "J1 opens to the left edge", "J3": "J3 opens to the right edge"}
        lines, bad = self.look(design([], {}), PLACEMENT=outcome("NOT_VERIFIED", "; ".join(["placed", note.format("J1"), "C2: unassociated", note.format("J11"), note.format("XJ1")])))
        self.assertEqual((lines[1:6], bad), (["PLACEMENT C2: unassociated", f"PLACEMENT {note.format('J11')}", f"PLACEMENT {note.format('XJ1')}", "PLACEMENT J1 opens to the left edge", "PLACEMENT J3 opens to the right edge"], []))

    def test_a_distance_that_the_tool_named_is_said_once(self) -> None:
        missed = "constraint not met: C3 3.682 mm > 3 mm (FANOUT reservation, anchor extents or spacing; C3.2->U1.1)"
        self.far = ["constraint not met: C3 3.682 mm > 3 mm (C3.2->U1.1)", "constraint not met: C33 3.682 mm > 3 mm (C33.2->U1.1)"]
        lines, bad = self.look(design([], {}), PLACEMENT=outcome("NOT_VERIFIED", f"placed; {missed}"))
        self.assertEqual((lines[1:3], bad), ([f"PLACEMENT {missed}", f"PLACEMENT {self.far[1]}"], []))  # to look at, as before: ERC and DRC do not depend on it

    def test_a_board_that_is_not_there_is_not_described(self) -> None:
        ir = design([], {})
        ir.pcb = None
        self.assertEqual(self.look(ir, PLACEMENT=outcome("NEEDS_USER", "not placed: no way"))[0], ["SPICE PASS: ran", "PLACEMENT not placed: no way", "ERC PASS: 0", "DRC PASS: 0"])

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

    def test_blocks_without_pictures_is_a_mistake(self) -> None:
        done = self.start("d.json", "--blocks", "b.json")
        self.assertEqual((done.returncode, done.stdout), (2, ""))
        self.assertIn("--blocks goes with --pictures", done.stderr)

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
            look = Path(tmp) / "look"
            look.mkdir()
            for name in ("notes.txt", "schematic.png", "sheet07_old.png"):  # all but the first are an earlier run's: they must not be taken for this one's
                (look / name).write_text("old", encoding="utf-8")
            code, out, err = self.check(tmp, self.example(), "--pictures", str(look))
            self.assertEqual((code, err), (0, ""), out)
            order = [out.index("\n" + line) for line in ("WIRING", "SPICE PASS: ", "Now the board", "BOARD ", "ERC PASS: ", "DRC PASS: ", "RESULT: simulation, ERC and DRC PASS and nothing FAILs. This is not the project's verdict")]
            self.assertEqual(order, sorted(order))  # what is known within seconds comes first
            self.assertRegex(out, r"\nBOARD [\d.]+ x [\d.]+ mm, 2 copper layers, tracks 0.4 mm wide, good for about 1.2 A")
            self.assertNotIn(tmp + os.sep + "precheck_", out)
            self.assertEqual({p.name for p in Path(tmp).iterdir()} - {"org.kicad.kicad"}, {"design.json", "look"})  # the first is kicad-cli's own
            drawn = ["blocks.json", "board.json", "board_bottom.png", "board_bottom.svg", "board_top.png", "board_top.svg", "notes.txt", "schematic.pdf", "sheet01_design.png", "sheet02_circuit.png",
                     "trial.kicad_pcb", "trial.kicad_pro", "trial.kicad_sch"]
            if "\nnote: no pictures of the sheets: no Chromium-family browser found" in out:
                drawn = [name for name in drawn if not name.startswith("sheet")]
            self.assertEqual(sorted(p.name for p in look.iterdir()), drawn)
            self.assertIn(f"\nschematic: {look / 'schematic.pdf'}, 2 A4 sheets, the first the block diagram\n", out)
            self.assertIn(f"\nblocks: guessed; name them in {look / 'blocks.json'} and run this again\n", out)
            blocks = json.loads((look / "blocks.json").read_text(encoding="utf-8"))
            blocks["blocks"][0].update(id="filter", title="고역 통과 필터")
            mine = look / "blocks.json"  # edited, it counts from now on, and stays as it is
            mine.write_text(json.dumps(blocks, ensure_ascii=False), encoding="utf-8")
            code, out, err = self.check(tmp, self.example(), "--pictures", str(look))
            self.assertEqual((code, err), (0, ""), out)
            self.assertEqual({p.name for p in look.glob("sheet*")} - {"sheet01_design.png", "sheet02_filter.png"}, set())
            self.assertEqual(json.loads(mine.read_text(encoding="utf-8")), blocks)
            self.assertIn(f"\nblocks: as in {mine}\n", out)
            blocks["blocks"][0]["parts"].pop()
            changed = look / "trial.kicad_pcb"
            self.assertIn(f"\nboard: {changed}, to try a change on before the design is confirmed, in a copy: the next run writes it anew; nothing to order\n", out)
            changed.write_text("tried here", encoding="utf-8")
            given = Path(tmp) / "given.json"
            for file, args in ((mine, ()), (given, ("--blocks", str(given)))):
                file.write_text(json.dumps(blocks, ensure_ascii=False), encoding="utf-8")
                code, out, err = self.check(tmp, self.example(), "--pictures", str(look), *args)
                self.assertEqual((code, len(out.splitlines())), (2, 1), out)  # told before the simulation
                self.assertIn("blocks: in no block are ", err)
                self.assertIn(str(file), err)
                self.assertEqual(changed.read_text(encoding="utf-8"), "tried here")  # what cannot be drawn anew stays
            code, out, err = self.check(str(look), self.example(), "--pictures", str(look), name="board.json")
            self.assertEqual((code, out), (2, ""))
            self.assertIn("which is the design file", err)
            self.assertEqual(json.loads((look / "board.json").read_text(encoding="utf-8")), self.example())
            (Path(tmp) / "a file").write_text("", encoding="utf-8")
            code, out, err = self.check(tmp, self.example(), "--pictures", str(Path(tmp) / "a file"))
            self.assertEqual((code, out), (2, ""))  # before anything runs, not after all of it
            self.assertIn("a file", err)

    def test_a_board_that_could_not_be_written_is_not_named(self) -> None:
        def part(ref: str, symbol: str, footprint: str) -> dict:
            return {"ref": ref, "value": ref, "symbol": symbol, "footprint": footprint, "spice": {"exclude": True, "exclude_reason": "no model"}}

        parts = [part("J1", "Connector_Generic:Conn_01x04", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"), part("U1", "Amplifier_Operational:MCP6002-xSN", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")]
        nets = {"+5V": ("power", "J1.1 U1.8"), "GND": ("ground", "J1.2 U1.4"), "IN": ("signal", "J1.3 U1.3 U1.5"), "OUT": ("signal", "J1.4 U1.1 U1.2"), "OTHER": ("signal", "U1.6 U1.7")}
        data = {**self.example(), "components": parts, "nets": [{"name": name, "kind": kind, "pins": pins.split()} for name, (kind, pins) in nets.items()]}
        data = {key: data[key] for key in ("format", "title", "topology", "components", "nets")}
        data["topology"] = {"name": "followers", "domains": ["analog"], "rationale": "two in one package"}
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = self.check(tmp, data, "--pictures", str(Path(tmp) / "look"))
            self.assertEqual((code, err), (1, ""), out)
            self.assertIn("\nFAIL compile.kicad_pcb: ", out)
            self.assertEqual(("\nboard: " in out, [p.name for p in (Path(tmp) / "look").glob("trial*")]), (False, []), out)

    def test_a_terminal_that_opens_into_the_board_is_at_an_edge_in_board_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wired, look = self.example(), Path(tmp) / "look"
            part = next(c for c in wired["components"] if c["ref"] == "J1")
            part.update(symbol="Connector:Screw_Terminal_01x03", footprint="TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-3_1x03_P5.00mm_Horizontal")
            code, out, err = self.check(tmp, wired, "--pictures", str(look), "--answer", "pcb.placement_policy=functional")
            self.assertEqual((code, err), (0, ""), out)
            self.assertRegex(out, r"\nPLACEMENT J1 opens to the \w+ edge, \d\d\.\d mm of board in front of it; the board\.json of --pictures DIR has it at an edge, open to the outside")
            wired["board"] = json.loads((look / "board.json").read_text(encoding="utf-8"))  # as it is: the `board` section of the same file
            code, out, err = self.check(tmp, wired)
            self.assertEqual((code, err), (0, ""), out)
            self.assertRegex(out, r"\nPLACEMENT J1 opens to the \w+ edge, 2\.0 mm of board in front of it\n")
            size = wired["board"]["outline"]
            self.assertIn(f"\nBOARD {size['width_mm']:g} x {size['height_mm']:g} mm, 2 copper layers", out)
            del wired["board"]
            part.update(symbol="Connector_Audio:AudioJack3", footprint="Connector_Audio:Jack_3.5mm_PJ320D_Horizontal")
            for net in wired["nets"]:
                net["pins"] = [{"J1.1": "J1.T", "J1.2": "J1.R", "J1.3": "J1.S"}.get(pin, pin) for pin in net["pins"]]
            code, out, err = self.check(tmp, wired, "--answer", "pcb.placement_policy=functional")
            self.assertEqual((code, err), (1, ""), out)
            self.assertIn("\nPADS J1: Connector_Audio:Jack_3.5mm_PJ320D_Horizontal has the pads R1, R2, S, T, the symbol the pins R, S, T; not on both: R, R1, R2\n", out)
            self.assertNotIn("\nBOARD", out)

    def test_the_side_the_gap_and_the_mark_of_real_connectors(self) -> None:
        """KiCad's own footprints, one for every kind of name the rules go by, and some of those whose body lies on another side: as their drawings show them."""
        shown = {  # the side it opens to, its distance to the edge there, the place of its PCB Edge mark; None: plugged from above
            "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2_1x02_P5.00mm_Horizontal": [[0, 1], 2.0, None],
            "Connector_Phoenix_SPT:PhoenixContact_SPT_1.5_2-H-3.5_1x02_P3.5mm_Horizontal": [[0, 1], 2.0, None],
            "Connector_USB:USB_C_Receptacle_GCT_USB4125-xx-x_6P_TopMnt_Horizontal": [[0, 1], 0.1, [0, 3.4]],
            "Connector_USB:USB_A_Molex_48037-2200_Horizontal": [[1, 0], 0.1, [-5.62, 0]],
            "Connector_BarrelJack:BarrelJack_Horizontal": [[-1, 0], 2.0, None],
            "Connector_Audio:Jack_3.5mm_PJ320D_Horizontal": [[-1, 0], 0.1, None],
            "Connector_Audio:Jack_3.5mm_CUI_SJ-3523-SMT_Horizontal": [[0, -1], 0.1, None],
            "Connector_RJ:RJ45_Amphenol_54602-x08_Horizontal": [[0, 1], 2.0, None],
            "Connector_Card:microSD_HC_Hirose_DM3AT-SF-PEJM5": [[0, 1], 0.1, None],
            "Connector_Card:microSD_HC_Molex_104031-0811": [[0, -1], 0.1, None],
            "Connector_Card:microSD_HC_Hirose_DM3D-SF": [[0, 1], 0.445, None],
            "Connector_Card:microSD_HC_Wuerth_693072010801": [[0, -1], 1.21, None],
            "Connector_Video:HDMI_A_Amphenol_10029449-x01xLF_Horizontal": [[0, 1], 0.1, [0, 3.5]],
            "Connector_Coaxial:SMA_Amphenol_132289_EdgeMount": [[1, 0], 0.1, None],
            "Connector_Dsub:DSUB-9_Pins_EdgeMount_P2.77mm": [[0, 1], 2.0, [0, 1.99]],
            "Connector:Conn_C14_Receptacle_RightAngle_Schurter_DD21.01xx": [[0, 1], 2.0, None],
            "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Horizontal": [[1, 0], 2.0, None],
            "Connector_JST:JST_PH_S2B-PH-K_1x02_P2.00mm_Horizontal": [[0, 1], 2.0, None],
            "Connector_JST:JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical": None,
            "Connector_USB:USB_C_Receptacle_GCT_USB4115-03-C": None,
            "Connector_Card:microSD_HC_Molex_47219-2001": None,
        }
        code = """
import importlib.util, json, sys
from ai_eda.ir import BoardSide, LibraryRef, Placement
from ai_eda.tools.kicad import KicadLibrary
from ai_eda.tools.kicad.geometry import footprint_bbox, pads_bbox, to_board
spec = importlib.util.spec_from_file_location("precheck", sys.argv[1])
precheck = importlib.util.module_from_spec(spec)
spec.loader.exec_module(precheck)
library, said = KicadLibrary(), {}
for name in json.loads(sys.argv[2]):
    try:
        shape = library.load_footprint(LibraryRef(library=name.partition(":")[0], name=name.partition(":")[2]))
    except Exception:
        continue
    said[name] = None
    if precheck.SIDEWAYS.match(name) and not precheck.FROM_ABOVE.search(f"{name} {shape.descr}"):
        at = Placement.model_construct(component_ref="J1", x_mm=90.0, y_mm=70.0, rotation_deg=90.0, side=BoardSide.TOP)
        edge, box = precheck.facing(at, shape, to_board), footprint_bbox(at, shape)
        gap = precheck.behind(edge, at, shape, (0.0, 0.0, 200.0, 150.0), (box.x1, box.y1, box.x2, box.y2), pads_bbox(at, shape), to_board)
        said[name] = [precheck.opening(shape), round(gap, 3) if precheck.LOW.match(name) else 2.0, precheck.edge_mark(shape)]
print(json.dumps(said))
"""
        done = subprocess.run([precheck.ai_eda_python(precheck.on_path("ai-eda")), "-c", code, str(SCRIPT), json.dumps(list(shown))], capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"})
        self.assertEqual(done.returncode, 0, done.stderr)
        said = json.loads(done.stdout)
        self.assertGreater(len(said), len(shown) - 4)  # a later library may name one differently
        self.assertEqual(said, {name: facts for name, facts in shown.items() if name in said})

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
