# Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE.
"""Pre-check of a design file, before the user is asked to confirm it: what ai-eda's own simulation, ERC, DRC and review say about it.

    python <skill>/scripts/precheck.py FILE.json [--answer KEY=VALUE ...] [--pictures DIR [--blocks FILE.json]] [--python PATH]

`ai-eda run` simulates and lays out a design only after the user confirmed its table, and never replaces a confirmed one. This
script runs the same stages on FILE in a temporary folder and prints the outcome, so that a wrong value, pin order or
expectation is corrected in the file first. What the file says and the simulation come first, within seconds; placing and routing a
large board can take many minutes. It confirms nothing: it types no answer for the user, refuses `confirm_*` and `accept_*` answers,
writes nothing into a project and keeps no design file (only what --pictures asks for). Its result is not the project's verdict;
the user still has to see and confirm the table of `ai-eda run`.

--answer    the answers the project's run gets (requirements, pcb.placement_policy), so that the review can trace them
--pictures  also draw into DIR, before the confirmation: the schematic as the user gets it, on A4 sheets (schematic.pdf, and a PNG of each
            sheet to look at), and the board (SVG, PNG). It writes board.json, the placement as the `board` section of a design file, in
            which a connector that opened into the board is at an edge, turned; trial.kicad_pcb with its schematic, the board as a KiCad
            project, to try a change on a copy of it; without --blocks also blocks.json, the division it guessed. The next run writes
            all but the last anew
--blocks    how the schematic is divided into blocks and what they are called (references/drawing.md)
--python    the Python that has ai-eda; without it this one, else the one behind the `ai-eda` on PATH

Exit codes: 0 simulation, ERC and DRC PASS and nothing FAILs; 1 something did not pass, the lines say what; 2 usage error, or
ai-eda refused the file; 3 the pre-check could not be made here (no ai-eda, or it stopped on an error).
Python 3.8 or newer can start it, the work is done by ai-eda's own Python; standard library only.
"""

from __future__ import annotations

import argparse
import importlib.util
import itertools
import json
import math
import ntpath
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # no cache folder in the skill's own

#: the project's name in the temporary folder
NAME = "precheck"
#: set for the second start, with ai-eda's Python: that one never starts a third
CHILD = "EDA_PRECHECK_CHILD"
#: the pipeline's stages from the applied design to the review: every one that can FAIL after the user's confirmation
STAGES = ("PLACEMENT", "FAB_CAPABILITY", "IR_BUILD", "CALCULATION", "SPICE", "SCHEMATIC", "ERC", "PCB", "DRC", "MANUFACTURABILITY",
          "MANUFACTURING_OUTPUTS", "INDEPENDENT_REVIEW")
#: run before them, so that a wrong simulation is known within seconds; the placement changes the design, and the review wants a simulation of the final one
FIRST = ("IR_BUILD", "CALCULATION", "SPICE")
#: the files --pictures writes; those of an earlier run are deleted first, and with them the sheets sheet01_*.png, sheet02_*.png, ...
PICTURES = ("schematic.pdf", "schematic.svg", "schematic.png", "board_top.svg", "board_top.png", "board_bottom.svg", "board_bottom.png", "board.json", "blocks.json",
            "trial.kicad_pcb", "trial.kicad_sch", "trial.kicad_pro")
#: SPICE's names for a device's nodes, in the order it reads them; a subcircuit's are on its .subckt line
TERMINALS = {"D": ["anode", "cathode"], "Q": ["collector", "base", "emitter", "substrate"], "M": ["drain", "gate", "source", "bulk"]}
PREFIXES = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
UNITS = {"R": "R|[oO]hms?|Ω|Ω", "C": "F", "L": "H"}
#: symbols of parts that have their printed value only at one position, temperature, light or frequency
VARIABLE = re.compile(r"Device:(?:R_Potentiometer|R_Trim|R_Variable|R_Photo|Thermistor|Varistor|FerriteBead)|Sensor_Optical:LDR")
CAPACITOR, COIL, DIODE = re.compile(r"Device:C(?:_|$)"), re.compile(r"Device:L(?:_|$)"), re.compile(r"Device:D(?:_|$)|Diode:")
#: symbols of parts that take their voltage from a supply net and give it none
CONSUMER = re.compile(r"(?:Diode|LED|Motor|Relay\w*|Switch|Jumper):|Device:(?!Battery|Solar|D_Bridge|Transformer|Thermocouple|Peltier|Q_)")
#: footprints of connectors that are plugged or wired from the side, and the words in their name or description that say from above
SIDEWAYS = re.compile(r"TerminalBlock|Connector_(?:USB|BarrelJack|Audio|RJ|Card|Video):|Connector.*(?:Horizontal|Right.?Angle|Edge.?Mount)", re.I)
FROM_ABOVE = re.compile(r"vertical(?!.?right)|\bvert\b|hinge|SD card device", re.I)
#: those of KiCad 10 whose body does not lie on the side they open to (x, y downwards), and that side, as their drawings show it
DRAWN = {"Connector_Phoenix_SPT:": (0, 1), "DD21.01": (0, 1), "SJ-3523-SMT": (0, -1), "SJ1-3533NG": (0, -1), "NRJ3HF-1": (1, 0), "NMJ6HCD3": (1, 0),
         "104168-1620": (0, 1), "DM3D-SF": (0, 1), "104031-0811": (0, -1), "693072010801": (0, -1)}
#: the edges of the board, each the former after a quarter turn as ai-eda and KiCad count it
EDGES = ("right", "upper", "left", "lower")
#: sockets so low that the thicker plug needs the board's edge itself; any other connector takes its plug or wire over the 2 mm ai-eda keeps there
LOW = re.compile(r"Connector_(?:USB|Audio|Video|Card|Coaxial):", re.I)
#: pin types with which an IC does not do such a job on a net: feed a supply net, give a signal its voltage, switch it, load it
CANNOT = {"supply": {"power_in", "input", "bidirectional", "tri_state", "open_collector", "open_emitter"}, "voltage": {"power_in", "input"},
          "switch": {"power_in", "input", "bidirectional"}, "load": {"power_out", "output", "tri_state", "open_collector", "open_emitter"}}


def on_path(program: str) -> str | None:
    """``program`` by the absolute folders of PATH: Windows would look in the current folder first, and a file lying there would be run."""
    found = shutil.which(program, path=os.pathsep.join(d for d in os.environ.get("PATH", "").split(os.pathsep) if d and os.path.isabs(d)))
    return found if found and os.path.isabs(found) else None


def ai_eda_python(program: str | None) -> str | None:
    """The Python beside the program that ``ai-eda`` on PATH leads to: a link on Linux and macOS, on Windows a .cmd file that names it."""
    if not program:
        return None
    path = Path(program)
    if path.suffix.lower() == ".cmd":
        named = re.search(r'"([^"]+)"', path.read_text(encoding="oem" if os.name == "nt" else "utf-8", errors="replace"))
        if named is None:
            return None
        path = Path(ntpath.expandvars(named.group(1)))
    folder = path.resolve().parent
    return next((str(folder / name) for name in ("python.exe", "python3", "python") if (folder / name).is_file()), None)


