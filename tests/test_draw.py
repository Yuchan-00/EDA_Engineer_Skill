# Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE.
"""scripts/draw_schematic.py with sheet_layout.py and block_diagram.py on small made-up projects. The connections are read back from the
files it writes by a netlister of this test's own, which also stands in for kicad-cli; the last class asks KiCad itself, where it is installed."""

from __future__ import annotations

import contextlib
import html
import importlib.util
import io
import json
import multiprocessing
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / ".agents" / "skills" / "eda-engineer" / "scripts" / "draw_schematic.py"
SPEC = importlib.util.spec_from_file_location("draw_schematic", SCRIPT)
draw = importlib.util.module_from_spec(SPEC)
sys.modules["draw_schematic"] = draw  # its dataclasses look their module up there
SPEC.loader.exec_module(draw)
lay, dia, deliver = draw.lay, draw.dia, draw.deliver

# ------------------------------------------------------------------------------------------------ made-up symbols and projects

PASSIVE = "passive"
#: library:name -> (pins as (number, type, x, y, angle), what is drawn); as in KiCad's libraries: mm, y upwards, the angle leads into the body
SYMBOLS = {
    "Device:R": ([("1", PASSIVE, 0, 3.81, 270), ("2", PASSIVE, 0, -3.81, 90)], "(rectangle (start -1.016 -2.54) (end 1.016 2.54) STYLE)"),
    "Device:C": ([("1", PASSIVE, 0, 3.81, 270), ("2", PASSIVE, 0, -3.81, 90)], "(polyline (pts (xy -2.032 -0.762) (xy 2.032 -0.762)) STYLE) (polyline (pts (xy -2.032 0.762) (xy 2.032 0.762)) STYLE)"),
    "Device:LED": ([("1", PASSIVE, -3.81, 0, 0), ("2", PASSIVE, 3.81, 0, 180)], "(polyline (pts (xy -1.27 -1.27) (xy -1.27 1.27) (xy 1.27 0)) STYLE)"),
    "Device:D_Schottky": ([("1", PASSIVE, -3.81, 0, 0, "K"), ("2", PASSIVE, 3.81, 0, 180, "A")], "(polyline (pts (xy -1.27 -1.27) (xy -1.27 1.27) (xy 1.27 0)) STYLE)"),
    "Relay:SPST": ([("5", PASSIVE, -5.08, 7.62, 270), ("2", PASSIVE, -5.08, -7.62, 90), ("3", PASSIVE, 5.08, 7.62, 270), ("1", PASSIVE, 5.08, -7.62, 90)], "(rectangle (start -7.62 5.08) (end 7.62 -5.08) STYLE)"),
    "Device:Battery_Cell": ([("1", PASSIVE, 0, 5.08, 270, "+"), ("2", PASSIVE, 0, -2.54, 90, "-")], "(rectangle (start -2.286 1.778) (end 2.286 1.524) STYLE)"),
    "Relay:SPDT": ([("A1", PASSIVE, -5.08, 7.62, 270), ("A2", PASSIVE, -5.08, -7.62, 90), ("11", PASSIVE, 5.08, 7.62, 270), ("12", PASSIVE, 2.54, -7.62, 90), ("14", PASSIVE, 7.62, -7.62, 90)],
                   "(rectangle (start -7.62 5.08) (end 10.16 -5.08) STYLE)"),
    "Relay:G5V-1": ([("1", PASSIVE, 2.54, 7.62, 270), ("2", PASSIVE, -5.08, 7.62, 270), ("5", PASSIVE, 5.08, -7.62, 90), ("6", PASSIVE, 5.08, -7.62, 90), ("9", PASSIVE, -5.08, -7.62, 90),
                     ("10", PASSIVE, 7.62, 7.62, 270)], "(rectangle (start -7.62 5.08) (end 10.16 -5.08) STYLE)"),
    "Switch:SW_SPDT": ([("1", PASSIVE, 5.08, 2.54, 180), ("2", PASSIVE, -5.08, 0, 0), ("3", PASSIVE, 5.08, -2.54, 180)], "(rectangle (start -2.54 3.81) (end 2.54 -3.81) STYLE)"),
    "Switch:SW_Slide_DPDT": ([("1", PASSIVE, -5.08, 5.08, 0, "A"), ("2", PASSIVE, -5.08, 0, 0, "B"), ("3", PASSIVE, -5.08, -5.08, 0, "C"), ("4", PASSIVE, 5.08, -5.08, 180, "A"),
                              ("5", PASSIVE, 5.08, 0, 180, "B"), ("6", PASSIVE, 5.08, 5.08, 180, "C")], "(rectangle (start -2.54 6.35) (end 2.54 -6.35) STYLE)"),
    "Diode:BAT54C": ([("1", PASSIVE, -7.62, 0, 0, ""), ("2", PASSIVE, 7.62, 0, 180, ""), ("3", PASSIVE, 0, -5.08, 90, "")], "(rectangle (start -5.08 1.27) (end 5.08 -2.54) STYLE)"),
    "Device:D_Bridge_+-AA": ([("1", PASSIVE, 7.62, 0, 180, "+"), ("2", PASSIVE, -7.62, 0, 0, "-"), ("3", PASSIVE, 0, 7.62, 270, ""), ("4", PASSIVE, 0, -7.62, 90, "")],
                             "(rectangle (start -5.08 5.08) (end 5.08 -5.08) STYLE)"),
    "Device:Transformer_1P_1S": ([("1", PASSIVE, -10.16, 5.08, 0, "AA"), ("2", PASSIVE, -10.16, -5.08, 0, "AB"), ("3", PASSIVE, 10.16, -5.08, 180, "SA"), ("4", PASSIVE, 10.16, 5.08, 180, "SB")],
                                 "(rectangle (start -7.62 7.62) (end 7.62 -7.62) STYLE)"),
    "Transistor_FET:Q_NMOS": ([("1", "input", -5.08, 0, 0), ("2", PASSIVE, 2.54, 5.08, 270), ("3", PASSIVE, 2.54, -5.08, 90)], "(circle (center 1.651 0) (radius 2.794) STYLE)"),
    "Regulator_Linear:REG": ([("1", "power_in", -7.62, 0, 0), ("2", "power_in", 0, -7.62, 90), ("3", "power_out", 7.62, 0, 180)], "(rectangle (start -5.08 -5.08) (end 5.08 1.905) STYLE)"),
    "Amplifier_Operational:OPAMP": ([("1", "input", -7.62, 2.54, 0), ("2", "input", -7.62, -2.54, 0), ("3", "output", 7.62, 0, 180), ("4", "power_in", -2.54, -7.62, 90),
                                     ("5", "power_in", -2.54, 7.62, 270)], "(polyline (pts (xy 5.08 0) (xy -5.08 5.08) (xy -5.08 -5.08) (xy 5.08 0)) STYLE)"),
    "Logic:GATE": ([("1", "input", -7.62, 0, 0), ("2", "input", 2.54, 7.62, 270), ("3", "output", 7.62, 0, 180), ("4", "power_in", -2.54, 7.62, 270), ("5", "power_in", -2.54, -7.62, 90)],
                   "(rectangle (start -5.08 5.08) (end 5.08 -5.08) STYLE)"),
    "MCU_Module:NANO": ([("30", "power_in", -7.62, 2.54, 0, "VIN"), ("27", "power_out", -7.62, 0, 0, "+5V"), ("17", "power_out", 7.62, 2.54, 180, "3V3"), ("4", "power_in", 0, -7.62, 90, "GND"), ("5", "bidirectional", 7.62, 0, 180, "D2")],
                        "(rectangle (start -5.08 5.08) (end 5.08 -5.08) STYLE)"),
    "MCU_Module:FEATHER": ([("1", "power_in", -7.62, 2.54, 0, "USB"), ("2", "power_in", -7.62, 0, 0, "3V3"), ("3", "power_in", 0, -7.62, 90, "GND"), ("4", "bidirectional", 7.62, 0, 180, "D2")], "(rectangle (start -5.08 5.08) (end 5.08 -5.08) STYLE)"),
    "Interface_USB:BRIDGE": ([("1", "power_in", -2.54, 7.62, 270, "VCC"), ("2", "power_out", 2.54, 7.62, 270, "V3"), ("3", "power_in", 0, -7.62, 90, "GND"), ("4", "bidirectional", -7.62, 0, 0, "UD+"), ("5", "output", 7.62, 0, 180, "TXD")],
                             "(rectangle (start -5.08 5.08) (end 5.08 -5.08) STYLE)"),
    "Connector:USB_B": ([("1", "power_out", 7.62, 2.54, 180, "VBUS"), ("2", "bidirectional", 7.62, 0, 180, "D+"), ("3", "power_out", 0, -7.62, 90, "GND")], "(rectangle (start -5.08 5.08) (end 5.08 -5.08) STYLE)"),
    "Power_Management:SMART": ([("1", "power_in", 0, 7.62, 270, "Vbb"), ("2", "power_out", 7.62, 0, 180, "OUT"), ("3", "input", -7.62, 0, 0, "IN")], "(rectangle (start -5.08 5.08) (end 5.08 -5.08) STYLE)"),
    **{f"Connector_Generic:Conn_01x{n:02d}": ([(str(i + 1), PASSIVE, -5.08, -2.54 * i, 0) for i in range(n)], f"(rectangle (start -1.27 1.27) (end 1.27 {1.27 - 2.54 * n:.2f}) STYLE)") for n in (1, 2, 3, 5)},
    "Connector_Generic:Conn_02x03_Top_Bottom": ([(str(i + 1), PASSIVE, (-5.08, 7.62)[i // 3], 2.54 - 2.54 * (i % 3), 180 * (i // 3)) for i in range(6)], "(rectangle (start -1.27 3.81) (end 3.81 -3.81) STYLE)"),
}
STYLE = "(stroke (width 0.254) (type default)) (fill (type none))"
FONT = "(effects (font (size 1.27 1.27)))"
POWER = {"VCC": ("(at 0 0 90)", "(polyline (pts (xy 0 0) (xy 0 2.54)) STYLE)", "power_in"), "GND": ("(at 0 0 270)", "(polyline (pts (xy 0 0) (xy 0 -1.27)) STYLE)", "power_in"),
         "GNDA": ("(at 0 0 270)", "(polyline (pts (xy 0 0) (xy 0 -1.27)) STYLE)", "power_in"), "PWR_FLAG": ("(at 0 0 90)", "(polyline (pts (xy 0 0) (xy 0 1.27)) STYLE)", "power_out")}

AMPLIFIER = {  # ref: (symbol, value, nets of its pins)
    "J1": ("Connector_Generic:Conn_01x02", "12 V", ["VIN", "GND"]), "U1": ("Regulator_Linear:REG", "REG 5 V", ["VIN", "GND", "+5V"]),
    "C1": ("Device:C", "10u", ["VIN", "GND"]), "C2": ("Device:C", "10u", ["+5V", "GND"]),
    "J2": ("Connector_Generic:Conn_01x02", "MIC", ["MIC", "GND"]), "C3": ("Device:C", "100n", ["MIC", "BIAS"]),
    "R1": ("Device:R", "100k", ["+5V", "BIAS"]), "R2": ("Device:R", "100k", ["BIAS", "GND"]),
    "U2": ("Amplifier_Operational:OPAMP", "OPAMP", ["BIAS", "FB", "OUT", "GND", "+5V"]), "R3": ("Device:R", "47k", ["OUT", "FB"]), "R4": ("Device:R", "1k", ["FB", "GND"]),
    "J3": ("Connector_Generic:Conn_01x02", "OUT", ["OUT", "GND"]),
}
AMPLIFIER_BLOCKS = {
    "format": draw.FORMAT, "title": "마이크 앰프", "text": "마이크 신호를 48배로 키움", "facts": [["입력", "12 V"], ["이득", "48배"]],
    "blocks": [{"id": "supply", "title": "전원", "text": "12 V를 5 V로", "in": ["12 V 어댑터 (J1)"], "parts": ["J1", "C1", "U1", "C2"]},
               {"id": "amp", "title": "증폭기", "text": "비반전 증폭", "in": ["마이크 (J2)"], "out": ["출력 (J3)"], "parts": ["J2", "C3", "R1", "R2", "U2", "R3", "R4", "J3"], "note": "이득은 R3로 바꿉니다."}],
}
STEREO = {"J1": ("Connector_Generic:Conn_01x02", "12 V", ["VIN", "GND"]), "U1": ("Regulator_Linear:REG", "REG 5 V", ["VIN", "GND", "+5V"]),
          "C1": ("Device:C", "10u", ["VIN", "GND"]), "C2": ("Device:C", "10u", ["+5V", "GND"]), "R1": ("Device:R", "100k", ["+5V", "BIAS"]),
          "R2": ("Device:R", "100k", ["BIAS", "GND"]), "C3": ("Device:C", "10u", ["BIAS", "GND"]), "J2": ("Connector_Generic:Conn_01x03", "PHONE", ["IN_L", "IN_R", "GND"]),
          "C4": ("Device:C", "1u", ["IN_L", "A_L"]), "R3": ("Device:R", "10k", ["A_L", "FB_L"]), "U2": ("Amplifier_Operational:OPAMP", "OPAMP", ["BIAS", "FB_L", "AMP_L", "GND", "+5V"]),
          "R4": ("Device:R", "20k", ["FB_L", "AMP_L"]), "C5": ("Device:C", "470u", ["AMP_L", "HP_L"]), "R5": ("Device:R", "1k", ["HP_L", "GND"]),
          "C6": ("Device:C", "1u", ["IN_R", "A_R"]), "R6": ("Device:R", "10k", ["A_R", "FB_R"]), "U3": ("Amplifier_Operational:OPAMP", "OPAMP", ["BIAS", "FB_R", "AMP_R", "GND", "+5V"]),
          "R7": ("Device:R", "20k", ["FB_R", "AMP_R"]), "C7": ("Device:C", "470u", ["AMP_R", "HP_R"]), "R8": ("Device:R", "1k", ["HP_R", "GND"]),
          "J3": ("Connector_Generic:Conn_01x03", "HEADPHONES", ["HP_L", "HP_R", "GND"])}
STEREO_BLOCKS = {"format": draw.FORMAT, "title": "Headphone amplifier", "blocks": [
    {"id": "supply", "title": "Supply", "text": "5 V and its half", "in": ["12 V adapter (J1)"], "parts": ["J1", "C1", "U1", "C2", "R1", "R2", "C3"]},
    {"id": "input", "title": "Input", "in": ["Phone (J2)"], "parts": ["J2"], "note": "Line level"},
    {"id": "left", "title": "Left amplifier", "parts": ["C4", "R3", "U2", "R4", "C5", "R5"]},
    {"id": "right", "title": "Right amplifier", "parts": ["C6", "R6", "U3", "R7", "C7", "R8"]},
    {"id": "output", "title": "Output", "out": ["Headphones (J3)"], "parts": ["J3"]}]}
VOLUME = {"J1": ("Connector_Generic:Conn_01x03", "PHONE", ["IN_L", "IN_R", "GND"]), "RV1": ("Connector_Generic:Conn_02x03_Top_Bottom", "10k", ["GND", "VOL_L", "IN_L", "GND", "VOL_R", "IN_R"]),
          "R1": ("Device:R", "1k", ["VOL_L", "OUT_L"]), "C1": ("Device:C", "1n", ["OUT_L", "GND"]), "R2": ("Device:R", "1k", ["VOL_R", "OUT_R"]), "C2": ("Device:C", "1n", ["OUT_R", "GND"]),
          "J2": ("Connector_Generic:Conn_01x03", "AMP", ["OUT_L", "OUT_R", "GND"])}
DOUBLE = {"RV1": "Potentiometer_THT:Potentiometer_Alps_RK09L_Double_Vertical"}
LAMP = {"J1": ("Connector_Generic:Conn_01x02", "5 V", ["+5V", "GND"]), "J2": ("Connector_Generic:Conn_01x02", "PWM", ["PWM", "GND"]),
        "R1": ("Device:R", "220", ["PWM", "GATE"]), "R2": ("Device:R", "10k", ["GATE", "GND"]), "Q1": ("Transistor_FET:Q_NMOS", "FET", ["GATE", "LOW", "GND"]),
        **{f"R{n + 2}": ("Device:R", "150", ["+5V", f"A{n}"]) for n in range(1, 10)}, **{f"D{n}": ("Device:LED", "RED", ["LOW", f"A{n}"]) for n in range(1, 10)}}


def symbol_text(name: str) -> str:
    """A library symbol, called as in a schematic file: with its library."""
    pins, look = SYMBOLS[name]
    own = name.split(":")[1]
    drawn = " ".join(f'(pin {kind} line (at {x} {y} {angle}) (length 2.54) (name "{(*called, f"P{number}")[0]}" {FONT}) (number "{number}" {FONT}))' for number, kind, x, y, angle, *called in pins)
    return (f'(symbol "{name}" (exclude_from_sim no) (in_bom yes) (on_board yes) (property "Reference" "X" (at 0 0 0) {FONT}) (property "Value" "{own}" (at 0 0 0) {FONT}) '
            f'(symbol "{own}_0_1" {look.replace("STYLE", STYLE)}) (symbol "{own}_1_1" {drawn}) (embedded_fonts no))')


def power_library() -> str:
    parts = []
    for name, (at, look, kind) in POWER.items():
        parts.append(f'\t(symbol "{name}" (power global) (pin_numbers (hide yes)) (pin_names (offset 0) (hide yes)) (exclude_from_sim no) (in_bom yes) (on_board yes) '
                     f'(property "Reference" "{"#FLG" if name == "PWR_FLAG" else "#PWR"}" (at 0 -6.35 0) (hide yes) {FONT}) (property "Value" "{name}" (at 0 3.8 0) {FONT}) '
                     f'(symbol "{name}_0_1" {look.replace("STYLE", STYLE)}) (symbol "{name}_1_1" (pin {kind} line {at} (length 0) (name "" {FONT}) (number "1" {FONT}))) (embedded_fonts no))')
    return '(kicad_symbol_lib (version 20251024) (generator "test") (generator_version "10.0")\n' + "\n".join(parts) + "\n)\n"


def device_library() -> str:
    """The dual potentiometer of KiCad's library: one symbol of two units."""
    units = []
    for unit, numbers in enumerate((("1", "2", "3"), ("4", "5", "6")), 1):
        ends = zip(numbers, ((0, -3.81, 90), (3.81, 0, 180), (0, 3.81, 270)))
        units.append(f'(symbol "R_Potentiometer_Dual_Separate_{unit}_1" (rectangle (start -1.016 -2.54) (end 1.016 2.54) {STYLE}) '
                     + " ".join(f'(pin passive line (at {x} {y} {angle}) (length 1.27) (name "{n}" {FONT}) (number "{n}" {FONT}))' for n, (x, y, angle) in ends) + ")")
    return ('(kicad_symbol_lib (version 20251024) (generator "test") (generator_version "10.0")\n\t(symbol "R_Potentiometer_Dual_Separate" (exclude_from_sim no) (in_bom yes) (on_board yes) '
            f'(property "Reference" "RV" (at 0 0 0) {FONT}) (property "Value" "R_Potentiometer_Dual_Separate" (at 0 0 0) {FONT}) ' + " ".join(units) + " (embedded_fonts no))\n)\n")


def kind_of(net: str) -> str:
    return "ground" if net.startswith("GND") else "power" if net == "VIN" or net[0] in "+-" else "signal"


def make_project(folder: Path, parts: dict, name: str = "demo", library: Path | None = None, feet: dict | None = None) -> Path:
    """What draw_schematic.py reads of an ai-eda project: ir.json, a schematic of one sheet with a global label at every pin, and a board.
    ``library``: the folder of KiCad's symbols, else a made-up one; ``feet``: the footprints that matter."""
    project = folder / name
    project.mkdir()
    if library is None:
        library = folder / "symbols"
        library.mkdir(exist_ok=True)
        (library / "power.kicad_sym").write_text(power_library(), encoding="utf-8")
        (library / "Device.kicad_sym").write_text(device_library(), encoding="utf-8")
    root, items, nets, footprints = "11111111-0000-4000-8000-000000000000", [], {}, []
    for i, (ref, (symbol, value, ends)) in enumerate(parts.items()):
        x, y, uid = 50.8 + i % 6 * 50.8, 50.8 + i // 6 * 50.8, f"22222222-0000-4000-8000-{i:012d}"
        items.append(f'(symbol (lib_id "{symbol}") (at {x} {y} 0) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no) (uuid "{uid}") '
                     f'(property "Reference" "{ref}" (at {x} {y} 0) {FONT}) (property "Value" "{value}" (at {x} {y} 0) {FONT}) '
                     f'(property "Footprint" "{(feet or {}).get(ref, f"Test:{ref}")}" (at {x} {y} 0) (hide yes) {FONT}) (property "Description" "what \\"{ref}\\" is for" (at {x} {y} 0) (hide yes) {FONT}) '
                     + " ".join(f'(pin "{n}" (uuid "{uid[:-1]}{n}"))' for n, *_ in SYMBOLS[symbol][0]) + f' (instances (project "{name}" (path "/{root}" (reference "{ref}") (unit 1)))))')
        for (number, _, px, py, *_), net in zip(SYMBOLS[symbol][0], ends):
            items.append(f'(global_label "{net}" (shape input) (at {x + px:.4f} {y - py:.4f} 0) {FONT} (uuid "33333333-0000-4000-8000-{len(items):012d}"))')
            nets.setdefault(net, []).append({"component_ref": ref, "pin_number": number})
        footprints.append(f'\t(footprint "Test:{ref}" (layer "F.Cu") (uuid "{uid}") (at {5 * i} 5) (property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS")) (path "/{uid}") '
                          f'(sheetname "/") (sheetfile "{name}.kicad_sch") (pad "1" thru_hole circle (at 0 0) (size 1 1) (drill 0.5) (layers "*.Cu") (net "{ends[0]}")))')
    symbols = "\n".join(symbol_text(s) for s in dict.fromkeys(p[0] for p in parts.values()))
    (project / f"{name}.kicad_sch").write_text(
        f'(kicad_sch (version 20260101) (generator "eeschema") (generator_version "10.0") (uuid "{root}") (paper "A3")\n(lib_symbols\n{symbols}\n)\n' + "\n".join(items)
        + '\n(sheet_instances (path "/" (page "1")))\n(embedded_fonts no)\n)\n', encoding="utf-8")
    (project / f"{name}.kicad_pro").write_text(json.dumps({"meta": {"filename": f"{name}.kicad_pro", "version": 3}, "net_settings": {"classes": [{"name": "Default"}]}}), encoding="utf-8")
    (project / f"{name}.kicad_pcb").write_text('(kicad_pcb (version 20260206) (generator "pcbnew")\n' + "\n".join(footprints) + '\n\t(segment (net "BIAS") (width 0.4))\n)\n', encoding="utf-8")
    ir = {"project": {"id": name, "name": name, "created_at": "2026-12-01T10:00:00Z"}, "topology": {"pin_associations": []},
          "components": [{"ref": ref, "symbol": {"library_path": str(library / "Device.kicad_sym")}} for ref in parts],
          "nets": [{"name": net, "kind": kind_of(net), "pins": pins} for net, pins in nets.items()],
          "simulation": {"expectations": [{"vector": "v(OUT)"}]}}
    (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
    return project


# ------------------------------------------------------------------------------------------------ a netlister, to read the drawings back

#: KiCad's turns of a symbol, from its own source: x' = a x + b y, y' = c x + d y, y downwards on the sheet
TURNS = {0: (1, 0, 0, -1), 90: (0, -1, -1, 0), 180: (-1, 0, 0, 1), 270: (0, 1, 1, 0)}


def key(x: float, y: float) -> tuple:
    return round(float(x) * 1000), round(float(y) * 1000)


def on(p: tuple, wire: tuple) -> bool:
    (ax, ay), (bx, by) = wire
    return (min(ax, bx) <= p[0] <= max(ax, bx)) and (min(ay, by) <= p[1] <= max(ay, by))


class Netlist:
    """The connections of a schematic with its sheets, by KiCad's rules: what ends on one point is joined, a point inside a wire only by
    a junction or a label. ``loose``: the pins and wire ends that touch a wire without being joined to it, which no drawing should have.
    ``flags``: ``(net, x and y in mm)`` of every PWR_FLAG."""

    def __init__(self, main: Path) -> None:
        self.up: dict = {}
        self.pins: dict = {}
        self.parts: dict = {}
        self.names: dict = {}
        self.loose: list = []
        self.flags: list = []
        self.sheets = [main.name]
        self.read(main, "/")
        groups: dict = {}
        for pin, node in self.pins.items():
            groups.setdefault(self.top(node), set()).add(pin)
        named = {self.top(node): name for name, node in sorted(self.names.items())}
        self.nets = {named.get(top) or "Net-({}-Pad{})".format(*min(pins)): frozenset(pins) for top, pins in groups.items()}
        self.flags = [(named.get(self.top(node), ""), node[1][0] / 1000, node[1][1] / 1000) for node in self.flags]

    def top(self, a: object) -> object:
        while self.up.setdefault(a, a) != a:
            a = self.up[a]
        return a

    def join(self, a: object, b: object) -> None:
        self.up[self.top(a)] = self.top(b)

    def read(self, path: Path, sheet: str) -> None:
        tree = draw.parse(path.read_text(encoding="utf-8"))
        shapes = {}
        for symbol in draw.kids(draw.kid(tree, "lib_symbols"), "symbol"):
            shapes[str(symbol[1])] = [(int(str(unit[1]).rsplit("_", 2)[1]), draw.word(pin, "number"), *(float(v) for v in draw.kid(pin, "at")[1:3]))
                                      for unit in draw.kids(symbol, "symbol") for pin in draw.kids(unit, "pin")]
        wires = [tuple(key(*p[1:]) for p in draw.kids(draw.kid(w, "pts"), "xy")) for w in draw.kids(tree, "wire")]
        joints = {key(*draw.kid(j, "at")[1:3]) for j in draw.kids(tree, "junction")}
        points = {p for w in wires for p in w}
        for a, b in wires:
            assert a[0] == b[0] or a[1] == b[1], (path.name, a, b)
            self.join((sheet, a), (sheet, b))
        for symbol in draw.kids(tree, "symbol"):
            x, y, turn = (float(v) for v in draw.kid(symbol, "at")[1:4])
            mirror, (a, b, c, d) = draw.word(symbol, "mirror"), TURNS[int(turn)]
            values = {str(p[1]): str(p[2]) for p in draw.kids(symbol, "property")}
            for unit, number, px, py in shapes[draw.word(symbol, "lib_id")]:
                if unit not in (0, int(draw.word(symbol, "unit"))):
                    continue
                sx, sy = a * px + b * py, c * px + d * py
                p = key(x + (-sx if mirror == "y" else sx), y + (-sy if mirror == "x" else sy))
                points.add(p)
                if values["Reference"].startswith("#PWR"):
                    self.name(values["Value"], (sheet, p))
                elif values["Reference"].startswith("#FLG"):
                    self.flags.append((sheet, p))
                elif values["Reference"][0] != "#":
                    self.pins[(values["Reference"], number)] = sheet, p
                    self.parts[values["Reference"]] = values
                self.top((sheet, p))
        for kind in ("global_label", "label"):
            for label in draw.kids(tree, kind):
                p = key(*draw.kid(label, "at")[1:3])
                joints.add(p)
                self.name(str(label[1]) if kind == "global_label" else f"{sheet}{label[1]}", (sheet, p))
        for p in joints:
            for wire in wires:
                if on(p, wire):
                    self.join((sheet, p), (sheet, wire[0]))
        self.loose += [(path.name, p) for p in points - joints for wire in wires if p not in wire and on(p, wire)]
        for child in draw.kids(tree, "sheet"):
            values = {str(p[1]): str(p[2]) for p in draw.kids(child, "property")}
            self.sheets.append(values["Sheetfile"])
            self.read(path.with_name(values["Sheetfile"]), f"{sheet}{values['Sheetname']}/")

    def name(self, name: str, node: tuple) -> None:
        if name in self.names:
            self.join(self.names[name], node)
        self.names[name] = node


class Kicad:
    """Stands in for kicad-cli: netlists by the class above, rule checks that find what a test says, and empty pictures."""

    def __init__(self) -> None:
        self.found: dict = {}  # file name -> violations
        self.calls: list = []

    def __call__(self, cmd: list, timeout: float = 0) -> tuple:
        self.calls.append(cmd)
        target, source = Path(cmd[cmd.index("-o") + 1]) if "-o" in cmd else None, Path(cmd[-1])
        if "netlist" in cmd:
            read = Netlist(source)
            comps = "".join(f'(comp (ref {draw.quoted(ref)}) (value {draw.quoted(v["Value"])}) (footprint {draw.quoted(v["Footprint"])}) (fields '
                            + "".join(f"(field (name {draw.quoted(k)}) {draw.quoted(text)})" for k, text in v.items()) + "))" for ref, v in read.parts.items())
            nets = "".join(f"(net (name {draw.quoted(n)}) " + "".join(f"(node (ref {draw.quoted(r)}) (pin {draw.quoted(p)}))" for r, p in sorted(pins)) + ")" for n, pins in read.nets.items())
            target.write_text(f'(export (version "E") (components {comps}) (nets {nets}))', encoding="utf-8")
        elif "erc" in cmd or "drc" in cmd:
            violations = self.found.get((source.parent.name == "check", source.suffix), [])
            target.write_text(json.dumps({"violations": [{"type": v, "description": "made up", "items": [{"description": "R1"}]} for v in violations]}), encoding="utf-8")
        elif "pdf" in cmd:
            target.write_bytes(b"%PDF-1.5 made up")
        elif "svg" in cmd and "pcb" in cmd:
            target.write_text('<svg width="20mm" height="10mm" viewBox="0 0 20 10"></svg>', encoding="utf-8")
        elif "svg" in cmd:
            for sheet in Netlist(source).sheets:
                stem = source.stem if sheet == source.name else f"{source.stem}-{Path(sheet).stem}"
                (target / f"{stem}.svg").write_text('<svg width="297mm" height="210mm" viewBox="0 0 297 210"></svg>', encoding="utf-8")
            source.with_suffix(".kicad_prl").write_text("{}", encoding="utf-8")
        else:
            return 1, "not known here"
        return 0, ""


class DrawTest(unittest.TestCase):
    """The searches are cut short and run in this process: these tests are about what holds for every drawing, not about its looks."""

    STEPS = 300, 150

    def setUp(self) -> None:
        self.kicad = Kicad()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name).resolve()
        for patch in (mock.patch.object(deliver, "run", self.kicad), mock.patch.object(deliver, "find_kicad_cli", lambda: sys.executable), mock.patch.object(deliver, "find_browser", lambda: None),
                      mock.patch.object(draw.os, "cpu_count", lambda: 1), mock.patch.object(lay, "TRIES", (1, 1, 1)), mock.patch.object(lay, "STEPS", self.STEPS),
                      mock.patch.dict(draw.os.environ, {"EDA_DRAWING_FONT": "Some Font"})):
            patch.start()
            self.addCleanup(patch.stop)

    def blocks(self, data: dict, **changes: object) -> Path:
        path = self.tmp / "my_blocks.json"
        path.write_text(json.dumps({**data, **changes}, ensure_ascii=False), encoding="utf-8")
        return path

    def run_main(self, *args: object) -> tuple:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = draw.main([str(a) for a in args])
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def places(self, path: Path) -> list:
        """Every point of a sheet that something is drawn at, in mm; not those of the symbols in its library."""
        tree, found = draw.parse(path.read_text(encoding="utf-8")), []

        def walk(node: list) -> None:
            if node[0] in ("at", "xy", "start", "end"):
                found.append((float(node[1]), float(node[2])))
            for child in node:
                if isinstance(child, list) and child and child[0] != "lib_symbols":
                    walk(child)

        walk(tree)
        return found

    def assertSameCircuit(self, project: Path, main: Path) -> Netlist:
        old, new = Netlist(project / "demo.kicad_sch"), Netlist(main)
        self.assertEqual(set(new.nets.values()), set(old.nets.values()))
        self.assertEqual(new.loose, [])
        self.assertEqual({ref: v["Value"] for ref, v in new.parts.items()}, {ref: v["Value"] for ref, v in old.parts.items()})
        return new


class Sheets(DrawTest):
    def test_the_drawn_sheets_hold_the_circuit_and_nothing_leaves_the_a4_sheet(self) -> None:
        project = make_project(self.tmp, AMPLIFIER)
        for pages, stems in (("", ["circuit"]), ("one", ["circuit"]), ("each", ["supply", "amp"])):
            with self.subTest(pages=pages):
                made = draw.make(project, self.tmp / "out", self.blocks(AMPLIFIER_BLOCKS, pages=pages))
                self.assertEqual((made["problems"], made["notes"], made["kept"]), ([], [], ""))
                self.assertEqual([name for name, _ in made["sheets"]], ["demo", *stems])
                read = self.assertSameCircuit(project, made["main"])
                self.assertEqual(read.sheets, ["demo.kicad_sch", *(f"{s}.kicad_sch" for s in stems)])
                self.assertEqual({name for name in read.nets if not name.startswith("Net-(")} & {"GND", "+5V"}, {"GND", "+5V"})  # supplies keep their plain names
                for path in [p for p in made["files"] if p.suffix == ".kicad_sch"]:
                    self.assertIn('(paper "A4")', path.read_text(encoding="utf-8"))
                    for x, y in self.places(path):
                        self.assertTrue(10 < x < 287 and 10 < y < 200, (path.name, x, y))
                        if path != made["main"]:
                            self.assertFalse(x > 177 and y > 166, (path.name, x, y))  # the title block
                self.assertEqual(sorted(p.name for p in (self.tmp / "out").iterdir()),
                                 sorted(["blocks.json", "demo.kicad_pcb", "demo.kicad_pro", "demo.kicad_sch", "demo_schematic.pdf", *(f"{s}.kicad_sch" for s in stems)]))
                self.assertEqual([p.name for p in self.tmp.iterdir() if p.name.startswith(".")], [])  # the folder it was made in

    def test_small_blocks_that_follow_each_other_share_a_sheet(self) -> None:
        project = make_project(self.tmp, STEREO)
        rest, ids = "input-left-right-output", ["supply", "input", "left", "right", "output"]
        for pages, stems in (("", ["supply", rest]), ("each", ids), ([["supply", "input"], ["left", "right", "output"]], ["supply-input", "left-right-output"]),
                             ([["left", "right"], ["input", "output"], ["supply"]], ["left-right", "input-output", "supply"])):
            with self.subTest(pages=pages):
                made = draw.make(project, self.tmp / "out", self.blocks(STEREO_BLOCKS, pages=pages))
                self.assertEqual((made["problems"], [name for name, _ in made["sheets"]]), ([], ["demo", *stems]))
                read = self.assertSameCircuit(project, made["main"])
                self.assertEqual(sorted(read.sheets), sorted(["demo.kicad_sch", *(f"{stem}.kicad_sch" for stem in stems)]))
                text = made["main"].read_text(encoding="utf-8")
                tree = draw.parse(text)
                self.assertEqual((len(draw.kids(tree, "sheet")), len(draw.kids(tree, "rectangle"))), (len(stems), 5 - len(stems)))  # a box for every block
                number = {b: n + 2 for n, stem in enumerate(stems) for b in (stem.split("-") if stem not in ids else [stem])}
                self.assertEqual([text.count(f'(text "page {n}"') for n in range(2, 7)], [list(number.values()).count(n) for n in range(2, 7)])
                again = json.loads((self.tmp / "out" / "blocks.json").read_text(encoding="utf-8"))
                self.assertEqual(again.get("pages", ""), pages)
        design = draw.read_design(project)
        book = draw.Book(design, draw.read_plan(self.blocks(STEREO_BLOCKS), design), "en")
        self.assertEqual([(p.title, p.notes) for p in book.pages], [("Supply", []), ("Input · Left amplifier · Right amplifier · Output", ["Input: Line level"])])
        self.assertIn("Blocks: Input (J2) · Left amplifier (C4 C5 R3 R4 R5 U2) · ", book.pages[1].text)
        self.assertEqual({net for net, role in book.sheets[rest].roles.items() if role in ("port", "ports")}, {"BIAS"})  # the others run as wires

    def test_equal_blocks_share_a_sheet_with_all_of_their_kind_or_as_many_on_each(self) -> None:
        def shared(parts: dict, blocks: dict, small: int) -> list:
            design = draw.read_design(make_project(Path(tempfile.mkdtemp(dir=self.tmp)), parts))
            with mock.patch.object(draw, "SMALL", small):
                return ["-".join(b.id for b in group) for group in draw.together(design, draw.read_plan(self.blocks(blocks), design))]

        for small, sheets in ((14, ["supply", "input-left-right-output"]), (13, ["supply-input", "left-right-output"]), (12, ["supply-input", "left-right", "output"]), (11, ["supply-input", "left", "right", "output"])):
            with self.subTest(small=small):  # not the output with the right one, and the left one alone
                self.assertEqual(shared(STEREO, STEREO_BLOCKS, small), sheets)
        for count, small, sheets in ((3, 6, ["a1", "a2", "a3"]), (4, 6, ["a1-a2", "a3-a4"]), (4, 9, ["a1-a2", "a3-a4"]), (6, 9, ["a1-a2-a3", "a4-a5-a6"]), (3, 9, ["a1-a2-a3"])):
            with self.subTest(count=count, small=small):
                numbers = range(1, count + 1)
                lamps = {name: part for n in numbers for name, part in ((f"R{n}", ("Device:R", "1k", [f"IN{n}", f"G{n}"])), (f"Q{n}", ("Transistor_FET:Q_NMOS", "FET", [f"G{n}", f"LOW{n}", "GND"])),
                                                                       (f"J{n}", ("Connector_Generic:Conn_01x02", "LAMP", ["+5V", f"LOW{n}"])))}
                inputs = {f"J{n + 9}": ("Connector_Generic:Conn_01x02", "IN", [f"IN{n}", "GND"]) for n in numbers}
                blocks = [{"id": f"a{n}", "title": f"Lamp {n}", "parts": [f"R{n}", f"Q{n}", f"J{n}"]} for n in numbers] + [{"id": "in", "title": "Inputs", "parts": list(inputs)}]
                self.assertEqual(shared({**lamps, **inputs}, {"format": draw.FORMAT, "title": "Lamps", "blocks": blocks}, small)[:len(sheets)], sheets)

    def test_mounting_holes_are_named_apart_from_what_the_blocks_do(self) -> None:
        hole = ("Connector_Generic:Conn_01x01", "M3", ["GND"])
        parts = {"J1": ("Connector_Generic:Conn_01x02", "5 V", ["+5V", "GND"]), "H3": ("Device:R", "HEATER", ["+5V", "GND"]), "H1": hole, "H2": hole}  # H3 has two pins: a part
        design = draw.read_design(make_project(self.tmp, parts))
        blocks = [{"id": "supply", "title": "Supply", "in": ["Adapter (J1)"], "parts": ["J1"]}, {"id": "heat", "title": "Heater", "parts": ["H1", "H2", "H3"]}]
        book = draw.Book(design, draw.read_plan(self.blocks({"format": draw.FORMAT, "title": "Heater", "blocks": blocks}), design), "en")
        self.assertEqual([page.text for page in book.pages], ["Blocks: Supply (J1) · Heater (H3) · mounting holes (H1 H2)"])

    def test_blocks_that_do_not_fit_on_one_sheet_together_get_one_each(self) -> None:
        project = make_project(self.tmp, STEREO)
        real = lay.draw_sheets

        def crowded(jobs: list, run=map) -> list:
            if len(jobs) < 5:
                raise ValueError("no room on an A4 sheet")
            return real(jobs, run)

        def larger(jobs: list, run=map) -> list:
            drawings = real(jobs, run)
            if len(jobs) < 5:
                drawings[-1].size = 999, 999
            return drawings

        for way in (crowded, larger):
            with self.subTest(way.__name__), mock.patch.object(lay, "draw_sheets", way):
                made = draw.make(project, self.tmp / way.__name__, self.blocks(STEREO_BLOCKS))
                self.assertEqual((made["problems"], len(made["sheets"])), ([], 6))
                self.assertEqual(json.loads((self.tmp / way.__name__ / "blocks.json").read_text(encoding="utf-8"))["pages"], "each")  # the next time at once
        with mock.patch.object(lay, "draw_sheets", larger):  # but when the file asks for it, it is told
            made = draw.make(project, self.tmp / "asked", self.blocks(STEREO_BLOCKS, pages=[["supply"], ["input", "left", "right", "output"]]))
        self.assertEqual(made["problems"], ["input-left-right-output: 14 parts do not fit on an A4 sheet; divide the block"])

    def test_a_part_that_would_stand_on_a_sheet_twice_is_told(self) -> None:  # KiCad's netlist takes the two for one
        real = lay.draw_sheets

        def double(jobs: list, run=map) -> list:
            drawings = real(jobs, run)
            drawings[-1].shape.parts.append(next(part for part in drawings[-1].shape.parts if part[0] == "R5"))
            return drawings

        with mock.patch.object(lay, "draw_sheets", double):
            made = draw.make(make_project(self.tmp, STEREO), self.tmp / "out", self.blocks(STEREO_BLOCKS, pages=[["supply"], ["input", "left", "right", "output"]]))
        self.assertEqual(made["problems"], ["input-left-right-output: R5 is drawn 2 times"])

    def test_the_same_files_every_time_also_on_several_cores(self) -> None:
        project, blocks = make_project(self.tmp, AMPLIFIER), self.blocks(AMPLIFIER_BLOCKS, pages="each")
        first, pool = draw.make(project, self.tmp / "a", blocks), draw.ProcessPoolExecutor
        for way in multiprocessing.get_all_start_methods():  # a helper that starts anew, as on Windows, has nothing but what it is given
            helpers = mock.Mock(side_effect=lambda count, initializer: pool(count, initializer=initializer, mp_context=multiprocessing.get_context(way)))
            with self.subTest(way), mock.patch.object(draw.os, "cpu_count", lambda: 2), mock.patch.object(draw, "ProcessPoolExecutor", helpers):
                second = draw.make(project, self.tmp / way, blocks)
                self.assertTrue(helpers.called)
                self.assertEqual([p.name for p in first["files"]], [p.name for p in second["files"]])
                for one, two in zip(first["files"], second["files"]):
                    self.assertEqual(one.read_bytes(), two.read_bytes(), one.name)
        with mock.patch.object(draw, "ProcessPoolExecutor", side_effect=OSError("no processes here")), mock.patch.object(draw.os, "cpu_count", lambda: 2):
            third = draw.make(project, self.tmp / "c", blocks)
        self.assertEqual(first["main"].read_bytes(), third["main"].read_bytes())

    def test_a_dual_potentiometer_is_drawn_as_the_two_it_is(self) -> None:
        # ai-eda takes no symbol of two units: in the design it is a connector with six pins on the footprint of the potentiometer
        project = make_project(self.tmp, VOLUME, feet=DOUBLE)
        whole = [{"id": "input", "title": "Volume", "in": ["Phone (J1)"], "parts": ["J1", "RV1"]}, {"id": "filter", "title": "Filter", "out": ["Amplifier (J2)"], "parts": ["R1", "C1", "R2", "C2", "J2"]}]
        apart = [{"id": "jack", "title": "Input", "parts": ["J1"]}, {"id": "left", "title": "Left", "parts": ["RV1A", "R1", "C1"]},
                 {"id": "right", "title": "Right", "parts": ["RV1B", "R2", "C2"]}, {"id": "out", "title": "Output", "parts": ["J2"]}]
        design = draw.read_design(project)
        self.assertEqual({ref: [design.net_of[(ref, p.number)] for p in design.shapes[design.parts[ref].symbol].pins] for ref in ("RV1A", "RV1B")},
                         {"RV1A": ["GND", "VOL_L", "IN_L"], "RV1B": ["GND", "VOL_R", "IN_R"]})
        for name, blocks, captions in (("whole", whole, {"RV1": "both turn together"}), ("apart", apart, {"RV1B": "right channel"})):
            file = self.blocks({"format": draw.FORMAT, "title": "Volume", "blocks": blocks, "captions": captions, "pages": "each"})
            made = draw.make(project, self.tmp / name, file)
            self.assertEqual((made["problems"], [n for n in made["notes"] if "RV1" in n]), ([], []))
            self.assertSameCircuit(project, made["main"])
            units = [(sheet, draw.word(symbol, "unit"), draw.word(symbol, "lib_id")) for sheet in Netlist(made["main"]).sheets[1:]
                     for symbol in draw.kids(draw.parse((self.tmp / name / sheet).read_text(encoding="utf-8")), "symbol") if '"RV1"' in repr(symbol).replace("'", '"')]
            self.assertEqual(units, [(sheet, unit, draw.DUAL) for sheet, unit in zip(("input", "input") if name == "whole" else ("left", "right"), "12") for sheet in [f"{sheet}.kicad_sch"]])
            self.assertEqual(draw.equals(design, draw.read_plan(file, design)), () if name == "whole" else (("left", "right"),))  # by the places of the pins, not by their numbers
        (self.tmp / "symbols" / "Device.kicad_sym").unlink()
        self.assertIn("RV1", draw.read_design(project).parts)  # KiCad's own symbol is not there: it stays the one of the design
        with tempfile.TemporaryDirectory() as folder:
            self.assertIn("RV1", draw.read_design(make_project(Path(folder), VOLUME)).parts)  # a header with six pins is one

    @unittest.skipUnless(os.name == "posix", "how a program is killed on Windows is another matter")
    def test_when_the_program_is_killed_its_helpers_end_too(self) -> None:
        code = ("import multiprocessing, os, signal, sys\nsys.path.insert(0, sys.argv[1])\nimport draw_schematic as d\n"
                "def killed(jobs, each):\n    print(each.__self__.submit(os.getpid).result(), flush=True)\n    os.kill(os.getpid(), getattr(signal, 'SIGKILL', signal.SIGTERM))\n"
                "multiprocessing.set_start_method(sys.argv[2])\nd.os.cpu_count, d.lay.draw_sheets = lambda: 2, killed\nd.draw_all([])\n")
        for way in multiprocessing.get_all_start_methods():  # macOS and Windows start a process anew, Linux does it one way or the other
            with self.subTest(way=way):
                done = subprocess.run([sys.executable, "-c", code, str(SCRIPT.parent), way], capture_output=True, text=True, timeout=60)  # returns when nobody holds the pipe any more
                self.assertNotEqual(done.returncode, 0)
                self.assertNotIn("Traceback", done.stderr)  # but a line of Python's own about what the killed program left
                self.assertNotEqual(int(done.stdout), os.getpid())

    def test_without_a_blocks_file_the_division_is_guessed_and_written_down(self) -> None:
        project = make_project(self.tmp, LAMP)
        made = draw.make(project, self.tmp / "out")
        self.assertEqual((made["problems"], made["notes"]), ([], []))
        self.assertSameCircuit(project, made["main"])
        written = json.loads((self.tmp / "out" / "blocks.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(ref for b in written["blocks"] for ref in b["parts"]), sorted(LAMP))
        self.assertGreater(len(written["blocks"]), 1)
        self.assertIn("5 V (J1)", [name for b in written["blocks"] for name in b.get("in", [])])
        again = draw.make(project, self.tmp / "again", self.tmp / "out" / "blocks.json")  # the guess is a blocks file
        self.assertEqual((again["problems"], again["main"].read_bytes()), ([], made["main"].read_bytes()))

    def test_a_battery_comes_in_also_when_no_net_is_marked_as_a_supply(self) -> None:
        parts = {"J1": ("Connector_Generic:Conn_01x02", "9 V BATTERY", ["CELL", "GND"]), "R1": ("Device:R", "1k", ["CELL", "GATE"]), "R2": ("Device:R", "10k", ["GATE", "GND"]),
                 "Q1": ("Transistor_FET:Q_NMOS", "FET", ["GATE", "DRAIN", "GND"]), "R3": ("Device:R", "100", ["CELL", "DRAIN"])}
        made = draw.make(make_project(self.tmp, parts), self.tmp / "out")
        block, = json.loads((self.tmp / "out" / "blocks.json").read_text(encoding="utf-8"))["blocks"]
        self.assertEqual((block.get("in"), block.get("out")), (["9 V BATTERY (J1)"], None))
        text = made["main"].read_text(encoding="utf-8")
        self.assertIn("circuit on page 2", text)
        self.assertNotIn("global labels", text)  # there are none on one sheet

    def test_the_words_the_script_adds_follow_the_blocks_file_or_the_option(self) -> None:
        project = make_project(self.tmp, AMPLIFIER)
        english = json.loads(json.dumps(AMPLIFIER_BLOCKS).replace("\\u", "u"))
        for blocks, lang, title in ((AMPLIFIER_BLOCKS, "", "전체 블록도"), (AMPLIFIER_BLOCKS, "en", "Block diagram"), (english, "", "Block diagram"), (english, "ko", "전체 블록도")):
            made = draw.make(project, self.tmp / "out", self.blocks(blocks), lang)
            self.assertEqual(made["sheets"][0], ("demo", title))
            self.assertIn("Arrows follow" if title.isascii() else "화살표는", made["main"].read_text(encoding="utf-8"))
        text = made["main"].read_text(encoding="utf-8")
        self.assertIn('(face "Some Font")', text)

    def test_the_board_gets_the_new_names_and_places_and_nothing_else_changes(self) -> None:
        project = make_project(self.tmp, AMPLIFIER)
        made = draw.make(project, self.tmp / "out", self.blocks(AMPLIFIER_BLOCKS))
        old, new = ((folder / "demo.kicad_pcb").read_text(encoding="utf-8") for folder in (project, self.tmp / "out"))
        names = {pins: name for name, pins in Netlist(made["main"]).nets.items()}
        for ref, (_, _, ends) in AMPLIFIER.items():
            line = next(ln for ln in new.splitlines() if f'"Reference" "{ref}"' in ln)
            net = names[next(pins for pins in names if (ref, "1") in pins)]
            self.assertIn(f"(net {draw.quoted(net)})", line)
            self.assertIn('(sheetname "/circuit/") (sheetfile "circuit.kicad_sch")', line)
            self.assertRegex(line, r'\(path "/[0-9a-f-]{36}/22222222-')
        strip = re.compile(r'\((?:net|path|sheetname|sheetfile) "[^"]*"\)')
        self.assertEqual(strip.sub("", new), strip.sub("", old))
        settings = json.loads((self.tmp / "out" / "demo.kicad_pro").read_text(encoding="utf-8"))
        self.assertEqual(settings["net_settings"], {"classes": [{"name": "Default", "wire_width": 6, "bus_width": 12}]})  # the rules of the checked board, and wires that can be seen
        self.assertEqual([name for _, name in settings["sheets"]], ["Root", "circuit"])

    def test_the_main_sheet_shows_what_goes_from_block_to_block(self) -> None:
        design = draw.read_design(make_project(self.tmp, AMPLIFIER))
        plan = draw.read_plan(self.blocks(AMPLIFIER_BLOCKS, pages="each"), design)
        book = draw.Book(design, plan, "ko")
        self.assertEqual([(b.kind, b.source, b.targets, b.names, b.sure) for b in book.bundles()], [("supply", "supply", ["amp"], ["+5V"], True)])
        self.assertEqual(book.doubts(), [])
        three = {**AMPLIFIER_BLOCKS, "blocks": [AMPLIFIER_BLOCKS["blocks"][0], {"id": "mic", "title": "입력", "parts": ["J2", "C3", "R1", "R2"]}, {"id": "amp", "title": "증폭", "parts": ["U2", "R3", "R4", "J3"]}]}
        plan = draw.read_plan(self.blocks(three, pages="each"), design)
        bundles = draw.Book(design, plan, "ko").bundles()
        self.assertIn(("signal", "mic", ["amp"], ["BIAS"], True), [(b.kind, b.source, b.targets, b.names, b.sure) for b in bundles])
        self.assertEqual({(b.source, tuple(b.targets)) for b in bundles if b.kind == "supply"}, {("supply", ("mic", "amp"))})
        plan = draw.read_plan(self.blocks(three, pages="each", **{"from": {"BI*": "amp"}}), design)  # the file knows better
        self.assertIn(("signal", "amp", ["mic"], ["BIAS"], True), [(b.kind, b.source, b.targets, b.names, b.sure) for b in draw.Book(design, plan, "ko").bundles()])
        plan = draw.read_plan(self.blocks(three, pages="each", **{"from": {"BIAS": ["amp", "mic"]}, "meaning": {"B*": "바이어스"}}), design)  # both send
        found = [b for b in draw.Book(design, plan, "ko").bundles() if b.names == ["BIAS"]]
        self.assertEqual([(b.source, b.both, b.meaning) for b in found], [("amp", True, {"BIAS": "바이어스"})])

    def test_the_arrows_of_supplies_follow_the_current_and_the_legend_names_what_is_there(self) -> None:
        plug = "Connector_Generic:Conn_01x02"
        parts = {"J1": (plug, "PANEL", ["VIN", "GND"]), "U1": ("Regulator_Linear:REG", "CHARGER", ["VIN", "GND", "+BAT"]), "J2": (plug, "CELL", ["+BAT", "GND"]), "C1": ("Device:C", "10u", ["+BAT", "GND"]),
                 "R1": ("Device:R", "100k", ["+BAT", "SENSE"]), "R2": ("Device:R", "100k", ["SENSE", "GND"]), "U2": ("Logic:GATE", "LOGIC", ["SENSE", "GND", "ON", "+3V", "GND"]),
                 "Q1": ("Transistor_FET:Q_NMOS", "FET", ["ON", "LOW", "GND"]), "J3": (plug, "PUMP", ["+BAT", "LOW"])}
        blocks = [{"id": "charger", "title": "Charger", "in": ["Panel (J1)"], "parts": ["J1", "U1"]}, {"id": "cell", "title": "Cell", "in": ["Cell (J2)"], "out": ["Cell (J2)"], "parts": ["J2", "C1"]},
                  {"id": "logic", "title": "Logic", "in": ["5 V of the USB socket", "0-10 V control signal"], "parts": ["R1", "R2", "U2"]}, {"id": "pump", "title": "Pump", "out": ["Pump (J3)"], "parts": ["Q1", "J3"]}]
        project = make_project(self.tmp, parts)
        file = self.blocks({"format": draw.FORMAT, "title": "Pump", "blocks": blocks, "pages": "each", "from": {"+BAT": ["charger", "cell"]}})
        design = draw.read_design(project)
        book = draw.Book(design, draw.read_plan(file, design), "en")
        self.assertEqual([(b.kind, b.source, b.targets, b.label, b.both) for b in book.bundles()], [
            ("supply", "charger", ["cell"], "+BAT", False), ("supply", "cell", ["pump"], "+BAT", False), ("signal", "cell", ["logic"], "voltage of +BAT", False), ("signal", "logic", ["pump"], "ON", False)])
        self.assertEqual(book.supplying(), ("Panel (J1)", "Cell (J2)", "5 V of the USB socket", "Pump (J3)"))  # the load is switched on its way to ground
        self.assertIn("(thick red: supply, blue: signal)", book.main()[0])
        made = draw.make(project, self.tmp / "out", file)
        self.assertSameCircuit(project, made["main"])
        logic = draw.parse((self.tmp / "out" / "logic.kicad_sch").read_text(encoding="utf-8"))  # what is only measured comes in at a label, which tells the sheet it comes from
        self.assertEqual([[p[2] for p in draw.kids(label, "property")] for label in draw.kids(logic, "global_label") if label[1] == "+BAT"], [["(2)"]])

    def test_every_python_computes_the_same_widths(self) -> None:
        self.assertEqual(lay.text_width("IN_LEFT", 1), 5.71)  # sum() gave 5.710000000000001 before Python 3.12, and such a bit can lead to another drawing

    def test_a_supply_is_followed_through_a_fuse_and_a_switch(self) -> None:
        plug = "Connector_Generic:Conn_01x02"
        parts = {"J1": (plug, "ADAPTER", ["VIN", "GND"]), "F1": ("Device:R", "1 A", ["VIN", "FUSED"]), "D1": ("Device:LED", "DIODE", ["+5V", "FUSED"]), "C1": ("Device:C", "10u", ["+5V", "GND"]),
                 "R1": ("Device:R", "10k", ["FUSED", "+3V"]), "R2": ("Device:R", "10k", ["+3V", "GND"]), "U1": ("Logic:GATE", "LOGIC", ["IN", "GND", "OUT", "+5V", "GND"]),
                 "J2": ("Connector_Generic:Conn_01x03", "SENSOR", ["IN", "+3V", "GND"]), "J3": (plug, "LAMP", ["OUT", "GND"])}
        blocks = [{"id": "supply", "title": "Supply", "in": ["Adapter (J1)"], "parts": ["J1", "F1", "D1", "C1"]}, {"id": "logic", "title": "Logic", "in": ["Sensor (J2)"], "out": ["Lamp (J3)"], "parts": ["R1", "R2", "U1", "J2", "J3"]}]
        for middle, before in (("FUSED", "VIN"), ("+5F", "+5F")):  # the net between them a signal, as ai-eda takes most names, or a supply
            with self.subTest(middle):
                own = {ref: (symbol, value, [middle if net == "FUSED" else net for net in nets]) for ref, (symbol, value, nets) in parts.items()}
                design = draw.read_design(make_project(self.tmp, own, name=f"by_{before[-3:].lower()}"))
                plan = draw.read_plan(self.blocks({"format": draw.FORMAT, "title": "Lamp", "blocks": blocks, "pages": "each"}), design)
                fed = draw.feeders(design, plan)
                self.assertEqual((fed["VIN"], fed["+5V"], fed["+3V"]), (("J1", None), ("D1", before), ("R1", before)))
                self.assertEqual([(b.kind, b.source, b.targets) for b in draw.Book(design, plan, "en").bundles() if "+5V" in b.names], [("supply", "supply", ["logic"])])

    def test_the_supply_before_a_fuse_feeds_the_regulator_behind_it(self) -> None:
        plug = "Connector_Generic:Conn_01x02"
        parts = {"J1": (plug, "ADAPTER", ["VIN", "GND"]), "F1": ("Device:R", "1 A", ["VIN", "FUSED"]), "U1": ("Regulator_Linear:REG", "REG", ["FUSED", "GND", "+5V"]), "J2": (plug, "5 V OUT", ["+5V", "GND"]),
                 "D1": ("Device:D_Schottky", "PROTECTION", ["FUSED", "+5V"])}  # which leads back from its output
        design = draw.read_design(make_project(self.tmp, parts))
        blocks = [{"id": "supply", "title": "Supply", "in": ["Adapter (J1)"], "parts": ["J1"]}, {"id": "reg", "title": "Regulator", "out": ["5 V (J2)"], "parts": ["F1", "U1", "D1", "J2"]}]
        plan = draw.read_plan(self.blocks({"format": draw.FORMAT, "title": "Regulator", "blocks": blocks}), design)
        fed = draw.feeders(design, plan)
        self.assertEqual((fed, draw.main_way(design, plan, fed)), ({"+5V": ("U1", "VIN"), "VIN": ("J1", None)}, {"VIN", "+5V"}))

    def test_no_supply_is_followed_backwards_through_a_diode_or_from_the_coil_of_a_relay_to_its_contacts(self) -> None:
        plug, diode, cap = "Connector_Generic:Conn_01x02", "Device:D_Schottky", "Device:C"
        either = {"J1": (plug, "USB", ["+5V", "GND"]), "J2": (plug, "CELL", ["+BAT", "GND"]), "D1": (diode, "SS14", ["VSYS", "+5V"]), "D2": (diode, "SS14", ["VSYS", "+BAT"]), "C1": (cap, "10u", ["VSYS", "GND"]),
                  "U1": ("Regulator_Linear:REG", "REG", ["VSYS", "GND", "+3V3"]), "C2": (cap, "10u", ["+3V3", "GND"])}
        relay = {"J1": (plug, "12 V", ["+12V", "GND"]), "J2": (plug, "24 V", ["+24V", "GND"]), "F1": ("Device:R", "5 A", ["+24V", "FUSED"]), "K1": ("Relay:SPST", "RELAY", ["+12V", "COIL", "FUSED", "+LOAD"]),
                 "D1": (diode, "1N4148", ["+12V", "COIL"]), "Q1": ("Transistor_FET:Q_NMOS", "FET", ["IN", "COIL", "GND"]), "J3": (plug, "SWITCH", ["IN", "GND"]), "J4": (plug, "LOAD", ["+LOAD", "GND"])}
        ends = {"J3": ["Switch (J3)"], "J4": ["Load (J4)"]}
        for parts, words, expected in ((either, {}, {"+5V": ("J1", None), "+BAT": ("J2", None)}),
                                       ({**either, "D2": ("Device:R", "0R", ["+BAT", "+VSYS"]), "D1": (diode, "SS14", ["+VSYS", "+5V"])}, {}, {"+5V": ("J1", None), "+BAT": ("J2", None), "+VSYS": ("D1", "+5V")}),
                                       (relay, ends, {"+12V": ("J1", None), "+24V": ("J2", None), "+LOAD": ("K1", "+24V")})):
            with self.subTest(sorted(expected)), tempfile.TemporaryDirectory() as folder:
                design = draw.read_design(make_project(Path(folder), parts))
                blocks = [{"id": "one", "title": "One", "in": ["First (J1)"], "parts": ["J1"]}, {"id": "two", "title": "Two", "in": ["Second (J2)"], "parts": ["J2"]},
                          {"id": "rest", "title": "Rest", "in": words.get("J3", []), "out": words.get("J4", []), "parts": [ref for ref in parts if ref not in ("J1", "J2")]}]
                plan = draw.read_plan(self.blocks({"format": draw.FORMAT, "title": "Two supplies", "blocks": blocks, "pages": "each"}), design)
                fed = draw.feeders(design, plan)
                self.assertEqual({net: fed.get(net) for net in expected}, expected)
                self.assertEqual({(b.source, *b.targets) for b in draw.Book(design, plan, "en").bundles()}, {("one", "rest"), ("two", "rest")})

    def test_a_supply_comes_from_the_socket_the_battery_or_the_converter_and_from_no_gate_other_throw_or_load(self) -> None:
        two, three, five = (f"Connector_Generic:Conn_01x0{n}" for n in (2, 3, 5))
        diode, coil, cap, fet, chip, reg = "Device:D_Schottky", "Device:R", "Device:C", "Transistor_FET:Q_NMOS", "Logic:GATE", "Regulator_Linear:REG"
        cases = {
            "a cell takes over when the socket gives nothing": (
                {"J1": (five, "USB", ["+5V", "DP", "DM", "ID", "GND"]), "J2": (three, "CELL", ["+BAT", "NTC", "GND"]), "D1": (diode, "SS14", ["+SYS", "+5V"]), "Q1": (fet, "P-FET", ["+5V", "+BAT", "+SYS"]),
                 "U1": (reg, "REG", ["+SYS", "GND", "+3V3"]), "U2": (chip, "CHIP", ["DP", "DM", "NTC", "+3V3", "GND"])}, "J1 J2", "",
                {"+5V": ("J1", None), "+BAT": ("J2", None), "+SYS": ("Q1", "+BAT"), "+3V3": ("U1", "+SYS")}),
            "one or the other by a switch": (
                {"J1": (five, "HOST", ["+5V", "DP", "DM", "ID", "GND"]), "J2": (two, "CELL", ["+BAT", "GND"]), "SW1": ("Switch:SW_SPDT", "SELECT", ["+5V", "+SYS", "+BAT"]),
                 "U1": (chip, "CHIP", ["DP", "DM", "ID", "+SYS", "GND"])}, "J1 J2", "", {"+5V": ("J1", None), "+BAT": ("J2", None), "+SYS": ("SW1", "+BAT")}),
            "a relay that changes to the reserve": (
                {"J1": (two, "MAINS", ["+12V", "GND"]), "J2": (five, "BMS", ["+BAT", "A", "B", "C", "GND"]), "J3": (three, "BMS BUS", ["A", "B", "C"]), "K1": ("Relay:SPDT", "RELAY", ["+12V", "GND", "+LOAD", "+BAT", "+12V"])},
                "J1 J2 J3", "", {"+12V": ("J1", None), "+BAT": ("J2", None), "+LOAD": ("K1", "+12V")}),
            "a switching regulator": (
                {"J2": (two, "5 V OUT", ["+5V", "GND"]), "J1": (two, "12 V", ["VIN", "GND"]), "U1": (chip, "BUCK", ["+5V", "VIN", "SW", "VIN", "GND"]), "D1": (diode, "SS34", ["SW", "GND"]), "L1": (coil, "33u", ["SW", "+5V"]),
                 "C1": (cap, "220u", ["+5V", "GND"])}, "J1", "J2", {"VIN": ("J1", None), "+5V": ("L1", "VIN")}),
            "a transistor against reverse polarity behind a fuse": (
                {"J2": (two, "LOAD", ["+12V", "GND"]), "J1": (two, "12 V", ["VIN", "GND"]), "F1": (coil, "2 A", ["VIN", "FUSED"]), "Q1": (fet, "P-FET", ["GATE", "FUSED", "+12V"]), "R1": (coil, "100k", ["GATE", "GND"])},
                "J1", "J2", {"VIN": ("J1", None), "+12V": ("Q1", "VIN")}),
            "a module that gets its supply where it could give one": (
                {"J1": (two, "5 V", ["+5V", "GND"]), "A1": (reg, "MODULE", ["NC1", "GND", "+5V"]), "J2": (three, "SERVO", ["+5V", "PWM", "GND"]), "J3": (two, "PWM", ["PWM", "GND"])}, "J1 J3", "J2", {"+5V": ("J1", None)}),
            "a battery that is no connector": (
                {"J1": (five, "PROGRAMMER", ["+BAT", "A", "B", "C", "GND"]), "BT1": ("Device:Battery_Cell", "CR2032", ["+BAT", "GND"]), "U1": (chip, "CHIP", ["A", "B", "C", "+BAT", "GND"])},
                "J1 BT1", "J1", {"+BAT": ("BT1", None)}),
            "a load cell and a radio called BT": (
                {"J1": (two, "5 V", ["+5V", "GND"]), "F1": (coil, "1 A", ["+5V", "+5F"]), "J2": (five, "LOAD CELL", ["+5F", "A", "B", "X", "GND"]), "BT1": (chip, "RADIO", ["A", "B", "OUT", "+5F", "GND"]), "J3": (two, "LAMP", ["OUT", "GND"])},
                "J1 J2", "J3", {"+5V": ("J1", None), "+5F": ("F1", "+5V")}),
            "nothing tells what makes it": (
                {"J2": (two, "5 V OUT", ["+5V", "GND"]), "J1": (two, "12 V", ["VIN", "GND"]), "PS1": ("Relay:SPST", "MODULE", ["VIN", "GND", "+5V", "GND"])}, "J1", "J2", {"VIN": ("J1", None), "+5V": None}),
        }
        self.check_sources(cases, {"a cell takes over when the socket gives nothing": {"+5V"}, "one or the other by a switch": {"+5V"}, "a relay that changes to the reserve": {"+BAT"}, "nothing tells what makes it": {"+5V"}})

    def test_a_supply_is_followed_through_what_leads_it_and_not_through_what_measures_or_changes_it(self) -> None:
        one, two, three, five = (f"Connector_Generic:Conn_01x0{n}" for n in (1, 2, 3, 5))
        diode, coil, cap, chip, reg = "Device:D_Schottky", "Device:R", "Device:C", "Logic:GATE", "Regulator_Linear:REG"
        buck = {"J1": (two, "12 V", ["VIN", "GND"]), "U1": (chip, "BUCK", ["FB", "VIN", "SW", "VIN", "GND"]), "L1": (coil, "33u", ["SW", "+5V"]), "D1": (diode, "SS34", ["SW", "GND"]), "R8": (coil, "10k", ["FB", "GND"])}
        cases = {
            "a board that is fed at its 5 V pin over a converter and a fuse": (
                {**buck, "F1": (coil, "1 A", ["+5V", "+5F"]), "A1": (reg, "NANO", ["NC1", "GND", "+5F"])}, "J1", "", {"VIN": ("J1", None), "+5V": ("L1", "VIN"), "+5F": ("F1", "+5V")}),
            "plugs that are called like a source and take the supply": (
                {**buck, "J2": (five, "USB-UART ADAPTER", ["+5V", "A", "B", "NC1", "GND"]), "J3": (five, "CELLULAR MODEM", ["+5V", "A", "B", "NC2", "GND"]), "J4": (three, "BATTERY TEMP SENSOR", ["+5V", "T", "GND"]),
                 "U2": (chip, "CHIP", ["A", "T", "B", "+5V", "GND"])}, "J1 J2 J3 J4", "", {"+5V": ("L1", "VIN")}),
            "a switch on wires": (
                {"J1": (two, "12 V", ["VIN", "GND"]), "J2": (two, "SWITCH", ["VIN", "+12V"]), "U1": (reg, "REG", ["+12V", "GND", "+5V"]), "J3": (two, "LAMP", ["+5V", "GND"])},
                "J1 J2", "J3", {"VIN": ("J1", None), "+12V": ("J2", "VIN"), "+5V": ("U1", "+12V")}),
            "a battery on two pads": ({"J1": (one, "BATTERY +", ["+BAT"]), "J2": (one, "BATTERY -", ["GND"]), "SW1": ("Switch:SW_SPDT", "ON", ["+SYS", "+BAT", "NC1"]), "R1": (coil, "1k", ["+SYS", "GND"])},
                                      "J1 J2", "", {"+BAT": ("J1", None), "+SYS": ("SW1", "+BAT")}),
            "a fuse behind a plug with signals": (
                {"J1": (five, "HOST", ["+5V", "A", "B", "NC1", "GND"]), "F1": (coil, "1 A", ["+5V", "+5F"]), "U1": (chip, "CHIP", ["A", "B", "NC2", "+5F", "GND"]), "J2": (two, "LAMP", ["+5F", "GND"])},
                "J1", "J2", {"+5V": ("J1", None), "+5F": ("F1", "+5V")}),
            "a diode that holds a measured voltage below a supply": (
                {"J1": (two, "24 V", ["VIN", "GND"]), "R1": (coil, "100k", ["VIN", "SENSE"]), "R2": (coil, "10k", ["SENSE", "GND"]), "D1": (diode, "CLAMP", ["+3V3", "SENSE"]),
                 "U1": (chip, "CHIP", ["SENSE", "A", "B", "+3V3", "GND"]), "J2": (five, "HOST", ["+3V3", "A", "B", "NC1", "GND"])}, "J1 J2", "", {"VIN": ("J1", None), "+3V3": ("J2", None)}),
            "two diodes in one part, whose pins have no names": (
                {"J1": (two, "9 V", ["+9V", "GND"]), "J2": (two, "RESERVE", ["+AUX", "GND"]), "D1": ("Diode:BAT54C", "BAT54C", ["+9V", "+AUX", "+SYS"]), "J3": (two, "LAMP", ["+SYS", "GND"])},
                "J1", "J3", {"+9V": ("J1", None), "+AUX": ("J2", None), "+SYS": ("D1", "+9V")}),
            "a relay with two pins on its common contact": (
                {"J1": (two, "12 V", ["VIN", "GND"]), "K1": ("Relay:G5V-1", "RELAY", ["VIN", "VIN", "+OPEN", "+OPEN", "GND", "+REST"]), "J2": (two, "PUMP", ["+OPEN", "GND"]), "J3": (two, "RESERVE", ["+REST", "GND"])},
                "J1", "J2", {"VIN": ("J1", None), "+OPEN": ("K1", "VIN"), "+REST": ("J3", None)}),
            "a switch with two poles": (
                {"J1": (two, "9 V", ["+9V", "GND"]), "J2": (two, "9 V", ["GND", "-9V"]), "SW1": ("Switch:SW_Slide_DPDT", "ON", ["+9V", "+SYS", "NC1", "-9V", "-SYS", "NC2"]), "R1": (coil, "1k", ["+SYS", "GND"]),
                 "R2": (coil, "1k", ["-SYS", "GND"])}, "J1 J2", "", {"+SYS": ("SW1", "+9V"), "-SYS": ("SW1", "-9V")}),
            "a cell with a sensor of its warmth that is charged as well": (
                {"J1": (two, "5 V", ["+5V", "GND"]), "U1": (chip, "CHARGER", ["NTC", "+5V", "+BAT", "+5V", "GND"]), "J2": (three, "CELL", ["+BAT", "NTC", "GND"])}, "J1 J2", "J2", {"+5V": ("J1", None), "+BAT": ("J2", None)}),
            "a rectifier": (
                {"J1": (two, "12 V AC", ["+ACA", "+ACB"]), "D1": ("Device:D_Bridge_+-AA", "BRIDGE", ["+17V", "GND", "+ACA", "+ACB"]), "C1": (cap, "1000u", ["+17V", "GND"]), "U1": (reg, "REG", ["+17V", "GND", "+12V"])},
                "J1", "", {"+17V": ("D1", "+ACA"), "+12V": ("U1", "+17V")}),
            "a converter that makes a negative supply": (
                {"J1": (two, "5 V", ["VIN", "GND"]), "U1": (chip, "CHIP", ["FB", "VIN", "SW", "VIN", "GND"]), "L1": (coil, "33u", ["SW", "GND"]), "D1": (diode, "SS34", ["SW", "-5V"]), "R8": (coil, "10k", ["FB", "GND"]),
                 "J2": (two, "LOAD", ["GND", "-5V"])}, "J1", "J2", {"VIN": ("J1", None), "-5V": ("D1", "VIN")}),
            "a converter with a capacitor between its coils": (
                {"J1": (two, "5 V", ["VIN", "GND"]), "L1": (coil, "33u", ["VIN", "SW"]), "U1": (chip, "CHIP", ["FB", "VIN", "SW", "VIN", "GND"]), "C1": (cap, "10u", ["SW", "MID"]), "L2": (coil, "33u", ["MID", "GND"]),
                 "D1": (diode, "SS34", ["+5V", "MID"]), "R8": (coil, "10k", ["FB", "+5V"]), "J2": (two, "LOAD", ["+5V", "GND"])}, "J1", "J2", {"VIN": ("J1", None), "+5V": ("D1", "VIN")}),
            "a converter on a header": (
                {"J1": (two, "CELL", ["+BAT", "GND"]), "U1": (three, "BOOST MODULE", ["+BAT", "GND", "+5V"]), "J2": (three, "SERVO", ["+5V", "PWM", "GND"]), "J3": (two, "PWM", ["PWM", "GND"])},
                "J1 J3", "J2", {"+BAT": ("J1", None), "+5V": ("U1", "+BAT")}),
        }
        self.check_sources(cases, {"a diode that holds a measured voltage below a supply": {"+3V3"},
                                   "two diodes in one part, whose pins have no names": {"+AUX"}, "a relay with two pins on its common contact": {"+REST"}})

    def test_a_supply_has_an_arrow_only_from_the_block_that_feeds_it_for_certain(self) -> None:
        one, two, three, five = (f"Connector_Generic:Conn_01x0{n}" for n in (1, 2, 3, 5))
        diode, res, reg, nano, board = "Device:D_Schottky", "Device:R", "Regulator_Linear:REG", "MCU_Module:NANO", "MCU_Module:FEATHER"
        load = {"J9": (three, "LOAD", ["+5V", "PWM", "GND"]), "J8": (two, "PWM", ["PWM", "GND"])}
        ends = "J9 J8 | PWM (J8) | Load (J9)"
        cases = {  # name: (parts, {block: its parts | in | out}, {supply: the arrows as "from > to, to", or "from - to" without a head})
            "a diode that protects a regulator": (
                {"J1": (two, "12 V", ["VIN", "GND"]), "F1": (res, "1 A", ["VIN", "VF"]), "D2": (diode, "1N5822", ["+12V", "VF"]), "U1": (reg, "7805", ["+12V", "GND", "+5V"]), "D1": (diode, "1N4007", ["+12V", "+5V"]), **load},
                {"input": "J1 F1 D2 | 12 V (J1)", "reg": "U1 D1", "load": ends}, {"+12V": "input > reg", "+5V": "reg > load"}),
            "a board that a USB plug with signals feeds at its 5 V pin": (
                {"J1": ("Connector:USB_B", "USB", ["+5V", "DP", "GND"]), "U1": ("Interface_USB:BRIDGE", "BRIDGE", ["+5V", "V3", "GND", "DP", "TX"]), "A1": (nano, "NANO", [None, "+5V", "+3V3", "GND", "TX"]),
                 "J2": (three, "SENSOR", ["+3V3", "TX", "GND"])},
                {"usb": "J1 | PC (J1) | PC (J1)", "bridge": "U1", "nano": "A1", "sensor": "J2 | Sensor (J2)"}, {"+5V": "usb > bridge, nano", "+3V3": "nano > sensor"}),
            "a board whose outputs KiCad calls inputs": (
                {"A1": (board, "FEATHER", ["+5V", "+3V3", "GND", "IO"]), "J2": (three, "SENSOR", ["+3V3", "IO", "GND"]), "J3": (two, "FAN", ["+5V", "GND"])},
                {"board": "A1", "sensor": "J2 | Sensor (J2)", "fan": "J3 | | Fan (J3)"}, {"+5V": "board > fan", "+3V3": "board > sensor"}),
            "a board on a bus cable that may feed it": (
                {"A1": (nano, "NANO", [None, "+5V", "+3V3", "GND", "IO"]), "J1": (three, "BUS", ["+5V", "IO", "GND"])}, {"board": "A1", "bus": "J1 | Supply and bus (J1) | Supply and bus (J1)"}, {"+5V": "board - bus"}),
            "a chip that is bridged for its low supply, behind the only plug that brings one": (
                {"J1": (five, "MAIN BOARD", ["+3V3", "TX", "DP", "NC1", "GND"]), "U1": ("Interface_USB:BRIDGE", "BRIDGE", ["+3V3", "+3V3", "GND", "DP", "TX"])}, {"header": "J1 | Main board (J1) | Main board (J1)", "bridge": "U1"},
                {"+3V3": "header > bridge"}),
            "a charger without a pin for the battery": (
                {"J1": (two, "18 V", ["VIN", "GND"]), "U1": (reg, "LM317", ["VIN", "GND", "VREG"]), "D1": (diode, "1N5822", ["+BAT", "VREG"]), "J2": (two, "12 V 7 Ah", ["+BAT", "GND"]), "J3": (two, "LAMP", ["+BAT", "GND"])},
                {"input": "J1 | 18 V (J1)", "charger": "U1 D1", "battery": "J2 | Lead-acid battery (J2) | Lead-acid battery (J2)", "lamp": "J3 | | Lamp (J3)"}, {"+BAT": "charger > battery; battery > lamp"}),
            "a charger on a header": (
                {"J1": (two, "5 V", ["+5V", "GND"]), "U1": (three, "TP4056", ["+5V", "GND", "+BAT"]), "J2": (three, "CELL", ["+BAT", "NTC", "GND"]), "J3": (two, "NTC", ["NTC", "GND"])},
                {"input": "J1 | 5 V (J1)", "charger": "U1", "cell": "J2 J3 | 18650 cell with NTC (J2)"}, {"+5V": "input > charger", "+BAT": "charger > cell"}),
            "a battery behind a fuse that takes over": (
                {"J1": (two, "12 V", ["+12V", "GND"]), "D1": (diode, "SS34", ["+SYS", "+12V"]), "J2": (two, "PACK", ["+BAT", "GND"]), "F1": (res, "5 A", ["+BAT", "+BATF"]), "Q1": ("Transistor_FET:Q_NMOS", "P-FET", ["+12V", "+BATF", "+SYS"]),
                 "J3": (two, "RADIO", ["+SYS", "GND"])},
                {"input": "J1 | 12 V (J1)", "battery": "J2 F1 | Battery pack (J2)", "path": "D1 Q1", "radio": "J3 | | Radio (J3)"}, {"+12V": "input > path", "+BATF": "battery > path", "+SYS": "path > radio"}),
            "names that only sound like a source": (
                {"J1": (three, "MAIN", ["+5V", "A", "GND"]), "J2": (three, "SD", ["+5V", "A", "GND"]), "J3": (three, "GAUGE", ["+5V", "A", "GND"]), "J4": (three, "SCANNER", ["+5V", "A", "GND"])},
                {"main": "J1 | Arduino (J1) | Arduino (J1)", "card": "J2 | SD card adapter (J2)", "gauge": "J3 | Battery gauge (J3)", "scanner": "J4 | USB scanner (J4)"}, {"+5V": "card - main, gauge, scanner"}),
            "two sources, each behind its diode": (
                {"J1": (two, "12 V", ["VA", "GND"]), "D1": (diode, "SS34", ["+SYS", "VA"]), "J2": (two, "9 V", ["VB", "GND"]), "D2": (diode, "SS34", ["+SYS", "VB"]), "J3": (two, "LAMP", ["+SYS", "GND"])},
                {"one": "J1 D1 | 12 V (J1)", "two": "J2 D2 | 9 V (J2)", "lamp": "J3 | | Lamp (J3)"}, {"+SYS": "one - two, lamp"}),
            "a plug and another one behind a fuse": (
                {"J1": (two, "USB", ["+5V_USB", "GND"]), "F1": (res, "1 A", ["+5V_USB", "+5V"]), "J2": (two, "5 V", ["+5V", "GND"]), "J3": (two, "LAMP", ["+5V", "GND"])},
                {"usb": "J1 F1 | USB (J1)", "terminal": "J2 | 5 V (J2)", "lamp": "J3 | | Lamp (J3)"}, {"+5V": "terminal - usb, lamp"}),
            "two regulators for one supply": (
                {"J1": (two, "12 V", ["+12V", "GND"]), "U1": (reg, "REG", ["+12V", "GND", "+5V"]), "J2": (two, "9 V", ["+9V", "GND"]), "U2": (reg, "REG", ["+9V", "GND", "+5V"]), "J3": (two, "LAMP", ["+5V", "GND"])},
                {"one": "J1 U1 | 12 V (J1)", "two": "J2 U2 | 9 V (J2)", "lamp": "J3 | | Lamp (J3)"}, {"+5V": "one - two, lamp"}),
            "two regulators whose supplies the file calls signals": (
                {"J1": (two, "12 V", ["IN_A", "GND"]), "U1": (reg, "REG", ["IN_A", "GND", "+5V"]), "J2": (two, "9 V", ["IN_B", "GND"]), "U2": (reg, "REG", ["IN_B", "GND", "+5V"]), "J3": (two, "LAMP", ["+5V", "GND"])},
                {"one": "J1 U1 | 12 V (J1)", "two": "J2 U2 | 9 V (J2)", "lamp": "J3 | | Lamp (J3)"}, {"+5V": "one - two, lamp"}),
            "a jumper that may be open": (
                {"J1": (three, "CONTROL", ["+5V", "IN", "GND"]), "JP1": (res, "JD", ["+5V", "+5V_K"]), "J2": (two, "5 V", ["+5V_K", "GND"]), "J3": (two, "IN", ["IN", "GND"])},
                {"control": "J1 J3 | Control (J1)", "supply": "J2 JP1 | 5 V (J2)"}, {"+5V": "control - supply"}),
            "a rectifier of single diodes behind a transformer": (
                {"J1": (two, "12 V AC", ["ACL", "ACN"]), "T1": ("Device:Transformer_1P_1S", "TRANSFORMER", ["ACL", "ACN", "SA", "SB"]), "D1": (diode, "1N4007", ["+17V", "SA"]), "D2": (diode, "1N4007", ["+17V", "SB"]),
                 "D3": (diode, "1N4007", ["SA", "GND"]), "D4": (diode, "1N4007", ["SB", "GND"]), "U1": (reg, "REG", ["+17V", "GND", "+5V"]), "J2": (two, "LAMP", ["+5V", "GND"])},
                {"mains": "J1 T1 | 230 V AC (J1)", "rectifier": "D1 D2 D3 D4", "reg": "U1", "lamp": "J2 | | Lamp (J2)"}, {"+17V": "rectifier > reg", "+5V": "reg > lamp"}),
            "a switch in a chip behind a plug that only takes": (
                {"J1": (two, "24 V", ["+24V", "GND"]), "Q1": ("Power_Management:SMART", "SMART", ["+24V", "+LOAD", "IN"]), "J2": (two, "IN", ["IN", "GND"]), "J3": (two, "PUMP", ["+LOAD", "GND"])},
                {"rail": "J1 | | 24 V (J1)", "switch": "Q1 J2 | In (J2)", "pump": "J3 | | Pump (J3)"}, {"+24V": "rail - switch", "+LOAD": "switch > pump"}),
            "two switches that feed each other": (
                {"J1": (two, "24 V", ["+24V", "GND"]), "Q1": ("Power_Management:SMART", "SMART", ["+24V", "+LOAD", "IN"]), "Q2": ("Power_Management:SMART", "SMART", ["+LOAD", "+24V", "IN"]),
                 "J2": (two, "IN", ["IN", "GND"]), "J3": (two, "PUMP", ["+LOAD", "GND"])},
                {"input": "J1 | 24 V (J1)", "first": "Q1 J2 | In (J2)", "second": "Q2", "pump": "J3 | | Pump (J3)"}, {"+24V": "second - input, first", "+LOAD": "first - second, pump"}),
        }
        for i, (case, (parts, division, expected)) in enumerate(cases.items()):
            with self.subTest(case):
                parts = {ref: (symbol, value, [net or f"OPEN_{ref}{k}" for k, net in enumerate(nets)]) for ref, (symbol, value, nets) in parts.items()}
                design = draw.read_design(make_project(self.tmp, parts, name=f"way{i}"))
                blocks = [{"id": name, "title": name.title(), "parts": refs.split(), "in": [into] * (into != ""), "out": [out] * (out != "")}
                          for name, text in division.items() for refs, into, out in ([part.strip() for part in f"{text} | | ".split("|")][:3],)]
                book = draw.Book(design, draw.read_plan(self.blocks({"format": draw.FORMAT, "title": "Ways", "blocks": blocks, "pages": "each"}), design), "en")
                arrows: dict = {}
                for b in book.bundles():
                    for net in b.names if b.kind == "supply" else ():
                        arrows.setdefault(net, []).append(f"{b.source} {'>' if b.sure else '-'} {', '.join(b.targets)}")
                self.assertEqual({net: "; ".join(arrows.get(net, [])) for net in expected}, expected)
                notes = " ".join(note for note in book.doubts() if "do not tell" in note)
                self.assertEqual({net for net in expected if re.search(rf"(?<!\w){re.escape(net)}(?!\w)", notes)}, {net for net, text in expected.items() if " - " in text})

    def check_sources(self, cases: dict, guessed: dict) -> None:
        """``cases``: {name: (parts, connectors in "in", in "out", {supply: (the part that feeds it, the supply before it)})}, every connector in
        a block of its own; ``guessed``: the supplies without an arrow head, as a plug with signals may take a supply as well as bring it."""
        for i, (case, (parts, into, out, expected)) in enumerate(cases.items()):
            with self.subTest(case):
                design = draw.read_design(make_project(self.tmp, parts, name=f"case{i}"))
                ends = [ref for ref in parts if ref[0] in "JB"]
                blocks = [{"id": ref.lower(), "title": ref, "in": [f"Plug ({ref})"] * (ref in into), "out": [f"Plug ({ref})"] * (ref in out.split()), "parts": [ref]} for ref in ends]
                rest = {"id": "rest", "title": "Rest", "parts": [ref for ref in parts if ref not in ends]}
                plan = draw.read_plan(self.blocks({"format": draw.FORMAT, "title": "Supplies", "blocks": [*blocks, rest], "pages": "each"}), design)
                fed = draw.feeders(design, plan)
                self.assertEqual({net: fed.get(net) for net in expected}, expected)
                arrows = {net: (b.source, b.sure) for b in draw.Book(design, plan, "en").bundles() if b.kind == "supply" for net in b.names if net in expected}
                self.assertEqual({net for net, (_, sure) in arrows.items() if not sure}, guessed.get(case, set()))  # these get no head, and a note
                notes = [note for note in draw.Book(design, plan, "en").doubts() if "do not tell" in note]
                self.assertEqual({net for net in expected for note in notes if net in note}, guessed.get(case, set()), notes)
                for net, (start, sure) in arrows.items():
                    maker = fed.get(net, ("", None))[0]
                    self.assertTrue(not sure or start == (maker.lower() if maker in ends else "rest"), (net, start, maker))

    def test_the_pins_that_tell_a_charger_what_is_plugged_in_make_no_signal_of_a_supply(self) -> None:
        parts = {"J1": ("Connector_Generic:Conn_01x05", "USB-C", ["VIN", "CC1", "CC2", "SHIELD", "GND"]), "R1": ("Device:R", "5.1k", ["CC1", "GND"]), "R2": ("Device:R", "5.1k", ["CC2", "GND"]),
                 "U1": ("Regulator_Linear:REG", "REG", ["VIN", "GND", "+5V"]), "J2": ("Connector_Generic:Conn_01x03", "SENSOR", ["+5V", "OUT", "GND"]), "R3": ("Device:R", "10k", ["+5V", "OUT"]),
                 "Q1": ("Transistor_FET:Q_NMOS", "FET", ["OUT", "LAMP", "GND"]), "J3": ("Connector_Generic:Conn_01x02", "LAMP", ["+5V", "LAMP"])}
        design = draw.read_design(make_project(self.tmp, parts))
        blocks = [{"id": "supply", "title": "Supply", "in": ["USB-C (J1)"], "parts": ["J1", "R1", "R2", "U1"]},
                  {"id": "lamp", "title": "Lamp", "in": ["Sensor (J2)"], "out": ["Lamp (J3)"], "parts": ["J2", "R3", "Q1", "J3"]}]
        book = draw.Book(design, draw.read_plan(self.blocks({"format": draw.FORMAT, "title": "Lamp", "blocks": blocks}), design), "en")
        self.assertEqual(book.supplying(), ("USB-C (J1)", "Lamp (J3)"))

    def test_pins_that_are_not_connected_have_no_arrow_and_a_legend_without_supplies_names_none(self) -> None:
        parts = {"J1": ("Connector_Generic:Conn_01x05", "PORT", ["A", "NC_1", "NC2", "NCO", "GND"]), **{f"P{i}": ("Connector_Generic:Conn_01x01", "PAD", [net]) for i, net in enumerate(("A", "NC_1", "NC2", "NCO"), 1)}}
        design = draw.read_design(make_project(self.tmp, parts))
        blocks = [{"id": "port", "title": "Port", "parts": ["J1"]}, {"id": "pads", "title": "Pads", "parts": ["P1", "P2", "P3", "P4"]}]
        book = draw.Book(design, draw.read_plan(self.blocks({"format": draw.FORMAT, "title": "Port", "blocks": blocks, "pages": "each"}), design), "en")
        self.assertEqual([b.names for b in book.bundles()], [["A", "NCO"]])
        self.assertIn("(blue: signal)", book.main()[0])
        self.assertNotIn("thick red", book.main()[0])

    def test_what_the_blocks_file_leaves_open_is_said(self) -> None:
        parts = {"J1": ("Connector_Generic:Conn_01x02", "A", ["BUS", "GND"]), "J2": ("Connector_Generic:Conn_01x02", "B", ["BUS", "GND"]), "R1": ("Device:R", "1k", ["BUS", "GND"]),
                 "R2": ("Device:R", "1k", ["BUS", "N1"]), "R3": ("Device:R", "1k", ["N1", "GND"])}
        design = draw.read_design(make_project(self.tmp, parts))
        file = {"format": draw.FORMAT, "title": "Bus", "pages": "each", "blocks": [{"id": "one", "title": "One", "parts": ["J1", "R1"]}, {"id": "two", "title": "Two", "parts": ["J2", "R2", "R3"]}]}
        self.assertEqual(draw.Book(design, draw.read_plan(self.blocks(file), design), "en").doubts(), [
            'main sheet: the connections do not tell where these come from, so a line has no arrow head, or a box may name the wrong source (name the block in "from", two blocks when both send): BUS',
            'main sheet: no block names these connectors in "in" or "out", so what is plugged in there is not shown: J1, J2'])
        told = {**file, "from": {"BUS": ["one", "two"]}, "blocks": [{**file["blocks"][0], "in": ["A (J1)"], "out": ["A (J1)"]}, {**file["blocks"][1], "out": ["B (J2)"]}]}
        self.assertEqual(draw.Book(design, draw.read_plan(self.blocks(told), design), "en").doubts(), [])

    def test_a_net_that_the_file_calls_a_supply_is_one(self) -> None:
        design = draw.read_design(make_project(self.tmp, AMPLIFIER))
        book = draw.Book(design, draw.read_plan(self.blocks(AMPLIFIER_BLOCKS, pages="each", supplies=["+5V", "BIAS", "OUT"]), design), "en")
        self.assertEqual(book.rails, {"GND": "ground", "+5V": "supply", "BIAS": "supply"})  # the list replaces the choice: VIN is none now
        self.assertEqual(book.doubts(), ["supplies: OUT has an output pin on it, which KiCad's rule check allows no supply symbol beside; it is drawn as a signal"])
        project = make_project(self.tmp, AMPLIFIER, "other")  # a design file may leave the kinds of its nets out
        ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
        for net in ir["nets"]:
            net["kind"] = "ground" if net["name"] == "GND" else "signal"
        (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
        self.assertEqual({net: kind for net, kind in draw.read_design(project).kinds.items() if kind != "signal"}, {"GND": "ground", "+5V": "power"})

    def test_a_block_may_be_called_like_the_project_and_ask_for_another_arrangement(self) -> None:
        project = make_project(self.tmp, AMPLIFIER)
        first, second = AMPLIFIER_BLOCKS["blocks"]
        usual = draw.make(project, self.tmp / "a", self.blocks(AMPLIFIER_BLOCKS, pages="each", blocks=[{**first, "id": "Demo"}, second]))
        self.assertEqual([name for name, _ in usual["sheets"]], ["demo", "Demo_1", "amp"])  # the main sheet has that name, and only the built project tells it
        other = draw.make(project, self.tmp / "b", self.blocks(AMPLIFIER_BLOCKS, pages="each", blocks=[{**first, "id": "Demo"}, {**second, "try": 2}]))
        self.assertEqual((usual["problems"], other["problems"]), ([], []))
        self.assertSameCircuit(project, other["main"])
        same = {n: (self.tmp / "a" / n).read_bytes() == (self.tmp / "b" / n).read_bytes() for n in ("Demo_1.kicad_sch", "amp.kicad_sch")}
        self.assertEqual(same, {"Demo_1.kicad_sch": True, "amp.kicad_sch": False})
        self.assertIn('"try": 2', (self.tmp / "b" / "blocks.json").read_text(encoding="utf-8"))


class Looks(DrawTest):
    """With searches as long as the script's own."""

    STEPS = lay.STEPS

    def placed(self, sheet: Path) -> tuple:
        """``({reference: (x, y, angle, mirror)}, {supply or ground: its angles})`` of a drawn sheet, x and y in steps of 1.27 mm."""
        parts, rails = {}, {}
        for symbol in draw.kids(draw.parse(sheet.read_text(encoding="utf-8")), "symbol"):
            values = {str(p[1]): str(p[2]) for p in draw.kids(symbol, "property")}
            x, y, angle = (float(v) for v in draw.kid(symbol, "at")[1:4])
            if values["Reference"].startswith("#PWR"):
                rails.setdefault(values["Value"], set()).add(int(angle))
            else:
                parts[values["Reference"]] = round(x / 1.27), round(y / 1.27), int(angle), draw.word(symbol, "mirror")
        return parts, rails

    def test_equal_channels_at_one_connector_are_drawn_alike(self) -> None:
        parts = {"J1": ("Connector_Generic:Conn_01x05", "HALL", ["+5V", "H1", "H2", "H3", "GND"]), "J2": ("Connector_Generic:Conn_01x05", "MCU", ["+5V", "S1", "S2", "S3", "GND"])}
        for n in (1, 2, 3):
            parts.update({f"R{2 * n - 1}": ("Device:R", "4.7k", ["+5V", f"H{n}"]), f"R{2 * n}": ("Device:R", "1k", [f"H{n}", f"S{n}"]), f"C{n}": ("Device:C", "2.2n", [f"S{n}", "GND"])})
        blocks = [{"id": "hall", "title": "Filters", "parts": ["J1", *(r for r in parts if r[0] in "RC")]}, {"id": "mcu", "title": "To the controller", "parts": ["J2"]}]
        project = make_project(self.tmp, parts)
        with mock.patch.object(lay, "TRIES", (4, 1, 1)):
            made = draw.make(project, self.tmp / "out", self.blocks({"format": draw.FORMAT, "title": "Sensors", "blocks": blocks, "pages": "each"}))
        self.assertEqual(made["problems"], [])
        self.assertSameCircuit(project, made["main"])
        at, _ = self.placed(self.tmp / "out" / "hall.kicad_sch")
        channels = [[at[r] for r in (f"R{2 * n - 1}", f"R{2 * n}", f"C{n}")] for n in (1, 2, 3)]
        shapes = {tuple((x - c[0][0], y - c[0][1], angle, mirror) for x, y, angle, mirror in c) for c in channels}
        self.assertEqual(len(shapes), 1, channels)
        self.assertTrue(len({c[0][0] for c in channels}) == 1 or len({c[0][1] for c in channels}) == 1, channels)  # and in line

    def test_equal_drawings_stand_in_rows_and_columns(self) -> None:
        parts = {"J1": ("Connector_Generic:Conn_01x05", "PORT", [f"IO{n}" for n in range(1, 6)]), **{f"P{n}": ("Connector_Generic:Conn_01x01", "PAD", [f"IO{n}"]) for n in range(1, 6)}}
        blocks = [{"id": "port", "title": "Port", "parts": ["J1"]}, {"id": "pads", "title": "Pads", "parts": [r for r in parts if r[0] == "P"]}]
        made = draw.make(make_project(self.tmp, parts), self.tmp / "out", self.blocks({"format": draw.FORMAT, "title": "Pads", "blocks": blocks, "pages": "each"}))
        self.assertEqual(made["problems"], [])
        at, _ = self.placed(self.tmp / "out" / "pads.kicad_sch")
        self.assertEqual({(angle, mirror) for _, _, angle, mirror in at.values()}, {(0, "")})  # none is turned over because it comes late in the list
        columns, rows = {x for x, *_ in at.values()}, {y for _, y, *_ in at.values()}
        self.assertLessEqual((len(columns) - 1) * len(rows), 5 - 1)
        self.assertLessEqual((len(rows) - 1) * len(columns), 5 - 1)
        read = sorted((y, x) for x, y, *_ in at.values())
        self.assertEqual([(at[f"P{n}"][1], at[f"P{n}"][0]) for n in range(1, 6)], read)  # line by line, in the order of the file

    def test_measured_nets_show_their_names_and_so_do_their_like_in_equal_blocks(self) -> None:
        parts = {"J1": ("Connector_Generic:Conn_01x05", "PORT", ["IN1", "IN2", "OUT1", "OUT2", "GND"])}
        for n in (1, 2):
            parts.update({f"R{2 * n - 1}": ("Device:R", "1k", [f"IN{n}", f"MIDDLE{n}"]), f"R{2 * n}": ("Device:R", "1k", [f"MIDDLE{n}", f"OUT{n}"]), f"C{n}": ("Device:C", "1n", [f"MIDDLE{n}", "GND"])})
        project = make_project(self.tmp, parts)
        ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
        ir["simulation"]["expectations"] = [{"vector": "v(MIDDLE1)"}]
        (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
        blocks = [{"id": "port", "title": "Port", "parts": ["J1"]}, *({"id": f"filter{n}", "title": "Filter", "parts": [f"R{2 * n - 1}", f"R{2 * n}", f"C{n}"]} for n in (1, 2))]
        made = draw.make(project, self.tmp / "out", self.blocks({"format": draw.FORMAT, "title": "Filters", "blocks": blocks, "pages": "each"}))
        self.assertEqual(made["problems"], [])
        self.assertSameCircuit(project, made["main"])
        sheets = [(self.tmp / "out" / f"filter{n}.kicad_sch").read_text(encoding="utf-8") for n in (1, 2)]
        self.assertIn('(label "MIDDLE1"', sheets[0])
        self.assertIn('(label "MIDDLE2"', sheets[1])  # not measured itself, but at the same place
        places = [self.placed(self.tmp / "out" / f"filter{n}.kicad_sch")[0] for n in (1, 2)]
        self.assertEqual([places[0][r] for r in ("R1", "R2", "C1")], [places[1][r] for r in ("R3", "R4", "C2")])

    def test_what_the_main_sheet_shows_between_blocks_has_its_name_also_where_they_share_a_sheet(self) -> None:
        parts = {"J1": ("Connector_Generic:Conn_01x02", "SENSOR", ["IN", "GND"]), "R1": ("Device:R", "1k", ["IN", "MIDDLE"]), "C1": ("Device:C", "1n", ["MIDDLE", "GND"]), "R2": ("Device:R", "1k", ["MIDDLE", "SIGNAL"]),
                 "C2": ("Device:C", "1n", ["SIGNAL", "GND"]), "U1": ("Logic:GATE", "LOGIC", ["SIGNAL", "GND", "OUT", "+5V", "GND"]), "J2": ("Connector_Generic:Conn_01x02", "OUT", ["OUT", "GND"])}
        blocks = [{"id": "filter", "title": "Filter", "in": ["Sensor (J1)"], "parts": ["J1", "R1", "C1", "R2", "C2"]}, {"id": "logic", "title": "Logic", "out": ["Out (J2)"], "parts": ["U1", "J2"]}]
        project = make_project(self.tmp, parts)
        made = draw.make(project, self.tmp / "out", self.blocks({"format": draw.FORMAT, "title": "Filter", "blocks": blocks, "pages": "one"}))
        self.assertSameCircuit(project, made["main"])
        self.assertIn("SIGNAL", made["main"].read_text(encoding="utf-8"))
        sheet = (self.tmp / "out" / "circuit.kicad_sch").read_text(encoding="utf-8")
        self.assertIn('(label "SIGNAL"', sheet)
        self.assertNotIn('(label "MIDDLE"', sheet)

    def test_a_supply_that_others_only_measure_leaves_its_sheet_as_it_comes_in_there(self) -> None:
        two, res, cap = "Connector_Generic:Conn_01x02", "Device:R", "Device:C"
        parts = {"J1": (two, "PANEL", ["+PV", "GND"]), "C1": (cap, "10u", ["+PV", "GND"]), "U1": ("Regulator_Linear:REG", "REG", ["+PV", "GND", "+5V"]), "C2": (cap, "10u", ["+5V", "GND"]),
                 "R1": (res, "100k", ["+PV", "LIGHT"]), "R2": (res, "10k", ["LIGHT", "GND"]), "C3": (cap, "1n", ["LIGHT", "GND"]), "U2": ("Logic:GATE", "LOGIC", ["LIGHT", "GND", "OUT", "+5V", "GND"]), "J2": (two, "OUT", ["OUT", "GND"])}
        blocks = [{"id": "supply", "title": "Supply", "in": ["Panel (J1)"], "parts": ["J1", "C1", "U1", "C2"]}, {"id": "logic", "title": "Logic", "out": ["Out (J2)"], "parts": ["R1", "R2", "C3", "U2", "J2"]}]
        file = {"format": draw.FORMAT, "title": "Light", "blocks": blocks, "pages": "each"}
        project = make_project(self.tmp, parts)
        design = draw.read_design(project)
        book = draw.Book(design, draw.read_plan(self.blocks(file), design), "en")
        self.assertEqual([(book.sheets[name].roles["+PV"], book.sheets[name].ways["+PV"], book.sheets[name].leads["+PV"]) for name in ("supply", "logic")], [("port", "out", "(3)"), ("port", "in", "(2)")])
        self.assertEqual(book.rails["+PV"], "supply")  # on the main sheet it stays one
        made = draw.make(project, self.tmp / "out", self.blocks(file))
        self.assertEqual(made["problems"], [])
        self.assertSameCircuit(project, made["main"])

    def test_ground_points_down_and_a_wired_supply_shows_its_name(self) -> None:
        parts = {"J1": ("Connector_Generic:Conn_01x02", "BATTERY", ["V_BAT", "GND"]), "R1": ("Device:R", "10", ["V_BAT", "+5V"]), "C1": ("Device:C", "1u", ["+5V", "GND"]), "C2": ("Device:C", "1u", ["+5V", "GND"]),
                 "J2": ("Connector_Generic:Conn_01x02", "IN", ["IN", "GND"]), "U1": ("Logic:GATE", "BUFFER", ["IN", "GND", "OUT", "+5V", "GND"]), "J3": ("Connector_Generic:Conn_01x02", "OUT", ["OUT", "GND"])}
        project = make_project(self.tmp, parts)
        ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
        next(net for net in ir["nets"] if net["name"] == "V_BAT")["kind"] = "power"
        (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
        made = draw.make(project, self.tmp / "out")
        self.assertEqual(made["problems"], [])
        self.assertSameCircuit(project, made["main"])
        sheet = self.tmp / "out" / "circuit.kicad_sch"
        at, rails = self.placed(sheet)
        self.assertEqual((at["U1"][2:], rails["GND"], rails["+5V"]), ((0, ""), {0}, {0}))  # pin 2 looks up: a wire leads round to a symbol that stands upright
        self.assertIn('(label "V_BAT"', sheet.read_text(encoding="utf-8"))

    def test_two_channels_with_their_chips_and_one_connector_stand_one_over_the_other(self) -> None:
        project = make_project(self.tmp, STEREO)
        with mock.patch.object(lay, "TRIES", (8, 2, 1)):
            made = draw.make(project, self.tmp / "out", self.blocks(STEREO_BLOCKS))
        self.assertSameCircuit(project, made["main"])
        at, _ = self.placed(self.tmp / "out" / "input-left-right-output.kicad_sch")
        apart = {(at[b][0] - at[a][0], at[b][1] - at[a][1], at[a][2:] == at[b][2:]) for a, b in zip(["C4", "R3", "U2", "R4", "C5", "R5"], ["C6", "R6", "U3", "R7", "C7", "R8"])}
        self.assertEqual((len(apart), {(x, same) for x, _, same in apart}), (1, {(0, True)}), at)
        self.assertTrue(at["J2"][0] < at["C4"][0] < at["U2"][0] < at["C5"][0] < at["J3"][0], at)

    def test_equal_blocks_look_alike_on_sheets_of_their_own_whatever_the_numbers_of_their_parts(self) -> None:
        more = {ref: re.sub(r"\d", r"1\g<0>", ref) for ref in ("C6", "R6", "U3", "R7", "C7", "R8", "C8")}  # C16, R16, U13: names of three letters
        parts = {more.get(ref, ref): part for ref, part in STEREO.items()}
        parts.update({"C51": ("Device:C", "1n", ["HP_L", "GND"]), "C81": ("Device:C", "1n", ["HP_R", "GND"])})
        parts = {ref: (symbol, value, [re.sub("_L$", "_LEFT", re.sub("_R$", "_RIGHT", net)) for net in nets]) for ref, (symbol, value, nets) in parts.items()}
        left, right = ["C4", "R3", "U2", "R4", "C5", "R5", "C51"], ["C16", "R16", "U13", "R17", "C17", "R18", "C81"]
        blocks = [{**b, "parts": {"left": left, "right": right}.get(b["id"], b["parts"])} for b in STEREO_BLOCKS["blocks"]]
        project = make_project(self.tmp, parts)
        with mock.patch.object(lay, "TRIES", (4, 1, 1)):
            made = draw.make(project, self.tmp / "out", self.blocks(STEREO_BLOCKS, blocks=blocks, pages="each"))
        self.assertSameCircuit(project, made["main"])
        (one, _), (two, _) = (self.placed(self.tmp / "out" / f"{name}.kicad_sch") for name in ("left", "right"))
        apart = {(round(two[b][0] - one[a][0], 2), round(two[b][1] - one[a][1], 2), one[a][2:] == two[b][2:]) for a, b in zip(left, right)}
        self.assertEqual((len(apart), {same for _, _, same in apart}), (1, {True}), (one, two))

    def test_equal_blocks_follow_the_one_with_the_widest_names_and_else_the_one_that_it_does_not_fit(self) -> None:
        parts = {ref: (symbol, value, [re.sub("_R$", "_RIGHT", net) for net in nets]) for ref, (symbol, value, nets) in STEREO.items()}
        design, search = draw.read_design(make_project(self.tmp, parts)), lay.search
        plan = draw.read_plan(self.blocks(STEREO_BLOCKS, pages="each"), design)
        for refused, leads in (((), ["right"]), (("left",), ["right", "left"]), (("left", "right"), ["right", "left"])):
            with self.subTest(refused=refused):
                book, tried = draw.Book(design, plan, "en"), []

                def some(groups: list, run: object) -> list:
                    found = search(groups, run)
                    for i, (sheet, _, starts) in enumerate(groups):
                        name = "left" if "U2" in sheet.parts else "right"
                        if any(seed is not None for seed, _ in starts):
                            tried.extend([name] * (name not in tried))  # it looks for an arrangement of its own
                        elif name in refused:
                            found[i] = []  # that of the other has no room for its names
                    return found

                with mock.patch.object(lay, "TRIES", (2, 1, 1)), mock.patch.object(lay, "search", some), mock.patch.object(lay, "named", lambda *args: None):
                    left, right = lay.draw_sheets([(book.sheets[page.id], *book.area(page)[1:], draw.CORNER) for page in book.pages if page.id in ("left", "right")])
                self.assertEqual(tried, leads)
                (one, two) = ([(x - at[0][1], y - at[0][2], *turn) for _, x, y, *turn in at] for at in (sorted(d.shape.parts, key=lambda p: lay.natural(p[0])) for d in (left, right)))
                self.assertEqual((len(one), len(two)), (6, 6))
                if len(refused) < 2:
                    self.assertEqual(one, two)

    def test_an_amplifier_stands_as_in_a_textbook(self) -> None:
        project = make_project(self.tmp, AMPLIFIER)
        with mock.patch.object(lay, "TRIES", (8, 2, 1)):
            made = draw.make(project, self.tmp / "out", self.blocks(AMPLIFIER_BLOCKS, pages="each"))
        self.assertSameCircuit(project, made["main"])
        at, _ = self.placed(self.tmp / "out" / "amp.kicad_sch")
        self.assertIn(at["C3"][2], (90, 270), at)  # a signal passes through it: it lies
        self.assertEqual({at[r][2] % 180 for r in ("R1", "R2", "R4")}, {0}, at)  # branches to a supply and to ground stand
        self.assertEqual((at["R1"][0], at["R1"][1] < at["R2"][1]), (at["R2"][0], True), at)  # the divider: one over the other
        self.assertTrue(at["J2"][0] < at["C3"][0] < at["R1"][0] < at["U2"][0] < at["J3"][0], at)
        at, _ = self.placed(self.tmp / "out" / "supply.kicad_sch")
        self.assertTrue(at["J1"][0] < at["C1"][0] < at["U1"][0] < at["C2"][0], at)  # each capacitor on its side of the regulator

    def test_what_hangs_on_the_input_supply_of_a_chip_belongs_to_its_left(self) -> None:
        parts = {"J1": ("Connector_Generic:Conn_01x02", "PANEL", ["+PV", "GND"]), "D1": ("Device:LED", "DIODE", ["VIN", "+PV"]), "C1": ("Device:C", "10u", ["VIN", "GND"]),
                 "U1": ("Logic:GATE", "CHARGER", ["GND", "GND", "FULL", "VIN", "GND"]), "R1": ("Device:R", "1k", ["VIN", "LAMP"]), "D2": ("Device:LED", "GREEN", ["FULL", "LAMP"])}
        design, found, order = draw.read_design(make_project(self.tmp, parts)), [], lay.flow_pairs
        book = draw.Book(design, draw.own_plan(design), "en")
        with mock.patch.object(lay, "flow_pairs", lambda *args: found.append(order(*args)) or found[-1]):
            lay.draw_sheets([(book.sheets[page.id], *book.area(page)[1:], draw.CORNER) for page in book.pages])
        self.assertTrue(found)
        for pairs in found:
            self.assertTrue({("D1", "U1"), ("C1", "U1")} <= set(pairs), pairs)  # also where a lamp leads from its output back to that supply

    def test_a_bypass_capacitor_stands_at_the_supply_pin_of_its_chip(self) -> None:
        def two(name: str, value: str, net: str) -> dict:
            return {name: ("Connector_Generic:Conn_01x02", value, [net, "GND"])}

        parts = {**two("J1", "5 V", "+5V"), "C9": ("Device:C", "100u", ["+5V", "GND"]), **two("J2", "IN", "IN"), "U1": ("Logic:GATE", "GATE", ["IN", "IN", "MID", "+5V", "GND"]),
                 "R1": ("Device:R", "10k", ["MID", "END"]), "U2": ("Logic:GATE", "GATE", ["END", "END", "OUT", "+5V", "GND"]), **two("J3", "OUT", "OUT"),
                 "C1": ("Device:C", "100n", ["+5V", "GND"]), "C2": ("Device:C", "100n", ["GND", "+5V"])}
        blocks = [{"id": "supply", "title": "Supply", "in": ["Adapter (J1)"], "parts": ["J1", "C9"]},
                  {"id": "logic", "title": "Logic", "in": ["In (J2)"], "out": ["Out (J3)"], "parts": ["J2", "U1", "R1", "U2", "J3", "C1", "C2"]}]
        project = make_project(self.tmp, parts)
        file = self.blocks({"format": draw.FORMAT, "title": "Logic", "blocks": blocks, "pages": "each"})
        self.assertEqual(self.drawn(project, file), (True, None))  # nothing tells whose they are: side by side
        ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
        pins = [(("C1", "2"), ("U1", "5")), (("C1", "1"), ("U2", "4")), (("C2", "2"), ("U1", "4")), (("R1", "2"), ("U2", "1")), (("C9", "1"), ("U1", "4"))]  # by what is written last, not by the numbers
        ir["topology"]["pin_associations"] = [{end: {"component_ref": ref, "pin_number": pin} for end, (ref, pin) in zip(("terminal", "ic_pin"), pair)} for pair in pins]
        (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
        self.assertEqual(self.drawn(project, file), (False, {"C1": "U2", "C2": "U1"}))
        real = lay.draw_sheets

        def crowded(jobs: list, run=map) -> list:
            drawings = real(jobs, run)
            for (sheet, *_), drawing in zip(jobs, drawings):
                drawing.size = (999, 999) if sheet.serves else drawing.size
            return drawings

        with mock.patch.object(lay, "draw_sheets", crowded):  # where the sheet has no room for that, they share a place
            self.assertEqual(self.drawn(project, file), (True, None))

    def drawn(self, project: Path, file: Path) -> tuple:
        """Whether C1 and C2 of the test above stand side by side, and the chip beside which each of them stands."""
        made = draw.make(project, self.tmp / "out", file)
        self.assertEqual(made["problems"], [])
        self.assertSameCircuit(project, made["main"])
        at, _ = self.placed(self.tmp / "out" / "logic.kicad_sch")
        near = {c: {u: abs(at[c][0] - at[u][0]) + abs(at[c][1] - at[u][1]) for u in ("U1", "U2")} for c in ("C1", "C2")}
        chips = {c: min(far, key=far.get) for c, far in near.items() if min(far.values()) < lay.ASIDE + 10}
        beside = at["C1"][1] == at["C2"][1] and abs(at["C1"][0] - at["C2"][0]) < 16
        return beside, None if beside else chips

    def test_a_bypass_capacitor_stands_at_its_chip_also_where_a_wire_brings_the_supply(self) -> None:
        plug, cap, res, gate = "Connector_Generic:Conn_01x02", "Device:C", "Device:R", "Logic:GATE"  # a small circuit on one sheet
        parts = {"J1": (plug, "5 V", ["+5V", "GND"]), "C1": (cap, "10u", ["+5V", "GND"]), "J2": (plug, "IN", ["IN", "GND"]), "R1": (res, "10k", ["IN", "A"]), "C2": (cap, "1n", ["A", "GND"]),
                 "R2": (res, "10k", ["+5V", "B"]), "R3": (res, "10k", ["B", "GND"]), "U1": (gate, "GATE", ["A", "B", "OUT", "+5V", "GND"]), "C3": (cap, "100n", ["+5V", "GND"]), "J3": (plug, "OUT", ["OUT", "GND"])}
        project = make_project(self.tmp, parts)
        ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
        ir["topology"]["pin_associations"] = [{"terminal": {"component_ref": ref, "pin_number": "1"}, "ic_pin": {"component_ref": "U1", "pin_number": "4"}} for ref in ("C1", "C3")]
        (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
        blocks = [{"id": "supply", "title": "Supply", "in": ["Adapter (J1)"], "parts": ["J1", "C1"]},
                  {"id": "logic", "title": "Logic", "in": ["In (J2)"], "out": ["Out (J3)"], "parts": ["J2", "R1", "C2", "R2", "R3", "U1", "C3", "J3"]}]
        file, design = self.blocks({"format": draw.FORMAT, "title": "Logic", "blocks": blocks, "pages": "one"}), draw.read_design(project)
        sheet, = draw.Book(design, draw.read_plan(file, design), "en").sheets.values()
        self.assertEqual(sheet.roles["+5V"], "line")  # one chip only
        made = draw.make(project, self.tmp / "out", file)
        self.assertEqual(made["problems"], [])
        self.assertSameCircuit(project, made["main"])
        at, _ = self.placed(self.tmp / "out" / "circuit.kicad_sch")
        far = {ref: abs(at[ref][0] - at["U1"][0]) + abs(at[ref][1] - at["U1"][1]) for ref in at}
        self.assertLess(far["C3"], 24, at)
        self.assertLess(far["C3"], far["C1"], at)  # which the file associates with that chip too, but gave to the block of the supply

    def test_on_the_sheet_of_the_supply_too_every_bypass_capacitor_stands_at_its_own_of_several_chips(self) -> None:
        plug, nets, numbers = "Connector_Generic:Conn_01x02", ("IN", "A", "B", "OUT"), (1, 2, 3)
        parts = {"J1": (plug, "5 V", ["+5V", "GND"]), "J2": (plug, "IN", ["IN", "GND"]), "J3": (plug, "OUT", ["OUT", "GND"]),
                 **{f"U{n}": ("Logic:GATE", "GATE", [nets[n - 1], nets[n - 1], nets[n], "+5V", "GND"]) for n in numbers}, **{f"C{n}": ("Device:C", "100n", ["+5V", "GND"]) for n in numbers}}
        project = make_project(self.tmp, parts)
        blocks = self.blocks({"format": draw.FORMAT, "title": "Chain", "pages": "one", "blocks": [
            {"id": "supply", "title": "Supply", "in": ["Adapter (J1)"], "parts": ["J1"]},
            {"id": "chain", "title": "Chain", "in": ["In (J2)"], "out": ["Out (J3)"], "parts": ["J2", "J3", *(f"{kind}{n}" for n in numbers for kind in "UC")]}]})
        ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
        for whose, role in (((), "line"), ((2,), "supply"), ((1, 2, 3), "supply")):  # at a wire that several share nothing would tell whose is whose
            ir["topology"]["pin_associations"] = [{"terminal": {"component_ref": f"C{n}", "pin_number": "1"}, "ic_pin": {"component_ref": f"U{chip}", "pin_number": "4"}} for n, chip in zip(numbers, whose)]
            (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
            design = draw.read_design(project)
            sheet, = draw.Book(design, draw.read_plan(blocks, design), "en").sheets.values()
            self.assertEqual(sheet.roles["+5V"], role, whose)
        made = draw.make(project, self.tmp / "out", blocks)
        self.assertEqual(made["problems"], [])
        self.assertSameCircuit(project, made["main"])
        at, _ = self.placed(self.tmp / "out" / "circuit.kicad_sch")
        pin = {ref: (x + end[0], y + end[1]) for ref, (x, y, rot, mirror) in at.items() if ref[0] in "UC"
               for end, _ in [draw.read_symbol(symbol_text(parts[ref][0])).placed(rot, mirror)[0]["4" if ref[0] == "U" else "1"]]}
        for n in numbers:
            far = {m: abs(pin[f"C{n}"][0] - pin[f"U{m}"][0]) + 2 * abs(pin[f"C{n}"][1] - pin[f"U{m}"][1]) for m in numbers}
            self.assertEqual(min(far, key=far.get), n, at)

    def test_whose_bypass_capacitor_it_is_when_the_design_file_does_not_say(self) -> None:
        plug, cap, gate = "Connector_Generic:Conn_01x02", "Device:C", "Logic:GATE"
        parts = {"J1": (plug, "5 V", ["+5V", "GND"]), "C1": (cap, "10u", ["+5V", "GND"]),  # nobody's: the block has a connector only
                 "U1": (gate, "GATE", ["IN", "IN", "ON", "+5V", "GND"]), "R1": ("Device:R", "10k", ["+5V", "IN"]), "C2": (cap, "100n", ["+5V", "GND"]), "C3": (cap, "1n", ["IN", "GND"]),  # the only chip; a filter
                 "Q1": ("Transistor_FET:Q_NMOS", "FET", ["ON", "+5V", "OUT"]), "C4": (cap, "10u", ["GND", "+5V"]), "J2": (plug, "OUT", ["OUT", "GND"]),  # the only transistor
                 "U2": (gate, "GATE", ["OUT", "OUT", "A", "+5V", "GND"]), "U3": (gate, "GATE", ["A", "A", "B", "+5V", "GND"]), "C5": (cap, "100n", ["+5V", "GND"]), "J3": (plug, "B", ["B", "GND"])}  # one of two
        blocks = [{"id": name, "title": name, "parts": refs.split()} for name, refs in (("supply", "J1 C1"), ("logic", "U1 R1 C2 C3"), ("switch", "Q1 C4 J2"), ("two", "U2 U3 C5 J3"))]
        design = draw.read_design(make_project(self.tmp, parts))
        for pages in ("each", [["supply"], ["logic", "switch", "two"]]):
            book = draw.Book(design, draw.read_plan(self.blocks({"format": draw.FORMAT, "title": "Logic", "blocks": blocks, "pages": pages}), design), "en")
            found: dict = {}
            for sheet in book.sheets.values():
                found.update(sheet.serves)
            self.assertEqual(found, {"C2": ("U1", "4"), "C4": ("Q1", "2")}, pages)  # by the blocks, also where they share a sheet
        for (chip, number), serves in ((("C4", "2"), {"C2": ("U1", "4"), "C4": ("Q1", "2")}),  # that is no chip, and C4 has its own place
                                       (("U2", "4"), {"C4": ("Q1", "2")})):  # a chip of another block: then nobody guesses one here
            design.ir["topology"]["pin_associations"] = [{"terminal": {"component_ref": "C2", "pin_number": "1"}, "ic_pin": {"component_ref": chip, "pin_number": number}}]
            self.assertEqual(next(sheet.serves for sheet in draw.Book(design, book.plan, "en").sheets.values() if "U1" in sheet.parts), serves)

    def test_a_label_for_another_sheet_does_not_hide_a_joint(self) -> None:
        parts = {"J1": ("Connector_Generic:Conn_01x02", "SENSOR", ["IN", "GND"]), "R1": ("Device:R", "1k", ["IN", "SIGNAL"]), "C1": ("Device:C", "1n", ["SIGNAL", "GND"]),
                 "U1": ("Logic:GATE", "LOGIC", ["SIGNAL", "GND", "OUT", "+5V", "GND"]), "J2": ("Connector_Generic:Conn_01x02", "OUT", ["OUT", "GND"])}
        blocks = [{"id": "filter", "title": "Filter", "in": ["Sensor (J1)"], "parts": ["J1", "R1", "C1"]}, {"id": "logic", "title": "Logic", "out": ["Out (J2)"], "parts": ["U1", "J2"]}]
        project = make_project(self.tmp, parts)
        made = draw.make(project, self.tmp / "out", self.blocks({"format": draw.FORMAT, "title": "Filter", "blocks": blocks, "pages": "each"}))
        self.assertSameCircuit(project, made["main"])
        tree = draw.parse((self.tmp / "out" / "filter.kicad_sch").read_text(encoding="utf-8"))
        label, = [[float(v) for v in draw.kid(node, "at")[1:3]] for node in draw.kids(tree, "global_label")]
        joint, = [[float(v) for v in draw.kid(node, "at")[1:]] for node in draw.kids(tree, "junction")]  # resistor, capacitor and label
        wires = [[[float(v) for v in p[1:]] for p in draw.kids(draw.kid(wire, "pts"), "xy")] for wire in draw.kids(tree, "wire")]
        wire, = [wire for wire in wires if label in wire]
        self.assertEqual((label != joint, wire[0][1]), (True, wire[1][1]))  # one wire leads to it, straight into its frame

    def test_words_stand_beside_their_parts_and_touch_nothing(self) -> None:
        captions = {"U2": "48배로 키움", "J2,C3": "마이크 입력"}
        project = make_project(self.tmp, AMPLIFIER)
        for pages, titles in (("one", ["전원", "증폭기"]), ("each", [])):  # blocks that share a sheet get their titles there as well
            file = self.blocks(AMPLIFIER_BLOCKS, pages=pages, captions=captions)
            design = draw.read_design(project)
            plan = draw.read_plan(file, design)
            book, words = draw.Book(design, plan, "ko"), []
            belongs = {"48배로 키움": {"U2"}, "마이크 입력": {"J2", "C3"}, **{b.title: set(b.parts) for b in plan.blocks}}
            for page, drawing in zip(book.pages, lay.draw_sheets([(book.sheets[p.id], *book.area(p)[1:], draw.CORNER) for p in book.pages])):
                shape, taken = drawing.shape, []
                busy = shape.solid | shape.print | {node for _, *line in drawing.wires for node in lay.run_of(*line)}
                boxes = {ref: lay.shifted(book.sheets[page.id].parts[ref].symbol.placed(rot, mirror)[1], x, y) for ref, x, y, rot, mirror in shape.parts}
                for lines, size, x, y in book.captions(page, drawing):
                    box = x, y, x + max(dia.width_of(line, size, True) for line in lines) / lay.CELL, y + dia.line_of(size) * len(lines)
                    self.assertEqual(lay.nodes_in(box, 0.4) & busy, set(), lines)
                    self.assertTrue(0 <= box[0] and 0 <= box[1] and box[2] <= book.area(page)[1] and box[3] <= book.area(page)[2], lines)
                    self.assertFalse(any(dia.meet(box, other) for other in taken), lines)
                    self.assertIn(min(boxes, key=lambda ref: lay.gap_of(box, boxes[ref])), belongs[" ".join(lines)], lines)
                    taken.append(box)
                    words.append(" ".join(lines))
            self.assertEqual((sorted(words), book.wordless), (sorted([*captions.values(), *titles]), []))
            made = draw.make(project, self.tmp / pages, file)
            self.assertSameCircuit(project, made["main"])
            self.assertEqual(json.loads((self.tmp / pages / "blocks.json").read_text(encoding="utf-8"))["captions"], {"U2": "48배로 키움", "J2 C3": "마이크 입력"})

    def test_words_without_a_place_are_named(self) -> None:
        design = draw.read_design(make_project(self.tmp, AMPLIFIER))
        book = draw.Book(design, draw.read_plan(self.blocks(AMPLIFIER_BLOCKS, pages="each", captions={"U2": "48배로 키움"}), design), "ko")
        drawing = lay.draw_sheets([(book.sheets["amp"], *book.area(book.pages[1])[1:], draw.CORNER)])[0]
        drawing.shape.print |= {(x, y) for x in range(230) for y in range(160)}
        self.assertEqual((book.captions(book.pages[1], drawing), book.wordless), ([], ["amp: no room beside its parts for the words '48배로 키움'"]))

    def test_a_half_bridge_stands_in_one_line(self) -> None:
        parts = {"J1": ("Connector_Generic:Conn_01x05", "PORT", ["VIN", "HIGH", "LOW", "PHASE", "GND"]), "R1": ("Device:R", "10", ["HIGH", "GATE_H"]), "R2": ("Device:R", "10", ["LOW", "GATE_L"]),
                 "Q1": ("Transistor_FET:Q_NMOS", "FET", ["GATE_H", "VIN", "PHASE"]), "Q2": ("Transistor_FET:Q_NMOS", "FET", ["GATE_L", "PHASE", "GND"]), "C1": ("Device:C", "1u", ["VIN", "GND"])}
        blocks = [{"id": "port", "title": "Port", "in": ["Port (J1)"], "parts": ["J1", "C1"]}, {"id": "bridge", "title": "Half bridge", "parts": ["R1", "R2", "Q1", "Q2"]}]
        project = make_project(self.tmp, parts)
        with mock.patch.object(lay, "TRIES", (8, 2, 1)):
            made = draw.make(project, self.tmp / "out", self.blocks({"format": draw.FORMAT, "title": "Bridge", "blocks": blocks, "pages": "each"}))
        self.assertSameCircuit(project, made["main"])
        at, rails = self.placed(self.tmp / "out" / "bridge.kicad_sch")
        self.assertEqual((at["Q1"][0], at["Q1"][2:]), (at["Q2"][0], at["Q2"][2:]), at)
        self.assertLess(at["Q1"][1], at["Q2"][1], at)
        self.assertEqual(({at[r][2] % 180 for r in ("R1", "R2")}, rails), ({90}, {"VIN": {0}, "GND": {0}}), (at, rails))

    def test_what_keeps_a_transistor_off_stands_beside_it(self) -> None:
        parts = {"J1": ("Connector_Generic:Conn_01x05", "PORT", ["VIN", "HIGH", "LOW", "PHASE", "GND"]), "R1": ("Device:R", "10", ["HIGH", "GATE"]), "R2": ("Device:R", "22k", ["PHASE", "GATE"]),
                 "D1": ("Device:LED", "12V", ["PHASE", "GATE"]), "C1": ("Device:C", "1n", ["GATE", "PHASE"]), "Q1": ("Transistor_FET:Q_NMOS", "FET", ["GATE", "VIN", "PHASE"]),
                 "Q2": ("Transistor_FET:Q_NMOS", "FET", ["LOW", "PHASE", "GND"])}
        design = draw.read_design(make_project(self.tmp, parts))
        sheet, = draw.Book(design, draw.own_plan(design), "en").sheets.values()
        for ref, angle in (("R1", None), ("R2", 180), ("D1", 90), ("C1", None)):  # the gate above the source; a resistor before the gate may lie
            (two,), _ = lay.reduce_two(sheet, [ref])
            costs = sorted((shape.cost, shape.parts[0][3]) for shape in lay.two_shapes(sheet, two))
            self.assertEqual(costs[0][1] == angle and costs[0][0] + 10 < costs[1][0], angle is not None, (ref, costs))

    def test_a_transistor_stands_with_the_end_towards_ground_below_also_where_the_load_is_at_a_connector(self) -> None:
        fet = "Transistor_FET:Q_NMOS"  # its pin 2 is at the top, its pin 3 at the bottom
        parts = {"J1": ("Connector_Generic:Conn_01x02", "LAMP", ["+5V", "LAMP-"]), "Q1": (fet, "LOW SIDE", ["G1", "LAMP-", "SENSE"]), "R1": ("Device:R", "0.1", ["SENSE", "GND"]),
                 "J2": ("Connector_Generic:Conn_01x02", "MOTOR", ["MOTOR+", "GND"]), "Q2": (fet, "HIGH SIDE", ["G2", "MOTOR+", "FUSED"]), "R2": ("Device:R", "0.1", ["+5V", "FUSED"]),
                 "J3": ("Connector_Generic:Conn_01x02", "12 V", ["VIN", "GND"]), "Q3": (fet, "TURNED BATTERY", ["G3", "VIN", "AFTER"]), "R3": ("Device:R", "10", ["AFTER", "LOAD"]), "R4": ("Device:R", "1k", ["LOAD", "GND"])}
        design = draw.read_design(make_project(self.tmp, parts))
        sheet = next(iter(draw.Book(design, draw.own_plan(design), "en").sheets.values()))
        sheet.roles.update(VIN="wire")  # as where a wire leads from the connector to the transistor
        for ref, wrong in (("Q1", 180), ("Q2", 0), ("Q3", 180)):
            found = {(angle, mirror) for angle in (0, 90, 180, 270) for mirror in ("", "y") if lay.overturned(sheet, sheet.parts[ref], angle, mirror)}
            self.assertEqual(found, {(wrong, ""), (wrong, "y")}, ref)

    def test_the_lower_end_of_a_switched_load_is_no_negative_supply(self) -> None:
        two, fet, res = "Connector_Generic:Conn_01x02", "Transistor_FET:Q_NMOS", "Device:R"
        fan = {"J1": (two, "12 V", ["+12V", "GND"]), "C1": ("Device:C", "100u", ["+12V", "GND"]), "J2": (two, "PWM", ["PWM", "GND"]), "R1": (res, "100", ["PWM", "GATE"]),
               "Q1": (fet, "FET", ["GATE", "FAN-", "GND"]), "D1": ("Device:LED", "SS34", ["+12V", "FAN-"]), "J3": (two, "FAN", ["+12V", "FAN-"])}
        sensed = {**fan, "Q1": (fet, "FET", ["GATE", "FAN-", "SENSE"]), "R2": (res, "0.1", ["SENSE", "GND"])}
        one_plug = {**{ref: part for ref, part in fan.items() if ref not in ("J1", "J3")}, "J1": ("Connector_Generic:Conn_01x05", "ALL", ["+12V", "GND", "+12V", "FAN-", "GND"])}
        battery = {"J1": (two, "CELL", ["FAN+", "FAN-"]), "Q1": (fet, "FET", ["GATE", "FAN-", "GND"]), "R1": (res, "1k", ["FAN+", "GATE"]), "C1": ("Device:C", "1u", ["FAN+", "FAN-"]), "R3": (res, "1k", ["FAN+", "GND"])}
        follower = {**fan, "Q1": (fet, "FET", ["GATE", "FAN-", "OUT"]), "R2": (res, "1k", ["OUT", "GND"])}
        for parts, low in ((fan, False), (sensed, False), (one_plug, False), (battery, True), (follower, True)):
            with tempfile.TemporaryDirectory() as folder:
                project = make_project(Path(folder), parts)
                ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
                for net in ir["nets"]:
                    if net["name"].startswith("FAN"):
                        net["kind"] = "power"  # for the width of its tracks
                (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
                design = draw.read_design(project)
                rails = draw.supplies_of(design, draw.own_plan(design))
                self.assertEqual((rails.get("FAN-"), draw.switched_low(design, "FAN-")), ("negative" if low else None, parts is not follower), parts)
        made = draw.make(make_project(self.tmp, sensed), self.tmp / "out")
        self.assertEqual(made["problems"], [])
        self.assertEqual(self.placed(self.tmp / "out" / "circuit.kicad_sch")[0]["Q1"][2], 0)  # it stands, its drain above

    def test_a_net_that_leads_nowhere_shows_its_name(self) -> None:
        parts = {**AMPLIFIER, "J9": ("Connector_Generic:Conn_01x02", "SPARE", ["SPARE", "GND"])}
        project = make_project(self.tmp, parts)
        made = draw.make(project, self.tmp / "out")
        self.assertEqual(made["problems"], [])
        labels = [name for path in made["files"] if path.suffix == ".kicad_sch" for name in re.findall(r'\((?:global_|hierarchical_)?label "([^"]*)"', path.read_text(encoding="utf-8"))]
        self.assertEqual(labels.count("SPARE"), 1)

    def test_a_signal_at_very_many_pins_is_shown_by_its_name(self) -> None:
        for keys, role in ((10, "wire"), (draw.MANY + 1, "tag")):
            with tempfile.TemporaryDirectory() as folder:
                parts = {f"R{i}": ("Device:R", "1k", [f"K{i}", "COMMON"]) for i in range(1, keys + 1)}
                design = draw.read_design(make_project(Path(folder), parts))
                sheet = next(iter(draw.Book(design, draw.own_plan(design), "en").sheets.values()))
                self.assertEqual(sheet.roles["COMMON"], role)

    def test_a_wire_that_goes_a_long_way_round_is_given_up_for_a_name(self) -> None:
        design = draw.read_design(make_project(self.tmp, AMPLIFIER))
        sheet = draw.Book(design, draw.read_plan(self.blocks(AMPLIFIER_BLOCKS, pages="each"), design), "ko").sheets["amp"]
        self.assertEqual(sheet.roles["MIC"], "wire")
        for points, names in (([(0, 0), (0, -30), (20, -30), (20, 0)], {"MIC": "tag"}), ([(0, 0), (0, -20), (20, -20), (20, 0)], {}), ([(0, 0), (120, 0)], {})):  # round, less so, straight
            shape = lay.Shape(ends=[("MIC", 0, *points[0], lay.UP), ("MIC", 1, *points[-1], lay.UP)])
            self.assertEqual(lay.knots(sheet, lay.Drawing(shape, [("MIC", *a, *b) for a, b in zip(points, points[1:])], [], (1, 1))), names, points)

    def test_a_knot_is_cut_at_the_largest_part_and_the_small_ones_stay_together(self) -> None:
        project = make_project(self.tmp, AMPLIFIER)
        design = draw.read_design(project)
        plan = draw.read_plan(self.blocks(AMPLIFIER_BLOCKS, pages="each"), design)
        sheet = draw.Book(design, plan, "ko").sheets["amp"]
        for roles, cuts in (({"MIC": "tag", "BIAS": "cut"}, {"BIAS": {"U2"}}), ({"MIC": "tag", "BIAS": "tag"}, {})):  # MIC has two pins: no wire would be left
            hopeless = lay.Drawing(lay.Shape(), [], [], (1, 1), bad=["MIC", "BIAS"])
            self.assertEqual(lay.knots(sheet, hopeless), roles)  # and when that does not help either, all pins have the name
            sheet.show(roles)
            self.assertEqual((sheet.cuts, sheet.roles["MIC"], sheet.roles["BIAS"]), (cuts, "tag", "wire" if cuts else "tag"))
            sheet.roles["MIC"] = "wire"

        def once(sheet: lay.Sheet, drawing: lay.Drawing) -> dict:
            return {"BIAS": "cut"} if "BIAS" in sheet.roles and not sheet.cuts else {}

        with mock.patch.object(lay, "knots", once), mock.patch.object(lay, "TRIES", (6, 1, 1)):
            made = draw.make(project, self.tmp / "out", self.blocks(AMPLIFIER_BLOCKS, pages="each"))
        self.assertSameCircuit(project, made["main"])
        path = self.tmp / "out" / "amp.kicad_sch"
        self.assertEqual(path.read_text(encoding="utf-8").count('(label "BIAS"'), 2)  # at the pin of the chip, and where the divider leads there
        at, _ = self.placed(path)
        self.assertEqual((at["R1"][0], at["R1"][1] < at["R2"][1]), (at["R2"][0], True), at)  # the divider: one over the other as before

    def test_where_a_net_is_cut(self) -> None:
        def sheet(*refs: str) -> lay.Sheet:
            count = {"U1": 32, "U2": 16, "U3": 5, "J1": 5, "J2": 2, "Q1": 3}
            return lay.Sheet({ref: lay.Part(ref, lay.Symbol("Made:UP", [lay.Pin(str(n), "passive", 0, 2 * n, lay.LEFT) for n in range(count.get(ref, 2))], (0, 0, 8, 40)), {"0": "NET"})
                              for ref in refs}, {"NET": "wire"})

        for refs, large in (("U1 R1 R2 C1", {"U1"}), ("U1 J1 C1", {"U1"}),  # a divider; a reset line, whose capacitor stays with the plug
                            ("U1 U2 R1 R2", {"U1", "U2"}), ("U1 U2 R1", {"U1"}),  # a bus and its resistors
                            ("U1 J1 U2", set()), ("U1 J1 J2", set()), ("U1 R1", set()), ("J2 R1", set()),  # nothing small, or nothing that would stay joined
                            ("U1 J2 R1 C1", {"U1"}), ("U3 R1 R2", {"U3"}), ("Q1 R1 R2", {"Q1"}), ("U1 Q1 R1", {"U1"})):
            with self.subTest(refs=refs):
                self.assertEqual(sheet(*refs.split()).cut_at("NET"), large)

    def test_between_a_large_chip_and_a_connector_names_take_the_place_of_wires_with_many_corners(self) -> None:
        def pins(count: int) -> list:
            return [lay.Pin(str(n), "bidirectional", 0, 2 * n, lay.LEFT) for n in range(1, count + 1)]

        steps = [(0, 0), (6, 0), (6, 8), (12, 8), (12, 20)]
        for chip, connector, names in ((16, 5, {"A": "tag", "B": "tag"}), (16, 3, {}), (8, 5, {})):  # a small one leaves the reader no search
            with self.subTest(chip=chip, connector=connector):
                nets = {"1": "A", "2": "B"}
                parts = {ref: lay.Part(ref, lay.Symbol("Made:UP", pins(count), (0, 0, 8, 40)), nets) for ref, count in (("U1", chip), ("J1", connector))}
                sheet = lay.Sheet(parts, {"A": "wire", "B": "wire"})
                shape = lay.Shape(ends=[(net, i, *point, lay.LEFT) for net in "AB" for i, point in enumerate((steps[0], steps[-1]))])
                wires = [("A", *a, *b) for a, b in zip(steps, steps[1:])] + [("B", 30, 0, 40, 0)]
                self.assertEqual(lay.knots(sheet, lay.Drawing(shape, wires, [], (1, 1))), names)

    def test_ground_pins_between_others_get_symbols_that_stand_upright(self) -> None:
        parts = {"J1": ("Connector_Generic:Conn_01x05", "ISP", ["A", "GND", "B", "GND", "C"]), **{f"R{i}": ("Device:R", "1k", [net, "GND"]) for i, net in enumerate("ABC", 1)}}
        project = make_project(self.tmp, parts)
        blocks = [{"id": "plug", "title": "Plug", "in": ["ISP (J1)"], "parts": ["J1"]}, {"id": "loads", "title": "Loads", "parts": ["R1", "R2", "R3"]}]
        made = draw.make(project, self.tmp / "out", self.blocks({"format": draw.FORMAT, "title": "Plug", "blocks": blocks, "pages": "each"}))
        self.assertSameCircuit(project, made["main"])
        self.assertEqual(self.placed(self.tmp / "out" / "plug.kicad_sch")[1], {"GND": {0}})  # beyond the names of the pins beside them

    def test_flags_stand_in_a_row_at_the_lower_left_each_on_a_named_net(self) -> None:
        project = make_project(self.tmp, AMPLIFIER)
        for pages in ("one", "each"):
            flags = Netlist(draw.make(project, self.tmp / "out", self.blocks(AMPLIFIER_BLOCKS, pages=pages))["main"]).flags
            self.assertEqual(sorted(net for net, *_ in flags), ["GND", "VIN"])  # +5V has an output pin, and two flags on one net are an error
            self.assertEqual(len({y for _, _, y in flags}), 1, flags)
            self.assertTrue(all(x < 100 and y > 170 for _, x, y in flags), flags)

    def test_the_page_number_stays_clear_of_a_long_title(self) -> None:
        design = draw.read_design(make_project(self.tmp, AMPLIFIER))
        corners = set()
        for title in ("N" * n for n in range(16, 32)):
            blocks = [{"id": b["id"], "title": title, "parts": b["parts"]} for b in AMPLIFIER_BLOCKS["blocks"]]
            plan = draw.read_plan(self.blocks({"format": draw.FORMAT, "title": "Demo", "blocks": blocks, "pages": "each"}), design)
            texts = []
            for node in draw.kids(draw.parse(draw.Book(design, plan, "en").main()[0]), "text"):
                effects, (x, y) = draw.kid(node, "effects"), [float(v) for v in draw.kid(node, "at")[1:3]]
                size, justify = float(draw.kid(draw.kid(effects, "font"), "size")[1]), draw.kid(effects, "justify") or []
                wide, high = dia.width_of(node[1], size, False), size * (node[1].count("\n") + 1)
                left, top = x - (wide if "right" in justify else 0 if "left" in justify else wide / 2), y - (high if "bottom" in justify else 0)
                texts.append((node[1], left, top, left + wide, top + high))
                if node[1].startswith("page "):
                    corners.add("bottom" if "bottom" in justify else "top")
            for page, x0, y0, x1, y1 in (t for t in texts if t[0].startswith("page ")):
                near = [t[0] for t in texts if t[0] != page and t[1] < x1 + 0.5 and x0 < t[3] + 0.5 and t[2] < y1 + 0.5 and y0 < t[4] + 0.5]
                self.assertEqual(near, [], title)
        self.assertEqual(corners, {"top", "bottom"})

    def test_equal_blocks_stand_in_one_column_of_the_main_sheet(self) -> None:
        parts = {"J1": ("Connector_Generic:Conn_01x05", "MCU", ["S1", "S2", "S3", "+5V", "GND"])}
        for n in (1, 2, 3):
            parts.update({f"R{2 * n - 1}": ("Device:R", "1k", [f"S{n}", f"G{n}"]), f"R{2 * n}": ("Device:R", "10k", [f"G{n}", "GND"]), f"Q{n}": ("Transistor_FET:Q_NMOS", "FET", [f"G{n}", f"OUT{n}", "GND"]),
                          f"J{n + 1}": ("Connector_Generic:Conn_01x02", f"LAMP {n}", ["+5V", f"OUT{n}"])})
        blocks = [{"id": "mcu", "title": "Controller", "in": ["MCU (J1)"], "parts": ["J1"]},
                  *({"id": f"lamp{n}", "title": f"Lamp {n}", "out": [f"Lamp {n} (J{n + 1})"], "parts": [f"R{2 * n - 1}", f"R{2 * n}", f"Q{n}", f"J{n + 1}"]} for n in (1, 2, 3))]
        design = draw.read_design(make_project(self.tmp, parts))
        book = draw.Book(design, draw.read_plan(self.blocks({"format": draw.FORMAT, "title": "Lamps", "blocks": blocks, "pages": "each"}), design), "en")
        with mock.patch.object(dia, "draw", wraps=dia.draw) as drawn:
            book.main()
        boxes = {b.id: (b.x, b.y) for b in dia.draw(*drawn.call_args[0]).boxes}
        self.assertEqual(len({boxes[f"lamp{n}"][0] for n in (1, 2, 3)}), 1, boxes)
        self.assertEqual([boxes[f"lamp{n}"][1] for n in (1, 2, 3)], sorted(boxes[f"lamp{n}"][1] for n in (1, 2, 3)))
        self.assertLess(boxes["mcu"][0], boxes["lamp1"][0])

    def test_every_wire_and_pin_is_on_the_grid_the_input_at_the_left_and_the_output_at_the_right(self) -> None:
        project = make_project(self.tmp, AMPLIFIER)
        made = draw.make(project, self.tmp / "out", self.blocks(AMPLIFIER_BLOCKS))
        tree = draw.parse((self.tmp / "out" / "circuit.kicad_sch").read_text(encoding="utf-8"))
        for wire in draw.kids(tree, "wire"):
            for _, x, y in draw.kids(draw.kid(wire, "pts"), "xy"):
                for v in (x, y):
                    self.assertAlmostEqual(float(v) / 1.27, round(float(v) / 1.27), places=6)
        at = {str(draw.kids(s, "property")[0][2]): [float(v) for v in draw.kid(s, "at")[1:]] for s in draw.kids(tree, "symbol")}
        self.assertLess(at["J2"][0], at["U2"][0])
        self.assertLess(at["U2"][0], at["J3"][0])
        self.assertLess(at["J1"][0], at["U1"][0])
        turned = {ref: (place[2], next((draw.word(s, "mirror") for s in draw.kids(tree, "symbol") if str(draw.kids(s, "property")[0][2]) == ref), "")) for ref, place in at.items()}
        self.assertEqual(turned["U2"][0], 0)  # an amplifier points to the right, supplies up
        for ref, angle in ((r, a[0]) for r, a in turned.items() if r.startswith("#PWR")):
            self.assertIn(angle, (0, 90, 270), ref)
        self.assertEqual(made["problems"], [])


class Checks(DrawTest):
    def test_a_lost_connection_is_a_problem_and_exit_1(self) -> None:
        project, whole = make_project(self.tmp, AMPLIFIER), draw.Book.detail

        def broken(book: object, page: object, drawing: object) -> str:
            text = whole(book, page, drawing)
            return text.replace(next(m for m in re.findall(r"\n\t\(wire .*", text)), "", 1)

        with mock.patch.object(draw.Book, "detail", broken):
            code, out, err = self.run_main(project, "--blocks", self.blocks(AMPLIFIER_BLOCKS), "--out", self.tmp / "out")
        self.assertEqual((code, err), (1, ""))
        self.assertRegex(out, r"\nPROBLEM: the connections differ from the checked schematic: \S+ \(")
        self.assertTrue(out.endswith("RESULT: a check found problems; do not use these files.\n"), out)
        self.assertFalse((self.tmp / "out" / "demo.kicad_pcb").exists())  # no board is said to belong to it

    def test_a_changed_part_is_a_problem(self) -> None:
        project, whole = make_project(self.tmp, AMPLIFIER), draw.Book.detail
        with mock.patch.object(draw.Book, "detail", lambda *args: whole(*args).replace('"47k"', '"48k"')):
            made = draw.make(project, self.tmp / "out", self.blocks(AMPLIFIER_BLOCKS))
        self.assertEqual(len(made["problems"]), 1)
        self.assertEqual(made["problems"][0], "R3 is not the part of the checked schematic: Value '47k' became '48k'")
        self.assertEqual((made["main"], sorted(p.name for p in self.tmp.glob("out*"))), (self.tmp / "out_rejected" / "demo.kicad_sch", ["out_rejected"]))

    def test_only_what_a_rule_check_finds_anew_is_a_problem(self) -> None:
        project, blocks = make_project(self.tmp, AMPLIFIER), self.blocks(AMPLIFIER_BLOCKS)
        self.kicad.found = {(True, ".kicad_sch"): ["pin_not_driven"], (False, ".kicad_sch"): ["pin_not_driven"], (True, ".kicad_pcb"): ["silk", "silk"], (False, ".kicad_pcb"): ["silk"]}
        code, out, _ = self.run_main(project, "--blocks", blocks, "--out", self.tmp / "out")
        self.assertEqual(code, 0, out)
        self.assertIn("ERC finds 1, as in the checked files, DRC finds 1, as in the checked files.", out)
        self.kicad.found[(False, ".kicad_pcb")] = ["silk", "footprint_symbol_mismatch"]
        code, out, _ = self.run_main(project, "--blocks", blocks, "--out", self.tmp / "out")
        self.assertEqual(code, 1)
        self.assertIn("PROBLEM: DRC footprint_symbol_mismatch: made up; R1\n", out)
        self.assertNotIn("PROBLEM: DRC silk", out)
        self.assertIn(f"\nwritten: {self.tmp / 'out_rejected' / 'demo.kicad_pro'}\n", out)
        self.assertTrue((self.tmp / "out" / "demo.kicad_sch").is_file())  # the right one of the call before
        self.kicad.found = {(True, ".kicad_sch"): ["lib_symbol_issues"], (False, ".kicad_sch"): ["lib_symbol_issues"] * 3}  # a computer on which KiCad never ran
        code, out, _ = self.run_main(project, "--blocks", blocks, "--out", self.tmp / "out")
        self.assertEqual((code, sorted(p.name for p in self.tmp.glob("out*"))), (0, ["out"]), out)  # the rejected one is gone with it

    def test_exit_codes_and_what_is_said(self) -> None:
        project, blocks = make_project(self.tmp, AMPLIFIER), self.blocks(AMPLIFIER_BLOCKS)
        code, out, err = self.run_main(project, "--blocks", blocks)
        self.assertEqual((code, err), (0, ""))
        where = project / "deliverables" / "schematic"
        self.assertEqual(out.splitlines(), ["sheet 1: 전체 블록도 (demo.kicad_sch)", "sheet 2: 전체 회로 (circuit.kicad_sch)", f"written: {where / 'demo.kicad_pro'}", f"written: {where / 'demo_schematic.pdf'}",
                                            "RESULT: the same parts and connections as in the checked schematic; ERC finds nothing, DRC finds nothing."])
        code, out, err = self.run_main(project / "ir.json", "--blocks", blocks, "--png")  # the file is as good as its folder
        self.assertEqual((code, err), (0, ""))
        self.assertIn("\nnote: no pictures of the sheets: no Chromium-family browser found", out)
        self.assertEqual(self.run_main(self.tmp / "nothing")[::2], (2, f"not drawn: there is no {self.tmp / 'nothing' / 'ir.json'}\n"))
        self.assertEqual(self.run_main(project, "--out", project)[0], 2)
        with mock.patch.object(deliver, "find_kicad_cli", lambda: None):
            self.assertEqual(self.run_main(project)[::2], (3, "not drawn: kicad-cli was not found (set KICAD_CLI)\n"))
        with mock.patch.object(deliver, "find_kicad_cli", lambda: str(self.tmp / "none")):
            self.assertEqual(self.run_main(project)[0], 3)
        (self.tmp / "symbols" / "power.kicad_sym").unlink()
        with mock.patch.dict(draw.os.environ, {"KICAD10_SYMBOL_DIR": "", "KICAD_SYMBOL_DIR": ""}):
            code, _, err = self.run_main(project)
        self.assertEqual(code, 3)
        self.assertIn("KiCad's symbol library has no power:", err)
        (self.tmp / "symbols" / "power.kicad_sym").write_text(power_library(), encoding="utf-8")
        with mock.patch.object(draw, "violations", mock.Mock(side_effect=draw.NotHere("kicad-cli checked nothing in demo.kicad_sch (exit 5): no display"))):
            self.assertEqual(self.run_main(project)[::2], (3, "not drawn: kicad-cli checked nothing in demo.kicad_sch (exit 5): no display\n"))
        self.assertEqual(sorted(p.name for p in (project / "deliverables").iterdir()), ["schematic"])  # nothing half done is left

    def test_a_drawing_that_was_edited_is_kept_and_a_foreign_folder_is_refused(self) -> None:
        project, blocks, out = make_project(self.tmp, AMPLIFIER), self.blocks(AMPLIFIER_BLOCKS), self.tmp / "out"
        draw.make(project, out, blocks)
        (out / "sheet07_old.png").write_text("an earlier picture", encoding="utf-8")
        (out / "my notes.txt").write_text("the user's", encoding="utf-8")
        self.assertEqual(draw.make(project, out, self.blocks(AMPLIFIER_BLOCKS, pages="each"))["kept"], "")
        self.assertEqual({p.name for p in out.iterdir()} & {"circuit.kicad_sch", "sheet07_old.png", "my notes.txt", "supply.kicad_sch"}, {"my notes.txt", "supply.kicad_sch"})
        sheet = out / "supply.kicad_sch"
        sheet.write_text(sheet.read_text(encoding="utf-8").replace('"10u"', '"22u"'), encoding="utf-8")
        code, said, _ = self.run_main(project, "--blocks", blocks, "--out", out)
        self.assertEqual(code, 0)
        self.assertIn(f"\nnote: the earlier drawing was edited since it was made; it is kept in {self.tmp / 'out_edited1'}\n", said)
        self.assertIn('"22u"', (self.tmp / "out_edited1" / "supply.kicad_sch").read_text(encoding="utf-8"))
        self.assertTrue((self.tmp / "out_edited1" / "my notes.txt").exists())
        foreign = self.tmp / "documents"
        foreign.mkdir()
        (foreign / "letter.txt").write_text("not ours", encoding="utf-8")
        code, _, err = self.run_main(project, "--blocks", blocks, "--out", foreign)
        self.assertEqual((code, err), (2, f"not drawn: {foreign} holds files and no drawing of this script: move the folder away or name another one\n"))
        self.assertEqual([p.name for p in foreign.iterdir()], ["letter.txt"])

    def test_a_schematic_that_was_changed_after_the_checks_is_not_called_checked(self) -> None:
        project = make_project(self.tmp, AMPLIFIER)
        ir, source = json.loads((project / "ir.json").read_text(encoding="utf-8")), project / "demo.kicad_sch"
        ir["artifacts"] = {"kicad_sch": {"kind": "kicad_sch", "path": str(source), "content_hash": "sha256:" + deliver.file_sha256(source)}}
        (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
        code, out, _ = self.run_main(project)
        self.assertEqual((code, out.splitlines()[-1]), (0, "RESULT: the same parts and connections as in the checked schematic; ERC finds nothing, DRC finds nothing."))
        source.write_text(source.read_text(encoding="utf-8").replace('"100k"', '"10k"'), encoding="utf-8")
        code, out, _ = self.run_main(project)
        self.assertEqual((code, out.splitlines()[-1]), (0, "RESULT: the same parts and connections as in the schematic in the project folder; ERC finds nothing, DRC finds nothing."))
        self.assertIn("\nWARNING: FILES CHANGED AFTER THE CHECKS: demo.kicad_sch. ", out)

    def test_the_earlier_drawing_stays_whole_when_a_file_of_it_is_open_elsewhere(self) -> None:
        project, out = make_project(self.tmp, AMPLIFIER), self.tmp / "out"
        draw.make(project, out)
        before, rename = {p.name: p.read_bytes() for p in out.iterdir()}, Path.rename

        def held(path: Path, target: Path) -> Path:
            if path.name == "demo_schematic.pdf" and path.parent == out:
                raise PermissionError(13, "The process cannot access the file because it is being used by another process", str(path))
            return rename(path, target)

        with mock.patch.object(draw.Path, "rename", held):
            code, _, err = self.run_main(project, "--out", out)
        self.assertEqual((code, err), (2, f"not drawn: cannot write or replace {out / 'demo_schematic.pdf'}: permission denied - it may be open in another program, or the folder is not writable\n"))
        self.assertEqual({p.name: p.read_bytes() for p in out.iterdir()}, before)
        self.assertEqual([p.name for p in self.tmp.iterdir() if p.name.startswith((".drawing", "out_"))], [])

    def test_the_last_blocks_file_counts_until_another_is_given(self) -> None:
        project, out, last = make_project(self.tmp, AMPLIFIER), self.tmp / "out", self.tmp / "out" / "blocks.json"

        def titles() -> list:
            return [b["title"] for b in json.loads(last.read_text(encoding="utf-8"))["blocks"]]

        self.assertEqual(self.run_main(project, "--out", out)[0], 0)
        self.assertFalse(draw.written_by_hand(last))
        guessed = json.loads(last.read_text(encoding="utf-8"))
        guessed["blocks"][0]["title"] = "나의 회로"
        last.write_bytes(b"\xef\xbb\xbf" + json.dumps(guessed, ensure_ascii=False, indent=4).encode("utf-8"))  # as the editor of Windows may save it
        self.assertTrue(draw.written_by_hand(last))
        code, said, err = self.run_main(project, "--out", out)
        self.assertEqual((code, err, titles()), (0, "", ["나의 회로"]))
        self.assertNotIn("is kept in", said)
        text = last.read_text(encoding="utf-8")
        last.write_text(text.replace('"나의 회로",', '"나의 회로"', 1), encoding="utf-8")  # a comma lost
        code, _, err = self.run_main(project, "--out", out)
        self.assertEqual(code, 2)
        self.assertIn(f"not drawn: {last}: Expecting ',' delimiter: line ", err)
        last.write_text(text.replace('"C1", ', "").replace("나의 회로", "고친 회로"), encoding="utf-8")
        code, _, err = self.run_main(project, "--out", out)
        self.assertEqual(code, 2)
        self.assertIn("blocks: in no block are C1", err)
        code, said, _ = self.run_main(project, "--out", out, "--blocks", self.blocks(AMPLIFIER_BLOCKS))  # the edited one is kept, not lost
        self.assertEqual((code, titles()), (0, ["전원", "증폭기"]))
        self.assertIn(f"it is kept in {self.tmp / 'out_edited1'}\n", said)
        self.assertIn("고친 회로", (self.tmp / "out_edited1" / "blocks.json").read_text(encoding="utf-8"))


class HandOver(DrawTest):
    """deliver.py with the drawn schematic: in the report, in the zip, and when it cannot be drawn."""

    def project(self) -> Path:
        project = make_project(self.tmp, AMPLIFIER)
        (project / "pipeline.json").write_text(json.dumps({"state": {"outcomes": [{"stage": "erc", "status": "PASS", "message": "0 error(s), 0 warning(s)"}, {"stage": "release", "status": "NOT_VERIFIED", "message": "not releasable"}]}}), encoding="utf-8")
        (project / "demo.cir").write_text("* netlist", encoding="utf-8")
        return project

    def deliver(self, *args: object) -> tuple:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = deliver.main([str(a) for a in (*args, "--no-pdf")])
        return code, out.getvalue(), err.getvalue()

    def zipped(self, project: Path) -> tuple:
        with zipfile.ZipFile(project / "demo_deliverables.zip") as z:
            return {n[len("demo/"):] for n in z.namelist()}, z.read("demo/README.txt").decode("utf-8"), z.read("demo/demo.kicad_sch"), json.loads(z.read("demo/delivery-index.json"))

    def test_the_sheets_are_in_the_report_and_their_project_on_top_of_the_zip(self) -> None:
        project = self.project()
        for lang, blocks, first, whole, said in (("ko", self.blocks(AMPLIFIER_BLOCKS), "전체 블록도", "전체 회로", "회로도의 첫 시트는 전체 블록도이고, 그 뒤 1장은 세부 회로입니다."),
                                                 ("en", None, "Block diagram", "The whole circuit", "The first sheet of the schematic is the block diagram, the 1 after it the circuits.")):
            code, out, err = self.deliver(project, "--lang", lang, *(["--blocks", blocks] if blocks else []))
            self.assertEqual((code, err), (0, ""), out)
            sheets = project / "deliverables" / "schematic"
            self.assertSameCircuit(project, sheets / "demo.kicad_sch")
            self.assertIn("마이크 앰프", (sheets / "demo.kicad_sch").read_text(encoding="utf-8"))  # without --blocks the last division counts, not a guess
            html = (project / "deliverables" / f"{deliver.TEXT[lang]['summary_stem']}.html").read_text(encoding="utf-8")
            self.assertEqual(re.findall(r'<figure class="sheet" id="(sheet\d)">', html), ["sheet1", "sheet2"])
            self.assertIn(f'<td><a href="#sheet1">1</a></td><td>{first}</td><td>demo.kicad_sch</td>', html)
            self.assertIn(f"<td>{whole}</td><td>circuit.kicad_sch</td>", html)
            names, readme, main, index = self.zipped(project)
            self.assertLessEqual({"demo.kicad_pro", "demo.kicad_sch", "circuit.kicad_sch", "demo.kicad_pcb", "demo_schematic.pdf", "ai-eda/demo.kicad_pro", "ai-eda/demo.kicad_sch",
                                  "ai-eda/demo.kicad_pcb", "ir.json", "demo.cir"}, names)
            self.assertNotIn("blocks.json", names)
            self.assertEqual(main, (sheets / "demo.kicad_sch").read_bytes())
            self.assertEqual(index["files"]["demo/ai-eda/demo.kicad_sch"]["sha256"], deliver.file_sha256(project / "demo.kicad_sch"))
            self.assertIn(said, readme)
            self.assertIn("ai-eda/ ", readme)
            self.assertNotIn("note: The schematic was not drawn", out)

    def test_a_mistake_in_the_blocks_file_stops_before_anything_is_written(self) -> None:
        project = self.project()
        code, out, err = self.deliver(project, "--blocks", self.blocks(AMPLIFIER_BLOCKS, blocks=AMPLIFIER_BLOCKS["blocks"][:1]))
        self.assertEqual(code, 2)
        self.assertIn("blocks: in no block are J2, C3, R1, R2, U2, R3, R4, J3", err)
        self.assertFalse((project / "deliverables").exists() or (project / "demo_deliverables.zip").exists())

    def test_a_drawing_with_a_problem_is_not_handed_over(self) -> None:
        project, whole = self.project(), draw.Book.detail
        with mock.patch.object(draw.Book, "detail", lambda *args: whole(*args).replace('"47k"', '"48k"')):
            code, out, err = self.deliver(project, "--lang", "en")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("\nnote: The schematic was not drawn again as a block diagram and circuits on A4 sheets, so the tool's own sheet is shown: R3 is not the part", out)
        self.assertIn("Value '47k' became '48k' (see deliverables/schematic_rejected/)\n", out)
        self.assertEqual(sorted(p.name for p in (project / "deliverables").iterdir() if p.is_dir()), ["pictures", "schematic_rejected"])
        names, readme, main, _ = self.zipped(project)
        self.assertEqual(main, (project / "demo.kicad_sch").read_bytes())
        self.assertFalse({n for n in names if n.startswith("ai-eda/")} | {"circuit.kicad_sch"} & names)
        self.assertIn("so the tool's own sheet is shown: R3 is not the part", readme)
        self.assertNotIn('class="sheet"', (project / "deliverables" / "summary_report.html").read_text(encoding="utf-8"))

    def test_an_edited_drawing_is_kept_and_said(self) -> None:
        project = self.project()
        self.deliver(project)
        board = project / "deliverables" / "schematic" / "demo.kicad_pcb"
        board.write_text(board.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        code, out, _ = self.deliver(project)
        self.assertEqual(code, 0)
        self.assertIn("had been edited: that folder was kept as deliverables/schematic_edited1/ and a new one drawn. The edits are not in this zip.", out)
        self.assertIn("그 폴더를 deliverables/schematic_edited1/로 옮겨 두고 새로 그렸습니다.", self.zipped(project)[1])
        self.assertTrue((project / "deliverables" / "schematic_edited1" / "demo.kicad_pcb").exists())

    def test_a_design_that_changed_since_is_divided_anew_and_that_is_said(self) -> None:
        project, last = self.project(), self.tmp / "demo" / "deliverables" / "schematic" / "blocks.json"
        self.deliver(project, "--blocks", self.blocks(AMPLIFIER_BLOCKS))
        shutil.move(str(project), str(self.tmp / "before"))
        more = make_project(self.tmp, {**AMPLIFIER, "R9": ("Device:R", "1M", ["OUT", "GND"])})
        shutil.copytree(self.tmp / "before" / "deliverables", more / "deliverables")
        for name in ("pipeline.json", "demo.cir"):
            shutil.copyfile(self.tmp / "before" / name, more / name)
        code, out, err = self.deliver(project)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("\nnote: schematic: the parts are no longer those of the last drawing, so the blocks were guessed anew\n", out)
        self.assertIn('"R9"', last.read_text(encoding="utf-8"))
        self.assertNotIn("마이크 앰프", last.read_text(encoding="utf-8"))
        words = last.read_text(encoding="utf-8").replace('"R9"', '"R8"')  # words of the user's own are not thrown away: the mistake is told
        last.write_text(words, encoding="utf-8")
        code, out, err = self.deliver(project)
        self.assertEqual(code, 2)
        self.assertIn(f"cannot package project: {last}:\n", err)
        self.assertIn("the design has no R8", err)
        self.assertEqual(last.read_text(encoding="utf-8"), words)

    def test_an_older_drawing_beside_one_that_failed_is_named(self) -> None:
        project = self.project()
        self.deliver(project)
        with mock.patch.object(draw, "make", mock.Mock(side_effect=draw.NotHere("no symbols"))):
            code, out, _ = self.deliver(project, "--lang", "en")
        self.assertEqual(code, 0)
        self.assertIn("so the tool's own sheet is shown: no symbols (What lies in deliverables/schematic/ was drawn earlier.)\n", out)


class BlocksFile(DrawTest):
    def test_every_mistake_is_named(self) -> None:
        design = draw.read_design(make_project(self.tmp, AMPLIFIER))
        first, second = AMPLIFIER_BLOCKS["blocks"]
        cases = [
            ({"format": "x"}, "format: 'eda-engineer-drawing/1' is expected"),
            ({"colour": 1}, "the file: unknown key 'colour'; known are format, title, "),
            ({"title": 5}, "the file.title: a text is expected"),
            ({"blocks": {}}, "the file.blocks: a list is expected"),
            ({"blocks": [first]}, "blocks: in no block are J2, C3, R1, R2, U2, R3, R4, J3"),
            ({"blocks": [{**first, "parts": [*first["parts"], "R1", "X9"]}, second]}, "blocks[0].parts: the design has no X9"),
            ({"blocks": [{**first, "parts": [*first["parts"], "R1", "X9"]}, second]}, "blocks[1].parts: R1 is already in supply"),
            ({"blocks": [first, {**second, "id": "supply"}]}, "blocks[1].id: 'supply' must be a name of its own"),
            ({"blocks": [first, {**second, "try": 0}]}, "blocks[1].try: 1, 2, 3 ... is expected"),
            ({"blocks": [first, {**second, "try": "2"}]}, "blocks[1].try: a number is expected"),
            ({"blocks": [first, {**second, "id": "증폭"}]}, "blocks[1].id: '증폭' must be a name of its own"),
            ({"blocks": [first, {**second, "id": "CON"}]}, "blocks[1].id: a file named CON makes trouble"),
            ({"blocks": [first, {**second, "at": [0]}]}, "blocks[1].at: [column, row] is expected"),
            ({"blocks": [{**first, "at": [1, 0]}, {**second, "at": [1, 0]}]}, "blocks: two of them have the same place in at"),
            ({"blocks": [first, second, {"id": "none", "parts": []}]}, "blocks[2].parts: empty"),
            ({"supplies": ["+9V"]}, "supplies: the design has no net '+9V'"),
            ({"supplies": [["+5V"]]}, "supplies: the design has no net ['+5V']"),
            ({"blocks": [[], first, second]}, "blocks[0]: an object is expected"),
            ({"blocks": [{**first, "parts": [["J1"], {}]}, second]}, "blocks[0].parts: the design has no ['J1']"),
            ({"from": {"OUT": [["amp"]]}}, "from.OUT: there is no block ['amp']"),
            ({"meaning": {"OUT": ["words"]}}, "meaning.OUT: a few words are expected"),
            ({"blocks": [{"id": f"b{i}", "title": "b", "parts": ["R1"]} for i in range(17)]}, "blocks: 17; the main sheet shows up to 16 legibly, so join some of them"),
            ({"from": {"X*": "amp"}}, "from: the design has no net 'X*'"),
            ({"from": {"OUT": "nobody"}}, "from.OUT: there is no block 'nobody'"),
            ({"from": {"OUT": ["amp", "nobody"]}}, "from.OUT: there is no block 'nobody'"),
            ({"from": {"OUT": []}}, "from.OUT: there is no block ''"),
            ({"meaning": {"X*": "words"}}, "meaning: the design has no net 'X*'"),
            ({"meaning": {"OUT": "many words " * 9}}, "meaning.OUT: a few words are expected"),
            ({"captions": {"X9": "words"}}, "captions: 'X9' must be one part or several of one block"),
            ({"captions": {"U1 U2": "words"}}, "captions: 'U1 U2' must be one part or several of one block"),
            ({"captions": {"": "words"}}, "captions: '' must be one part"),
            ({"captions": {"U2": 48}}, "captions.U2: a few words are expected"),
            ({"captions": {"R1 R2": "many words " * 12}}, "captions.R1 R2: a few words are expected"),
            ({"pages": "two"}, 'pages: "one" (all blocks on one sheet), "each" (a sheet for each block) or the ids of the blocks by sheet'),
            ({"pages": ["supply", "amp"]}, 'pages: "one" (all blocks on one sheet), "each"'),
            ({"pages": [["supply"]]}, "pages: every block has to stand on exactly one sheet, by its id"),
            ({"pages": [["supply", "amp"], ["amp"]]}, "pages: every block has to stand on exactly one sheet, by its id"),
            ({"pages": [["supply", "amp", 5]]}, "pages: every block has to stand on exactly one sheet, by its id"),
            ({"pages": 1}, "the file.pages: a text or a list is expected"),
            ({"facts": [["a", "b", "c"]]}, "facts: every entry is [name, value]"),
            ({"facts": [["a", "b"]] * 9}, "facts: up to 8 fit on the main sheet"),
            ({"title": "긴 제목 " * 30}, "\n  title: longer than the sheet is wide"),
            ({"text": "long text " * 60}, "\n  text: more than the two lines"),
            ({"blocks": [{**first, "title": "긴 제목 " * 30}, second]}, "blocks[0].title: longer than the sheet is wide"),
        ]
        for changes, message in cases:
            with self.subTest(message), self.assertRaises(ValueError) as caught:
                draw.read_plan(self.blocks(AMPLIFIER_BLOCKS, **changes), design)
            self.assertIn(message, str(caught.exception))
        for text, message in (("{", "my_blocks.json: "), ("[]", "the file: an object is expected"), ("{}", "in no block are J1, U1")):
            (self.tmp / "my_blocks.json").write_text(text, encoding="utf-8")
            with self.assertRaises(ValueError) as caught:
                draw.read_plan(self.tmp / "my_blocks.json", design)
            self.assertIn(message, str(caught.exception))
        with self.assertRaises(ValueError):
            draw.read_plan(self.tmp / "none.json", design)

    def test_a_text_that_would_be_cut_on_the_sheet_is_refused(self) -> None:
        design = draw.read_design(make_project(self.tmp, AMPLIFIER))
        plain = {"format": draw.FORMAT, "title": "amp", "blocks": [{"id": b["id"], "title": b["id"], "parts": b["parts"]} for b in AMPLIFIER_BLOCKS["blocks"]]}
        for title, outline in (("amp", False), ("앰프", True)):  # with a Korean word all is written in an outline font, which is narrower than KiCad's own
            answers = set()
            for n in range(40, 110, 3):
                text, answer = "word " * n, ""
                try:
                    draw.read_plan(self.blocks(plain, title=title, text=text), design)
                except draw.Mistake as e:
                    answer = str(e)
                cut = len(dia.wrap(text, draw.ACROSS, draw.TEXT, outline)) > 2
                self.assertEqual("text: more than the two lines" in answer, cut, (title, n))
                answers.add(cut)
            self.assertEqual(answers, {True, False})

    def test_a_sheet_has_its_limit(self) -> None:
        many = {f"R{i}": ("Device:R", "1k", [f"N{i}", f"N{i + 1}"]) for i in range(1, 30)}
        design = draw.read_design(make_project(self.tmp, many))
        whole = {"format": draw.FORMAT, "title": "chain", "blocks": [{"id": "all", "title": "all", "parts": list(many)}]}
        with self.assertRaisesRegex(ValueError, r"blocks\[0\]\.parts: 29 parts; an A4 sheet shows up to 26 legibly, so make two blocks of it"):
            draw.read_plan(self.blocks(whole), design)
        halves = [{"id": f"half{i}", "title": "half", "parts": list(many)[i::2]} for i in (0, 1)]
        self.assertEqual(len(draw.read_plan(self.blocks(whole, blocks=halves), design).blocks), 2)
        with self.assertRaisesRegex(ValueError, "pages: 29 parts do not fit on one A4 sheet"):
            draw.read_plan(self.blocks(whole, blocks=halves, pages="one"), design)
        with self.assertRaisesRegex(ValueError, "pages: 29 parts do not fit on one A4 sheet"):
            draw.read_plan(self.blocks(whole, blocks=halves, pages=[["half0", "half1"]]), design)

    def test_a_large_design_is_guessed_into_as_many_blocks_as_the_main_sheet_shows(self) -> None:
        def chain(n: int) -> draw.Plan:
            folder = self.tmp / str(n)
            folder.mkdir()
            return draw.own_plan(draw.read_design(make_project(folder, {f"R{i}": ("Device:R", "1k", [f"N{i}", f"N{i + 1}"]) for i in range(1, n + 1)})))

        for n in (15, 100, 176, 240):
            plan = chain(n)
            self.assertEqual(sorted(ref for b in plan.blocks for ref in b.parts), sorted(f"R{i}" for i in range(1, n + 1)))
            self.assertLessEqual(len(plan.blocks), draw.CROWD)
            self.assertLessEqual(max(len(b.parts) for b in plan.blocks), draw.MOST)
            if n <= 176:
                self.assertLessEqual(max(len(b.parts) for b in plan.blocks), 16)  # no larger than it must be
        with self.assertRaisesRegex(ValueError, "^no division of the 420 parts into 16 blocks of up to 26 was found: write a blocks file and give it with --blocks$"):
            chain(420)

    def test_the_guess_follows_the_words_at_the_connectors_and_makes_no_block_of_one_part(self) -> None:
        plug, chain = "Connector_Generic:Conn_01x02", {f"R{i}": ("Device:R", "1k", [f"N{i}", f"N{i + 1}"]) for i in range(1, 15)}
        cases = {"long": {**chain, "J1": (plug, "12V IN", ["+12V", "GND"]), "J2": (plug, "PUMP OUT", ["+12V", "N1"])},
                 "short": {"J1": (plug, "PUMP OUT", ["+12V", "LOW"]), "J2": (plug, "12V IN", ["+12V", "GND"]), "J3": (plug, "PWM", ["GATE", "GND"]),
                           "Q1": ("Transistor_FET:Q_NMOS", "FET", ["GATE", "LOW", "GND"]), "R1": ("Device:R", "10k", ["GATE", "GND"])}}
        for name, inputs, outputs in (("long", ["12V IN (J1)"], ["PUMP OUT (J2)"]), ("short", ["12V IN (J2)", "PWM (J3)"], ["PUMP OUT (J1)"])):
            (self.tmp / name).mkdir()
            block, = draw.own_plan(draw.read_design(make_project(self.tmp / name, cases[name]))).blocks
            self.assertEqual((block.inputs, block.outputs, sorted(block.parts)), (inputs, outputs, sorted(cases[name])))

    def test_the_example_of_the_reference_is_a_blocks_file(self) -> None:
        text = (SCRIPT.parent.parent / "references" / "drawing.md").read_text(encoding="utf-8")
        example = json.loads(re.search(r"```json\n(.*?)```", text, re.S).group(1))
        nets = {"J1": ["+12V_IN", "GND"], "F1": ["+12V_IN", "+12V"], "C1": ["+12V", "GND"], "J3": ["D9", "GND"], "R1": ["D9", "GATE"], "R2": ["GATE", "GND"],
                "Q1": ["GATE", "PUMP_N", "GND"], "D1": ["+12V", "PUMP_N"], "J2": ["+12V", "PUMP_N"]}
        kinds = {"J": "Connector_Generic:Conn_01x02", "Q": "Transistor_FET:Q_NMOS", "C": "Device:C", "D": "Device:LED"}
        design = draw.read_design(make_project(self.tmp, {ref: (kinds.get(ref[0], "Device:R"), ref, ends) for ref, ends in nets.items()}))
        plan = draw.read_plan(self.blocks(example), design)
        self.assertEqual([b.id for b in plan.blocks], ["supply", "gate", "switch"])
        keys = set(re.findall(r"`(?:blocks\[\]\.)?([a-z]+)`", " ".join(row.split("|")[1] for row in re.findall(r"^\| `.*", text, re.M))))
        self.assertEqual(keys | {"format", "blocks", "files"}, set(draw.KEYS) | set(draw.BLOCK_KEYS))
        self.assertIn(f"at most {draw.MOST} |", text)
        self.assertIn(f"else up to {draw.SMALL} parts share one", text)


class Parts(unittest.TestCase):
    """The pieces the drawing is made of."""

    def test_two_texts_on_one_line_keep_apart(self) -> None:
        def text(x: float, y: float) -> tuple:
            return x, y - 0.6, x + 3, y + 0.6

        for other, apart, count in ((text(3.2, 0), 0.3, 1), (text(3.2, 1.3), 0.3, 1), (text(3.2, 1.9), 0.3, 0), (text(4, 0), 0.3, 0), (text(4, 0), 2, 1), (text(-5.5, 0), 2, 0), (text(1, 1.9), 2, 0)):
            self.assertEqual(lay.close([text(0, 0)], [other], apart), count, (other, apart))

    def test_kicad_files_are_read_and_written_as_they_are(self) -> None:
        text = '(a "x \\"y\\" (z)" (b 1 2) (c "two\\nlines") word)'
        self.assertEqual(draw.parse(text), ["a", 'x "y" (z)', ["b", "1", "2"], ["c", "two\nlines"], "word"])
        self.assertEqual(draw.pieces(text, 0), ["(b 1 2)", '(c "two\\nlines")'])
        self.assertEqual(draw.closing(text, 0), len(text))
        self.assertEqual(draw.quoted('a "b" \\ \n'), '"a \\"b\\" \\\\ \\n"')
        with self.assertRaises(ValueError):
            draw.closing("(a (b)", 0)

    def test_pins_point_outwards_in_nodes(self) -> None:
        symbol = draw.read_symbol(symbol_text("Transistor_FET:Q_NMOS"))
        self.assertEqual([(p.number, p.kind, p.x, p.y, p.out) for p in symbol.pins],
                         [("1", "input", -4, 0, (-1, 0)), ("2", "passive", 2, 4, (0, 1)), ("3", "passive", 2, -4, (0, -1))])  # y upwards, as in the library
        with self.assertRaisesRegex(ValueError, "more than one unit"):
            draw.read_symbol('(symbol "X:Y" (symbol "Y_2_1" (pin input line (at 0 0 0) (length 1) (name "" ) (number "1"))))')

    def test_wires_keep_off_what_is_drawn_beside_a_part(self) -> None:
        plain = draw.read_symbol(symbol_text("Device:LED"))
        arrow = f"(polyline (pts (xy -3.048 -0.762) (xy -4.572 -2.286) (xy -3.81 -2.286)) {STYLE})"  # of a LED in KiCad's library
        arrows = draw.read_symbol(symbol_text("Device:LED").replace('(symbol "LED_0_1" ', f'(symbol "LED_0_1" {arrow} '))
        self.assertLess(plain.solid(0, ""), arrows.solid(0, "") | plain.solid(0, ""))
        for angle in TURNS:
            for (x, y), out in arrows.placed(angle, "")[0].values():
                self.assertNotIn((x + out[0], y + out[1]), arrows.solid(angle, ""))  # its own pins stay free

    def test_a_symbol_turns_as_in_kicad(self) -> None:
        for angle, (a, b, c, d) in TURNS.items():
            for mirror, sign in (("", (1, 1)), ("x", (1, -1)), ("y", (-1, 1))):
                self.assertEqual(lay.turned(3, 5, angle, mirror), (sign[0] * (a * 3 + b * 5), sign[1] * (c * 3 + d * 5)), (angle, mirror))

    def test_printed_pin_numbers_take_room_and_hidden_ones_do_not(self) -> None:
        shown = symbol_text("Transistor_FET:Q_NMOS")
        beside = {(-3, -1), (-2, -1), (-1, -1), (0, -1), (1, -3), (1, -2), (1, 2), (1, 3)}  # over the gate, to the left of drain and source
        for hide, numbers in (("", beside), ("(pin_numbers (hide yes)) ", set()), ("(pin_numbers hide) ", set()), ("(pin_numbers (hide no)) ", beside)):
            symbol = draw.read_symbol(shown.replace("(exclude_from_sim", f"{hide}(exclude_from_sim", 1))
            self.assertEqual(symbol.numbers(0, ""), numbers, hide)

    def chip(self, seed: int) -> tuple:
        """``(sheet, shape)`` of a made-up chip U1 with up to five pins on every side, most supplies above and most grounds below."""
        rnd = random.Random(seed)
        some = {"supply": ["+5V", "+3V3", "+3V3A", "VBAT"], "ground": ["GND", "AGND"], "tag": ["SDA", "RESET_N", "SPI1_MOSI", "D0"], "port": ["PWM_U", "HALL_W"], "wire": ["A1", "A2", "A3"], "": [""]}
        likely = {lay.UP: (6, 0, 2, 1, 1, 1), lay.DOWN: (0, 6, 2, 1, 1, 1), lay.LEFT: (1, 2, 4, 2, 2, 1), lay.RIGHT: (1, 2, 4, 2, 2, 1)}
        pins, nets, roles = [], {}, {}
        for out, kinds in likely.items():
            at = 2
            for _ in range(rnd.randint(0, 3 if out[1] else 5)):
                x, y = (at, -2 if out == lay.UP else 14) if out[1] else (-2 if out == lay.LEFT else 14, at)
                pins.append(lay.Pin(str(len(pins) + 1), "passive", x, y, out))
                role = rnd.choices(list(some), kinds)[0]
                net = rnd.choice(some[role])
                if net and not (role == "port" and net in nets.values()):
                    nets[pins[-1].number], roles[net] = net, role
                at += rnd.choice((2, 2, 4))
        sheet = lay.Sheet({"U1": lay.Part("U1", lay.Symbol("Logic:CHIP", pins, (0, 0, 12, 12), True, ((0, 0, 12, 12),)), nets, "CHIP")}, roles)
        return sheet, lay.part_shapes(sheet, "U1")[0]

    def test_nothing_touches_at_the_pins_of_a_chip(self) -> None:
        def over(a: tuple, b: tuple, gap: float = 0.01) -> bool:
            return a[0] < b[2] + gap and b[0] < a[2] + gap and a[1] < b[3] + gap and b[1] < a[3] + gap

        for seed in range(400):
            sheet, shape = self.chip(seed)
            _, x, y, angle, mirror = shape.parts[0]
            chip = lay.shifted(sheet.parts["U1"].symbol.placed(angle, mirror)[1], x, y)
            lines = [(net, (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))) for net, x1, y1, x2, y2 in shape.wires]
            texts = [(text.what, text.box) for text in shape.texts]
            for net, role, x, y, way in shape.rails:
                (x0, y0, x1, y1), name = lay.rail_boxes(net, x, y, way, lay.is_named(net, role, way))
                lines.append((net, (x0 + 0.4, y0, x1 - 0.4, y1) if way[1] else (x0, y0 + 0.4, x1, y1 - 0.4)))
                texts += [(net, name)] if name else []
            texts += [(net, lay.label_box(x, y, way, net, role != "tag")) for net, role, x, y, way in shape.labels]
            touching = [(a[0], b[0]) for i, a in enumerate(lines) for b in lines[i + 1:] if a[0] != b[0] and over(a[1], b[1])]
            touching += [(a[0], b[0]) for i, a in enumerate(texts) for b in texts[i + 1:] if over(a[1], b[1], -0.01)]  # the frames of flags at neighbouring pins share a line
            touching += [(net, name) for net, line in lines for name, text in texts if over((line[0], line[1], line[2], line[3]), text, -0.05) and net != name]
            touching += [(name, "the chip") for name, text in texts if over(text, chip)]
            self.assertEqual(touching, [], seed)

    def test_a_sheet_holds_its_circuits_the_flags_and_the_title_block_or_says_that_it_does_not(self) -> None:
        def box(wide: int, high: int, **more: list) -> lay.Shape:
            return lay.Shape(solid={(x, y) for x in range(wide) for y in range(high)}, **more)

        rnd, wide, high, corner, fits, two_rows = random.Random(1), 210, 132, (86, 26), 0, 0
        for turn in range(250):
            sizes = [(rnd.randrange(10, 215, 2), rnd.randrange(20, 140, 2)), *((rnd.randrange(8, 80, 2), rnd.randrange(8, 60, 2)) for _ in range(rnd.randrange(3)))]
            kinds = [[lay.Drawing(box(*size, parts=[(f"U{i}", 0, 0, 0, "")]), [], [], size)] for i, size in enumerate(sizes)]
            pairs = [box(17, 6, flags=[(f"N{i}", 8, 0)]) for i in range(rnd.choice((0, 1, 2, 3, 13)))]  # thirteen need a second row
            packed = lay.pack(mock.Mock(parts=[f"U{i}" for i in range(len(sizes))], roles={}, serves={}), kinds, pairs, wide, high, corner, {})
            if packed.size[0] > wide or packed.size[1] > high:
                continue
            fits, two_rows = fits + 1, two_rows + (len(pairs) == 13)
            solid = packed.shape.solid
            self.assertEqual(len(solid), sum(w * h for w, h in sizes) + sum(len(p.solid) for p in pairs), turn)  # nothing lies on something else
            self.assertEqual([p for p in solid if not (0 <= p[0] <= wide and 0 <= p[1] <= high) or p[0] > wide - corner[0] and p[1] > high - corner[1]], [], turn)
        self.assertGreater(fits, 120)
        self.assertGreater(two_rows, 20)

    def test_capacitors_go_to_their_chips_and_touch_nothing_there(self) -> None:
        gate, cap = (draw.read_symbol(symbol_text(name)) for name in ("Logic:GATE", "Device:C"))
        parts = {"U1": lay.Part("U1", gate, dict(zip("12345", ("IN", "IN", "OUT", "+5V", "GND"))), "GATE"), **{f"C{n}": lay.Part(f"C{n}", cap, {"1": "+5V", "2": "GND"}, "100n 50V") for n in (1, 2, 3)}}
        sheet = lay.Sheet(parts, {"IN": "port", "OUT": "port", "+5V": "supply", "GND": "ground"}, serves={"C1": ("U1", "4"), "C2": ("U1", "4")})
        twos, _ = lay.reduce_two(sheet, list(parts))
        self.assertEqual(sorted(sorted(two.refs()) for two in twos), [["C1", "C2"], ["C3"]])  # nobody says that C3 belongs there
        rnd, joined, alone = random.Random(3), 0, 0
        for turn in range(150):
            def drawing(shape: lay.Shape) -> lay.Drawing:
                x0, y0, x1, y1 = shape.extent()
                left, top = x0 // 2 * 2, y0 // 2 * 2
                return lay.Drawing(shape.moved(-left, -top), [], [], (x1 - left + 1, y1 - top + 1))

            host = rnd.choice(lay.part_shapes(sheet, "U1")).moved(0, 0)
            for _ in range(rnd.choice((0, 3, 12, 40))):  # what else stands around it
                x, y = rnd.randrange(-60, 60, 2), rnd.randrange(-40, 40, 2)
                host.solid |= {(x + i, y + j) for i in range(8) for j in range(5)}
            chip, small = drawing(host), [drawing(lay.two_shapes(sheet, two)[0]) for two in twos]
            wide, high = rnd.choice(((210, 132), chip.size, (chip.size[0] + 10, chip.size[1] + 14)))
            kinds = lay.at_their_chips(sheet, [[chip], small], wide, high, {})
            self.assertEqual(sorted(ref for kind in kinds for d in kind for ref, *_ in d.shape.parts), ["C1", "C2", "C3", "U1"])
            whole = next(d for kind in kinds for d in kind if any(p[0] == "U1" for p in d.shape.parts))
            count = len(chip.shape.solid | chip.shape.print)
            if len(whole.shape.parts) == 1:
                alone += 1
                self.assertEqual(whole.size, chip.size)
                continue
            joined += 1
            own = small[[["C1", "C2"] == sorted(p[0] for p in d.shape.parts) for d in small].index(True)].shape
            nodes = whole.shape.solid | whole.shape.print
            self.assertEqual(len(nodes), count + len(own.solid | own.print), turn)  # nothing lies on something else
            self.assertTrue(whole.size[0] <= wide and whole.size[1] <= high and all(0 <= x <= whole.size[0] and 0 <= y <= whole.size[1] for x, y in nodes), turn)
            rails = [(x, y) for net, _, x, y, _ in whole.shape.rails if net == "+5V"]
            self.assertLessEqual(abs(rails[0][0] - rails[1][0]) + 2 * abs(rails[0][1] - rails[1][1]), lay.ASIDE)
            shifts = [[one[i] - next(rail for rail in shape.rails if rail[0] == "+5V")[2 + i] for i in (0, 1)] for one, shape in zip(rails, (chip.shape, own))]
            self.assertEqual([(a - b) % 2 for a, b in zip(*shifts)], [0, 0])  # the pins of both on one grid
        self.assertTrue(joined > 40 and alone > 15, (joined, alone))

    def test_capacitors_stand_at_equal_chips_alike_and_never_nearer_to_another(self) -> None:
        gate, cap, names = draw.read_symbol(symbol_text("Logic:GATE")), draw.read_symbol(symbol_text("Device:C")), ("1", "2", "3")
        parts = {**{f"U{n}": lay.Part(f"U{n}", gate, dict(zip("12345", (f"A{n}", f"B{n}", f"Y{n}", "+5V", "GND"))), "GATE") for n in names},
                 **{f"C{n}": lay.Part(f"C{n}", cap, {"1": "+5V", "2": "GND"}, "100n 50V") for n in names}}
        sheet = lay.Sheet(parts, {"+5V": "supply", "GND": "ground", **{f"{end}{n}": "port" for end in "ABY" for n in names}}, serves={f"C{n}": (f"U{n}", "4") for n in names})
        chips = {n: next(shape for shape in lay.part_shapes(sheet, f"U{n}") if shape.parts[0][3:] == (0, "")) for n in names}
        twos = {two.refs()[0][1:]: lay.two_shapes(sheet, two)[0] for two in lay.reduce_two(sheet, [f"C{n}" for n in names])[0]}
        rnd, alike, uneven, crowded = random.Random(5), 0, 0, 0

        def drawing(shape: lay.Shape) -> lay.Drawing:
            x0, y0, x1, y1 = shape.extent()
            left, top = x0 // 2 * 2, y0 // 2 * 2
            return lay.Drawing(shape.moved(-left, -top), [], [], (x1 - left + 1, y1 - top + 1))

        for turn in range(90):
            host, step = lay.Shape(), rnd.choice(((36, 0), (44, 0), (60, 0), (0, 26), (0, 36), (38, 10)))
            around = [(rnd.randrange(-20, 20, 2), rnd.randrange(-16, 16, 2), 6, 4) for _ in range(rnd.choice((0, 2, 5)))]  # beside each of them ...
            for i, n in enumerate(names):
                host.add(chips[n].moved(i * step[0], i * step[1]))
                for x, y, w, h in around + [(rnd.randrange(-50, 20, 2), rnd.randrange(-30, 10, 2), rnd.choice((6, 40, 90)), rnd.choice((4, 30, 60)))] * (i == 2):  # ... and beside the last only
                    host.solid |= {(x + i * step[0] + a, y + i * step[1] + b) for a in range(w) for b in range(h)}
            kinds = lay.at_their_chips(sheet, [[drawing(host)], [drawing(twos[n]) for n in names]], 210, 132, {})
            whole = next(d for kind in kinds for d in kind if any(ref == "U1" for ref, *_ in d.shape.parts)).shape
            ends = {ref: (x + end[0], y + end[1]) for ref, x, y, *way in whole.parts for end, _ in [parts[ref].symbol.placed(*way)[0]["4" if ref[0] == "U" else "1"]]}
            rails = [(x, y) for net, _, x, y, _ in whole.rails if net == "+5V"]
            at = {ref: min(rails, key=lambda p: abs(p[0] - end[0]) + abs(p[1] - end[1])) for ref, end in ends.items()}
            off = {ref: {chip: (at[ref][0] - at[chip][0], at[ref][1] - at[chip][1]) for chip in at if chip[0] == "U"} for ref in at if ref[0] == "C"}
            for ref, ways in off.items():
                far = {chip: abs(x) + 2 * abs(y) for chip, (x, y) in ways.items()}
                own = far.pop("U" + ref[1:])
                self.assertLess(own, min(far.values()), (turn, ref, off))
            crowded += len(off) < 3
            if len(off) == 3:
                own = {ways["U" + ref[1:]] for ref, ways in off.items()}
                alike, uneven = alike + (len(own) == 1), uneven + (len(own) > 1)
        self.assertTrue(alike > 60 and uneven < 12 and crowded > 5, (alike, uneven, crowded))  # uneven only for what stands beside the last one

    def test_a_capacitor_keeps_nearer_to_the_body_of_its_chip_than_to_that_of_the_one_before(self) -> None:
        body, cap = (0, 0, 14, 12), draw.read_symbol(symbol_text("Device:C"))  # the supply comes in over its left end, the chip before reaches almost there
        pins = [lay.Pin("1", "input", -4, 6, (-1, 0)), lay.Pin("2", "output", 18, 6, (1, 0)), lay.Pin("4", "power_in", 2, 15, (0, 1)), lay.Pin("5", "power_in", 2, -3, (0, -1))]
        gate = lay.Symbol("Logic:INV", pins, body, True, (body,))
        parts = {**{f"U{n}": lay.Part(f"U{n}", gate, {"1": f"A{n}", "2": f"Y{n}", "4": "+5V", "5": "GND"}, "INV") for n in (1, 2)}, "C2": lay.Part("C2", cap, {"1": "+5V", "2": "GND"}, "100n")}
        sheet = lay.Sheet(parts, {"+5V": "supply", "GND": "ground", **{f"{end}{n}": "port" for end in "AY" for n in (1, 2)}}, serves={"C2": ("U2", "4")})
        two, = lay.reduce_two(sheet, ["C2"])[0]
        for step in (28, 30, 32):
            host = lay.Shape()
            for i in (0, 1):
                host.add(next(shape for shape in lay.part_shapes(sheet, f"U{i + 1}") if shape.parts[0][3:] == (0, "")).moved(40 + step * i, 40))
            kinds = lay.at_their_chips(sheet, [[lay.Drawing(host, [], [], (110, 80))], [lay.Drawing(lay.two_shapes(sheet, two)[0].moved(10, 20), [], [], (30, 40))]], 210, 132, {})
            at = {ref: lay.shifted(parts[ref].symbol.placed(rot, mirror)[1], x, y) for kind in kinds for d in kind for ref, x, y, rot, mirror in d.shape.parts}
            off = {chip: max(at[chip][0] - at["C2"][2], at["C2"][0] - at[chip][2], 0) + max(at[chip][1] - at["C2"][3], 0) for chip in ("U1", "U2")}
            self.assertEqual((sum(map(len, kinds)), off["U2"] < off["U1"]), (1, True), (step, at))

    def test_the_title_of_a_block_stands_over_its_middle_and_not_beside_the_flag_of_another(self) -> None:
        look, size = draw.read_symbol(symbol_text("Device:R")), (8.0, 2.4)
        parts = {f"R{n}": lay.Part(f"R{n}", look, {"1": f"A{n}", "2": f"B{n}"}, "1k") for n in (1, 2, 3)}
        sheet = lay.Sheet(parts, {**{f"{end}{n}": "wire" for end in "AB" for n in (1, 2)}, "A3": "port", "B3": "wire"}, leads={"A3": "(3)"})

        def title(wires: list, flag: tuple | None = None) -> tuple:
            shape = lay.Shape()
            for ref, x in (("R1", 40), ("R2", 56), ("R3", 120)):  # the first two are the block
                shape.add(next(s for s in lay.part_shapes(sheet, ref) if s.parts[0][3] == 0).moved(x, 60))
            if flag:
                shape.labels.append(("A3", "port", *flag, lay.RIGHT))
                shape.solid |= lay.nodes_in(lay.label_box(*flag, lay.RIGHT, "A3", True, "(3)"))
            (_, x, y), = lay.beside(sheet, lay.Drawing(shape, wires, [], (200, 120)), [(["R1", "R2"], [size], True)], 200, 120, draw.CORNER)
            own = [lay.around([lay.shifted(look.placed(rot, mirror)[1], a, b), *(t.box for t in shape.texts if t.owner == ref)]) for ref, a, b, rot, mirror in shape.parts[:2]]
            return (x, y, x + size[0], y + size[1]), own

        box, own = title([("A1", 30, 55, 58, 55)])  # a wire over the block: the title stood at its right end
        self.assertAlmostEqual(box[0] + size[0] / 2, (own[0][0] + own[1][2]) / 2, delta=2)
        self.assertLess(box[3], 55)
        flag = 38, 52
        box, own = title([], flag)  # what is written there must not read as the name of a signal's flag
        self.assertGreaterEqual(lay.gap_of(box, lay.label_box(*flag, lay.RIGHT, "A3", True, "(3)")), min(lay.gap_of(box, one) for one in own) + 1.5)

    def test_words_stand_on_the_side_of_their_part_and_not_behind_a_wire_of_others(self) -> None:
        look, size = draw.read_symbol(symbol_text("Device:R")), (9.0, 2.0)
        sheet = lay.Sheet({"R1": lay.Part("R1", look, {"1": "A", "2": "B"}, "1k")}, {"A": "wire", "B": "wire", "OTHER": "wire"})
        shape = next(s for s in lay.part_shapes(sheet, "R1") if s.parts[0][3] == 0).moved(60, 60)
        x0, y0, x1, y1 = lay.around([lay.shifted(look.placed(0, "")[1], 60, 60), *(t.box for t in shape.texts)])
        above, below = round(y0) - 1, round(y1) + 1
        for wires, side in (([], "above"), ([("A", 40, above, 80, above)], "above"), ([("OTHER", 40, above, 80, above)], "below"),
                            ([("OTHER", 40, above, 80, above), ("OTHER", 40, below, 80, below)], "beside")):
            (_, x, y), = lay.beside(sheet, lay.Drawing(shape, wires, [], (200, 120)), [(["R1"], [size], False)], 200, 120, draw.CORNER)
            there = "above" if y + size[1] <= y0 else "below" if y >= y1 else "beside"
            self.assertEqual(there, side, (wires, x, y))
            self.assertTrue(y < y1 and y + size[1] > y0 if side == "beside" else x < x1 and x + size[0] > x0, (wires, x, y))  # not off its corner

    def test_pins_of_different_length_are_not_joined_aslant(self) -> None:
        for net, role in (("GND", "ground"), ("+5V", "supply")):
            for ends, out in ((((-2, 4), (-4, 6)), lay.LEFT), (((14, 6), (16, 4)), lay.RIGHT), (((4, -2), (6, -4)), lay.UP), (((4, 14), (6, 16)), lay.DOWN)):
                pins = [lay.Pin(str(i), "power_in", *end, out) for i, end in enumerate(ends, 1)]
                chip = lay.Part("U1", lay.Symbol("Logic:CHIP", pins, (0, 0, 12, 12), True, ((0, 0, 12, 12),)), {"1": net, "2": net}, "CHIP")
                for shape in lay.part_shapes(lay.Sheet({"U1": chip}, {net: role}), "U1"):
                    self.assertEqual([line for _, *line in shape.wires if (line[0] == line[2]) == (line[1] == line[3])], [], (net, out))
                    _, x, y, angle, mirror = shape.parts[0]
                    reached = {tuple(line[i:i + 2]) for _, *line in shape.wires for i in (0, 2)} | {rail[2:4] for rail in shape.rails}
                    self.assertLessEqual({(a + x, b + y) for (a, b), _ in chip.symbol.placed(angle, mirror)[0].values()}, reached, (net, out))

    def test_the_name_of_a_wire_stands_beside_its_joints(self) -> None:
        for n in (3, 5, 7):
            for turn in (False, True):  # a wire of ten nodes with a branch, also upright
                points = [(0, 0, 10, 0), (n, 0, n, 6)]
                wires = [("OUT", *((b, a, d, c) if turn else (a, b, c, d))) for a, b, c, d in points]
                shape = lay.Shape(wires=wires)
                self.assertEqual(lay.name_wires(lay.Sheet({}, {"OUT": "wire"}, names={"OUT"}), shape, wires, [(0, n) if turn else (n, 0)]), (0, 0))
                [(net, role, x, y, way)] = shape.labels
                long = lay.text_width("OUT") / lay.CELL
                span = (x, x + long) if way == lay.RIGHT else (y - long, y)
                joint = n if way == (lay.UP if turn else lay.RIGHT) else 0
                self.assertFalse(span[0] < joint < span[1], (n, turn, x, y, way))

    def test_the_name_of_a_wire_keeps_off_the_name_of_a_symbol_that_lies_beside_it(self) -> None:
        for x, way in ((2, lay.RIGHT), (12, lay.LEFT)):
            wires = [("OUT", 0, 4, 14, 4)]
            shape = lay.Shape(wires=wires, rails=[("GND", "ground", x, 2, way)])
            self.assertEqual(lay.name_wires(lay.Sheet({}, {"OUT": "wire", "GND": "ground"}, names={"OUT"}), shape, wires), (0, 0))
            [(net, role, at, y, side)] = shape.labels
            there = lay.rail_boxes("GND", x, 2, way, True)[1]
            self.assertFalse(at < there[2] + 0.4 and there[0] - 0.4 < at + lay.text_width("OUT") / lay.CELL, (at, there))

    def test_a_long_string_is_cut_into_pieces_that_fit_the_sheet(self) -> None:
        resistor = draw.read_symbol(symbol_text("Device:R"))

        def pieces(strings: int, long: int) -> list:
            parts, roles = {}, {"+24V": "supply", "GND": "ground"}
            for s in range(strings):
                nets = ["+24V", *(f"S{s}_{i}" for i in range(1, long)), "GND"]
                roles.update((net, "wire") for net in nets[1:-1])
                parts.update((f"R{100 * s + i}", lay.Part(f"R{100 * s + i}", resistor, {"1": nets[i - 1], "2": nets[i]}, "10k")) for i in range(1, long + 1))
            twos, others = lay.reduce_two(lay.Sheet(parts, roles), list(parts))
            self.assertEqual((others, sorted(ref for two in twos for ref in two.refs())), ([], sorted(parts)))
            return sorted(len(two.refs()) for two in twos)

        for strings, long, expected in ((1, 10, [10]), (1, 11, [5, 6]), (1, 24, [8, 8, 8]), (1, 21, [7, 7, 7]), (3, 4, [12]), (2, 14, [7, 7, 7, 7])):
            self.assertEqual(pieces(strings, long), expected, (strings, long))

    def test_a_part_that_no_a4_sheet_holds_is_named(self) -> None:
        pins = [lay.Pin(str(i), "passive", -2, 2 * i, lay.LEFT) for i in range(80)]
        sheet = lay.Sheet({"U7": lay.Part("U7", lay.Symbol("MCU:LARGE", pins, (0, 0, 40, 160), True, ((0, 0, 40, 160),)), {"0": "A"}, "LARGE")}, {"A": "tag"})
        with self.assertRaisesRegex(ValueError, r"^U7 with the names at its pins takes \d+ x 20\d mm, but an A4 sheet has room for 267 x 168 mm$"):
            lay.draw_sheets([(sheet, 210, 132, (86, 26))])

    def test_a_wire_through_a_name_and_a_text_on_a_name_count(self) -> None:
        sheet = lay.Sheet({}, {"SIGNAL": "tag", "OTHER": "wire", "+5V": "supply"})
        shape = lay.Shape()
        lay.attach_name(shape, sheet, "SIGNAL", 0, 0, lay.RIGHT, 2)
        lay.attach_rail(shape, "+5V", "supply", 20, 0, lay.UP, 0)
        for wires, clashes in (([], 0), ([("OTHER", 0, 4, 9, 4)], 0), ([("OTHER", 4, -4, 4, 4)], 1), ([("OTHER", 16, -3, 24, -3)], 1)):
            self.assertEqual(lay.settle_texts(sheet, shape, wires)[0], clashes, wires)

    def test_a_wire_goes_round_a_text_that_found_no_better_place(self) -> None:
        text = {(10, y) for y in range(3, 8)}
        shape = lay.Shape(ends=[("A", "R1", 2, 5, lay.RIGHT), ("A", "R2", 18, 5, lay.LEFT), ("B", "R3", 2, 9, lay.RIGHT), ("B", "R4", 18, 9, lay.LEFT)], print=set(text))
        wiring = lay.Wiring(shape, 21, 13)
        straight = wiring.run()  # the text may still move
        wires, _ = wiring.lines({})
        self.assertEqual(sorted(wires), [("A", 2, 5, 18, 5), ("B", 2, 9, 18, 9)])
        self.assertGreater(wiring.around(text), straight)
        wires, _ = wiring.lines({})
        self.assertTrue(text.isdisjoint(node for _, *line in wires for node in lay.run_of(*line)), wires)
        self.assertIn(("B", 2, 9, 18, 9), wires)  # this one was in nobody's way
        ends = [tuple(line[i:i + 2]) for net, *line in wires if net == "A" for i in (0, 2)]
        self.assertTrue({(2, 5), (18, 5)} <= set(ends), wires)  # and it still leads from one end to the other

    def test_joints_of_a_wire_keep_apart_from_each_other_and_from_the_pins(self) -> None:
        trunk = [("A", "R1", 0, 10, lay.RIGHT), ("A", "R1", 24, 10, lay.LEFT), ("A", "R1", 10, 16, lay.UP)]
        for x, joint in ((8, 12), (22, 24)):  # the shortest way would end right beside the joint at 10, or beside the pin at 24
            shape = lay.Shape(solid={(x, 5)}, wires=[("A", 0, 10, 24, 10), ("A", 10, 10, 10, 16)], ends=[*trunk, ("A", "R2", x, 4, lay.RIGHT)])
            wiring = lay.Wiring(shape, 28, 20)
            wiring.run()
            self.assertEqual(wiring.lines({(a, b): 1 for _, _, a, b, _ in trunk})[1], [(10, 10), (joint, 10)])

    def test_what_kicad_draws_twice_is_drawn_once(self) -> None:
        def text(word: str) -> str:
            return f'<text x="1" y="2"\nopacity="0">{word}</text>\n<g class="stroked-text"><desc>{word}</desc>\n<path d="M1 1\nL2 2\n" />\n</g>'

        blue, red = ('<g style="stroke:#%s;">\n' % colour for colour in ("006464", "840000"))
        head, pin = '<svg viewBox="0 0 1 1">\n<desc>Image generated by Eeschema-SVG </desc>\n', '<path d="M5 5\nL6 5\n" />\n'
        twice = head + red + pin + "</g>\n" + blue + text("R1") + text("10k") + "</g>\n" + blue + pin + "</g>\n" + red + pin + "</g>\n" + blue + text("R1") + "</g>\n</svg>"
        once = head + red + "\n</g>\n" + blue + text("10k") + "</g>\n" + blue + pin + "</g>\n" + red + pin + "</g>\n" + blue + text("R1") + "</g>\n</svg>"
        with tempfile.TemporaryDirectory() as folder:
            for svg, expected in ((twice, once.replace(red + "\n", red, 1)), (twice.replace("Eeschema", "PCBNEW"), None)):
                path = Path(folder, "sheet.svg")
                path.write_text('<?xml version="1.0"?>\n' + svg, encoding="utf-8")
                self.assertEqual(re.sub(r"\n+", "\n", deliver.inline_svg(path)), re.sub(r"\n+", "\n", expected or svg.replace("Eeschema", "PCBNEW")))

    def test_a_line_is_followed_over_its_joints(self) -> None:
        wires = [("A", 0, 0, 4, 0), ("A", 4, 0, 10, 0), ("A", 4, 0, 4, 6), ("B", 10, 0, 12, 0), ("A", 14, 0, 12, 0)]
        self.assertEqual(lay.straight(wires, "A"), [[False, 0, 0, 10], [False, 0, 12, 14], [True, 4, 0, 6]])

    def test_the_value_of_a_resistor_is_read(self) -> None:
        said = {"0.24R": 0.24, "0R05": 0.05, "R005": 0.005, "5m": 0.005, "10 mΩ": 0.01, "0,1": 0.1, "33": 33, "100": 100, "4.7k": 4700, "4k7": 4700, "2k2 1%": 2200, "1M": 1e6, "2M2": 2.2e6}
        for value, expected in (*said.items(), ("DNP", draw.math.inf), ("", draw.math.inf)):
            self.assertAlmostEqual(draw.ohms(value), expected, msg=value)

    def test_arrow_names_are_short(self) -> None:
        for names, short in ((["HALL_U", "HALL_V", "HALL_W"], "HALL_U/V/W"), (["A1", "A2", "A3"], "A1–3"), (["A1", "A3"], "A1/3"), (["OUT"], "OUT"), (["PWM", "EN"], "PWM, EN"),
                             ([f"S{c}X" for c in "ABCDEFGHI"], "SAX, SBX, SCX, SDX, SEX … (+4)")):
            self.assertEqual(dia.short_names(names), short)

    def test_words_beside_parts_are_divided_evenly_and_numbers_keep_their_units(self) -> None:
        self.assertEqual(draw.forms_of("trips at  2.45 V", 1.6, False), [["trips at 2.45 V"], ["trips at", "2.45 V"], ["trips", "at", "2.45 V"]])
        self.assertEqual(draw.forms_of("6.8 V로 제한", 1.6, True), [["6.8 V로 제한"], ["6.8 V로", "제한"]])
        self.assertEqual([len(lines) for lines in draw.forms_of("keeps the output of the amplifier away from the long cable", 1.6, False)], [2, 3])  # too long for one
        self.assertEqual("".join(draw.forms_of("W" * 40, 1.6, False)[0]), "W" * 40)

    def test_long_texts_are_wrapped_to_the_width(self) -> None:
        for text in ("전원 입력과 역접속 보호와 벌크 커패시터", "one_very_long_word_without_any_space_in_it", "a b c", ""):
            lines = dia.wrap(text, 30.0, 2.0, True)
            self.assertEqual("".join(lines).replace(" ", ""), text.replace(" ", ""))
            self.assertTrue(all(dia.width_of(line, 2.0, True) <= 30.0 for line in lines), lines)

    def test_boxes_of_the_block_diagram_do_not_touch_and_arrows_keep_out_of_them(self) -> None:
        blocks = [draw.Block(f"b{i}", f"Block {i}", ["R1"], "what it does", ["in"] if not i else [], ["out"] if i == 6 else []) for i in range(7)]
        bundles = [dia.Bundle("supply", "b0", ["b1", "b2", "b3"], ["+5V"])] + [dia.Bundle("signal", f"b{i}", [f"b{i + 1}"], [f"S{i}"], bool(i % 2)) for i in range(1, 6)]
        drawn = dia.draw(blocks, bundles, (12, 23, 222, 120), False, draw.WORDS["en"], 0)
        rects = [(b.x, b.y, b.x + b.w, b.y + b.h) for b in drawn.boxes]
        self.assertEqual(sorted(b.id for b in drawn.boxes), [b.id for b in blocks])
        for i, a in enumerate(rects):
            self.assertTrue(12 <= a[0] and a[2] <= 222 and 23 <= a[1] and a[3] <= 120, a)
            self.assertFalse(any(dia.meet(a, b) for b in rects[i + 1:]))
        for kind, points in drawn.lines:
            for (x1, y1), (x2, y2) in zip(points, points[1:]):
                self.assertTrue(x1 == x2 or y1 == y2)
                for a in rects:  # it may end at an edge, not run through the box
                    self.assertFalse(max(min(x1, x2), a[0] + 0.01) < min(max(x1, x2), a[2] - 0.01) and a[1] < y1 < a[3] and y1 == y2, (kind, points, a))
                    self.assertFalse(max(min(y1, y2), a[1] + 0.01) < min(max(y1, y2), a[3] - 0.01) and a[0] < x1 < a[2] and x1 == x2, (kind, points, a))
        self.assertEqual((drawn.unplaced, drawn.lost, drawn.over), (0, 0, 0))
        self.assertEqual(sum(1 for kind, *_ in drawn.heads if kind == "supply"), 3)
        apart = {(kind, *points[0]) for kind, points in drawn.lines[2:] if not any(a[0] <= points[0][0] <= a[2] and a[1] <= points[0][1] <= a[3] for a in rects)}
        self.assertEqual(set(drawn.dots), apart)  # where an arrow leaves another one of the same signal

    def test_two_branches_of_an_arrow_share_one_dot_behind_its_name_and_well_before_the_heads(self) -> None:
        blocks = [draw.Block(name, name, ["R1"], at=at) for name, at in (("source", (0, 1)), ("up", (1, 0)), ("middle", (1, 1)), ("down", (1, 2)))]
        drawn = dia.draw(blocks, [dia.Bundle("signal", "source", ["up", "middle", "down"], ["OK"])], (12, 23, 222, 120), False, draw.WORDS["en"], 0)
        (_, x, _, justify, _), = drawn.texts
        (_, dot, y), = drawn.dots
        self.assertEqual(justify, "")
        self.assertLess(x, dot)
        self.assertEqual((len(drawn.heads), min(abs(dot - a) + abs(y - b) for _, a, b, _ in drawn.heads) >= 6), (3, True), drawn.heads)

    def test_a_main_sheet_with_many_blocks_and_connectors_keeps_its_texts_apart_and_inside(self) -> None:
        long, area = "reads the sensors and switches the pump; stops it when the tank is empty or the current is too high", (12, 20, 222, 128)
        names = ["12 V adapter (J1)", "Temperature sensor (J2)", "Programming header (J6)", "Relay contact (J10)", "Pump (J8)", "Buttons (J5)"]
        rnd = random.Random(3)
        for turn in range(12):
            columns, rows = rnd.choice(((3, 3), (4, 3), (4, 4)))
            cells = [(c, r) for r in range(rows) for c in range(columns)]
            blocks = [draw.Block(f"b{i}", rnd.choice(("Power input", "Controller with display")), ["R1"], rnd.choice((long, "fuse", "")), rnd.sample(names, rnd.choice((0, 0, 1, 3))),
                                 rnd.sample(names, rnd.choice((0, 0, 1))), "", cell) for i, cell in enumerate(cells)]
            bundles = [dia.Bundle("supply", "b0", [b.id for b in blocks[1:]], ["+5V"])] + [dia.Bundle("signal", f"b{i}", [f"b{i + 1}"], ["PWM"]) for i in range(1, len(blocks) - 1)]
            drawn = dia.draw(blocks, bundles, area, bool(turn % 2), draw.WORDS["en"], 0)
            self.assertEqual(drawn.over, 0, turn)
            size = drawn.sizes[2]
            boxes = [(b.x, b.y, b.x + b.w, b.y + b.h) for b in drawn.boxes]
            outer = [text for text in drawn.texts if " ".join(text[4]) in names]
            for _, x, y, justify, lines in outer:
                wide, high = max(dia.width_of(line, size, bool(turn % 2)) for line in lines) / lay.CELL, dia.line_of(size) * len(lines)
                boxes.append((x, y, x + wide, y + high) if justify == "left" else (x - wide / 2, y, x + wide / 2, y + high))
            for i, a in enumerate(boxes):
                self.assertTrue(area[0] <= a[0] and a[2] <= area[2] + 1 and area[1] <= a[1] and a[3] <= area[3], (turn, a))
                self.assertEqual([b for b in boxes[i + 1:] if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]], [], (turn, a))

    def test_the_font_for_korean_is_asked_from_the_system(self) -> None:
        with mock.patch.dict(draw.os.environ, {"EDA_DRAWING_FONT": ""}):
            self.assertEqual(draw.find_face("plain text"), "")
            with mock.patch.object(draw.sys, "platform", "win32"):
                self.assertEqual(draw.find_face("전원"), "Malgun Gothic")
            for said, face in (("NanumGothic,나눔고딕\nZ Font\n", "NanumGothic"), ("Some Mono\nOther Font\n", "Other Font"), ("", "")):
                with mock.patch.object(draw.sys, "platform", "linux"), mock.patch.object(deliver, "run", lambda *_: (0, said)):
                    self.assertEqual(draw.find_face("전원"), face)


def kicad_symbols() -> Path | None:
    """The folder with the symbols of the installed KiCad, when kicad-cli is there too."""
    cli = deliver.find_kicad_cli()
    if cli is None or shutil.which(cli) is None:
        return None
    near = Path(shutil.which(cli)).resolve().parent.parent
    folders = [draw.os.environ.get("KICAD10_SYMBOL_DIR") or "none", near / "share" / "kicad" / "symbols", near / "SharedSupport" / "symbols"]
    return next((Path(f) for f in folders if (Path(f) / "power.kicad_sym").is_file()), None)


@unittest.skipIf(kicad_symbols() is None, "KiCad was not found")
class WithKicad(unittest.TestCase):
    """The same projects through KiCad itself: its netlist, its rule checks, its pictures."""

    def test_kicad_reads_the_drawing_as_the_test_does(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for parts, blocks, pages in ((AMPLIFIER, AMPLIFIER_BLOCKS, 3), (LAMP, None, None)):
                folder = Path(tmp).resolve() / f"n{len(parts)}"
                folder.mkdir()
                project = make_project(folder, parts, library=kicad_symbols())
                (project / "demo.kicad_pcb").unlink()  # it is no real board
                if blocks:
                    (folder / "blocks.json").write_text(json.dumps({**blocks, "pages": "each"}), encoding="utf-8")
                made = draw.make(project, folder / "out", folder / "blocks.json" if blocks else None)
                self.assertEqual((made["problems"], made["notes"], list(made["found"])), ([], [], ["ERC"]))
                nets, _ = draw.net_groups(deliver.find_kicad_cli(), made["main"], folder)
                read = Netlist(made["main"])
                self.assertEqual(set(nets.values()), set(read.nets.values()))
                self.assertEqual({n for n in nets if not n.startswith("Net-(")}, {n for n in read.nets if not n.startswith("Net-(")})
                sheets = made["pdf"].read_bytes().count(b"/Type /Page\n") or made["pdf"].read_bytes().count(b"/Type /Page ") or None
                if pages and sheets:
                    self.assertEqual(sheets, pages)

    def test_the_flags_of_signals_are_as_large_as_kicad_draws_them_and_their_page_numbers_keep_off(self) -> None:
        two, res = "Connector_Generic:Conn_01x05", "Device:R"
        parts = {"J1": (two, "PORT", ["IN", "BUS_DATA", "LINE", "GND", "GND"]), "R1": (res, "1k", ["IN", "SIGNAL"]), "R2": (res, "1k", ["BUS_DATA", "GND"]), "R3": (res, "1k", ["LINE", "GND"]),
                 "C1": ("Device:C", "1n", ["SIGNAL", "GND"]), "U1": ("Logic:GATE", "LOGIC", ["SIGNAL", "GND", "OUT", "+5V", "GND"]), "J2": (two, "PORT", ["OUT", "BUS_DATA", "LINE", "+5V", "GND"])}
        blocks = [{"id": "one", "title": "One", "in": ["In (J1)"], "parts": ["J1", "R1", "R2", "R3", "C1"]}, {"id": "two", "title": "Two", "out": ["Out (J2)"], "parts": ["U1", "J2"]}]
        seen = set()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            project = make_project(folder, parts, library=kicad_symbols())
            (project / "demo.kicad_pcb").unlink()
            (folder / "blocks.json").write_text(json.dumps({"format": draw.FORMAT, "title": "Flags", "blocks": blocks, "pages": "each", "from": {"BUS_DATA": ["one", "two"]}}), encoding="utf-8")
            made = draw.make(project, folder / "out", folder / "blocks.json")
            self.assertEqual(made["problems"], [])
            self.assertEqual(deliver.run([deliver.find_kicad_cli(), "sch", "export", "svg", "-o", str(folder / "svg"), str(made["main"])])[0], 0)
            for name, page in (("one", "(3)"), ("two", "(2)")):
                picture = (folder / "svg" / f"demo-{name}.svg").read_text(encoding="utf-8")
                frames = []
                for path in re.findall(r'<path [^>]*?d="(M[^"]+)"', picture):
                    points = [(float(x), float(y)) for x, y in re.findall(r"(-?[\d.]+)[ ,](-?[\d.]+)", path)]
                    if len(points) == 6:
                        frames.append((min(x for x, _ in points), min(y for _, y in points), max(x for x, _ in points), max(y for _, y in points)))
                numbers = [(float(x), float(y), float(long) * (-1 if anchor == "end" else 1)) for x, y, long, anchor in
                           re.findall(rf'<text x="([\d.]+)" y="([\d.]+)"\s+textLength="([\d.]+)"[^>]*?text-anchor="(\w+)"[^>]*>{re.escape(page)}<', picture)]
                for label in draw.kids(draw.parse((folder / "out" / f"{name}.kicad_sch").read_text(encoding="utf-8")), "global_label"):
                    x, y, angle = (float(v) for v in draw.kid(label, "at")[1:4])
                    way = -1 if angle == 180 else 1
                    frame, = [f for f in frames if abs(f[0 if way > 0 else 2] - x) < 0.02 and abs((f[1] + f[3]) / 2 - y) < 0.02]
                    end = frame[2 if way > 0 else 0]
                    number, = [n for n in numbers if abs(n[1] - y) < 1.5 and 0 < (n[0] - end) * way < 3]
                    self.assertAlmostEqual((number[0] - end) * way, 0.7, delta=0.12, msg=str(label[1]))
                    box = [v * lay.CELL for v in lay.label_box(x / lay.CELL, y / lay.CELL, (way, 0), str(label[1]), True, page)]
                    self.assertTrue(box[0] <= min(frame[0], number[0] + number[2]) + 0.1 and max(frame[2], number[0] + number[2]) <= box[2] + 0.1, (label[1], box, frame, number))
                    self.assertTrue(box[1] <= frame[1] + 0.02 and frame[3] <= box[3] + 0.02, (label[1], box, frame))
                    seen.add((draw.word(label, "shape"), way))
        self.assertEqual({form for form, _ in seen}, set(draw.BEHIND))
        self.assertEqual({way for _, way in seen}, {1, -1})

    def test_letters_are_as_wide_as_kicad_draws_them(self) -> None:
        texts, writer = ["NC_NC11", "TSR0.6-48120WI", "VIN-D13 (option)", "MMBT3904W @ 25 C", "10 k + 100 µF ±10 %", "'illicit', jaguar; fully quoted?"], draw.Writer("x", "")
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp).resolve() / "x.kicad_sch"
            file.write_text(writer.sheet(writer.uid("x"), "x", "2026-12-23", [], [], [writer.text(text, 20, 20 + 5 * i, lay.SIZE, "text") for i, text in enumerate(texts)]), encoding="utf-8")
            self.assertEqual(deliver.run([deliver.find_kicad_cli(), "sch", "export", "svg", "-o", str(file.parent), str(file)])[0], 0)
            printed = re.findall(r'<text [^>]*textLength="([\d.]+)"[^>]*>([^<]+)</text>', file.with_suffix(".svg").read_text(encoding="utf-8"))
        wide = {html.unescape(text): float(length) for length, text in printed}
        for text in texts:
            self.assertAlmostEqual(lay.text_width(text) / wide[text], 1, delta=0.02, msg=text)


if __name__ == "__main__":
    unittest.main()