def printed_value(device: str, text: str) -> float | None:
    """The number a part's value text starts with (``4k7``, ``100n 50V``, ``8.2 kohm``, ``1,6k``), or ``None`` when that is no value of this
    device or can be read in two ways (``1,600``; ``100 nf``, a number before a word that is no unit here)."""
    end = r"(?=$|[\s/,;(±])"
    plain = re.match(rf"\s*(\d+(?:\.\d+|,\d\d?(?!\d))?)(?!,\d)\s*([{''.join(PREFIXES)}]?)({UNITS[device]})?{end}(?P<rest>.*)", text, re.S)
    if plain:
        if not plain.group(2) and not plain.group(3) and re.match(r"\s+[^\W\d_]", plain.group("rest")):
            return None
        return float(plain.group(1).replace(",", ".")) * PREFIXES.get(plain.group(2), 1.0)
    inside = re.match(rf"\s*(\d+)([{''.join(PREFIXES)}{'R' if device == 'R' else ''}])(\d+){end}", text)  # the prefix in place of the point
    return float(f"{inside.group(1)}.{inside.group(3)}") * PREFIXES.get(inside.group(2), 1.0) if inside else None


def ports(cards: str, name: str) -> list[str]:
    """The port names on the ``.subckt`` line of the subcircuit ``name`` (a card may define helpers too), continuation lines included."""
    line = re.search(rf"^\s*\.subckt[ \t]+{re.escape(name)}(?!\S)(.*)$", re.sub(r"\r?\n\+", " ", cards), re.I | re.M)
    return re.split(r"\bparams:|\S+\s*=", line.group(1), maxsplit=1, flags=re.I)[0].split() if line else []


def nets_of_pins(ir) -> dict[tuple[str, str], str]:
    return {(p.component_ref, p.pin_number): n.name for n in ir.nets for p in n.pins}


def model_nodes(ir) -> dict[tuple[str, str], str]:
    """What a part's model takes each pin for: ``(part, pin number)`` to the terminal, or to the port of its ``.subckt``."""
    cards = "\n".join(str(p.spice.model_card.value) for p in ir.components if p.spice is not None and p.spice.model_card is not None)  # one part's card serves all
    nodes = {}
    for part in ir.components:
        spice = part.spice
        if spice is not None and not spice.exclude and spice.device is not None:
            names = ports(cards, spice.model_name or "") if spice.device.value == "X" else TERMINALS.get(spice.device.value, [])
            nodes.update({(part.ref, number): name for number, name in zip(spice.pin_order, names)})
    return nodes


def wiring(ir) -> list[str]:
    """One line per part but R, C and L: pin number, the library's name for it, its net, and what the model takes it for. A part that the
    simulation leaves out (a connector, a button) or whose pins it ignores (a trimmer's third) is listed too: no simulation sees them.
    """
    net_of, node_of, lines = nets_of_pins(ir), model_nodes(ir), []
    for part in ir.components:
        ignored = part.spice.ignored_pins if part.spice is not None and not part.spice.exclude else {}
        # a node that is only a number is no pin number: the card's comments say what it is
        roles = {p.number: f"node {n}" if n.isdigit() else n for p in part.pins for n in [node_of.get((part.ref, p.number))] if n is not None}
        named = {p.number: p.name for p in part.pins if p.name not in ("", "~", p.number, f"Pin_{p.number}")}
        if not named and part.symbol is not None and part.symbol.name.startswith("C_Polarized"):
            named = {"1": "+", str(len(part.pins)): "-"}  # KiCad draws the + at the first pin, the last one is the other end, and names neither
        if roles or named or ignored or ((part.spice is None or part.spice.exclude) and part.pins):
            lines.append(f"{part.ref} {part.value}: " + ", ".join(
                p.number + (f" ({named[p.number]})" if p.number in named else "") + f" on {net_of.get((part.ref, p.number), 'NO NET')}"
                + (f" as {roles[p.number]}" if p.number in roles else "") + (" not simulated" if p.number in ignored else "") for p in sorted(part.pins, key=lambda p: (len(p.number), p.number))))
    return lines


def unfit(ir, load) -> list[str]:
    """The parts whose pins are not the pads of their footprint, one line each, by the rule with which ai-eda refuses the board."""
    lines = []
    for part in ir.components:
        if part.footprint is None:
            continue
        pads, pins = load(part.footprint).pads, {pin.number for pin in part.pins}
        numbers = {pad.number for pad in pads if pad.number}
        without, extra = pins - numbers, {pad.number for pad in pads if pad.number and pad.pad_type != "np_thru_hole"} - pins
        if without or extra:
            lines.append(f"{part.ref}: {part.footprint.library}:{part.footprint.name} has the pads {', '.join(sorted(numbers)) or 'none'}, the symbol the pins {', '.join(sorted(pins))}; not on both: "
                         + ", ".join(sorted(without | extra)))
    return lines


def value_texts(ir) -> tuple[list[str], list[str]]:
    """R, C and L whose value text, which the BOM orders, is not the value that is simulated, and those whose text gives no number to compare.

    Nothing in ai-eda compares the two.
    """
    different, unread = [], []
    for part in ir.components:
        spice = part.spice
        if spice is None or spice.exclude or spice.device is None or spice.device.value not in UNITS or spice.value is None:
            continue
        stated, used = printed_value(spice.device.value, part.value), spice.value.value
        if not isinstance(used, (int, float)):
            continue
        simulated = f"{used:.6g}" + (f" {spice.value.unit}" if spice.value.unit else "")
        if stated is None:
            unread.append(f"{part.ref}: value {part.value!r} is not read as a number; {simulated} is simulated, compare the two yourself")
        elif abs(stated - used) > (1e-3 * abs(used) if stated else 1):  # a 0 ohm link may stand for a small resistance
            said = f"{part.ref}: value {part.value!r} is {stated:.6g}, but {simulated} is simulated"
            if part.symbol is not None and VARIABLE.match(f"{part.symbol.library}:{part.symbol.name}"):
                unread.append(f"{said}; right for a position, a temperature or a DC resistance")
            else:
                different.append(said)
    return different, unread


class Board:
    """Which parts are on which net, and what those that the simulation leaves out can be there."""

    def __init__(self, ir) -> None:
        self.parts = {part.ref: part for part in ir.components}
        self.out = {ref for ref, part in self.parts.items() if part.spice is None or part.spice.exclude}
        self.device = {ref: part.spice.device.value if ref not in self.out and part.spice.device is not None else "" for ref, part in self.parts.items()}
        self.symbol = {ref: f"{part.symbol.library}:{part.symbol.name}" if part.symbol is not None else "" for ref, part in self.parts.items()}
        self.connectors = {ref for ref, symbol in self.symbol.items() if symbol.startswith("Connector")}
        self.capacitors = {ref for ref, symbol in self.symbol.items() if CAPACITOR.match(symbol)}
        self.chips = {ref for ref, part in self.parts.items() if any(pin.electrical_type == "power_in" for pin in part.pins)} - self.connectors
        self.at = {net.name: {pin.component_ref for pin in net.pins} & set(self.parts) for net in ir.nets}
        self.nets = {ref: {net for net, refs in self.at.items() if ref in refs} for ref in self.parts}
        net_of = nets_of_pins(ir)
        self.pins = {(ref, net): [pin for pin in self.parts[ref].pins if net_of.get((ref, pin.number)) == net] for ref in self.parts for net in self.nets[ref]}
        self.ground = {net.name for net in ir.nets if net.kind.value == "ground"}
        self.supplies = {net.name for net in ir.nets if net.kind.value in ("power", "ground")}
        self.grounded = {ref for ref, nets in self.nets.items() if nets & self.ground}

    def suits(self, ref: str, net: str, job: str) -> bool:
        """Whether the library's type of one of its pins on ``net`` lets a part do the ``job`` (a key of ``CANNOT``) there."""
        return any(pin.electrical_type not in CANNOT[job] for pin in self.pins[ref, net])

    def does(self, ref: str, net: str, job: str) -> bool:
        """Whether a part can do on ``net`` the ``job`` of a stimulus or an element. A connector can do any, a plug-in board feeds a supply
        net, the pins of an IC tell; a part without a supply pin can, but a consumer feeds no supply net."""
        symbol = self.symbol[ref]
        if ref in self.connectors or (job == "supply" and symbol.startswith("MCU_Module:")):
            return True
        if ref in self.chips:
            return self.suits(ref, net, job)
        return ref not in self.capacitors and not (job == "supply" and CONSUMER.match(symbol))

    def able(self, net: str, job: str) -> set[str]:
        """The left-out parts on ``net`` that can do the ``job`` there."""
        return {ref for ref in self.at[net] & self.out if self.does(ref, net, job)}

    def sources(self, net: str, job: str) -> set[str]:
        """Those that give ``net`` a voltage against the ground: they are on it too, or they are a regulator without a ground pin (an LM317)."""
        return {ref for ref in self.able(net, job) if ref in self.grounded or any(pin.electrical_type == "power_out" for pin in self.pins[ref, net])}

    def leads(self, ref: str, net: str) -> set[str]:
        """The nets from which a part leads a voltage to ``net``: a fuse, a switch, a transformer, up to 10 ohm, a coil, a diode in its direction."""
        symbol, value = self.symbol[ref], self.parts[ref].spice.value if self.device[ref] == "R" else None
        if ref in self.chips | self.connectors | self.capacitors or (DIODE.match(symbol) and not any(pin.name == "K" for pin in self.pins[ref, net])):
            return set()
        if ref in self.out or COIL.match(symbol) or DIODE.match(symbol) or (value is not None and value.value <= 10):
            return self.nets[ref] - self.ground - {net}
        return set()

    def feeders(self, net: str, job: str) -> list[str]:
        """The parts of ``net`` through which a source on another net feeds it; behind a coil or a diode any IC may be a converter's."""
        found = []
        for first in sorted(self.at[net]):
            todo, seen = [(first, net)], {net}
            while todo:
                ref, here = todo.pop()
                converter = COIL.match(self.symbol[ref]) or DIODE.match(self.symbol[ref])
                for other in self.leads(ref, here) - seen:
                    seen.add(other)
                    if self.sources(other, job) or (converter and self.at[other] & self.out & self.chips & self.grounded):
                        found.append(first)
                        todo.clear()
                        break
                    todo += [(following, other) for following in self.at[other] - {ref}]
        return found


def without_a_part(board: Board, nets: list[str], links: list[tuple[str, str, bool]]) -> tuple[bool, str] | None:
    """Why no part left out of the simulation is what the ``links`` (device, job, faint) between ``nets`` stand for, and whether that counts."""
    devices, jobs = {device for device, _, _ in links}, {job for _, job, _ in links}
    job = next(job for job in ("voltage", "switch", "load") if job in jobs)
    job_on = {net: "supply" if job == "voltage" and net in board.supplies else job for net in nets}
    left = {net: board.at[net] & board.out - (set() if "C" in devices else board.capacitors) for net in nets}
    can = {net: board.able(net, job_on[net]) | (left[net] & board.capacitors) for net in nets}
    signals = [net for net in nets if net not in board.ground]
    to_ground = 0 < len(signals) < len(nets)
    if set.intersection(*can.values()) or (to_ground and all(board.sources(net, job_on[net]) if job == "voltage" else can[net] & board.grounded for net in signals)):
        return None
    if all(faint for _, _, faint in links):
        return False, "right if it is a leakage or a stray capacitance, not a part"
    where = "; ".join(f"{net}: {', '.join(sorted(left[net])) or 'none'}" for net in nets)
    several = False, f"no single part left out of it has pins on all of them ({where})"
    if job == "voltage":
        missing = [net for net in nets if not (board.sources(net, job_on[net]) if to_ground and net in signals else can[net])]
        through = {net: board.feeders(net, job_on[net]) for net in missing if net in signals}
        bare = [net for net in missing if not through.get(net) and not left[net] & board.connectors]
        if bare:
            taking = sorted(set().union(*(left[net] for net in bare)))
            return True, (f"no source left out of it (a connector, a battery, a regulator) is on {' or '.join(bare)}"
                          + (f"; {' and '.join(taking)} only take{'s' * (len(taking) == 1)} it from there" if taking else ""))
        if any(through.values()):
            return False, "right if " + " and ".join(f"{net} gets its voltage through {' or '.join(refs)}" for net, refs in through.items() if refs) + "; a source needs a connector, a battery or a regulator"
        return several
    # a simulated part that has it inside: an IC its supply current, a photodiode its photocurrent, a photoresistor the light; no plain R or C
    inside = {ref for ref in set.intersection(*(board.at[net] for net in nets)) - board.out if any(board.suits(ref, net, job) for net in signals or nets)
              and ref not in board.capacitors and (board.device[ref] != "R" or VARIABLE.match(board.symbol[ref]))}
    if job == "switch":
        if all(left[net] & board.connectors for net in nets):
            return several
        if not any(can[net] for net in signals):
            inside |= set.intersection(*(left[net] for net in signals)) & board.grounded if to_ground else set.intersection(*left.values())
        if inside:
            return False, f"right if {' or '.join(sorted(inside))} switches there; a button needs a part of its own"
        return True, f"no button, switch or relay left out of it has pins on all of them ({where})"
    bare = [net for net in nets if not can[net]]
    if not bare:
        return several
    inside |= set().union(*(left[net] for net in bare))
    if inside and "L" not in devices:
        return False, f"right if it is inside {' or '.join(sorted(inside))}; a load needs a connector"
    return True, f"no load left out of it (a connector, a motor) is on {' or '.join(bare)}"


def joined_in_simulation_only(ir) -> tuple[list[str], list[str]]:
    """What connects two nets of the board in the simulation and, as far as the file says, not on the board, where every check still
    PASSes: ``(open, to look at)``.

    A stimulus or an element (a supply, a load, a push button; on through private nodes) stands for something at a part the simulation
    leaves out, so such a part has pins there. A 0 V source or an element of up to 1 ohm between two nets joins them: right for a part
    that closes them (a fuse, a jumper, a closed switch; a connector only with two pins), else the board has no copper there. A
    ``.subckt`` port named ``gnd`` or ``0`` is ngspice's ground on whatever net its pin is.
    """
    if ir.simulation is None:
        return [], []
    board, net_of = Board(ir), nets_of_pins(ir)
    grounded = [(pin, net_of.get(pin, "NO NET"), node) for pin, node in model_nodes(ir).items() if node.lower() in ("gnd", "0")]
    apart = [f"{pin[0]}.{pin[1]} is on {net}, but the model's port {node} is the ground in the simulation, whatever the net" for pin, net, node in grounded if net not in board.ground]
    swept = {a.params["source"].value for a in ir.simulation.analyses if "source" in a.params}
    look, paths = [], []
    for item in (*ir.simulation.stimuli, *ir.simulation.elements):
        nodes, names = {item.net, item.reference_net}, [item.id]
        device = item.device.value if hasattr(item, "device") else {"voltage": "V", "current": "I"}[item.source]
        number = item.value.value if item.value is not None else None
        ammeter = device == "V" and item.kind.value == "dc" and number == 0 and "ac" not in item.params and item.id not in swept
        if nodes <= set(board.at) and (ammeter or (device == "R" and number <= 1)):
            both = board.at[item.net] & board.at[item.reference_net] & board.out - board.capacitors
            if any(len(board.nets[ref]) <= (2 if ref in board.connectors else 3) for ref in both):
                continue
            said = (f"the 0 V stimulus {item.id}" if ammeter else f"the element {item.id} of {number:g} ohm") + f" joins the nets {item.net} and {item.reference_net} in the simulation"
            closing = both - board.chips  # a contact among other pins
            if len(nodes - board.ground) == 1:  # an input held low from outside or by an output, or a way back that only the ammeter closes
                net = min(nodes - board.ground)
                closing = board.able(net, "supply" if net in board.supplies else "voltage") & (board.connectors | board.grounded)
            if closing:
                look.append(f"{said}; on the board only {' or '.join(sorted(closing))} can")
            else:
                apart.append(f"{said} only; no copper joins them")
            continue
        faint = ammeter or (number is not None and ((device == "C" and number <= 1e-9) or (device == "R" and number >= 1e7) or (device == "I" and abs(number) <= 1e-6)))
        links = [(device, "voltage" if device == "V" and not ammeter else "switch" if device == "S" else "load", faint)]
        for path in [path for path in paths if path[0] & nodes - set(board.at)]:  # they meet at a private node
            paths.remove(path)
            nodes, names, links = nodes | path[0], path[1] + names, path[2] + links
        paths.append((nodes, names, links))
    for nodes, names, links in paths:
        nets = sorted(nodes & set(board.at))
        why = without_a_part(board, nets, links) if len(nets) > 1 else None
        if why is not None:
            (apart if why[0] else look).append(f"{' + '.join(names)} between {' and '.join(nets)} is in the simulation only: {why[1]}")
    return apart, look


def heating(ir) -> list[str]:
    """The ICs that feed a net (a pin of the library's type ``power_out``), a regulator above all: ai-eda computes the heat of a resistor and
    of a transistor, never that of an IC."""
    net_of, lines = nets_of_pins(ir), []
    for part in ir.components:
        fed = sorted({net_of.get((part.ref, pin.number), "NO NET") for pin in part.pins if pin.electrical_type == "power_out"})
        if fed and not (part.symbol is not None and part.symbol.library.startswith("Connector")):
            lines.append(f"{' '.join(filter(None, (part.ref, part.value)))} feeds {' and '.join(fed)}: no check computes how hot it gets; work it out and tell the user")
    return lines


def too_far(ir, load_footprint, functional, pads_bbox) -> list[str]:
    """The parts farther from the pin that ``topology.pin_associations`` names for them than ai-eda aims at, in the words of its functional
    placement: with places that the file fixes that does not run, and nothing else says it. ``functional``: ai-eda's module that measures;
    a pad that it refuses, of a special shape or turned by another angle than a right one, counts with the box around it (``pads_bbox``)."""
    parts, placed, lines = {part.ref: part for part in ir.components}, {place.component_ref: place for place in ir.pcb.placements}, []

    def boxes(place, footprint, number: str) -> list:
        return [pads_bbox(place, SimpleNamespace(lib_id=footprint.lib_id, pads=[pad])) for pad in footprint.pads if pad.number == number]

    for entry in ir.topology.pin_associations if ir.topology is not None else ():
        pins, limit = (entry.terminal, entry.ic_pin), functional.association_limit(entry)[0]
        if all(pin.component_ref in placed for pin in pins):
            one, two = ((placed[pin.component_ref], load_footprint(parts[pin.component_ref].footprint), pin.pin_number) for pin in pins)
            try:
                far, how = functional.connection_distance(*one, *two), ""
            except functional.CompileError:
                gaps = [math.hypot(max(a.x1 - b.x2, b.x1 - a.x2, 0), max(a.y1 - b.y2, b.y1 - a.y2, 0)) for a in boxes(*one) for b in boxes(*two)]
                far, how = min(gaps, default=math.inf), ", by the boxes around the pads"
            if far > limit + 1e-6:
                lines.append(f"constraint not met: {entry.terminal.component_ref} {far:.3f} mm > {limit:g} mm ({entry.terminal}->{entry.ic_pin}{how})")
    return lines


def to_divide(ir, called: str, halves_of) -> SimpleNamespace:
    """What the check of a blocks file wants to know of a design (`draw_schematic.Design`), before there is a schematic to read it from."""
    parts = [part for part in ir.components if not part.board_only]
    halves = halves_of({part.ref: ({pin.number for pin in part.pins}, f"{part.footprint.library}:{part.footprint.name}" if part.footprint else "") for part in parts})
    return SimpleNamespace(name=called, parts=[ref for part in parts for ref in halves.get(part.ref, [part.ref])], nets=[net.name for net in ir.nets], halves=halves)


def requirements_not_given(ir) -> list[str]:
    """The requirement ids the file names that no answer created: in the project's run they are typed with --answer."""
    named = [r for item in (*ir.components, *ir.nets) for r in item.serves_requirements]
    named += [e.requirement_id for e in (ir.simulation.expectations if ir.simulation is not None else []) if e.requirement_id]
    return sorted(set(named) - {r.id for r in ir.requirements.requirements})


def placement_notes(message: str) -> list[str]:
    """What the long line of the PLACEMENT stage says was not reached: parts not placed or not routed, supply capacitors no pin
    association places, distances missed, connectors whose opening may face inwards, references the board does not print, answers that
    did nothing. A note about the title is left out: it is the temporary project's name.
    """
    return [note for note in re.split(r"; (?![^()]*\))", message)
            if re.search(r"\bnot (?:placed|routed|understood)\b|\bunrouted\b|: unassociated$|^constraint not met: |\bmating direction\b|^silkscreen: reference\(s\) on the fab layer\b", note) and not note.startswith("silkscreen title")]


def opening(footprint) -> tuple[int, int] | None:
    """The side of a library footprint (x, y downwards) at which the plug or the wires go in, or ``None`` when it does not show.

    A terminal block is wired at the side of the triangle the library prints at pin 1. The body of any other connector lies on that side of its
    contacts, but for those of ``DRAWN``: compared with a drawing of every series of KiCad 10.0.9 that is plugged or wired from the side.
    """
    drawn = next((side for named, side in DRAWN.items() if named in footprint.lib_id), None)
    if drawn is not None:
        return drawn
    contacts, box = [pad for pad in footprint.pads if pad.number not in ("", "MP", "SH")], footprint.courtyard
    if not contacts or box is None:
        return None
    x, y = (sum(at) / len(contacts) for at in zip(*((pad.x, pad.y) for pad in contacts)))
    if footprint.lib_id.startswith("TerminalBlock"):
        printed = [float(point[2]) for poly in footprint.node if isinstance(poly, list) and poly[0] == "fp_poly" and ["layer", "F.SilkS"] in poly
                   for points in poly if isinstance(points, list) and points[0] == "pts" for point in points[1:] if point[0] == "xy"]
        return (0, 1) if printed and min(printed) > y else None
    x, y = (box.x1 + box.x2) / 2 - x, (box.y1 + box.y2) / 2 - y
    if max(abs(x), abs(y)) < 1:
        return None
    return (1 if x > 0 else -1, 0) if abs(x) > abs(y) else (0, 1 if y > 0 else -1)


def edge_mark(footprint) -> tuple[float, float] | None:
    """The point, in line with its origin, at which a footprint marks the edge of the board: the one line across its opening beside the words
    ``PCB Edge``. ``None`` where the library draws none, or more than one."""
    side, words, lines = opening(footprint), [], []
    axis = 0 if side is not None and side[0] else 1
    for node in footprint.node:
        if isinstance(node, list) and node[0] in ("fp_text", "fp_line"):
            of = {entry[0]: entry[1:] for entry in node if isinstance(entry, list)}
            if node[0] == "fp_text" and re.search(r"\b(?:pcb|board)[ _-]?edge\b", node[2], re.I):
                words.append(float(of["at"][axis]))
            elif node[0] == "fp_line":
                start, end = ([float(number) for number in of[key]] for key in ("start", "end"))
                if start[axis] == end[axis] and abs(start[1 - axis] - end[1 - axis]) >= 3:
                    lines.append((start[axis], {"Dwgs.User": 1.5, "Cmts.User": 1.5, "F.Fab": 0.1}.get(of["layer"][0], -1)))  # how near its words are
    marked = {round(at, 2) for at, near in lines for word in words if abs(at - word) <= near}
    if side is None or len(marked) != 1:
        return None
    return (marked.pop(), 0) if axis == 0 else (0, marked.pop())


def place_of(placed, outline) -> str:
    """What turning or moving a part takes to know: its place and the board's size."""
    return (f"({placed.component_ref} is at {placed.x_mm:g}, {placed.y_mm:g} mm, turned {placed.rotation_deg:g} degrees, "
            f"on the {outline.width_mm:g} x {outline.height_mm:g} mm board)")


def facing(placed, footprint, to_board) -> str | None:
    """The edge of the board, as board_top.png shows it, to which a connector opens where it is ``placed``; ``to_board`` is ai-eda's."""
    side = opening(footprint)
    if side is None:
        return None
    (x, y), (to_x, to_y) = to_board(placed, 0, 0), to_board(placed, *side)
    if abs(to_x - x) > abs(to_y - y):
        return "right" if to_x > x else "left"
    return "lower" if to_y > y else "upper"


def in_front(edge: str, box: tuple[float, ...], area: tuple[float, ...]) -> float:
    """How much board there is between a ``box`` and that edge of the ``area``. Both are left, upper, right, lower."""
    return {"left": box[0] - area[0], "upper": box[1] - area[1], "right": area[2] - box[2], "lower": area[3] - box[3]}[edge]


def behind(edge: str, placed, footprint, area: tuple[float, ...], box: tuple[float, ...], copper, to_board) -> float:
    """How far behind that edge a low connector (one of ``LOW``) in ``box`` stays: 0.1 mm, or more where its ``copper`` or its printed lines
    are at its mouth. DRC asks 0.5 mm for copper, and printing on the board."""
    printed = [to_board(placed, float(entry[1]), float(entry[2])) * 2 for node in footprint.node if node[0] in ("fp_line", "fp_arc") and ["layer", "F.SilkS"] in node
               for entry in node if entry[0] in ("start", "mid", "end")]
    ahead = [(0.5, (copper.x1, copper.y1, copper.x2, copper.y2)), *((0.1, line) for line in printed)]
    return max(0.1, *(needs + in_front(edge, box, area) - in_front(edge, reach, area) for needs, reach in ahead))


def edge_place(edge: str, gap: float, box: tuple[float, ...], others: list[tuple[float, ...]], area: tuple[float, ...]) -> tuple[int, tuple[float, ...]] | None:
    """The nearest free place at an edge of the ``area`` for a connector in ``box`` that opens to ``edge``, and the quarter turns after which it
    opens to the outside there, ``gap`` behind the edge. Else it keeps ai-eda's distances: 2 mm to an edge, 1 mm to the next part."""
    middle, found = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), []
    for quarters in range(4):
        half = ((box[2] - box[0]) / 2, (box[3] - box[1]) / 2)[::-1 if quarters % 2 else 1]
        to_edge = EDGES[(EDGES.index(edge) + quarters) % 4]
        keep = {**dict.fromkeys(EDGES, 2.0), to_edge: gap}
        first = area[0] + keep["left"] + half[0], area[1] + keep["upper"] + half[1]
        last = area[2] - keep["right"] - half[0], area[3] - keep["lower"] - half[1]
        if first[0] > last[0] or first[1] > last[1]:
            continue
        along = 0 if to_edge in ("upper", "lower") else 1  # the axis on which it can move at that edge, and where it is on the other one
        across = (first if to_edge in ("left", "upper") else last)[1 - along]
        taken = [(other[along] - 1 - half[along], other[along + 2] + 1 + half[along]) for other in others
                 if max(other[1 - along] - across, across - other[3 - along]) < half[1 - along] + 1 - 1e-6]
        nearest = min(max(middle[along], first[along]), last[along])
        for at in {nearest, *(end for ends in taken for end in ends if first[along] <= end <= last[along])}:
            if not any(low + 1e-6 < at < high - 1e-6 for low, high in taken):
                at_x, at_y = (at, across)[::-1 if along else 1]
                found.append(((at_x - middle[0]) ** 2 + (at_y - middle[1]) ** 2, quarters, (at_x - half[0], at_y - half[1], at_x + half[0], at_y + half[1])))
    return min(found)[1:] if found else None


def settled(faces: dict[str, tuple[str, float]], places: dict[str, tuple[float, float, float]], boxes: dict[str, tuple[float, ...]],
            area: tuple[float, ...]) -> dict[str, tuple[float, float, float]] | None:
    """New places (x, y, rotation) on a board of that ``area`` for the connectors of ``faces`` (reference to the edge it opens to and the gap it
    may have there) that have 1 mm more in front of them: each at an edge, open to the outside. ``None`` when one finds no room."""
    inside = [ref for ref, (edge, gap) in faces.items() if in_front(edge, boxes[ref], area) > gap + 1]
    moved, others = {}, [box for ref, box in boxes.items() if ref not in inside]
    for ref in inside:
        (edge, gap), box, (x, y, rotation) = faces[ref], boxes[ref], places[ref]
        found = edge_place(edge, gap, box, others, area)
        if found is None:
            return None
        quarters, place = found
        dx, dy = x - (box[0] + box[2]) / 2, y - (box[1] + box[3]) / 2
        for _ in range(quarters):
            dx, dy = dy, -dx
        moved[ref] = (place[0] + place[2]) / 2 + dx, (place[1] + place[3]) / 2 + dy, (rotation + 90 * quarters) % 360
        others.append(place)
    return moved


def outwards(faces: dict[str, tuple[str, float]], places: dict[str, tuple[float, float, float]], boxes: dict[str, tuple[float, ...]],
             area: tuple[float, ...]) -> tuple[dict[str, tuple[float, float, float]], tuple[float, ...]]:
    """The places of ``settled``, all other parts staying, and the board's ``area`` with them: larger by the fewest mm, width and height
    together, that give every connector room (there is always such a size: on a long enough edge beyond all other parts)."""
    for more in itertools.count(0, 2):
        larger = [(*area[:2], area[2] + wider, area[3] + (more - wider)) for wider in range(0, more + 1, 2)]
        for size in sorted(larger, key=lambda it: (it[2] - it[0]) * (it[3] - it[1])):
            moved = settled(faces, places, boxes, size)
            if moved is not None:
                return moved, size


def openings(ir, load, box_of, pads_of, to_board) -> tuple[dict[str, str], dict[str, tuple[float, float, float]], tuple[float, ...]]:
    """What to say of each connector that is plugged or wired from the side: the edge it opens to and how much board is in front of it there,
    which no check of ai-eda looks at. And, for board.json, the places and the board's area with which all of them open to the outside.
    The functions are those of ai-eda's library and geometry."""
    outline, said, faces, marks, places, boxes = ir.pcb.outline, {}, {}, {}, {}, {}
    area = outline.origin_x_mm, outline.origin_y_mm, outline.origin_x_mm + outline.width_mm, outline.origin_y_mm + outline.height_mm
    for part in ir.components:
        placed = ir.pcb.placement(part.ref)
        if placed is None or part.footprint is None:
            continue
        footprint, name = load(part.footprint), f"{part.footprint.library}:{part.footprint.name}"
        box = box_of(placed, footprint)
        if box is None:  # neither pads nor a courtyard
            continue
        places[part.ref], boxes[part.ref] = (placed.x_mm, placed.y_mm, placed.rotation_deg), (box.x1, box.y1, box.x2, box.y2)
        if SIDEWAYS.match(name) and not FROM_ABOVE.search(f"{name} {footprint.descr}"):
            edge = facing(placed, footprint, to_board)
            if edge is None:
                said[part.ref] = f"{part.ref}: its footprint does not show which way it opens {place_of(placed, outline)}"
            else:
                gap = behind(edge, placed, footprint, area, boxes[part.ref], pads_of(placed, footprint), to_board) if LOW.match(name) else 2.0
                faces[part.ref], mark = (edge, gap), edge_mark(footprint)
                if mark is not None and "FFC-FPC" not in name:  # a flat cable passes over the board
                    marks[part.ref] = in_front(edge, to_board(placed, *mark) * 2, area)
    moved, new_area = outwards(faces, places, boxes, area)
    size = f", on a board of {new_area[2] - new_area[0]:g} x {new_area[3] - new_area[1]:g} mm" if new_area != area else ""
    for ref, (edge, _) in faces.items():
        said[ref] = f"{ref} opens to the {edge} edge, {max(in_front(edge, boxes[ref], area), 0):.1f} mm of board in front of it"
        if ref in moved:
            said[ref] += f"; the board.json of --pictures DIR has it at an edge, open to the outside{size}"
        elif marks.get(ref, 0) > 0.05:
            said[ref] += f"; before ordering, that edge has to move {marks[ref]:.1f} mm in, to the PCB Edge mark of its footprint"
    return said, moved, new_area


def where_it_is(note: str, pcb) -> str:
    """The tool's note about a connector whose opening may face inwards, with its place."""
    named = re.search(r"(\S+) mating direction\b", note)
    placed = pcb.placement(named.group(1)) if named else None
    return note if placed is None else f"{note} {place_of(placed, pcb.outline)}"


def unlabelled_pins(message: str, ir, place) -> list[str]:
    """The connector pins that line says got no printed name, with what a text of the file's own needs: the pad's ``place`` and the board's size.

    Not those whose net such a text (``board.silk_texts`` with the connector's ``ref``) names, and none where as many further texts of
    one or two words stand beside that connector as nets are left: "LED+" may be the pin on the net +12V, "MAX 24 V" is none.
    """
    skipped = re.search(r"pin label\(s\) skipped \([^()]*\): (.*)", message)
    if skipped is None:
        return []

    def plain(text: str) -> str:
        return re.sub(r"[\s_]", "", text).upper()

    texts, short, left = {}, {}, {}  # connector -> its own texts, those of them that may name a pin, its nets that no text names
    for text in ir.pcb.silkscreen:
        if text.kind == "user" and text.component_ref:
            texts.setdefault(text.component_ref, set()).add(plain(text.text))
            short.setdefault(text.component_ref, set()).update([plain(text.text)] if len(text.text.split()) < 3 else [])
    skipped_pins = re.findall(r"(?:^|; )([A-Za-z]\w*\d)\.(\S+) (\S+): ", skipped.group(1))
    for ref, _, net in skipped_pins:
        left.setdefault(ref, set()).add(plain(net))
    for ref in left.keys() & texts.keys():
        named = left[ref] & texts[ref]
        left[ref] = left[ref] - named if len(left[ref] - named) > len(short[ref] - named) else set()
    pins = [(pin, place(*pin[:2])) for pin in skipped_pins if plain(pin[2]) in left[pin[0]]]
    where = ", ".join("{}.{} {}".format(*pin) + (" (its footprint has no such pad)" if at is None else " (pad at {:g}, {:g} mm)".format(*at)) for pin, at in pins)
    return [f"no printed label at {where} on the {ir.pcb.outline.width_mm:g} x {ir.pcb.outline.height_mm:g} mm board: print it with board.silk_texts, or tell the user which pad is which"] if pins else []


def carries(width_mm: float) -> float:
    """The current in A that heats an outer track of 35 um copper by 10 degC: IPC-2221, with the constants of ai-eda's own circuit report."""
    return 0.048 * 10 ** 0.44 * (width_mm * 0.035 / 0.0254 ** 2) ** 0.725


def board_line(pcb) -> str:
    """Size, copper layers, track widths and vias of the board: but for a stated size, the tool chose them, whatever current flows."""
    count = {"through": 0}
    for via in pcb.vias:
        count[via.kind or "through"] = count.get(via.kind or "through", 0) + 1
    widths, vias = sorted({track.width_mm for track in pcb.tracks}), [f"{number} {kind}" for kind, number in count.items() if number]
    return (f"{pcb.outline.width_mm:g} x {pcb.outline.height_mm:g} mm, {len(pcb.layers)} copper layers, "
            + (f"tracks {' and '.join(f'{width:g}' for width in widths)} mm wide, good for about {carries(widths[0]):.1f} A" if widths else "no tracks") + (f", vias: {', '.join(vias)}" if vias else ""))


def board_section(pcb, refs: set[str], moved: dict[str, tuple[float, float, float]], area: tuple[float, ...]) -> str:
    """The placement of the design file's own parts as the ``outline`` and ``fixed`` of its ``board`` section, one part per line, with the
    ``moved`` connectors at their new places on a board of that ``area``."""
    size = {"width_mm": round(area[2] - area[0], 6), "height_mm": round(area[3] - area[1], 6), "origin_x_mm": area[0], "origin_y_mm": area[1]}
    outline = {key: value for key, value in size.items() if value}
    fixed = [{"ref": p.component_ref, "x_mm": round(x, 4), "y_mm": round(y, 4), "rotation_deg": rotation, **({} if p.side.value == "top" else {"side": p.side.value})}
             for p in pcb.placements if p.component_ref in refs for x, y, rotation in [moved.get(p.component_ref, (p.x_mm, p.y_mm, p.rotation_deg))]]
    return '{"outline": ' + json.dumps(outline) + ',\n "fixed": [\n  ' + ",\n  ".join(json.dumps(part) for part in fixed) + "\n ]}\n"


def violations(result) -> list[str]:
    """What an ERC or DRC result found, one line per item: its type, KiCad's sentence, the places."""
    items = [i for key in ("errors", "warnings", "other_severity") for i in result.details.get(key) or []]
    return [f"{i.get('type', '?')}: {i.get('description', '')} [" + "; ".join(str(x.get("description", "")) for x in i.get("items") or []) + "]" for i in items]


def readings(ir) -> tuple[list[str], list[str]]:
    """What the file itself says, before any stage runs, as lines to print, and what of it keeps the file from passing."""
    (different, unread), (apart, look), missing = value_texts(ir), joined_in_simulation_only(ir), requirements_not_given(ir)
    lines = [f"VALUE {line}" for line in different + unread] + [f"OPEN {line}" for line in apart] + [f"OPEN? {line}" for line in look] + [f"HEAT {line}" for line in heating(ir)]
    if missing:
        lines.append(f"REQUIREMENTS the file names and no --answer gave here: {', '.join(missing)}. Give the answers the project's run gets.")
    return lines, ["value texts"] * bool(different) + ["open on the board"] * bool(apart) + ["requirements not given"] * bool(missing)


def simulated(ir, outcome) -> tuple[list[str], list[str]]:
    """The same of the simulation: every expectation with its value, and why the operating point is not judged."""
    status, latest = outcome.status.value, ir.validation.latest_by_check()
    lines = [f"  {r.status.value:<12} {check[6:]}: {r.message}" for check, r in latest.items() if check.startswith("spice.")]
    lines += [f"  NOT_VERIFIED {r.check_id}: {r.message}" for r in latest.values() if r.check_id == "domain.analog.bias" and r.status.value == "NOT_VERIFIED"]
    return [f"SPICE {status}: {outcome.message}", *lines], [f"SPICE {status}"] * (status != "PASS")


def laid_out(ir, outcomes: dict, place, opens: dict[str, str], far: list[str]) -> tuple[list[str], list[str]]:
    """The same of the board, of ERC, of DRC and of every check that FAILs."""
    latest, message = ir.validation.latest_by_check(), outcomes["PLACEMENT"].message
    notes = [note for note in placement_notes(message) if not any(f" {ref} mating direction" in note for ref in opens)]
    said = {note.partition(" (")[0] for note in notes}
    notes += [line for line in far if line.partition(" (")[0] not in said]
    lines = [f"PLACEMENT {line}" for line in (*(where_it_is(note, ir.pcb) for note in notes), *opens.values(), *unlabelled_pins(message, ir, place))]
    bad = ["answers not understood"] * any("not understood" in note for note in notes)
    if ir.pcb is not None and ir.pcb.outline is not None and ir.pcb.placements:
        lines.append(f"BOARD {board_line(ir.pcb)}")
    for name in ("ERC", "DRC"):
        outcome, result = outcomes[name], latest.get(f"kicad.{name.lower()}")
        lines += [f"{name} {outcome.status.value}: {outcome.message}", *(f"  {line}" for line in (violations(result) if result is not None else []))]
        if outcome.status.value != "PASS":
            bad.append(f"{name} {outcome.status.value}")
    failed = [r for check, r in latest.items() if r.status.value == "FAIL" and not check.startswith(("spice", "kicad."))]
    return lines + [f"FAIL {r.check_id}: {r.message}" for r in failed], bad + [r.check_id for r in failed]


def verdict(bad: list[str], answers: dict[str, str]) -> tuple[int, str]:
    """The exit code and the last line. The board answers are repeated there: the run that confirms the table needs them again."""
    if bad:
        return 1, f"RESULT: not passed ({', '.join(bad)}). Correct the file, or know why it is right, before the user is shown its table."
    board = " ".join(f"--answer {key}={value}" for key, value in answers.items() if key.startswith("pcb."))
    return 0, ("RESULT: simulation, ERC and DRC PASS and nothing FAILs. This is not the project's verdict: run ai-eda with the file, show the user its table and wait for the answer."
               + (f" The run that confirms it needs {board} again, else it builds another board." if board else ""))


def precheck(design: str, answers: dict[str, str], pictures: Path | None, blocks: Path | None = None) -> int:
    """Run the stages on ``design`` in a temporary folder and print what they say. Needs ai-eda importable."""
    from ai_eda.agents import AgentContext, IRProposal
    from ai_eda.cli import new_project
    from ai_eda.design.design_file import DesignFileError, load_design_file
    from ai_eda.ir import CircuitIR
    from ai_eda.tools.kicad import KicadCli, KicadLibrary
    from ai_eda.tools.kicad.geometry import footprint_bbox, pad_copper_center, pads_bbox, to_board
    from ai_eda.tools.placement import functional
    from ai_eda.tools.spice import NgspiceShared
    from ai_eda.workflow import Orchestrator, Stage

    library, kicad = KicadLibrary(), KicadCli()
    try:
        plan = load_design_file(design, library)
    except DesignFileError as e:
        print(e, file=sys.stderr)
        return 2
    if pictures is not None:
        if Path(design).resolve() in {(pictures / name).resolve() for name in PICTURES}:
            print(f"--pictures {pictures}: the pre-check writes a file named {Path(design).name} there, which is the design file; name another folder", file=sys.stderr)
            return 2
        try:
            pictures.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            print(f"--pictures {pictures}: {e.strerror or e}", file=sys.stderr)
            return 2
    print(f"PRE-CHECK of {design} ({plan.sha256}) in a temporary folder. Nothing is confirmed and nothing is stored in a project.")
    with tempfile.TemporaryDirectory(prefix="precheck_", ignore_cleanup_errors=True) as temporary:
        folder = Path(temporary).resolve() / NAME

        def say(text: str) -> None:
            print(text.replace(str(folder) + os.sep, "").replace(str(folder), "the temporary folder"))

        def pad_place(ref: str, number: str) -> tuple[float, float] | None:
            pad = library.load_footprint(next(p for p in ir.components if p.ref == ref).footprint).pad(number)
            return None if pad is None else pad_copper_center(ir.pcb.placement(ref), pad)

        ir = CircuitIR.load(new_project(NAME, None, folder))
        ctx = AgentContext(workdir=folder, tools={"kicad_cli": kicad, "kicad_library": library, "spice": NgspiceShared()}, answers=answers)
        pipeline = Orchestrator(ctx)
        analysed = pipeline.stages[Stage.REQUIREMENT_ANALYSIS](ir, ctx)
        said = analysed.message.replace("no LLM configured: free-text parsing skipped, baseline checklist only", "").strip(" ;")
        if said:
            say(f"ANSWERS {said}")
        pipeline.apply_proposals(ir, [IRProposal(description=c.description, target=c.target, operation=c.operation, payload=c.payload, rationale=c.rationale)
                                      for c in plan.for_board(ir.pcb).changes])
        bad, refs = [], {part.ref for part in ir.components}  # without the mounting holes the placement adds
        called = re.sub(r"[^A-Za-z0-9_-]+", "_", Path(design).stem).strip("_") or NAME
        if pictures is not None:  # a mistake in the blocks file is told now, not after the board
            import draw_schematic  # beside this file

            circuit = to_divide(ir, called, draw_schematic.halves_of)
            try:
                blocks, _ = draw_schematic.choose(circuit, blocks, pictures)
                if blocks is not None:
                    draw_schematic.read_plan(blocks, circuit)
                for path in (*(pictures / name for name in PICTURES if name != "blocks.json"), *pictures.glob("sheet[0-9][0-9]_*.png")):  # none of an earlier run's
                    path.unlink(missing_ok=True)
            except OSError as e:
                print(f"--pictures {pictures}: {e.strerror or e}", file=sys.stderr)
                return 2
            except ValueError as e:
                print(e, file=sys.stderr)
                return 2

        def tell(found: tuple[list[str], list[str]]) -> None:
            for line in found[0]:
                say(line)
            bad.extend(found[1])

        for number, line in enumerate(wiring(ir)):
            if number == 0:
                say("WIRING, pin number (the library's name for it) on net as what the model takes it for - compare it with the datasheet and your circuit:")
            say(f"  {line}")
        tell(readings(ir))
        different = unfit(ir, library.load_footprint)
        tell(([f"PADS {line}" for line in different], ["pins and pads differ"] * bool(different)))
        for name in FIRST:
            outcome = pipeline.stages[Stage[name]](ir, ctx)
        tell(simulated(ir, outcome))
        if different:
            print("No board: ai-eda builds none for a part whose pins are not its pads.")
            code, last = verdict(bad, answers)
            print(last)
            return code
        say("Now the board: seconds for a small one, many minutes with an IC of 100 pins. A first look without tracks: --answer pcb.routing=skip")
        outcomes = {name: pipeline.stages[Stage[name]](ir, ctx) for name in STAGES}
        if outcomes["SPICE"].status is not outcome.status:
            tell(simulated(ir, outcomes["SPICE"]))
        built = ir.pcb is not None and ir.pcb.outline is not None and bool(ir.pcb.placements)
        opens, moved, area = openings(ir, library.load_footprint, footprint_bbox, pads_bbox, to_board) if built else ({}, {}, ())
        tell(laid_out(ir, outcomes, pad_place, opens, too_far(ir, library.load_footprint, functional, pads_bbox) if built else []))
        if pictures is not None:
            try:
                if built:
                    (pictures / "board.json").write_text(board_section(ir.pcb, refs, moved, area), encoding="utf-8")
                    print(f"placement: {pictures / 'board.json'}")
                    if (folder / f"{NAME}.kicad_pcb").is_file():  # none where ai-eda could not write one
                        for path in (path for path in folder.glob(f"{NAME}.kicad_*") if f"trial{path.suffix}" in PICTURES):
                            shutil.copyfile(path, pictures / f"trial{path.suffix}")
                        print(f"board: {pictures / 'trial.kicad_pcb'}, to try a change on before the design is confirmed, in a copy: the next run writes it anew; nothing to order")
                ir.save(folder / "ir.json")  # the drawing reads the finished design from there
                draw(kicad, folder, pictures, called, blocks)
            except Exception as e:  # noqa: BLE001 - a picture less is no reason to lose the results printed above
                print(f"no more pictures: {type(e).__name__}: {e}")
    code, last = verdict(bad, answers)
    print(last)
    return code


def draw(kicad, folder: Path, out: Path, called: str, blocks: Path | None) -> None:
    """The schematic and the board in ``out``, to look at: the A4 sheets as deliver.py hands them over, else the one sheet ai-eda drew,
    and the board's two sides."""
    import deliver  # these two lie beside this file
    import draw_schematic

    drawn = deliver.draw(folder, NAME, folder)
    for key, path in drawn.items():
        if key.startswith("board"):
            print(f"picture: {shutil.copyfile(path, out / f'{key}.svg')}")
    try:
        made = draw_schematic.make(folder, folder / "sheets", blocks, called=called)
        shots, notes = draw_schematic.previews(made, out)
        if made["problems"]:
            raise ValueError("; ".join(made["problems"][:3]))
        print(f"schematic: {shutil.copyfile(made['pdf'], out / 'schematic.pdf')}, {len(made['sheets'])} A4 sheets, the first the block diagram")
        for line in [f"picture: {path}" for path in shots] + made["supplies"] + [f"note: {note}" for note in made["notes"] + notes]:
            print(line)
        if blocks is None:
            print(f"blocks: guessed; name them in {shutil.copyfile(folder / 'sheets' / draw_schematic.BLOCKS, out / 'blocks.json')} and run this again")
        else:
            print(f"blocks: as in {blocks}")
    except Exception as e:  # noqa: BLE001 - the drawing is no part of the verdict
        print(f"the schematic is not on A4 sheets: {e if isinstance(e, (ValueError, draw_schematic.NotHere)) else f'{type(e).__name__}: {e}'}")
        if "schematic" in drawn:
            print(f"picture: {shutil.copyfile(drawn['schematic'], out / 'schematic.svg')}")
            problem = circuit_png(deliver, drawn["schematic"], folder / f"{NAME}.kicad_sch", out / "schematic.png")
            print(f"no PNG of the schematic: {problem}" if problem else f"picture: {out / 'schematic.png'}")
    for side in ("top", "bottom") if (folder / f"{NAME}.kicad_pcb").exists() else ():
        try:
            print(f"picture: {kicad.render(folder / f'{NAME}.kicad_pcb', out / f'board_{side}.png', side)}")
        except Exception as e:  # noqa: BLE001 - one view less
            print(f"no view of the {side} side: {e}")


def circuit_png(deliver, sheet: Path, schematic: Path, png: Path) -> str:
    """The circuit on ``sheet`` (KiCad's SVG of it) without the empty paper, drawn by the browser that prints deliver.py's reports; why not, or an empty text."""
    browser, box = deliver.find_browser(), deliver.circuit_box(schematic)
    if browser is None or box is None:
        return "no Chromium-family browser found (set AI_EDA_BROWSER)" if browser is None else "nothing is drawn on the sheet"
    width, height = (round(5 * mm) for mm in box[2:])  # 10 pixels per mm at twice the scale: the sheet's 1.27 mm text stays readable
    page = sheet.with_suffix(".html")
    page.write_text(f'<body style="margin:0"><div style="width:{width}px">{deliver.crop_svg(deliver.inline_svg(sheet) or "", box)}</div>', encoding="utf-8")
    png.unlink(missing_ok=True)
    code, said = deliver.run([browser, *deliver.PRINT_FLAGS, f"--user-data-dir={sheet.parent / 'browser'}", "--hide-scrollbars", "--force-device-scale-factor=2",
                              f"--window-size={max(width, 500)},{max(height, 400)}", f"--screenshot={png.resolve()}", page.resolve().as_uri()], 180.0)
    return "" if png.is_file() else f"the browser wrote none (exit {code})"


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # a character the console's code page lacks is printed escaped, not a stop; a line is out when it is known
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="backslashreplace", line_buffering=True)
            except (ValueError, OSError):
                pass
    given = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0], epilog="Exit codes: 0 passed, 1 not passed, 2 usage error or refused file, 3 not possible here.")
    parser.add_argument("design", metavar="FILE.json", help="the design file, as for ai-eda run --design")
    parser.add_argument("--answer", action="append", default=[], metavar="KEY=VALUE", help="an answer the project's run gets; no confirm_* or accept_*")
    parser.add_argument("--pictures", metavar="DIR", help="draw the schematic and the board into DIR")
    parser.add_argument("--blocks", metavar="FILE.json", help="how the drawn schematic is divided into blocks; goes with --pictures")
    parser.add_argument("--python", metavar="PATH", help="the Python that has ai-eda")
    args = parser.parse_args(given)
    answers = {}
    for item in args.answer:
        key, separator, value = item.partition("=")
        if not separator or not key.strip():
            parser.error(f"--answer {item!r} is not KEY=VALUE")
        if key.strip().startswith(("confirm_", "accept_")):
            parser.error(f"--answer {key.strip()}: only the user confirms, and only in the project; the pre-check needs no confirmation")
        answers[key.strip()] = value
    if args.blocks and not args.pictures:
        parser.error("--blocks goes with --pictures: it divides the schematic that is drawn there")
    child = bool(os.environ.get(CHILD))
    if not child and (args.python or importlib.util.find_spec("ai_eda") is None):
        python = args.python or ai_eda_python(on_path("ai-eda"))
        if python is None:
            print("no pre-check: this Python has no ai-eda, and no `ai-eda` on PATH leads to the one that has; name that one with --python "
                  "(<repo>/.venv/bin/python, on Windows <repo>\\.venv\\Scripts\\python.exe)", file=sys.stderr)
            return 3
        try:
            done = subprocess.run([python, str(Path(__file__).resolve()), *given], env={**os.environ, CHILD: "1", "PYTHONUTF8": "1"})
        except OSError as e:
            print(f"no pre-check: {python} does not start ({e})", file=sys.stderr)
            return 3
        if done.returncode in (0, 1, 2, 3):
            return done.returncode
        print(f"no pre-check: {python} ended with code {done.returncode}", file=sys.stderr)
        return 3
    try:
        return precheck(args.design, answers, Path(args.pictures) if args.pictures else None, Path(args.blocks) if args.blocks else None)
    except Exception as e:  # noqa: BLE001 - whatever stopped it, there is no result; ai-eda's own message says why
        print(f"no pre-check: stopped by {type(e).__name__}: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
