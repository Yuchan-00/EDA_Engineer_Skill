# Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE.
"""The schematic of an ai-eda project drawn again for a reader: the main sheet as a block diagram, then textbook-style sheets, all of them A4.

    python <skill>/scripts/draw_schematic.py PROJECT [--blocks FILE.json] [--out DIR] [--lang ko|en] [--png]

ai-eda draws the circuit on one sheet of any size and in the style its own setting names; this script leaves that file and the setting
alone. It reads the project's schematic and writes a KiCad project of its own into DIR (PROJECT/deliverables/schematic): the main
sheet with the blocks and what runs between them, one sheet per block (one for all blocks of a small circuit), a copy of the board that
belongs to these sheets, a PDF of all sheets, and blocks.json, the division it used. A drawing that was edited in KiCad since is kept
beside the new one, and one that a check finds wrong goes into a folder of its own, DIR_rejected.

--blocks    how the circuit is divided and what the blocks are called (references/drawing.md); without it the division is that of the
            last drawing in DIR, else it is guessed
--lang      language of the few words the script adds itself (default: Korean when the titles of the blocks file are)
--png       also a picture of every sheet, to look at

Nothing is redesigned: KiCad's own netlist of the new sheets must hold the same parts and the same connections as that of the checked
schematic, and ERC and DRC (with schematic parity) must find nothing that they do not find in the checked files. What differs is printed
as PROBLEM.

Exit codes: 0 drawn, and the checks found nothing; 1 drawn, but a check found a PROBLEM: do not use these files; 2 usage error, no
project, a mistake in the blocks file, or a file that cannot be read or replaced; 3 not possible here (no kicad-cli or one that fails,
or KiCad's symbols were not found).
Python 3.8 or newer, standard library and kicad-cli only.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import itertools
import json
import math
import multiprocessing
import os
import re
import shutil
import sys
import tempfile
import threading
import uuid
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

sys.dont_write_bytecode = True  # no cache folder in the skill's own
sys.path.insert(0, str(Path(__file__).resolve().parent))
import block_diagram as dia  # noqa: E402 - these three lie beside this file
import deliver  # noqa: E402
import sheet_layout as lay  # noqa: E402

FORMAT = "eda-engineer-drawing/1"
BLOCKS = "blocks.json"  # beside the drawing: its division, and the hashes of its files
MOST = 26  # parts that one A4 sheet still shows legibly
CROWD = 16  # blocks that the main sheet still shows legibly
MANY = 12  # pins of one signal on a sheet: with more, its name at each is easier to follow than a wire, and much quicker to draw
FEW = 10  # pins of a supply on the sheet it comes from: up to so many hang on a wire, more get its symbol
SMALL = 18  # parts up to which blocks share one sheet
FACTS = 8  # lines of the table on the main sheet
SUPPLY = re.compile(r"[+-]\d+(\.\d+)?(V\d*)?|[AD]?V(CC|DD)(_\w+)?", re.I)  # names that nobody gives a signal, whatever the design file calls the net
SIGNAL = re.compile(r"signal|control|data|pwm|신호|제어|데이터", re.I)  # what has a voltage in its name but is no supply
DUAL = "Device:R_Potentiometer_Dual_Separate"  # a dual potentiometer as two; ai-eda refuses it, so the design has a symbol with six pins there
ACROSS = 262.0  # mm, width of a sheet inside its frame
TITLE, TEXT, HEAD, LINE = 4.0, 1.7, 3.0, 1.6  # mm, heights of the title and text of the main sheet, and of those of the others
#: where the numbers of the other sheets begin, in nodes from the end of a signal's flag: as KiCad 10 draws its forms, that leaves 1 mm between them
BEHIND = {"input": -0.6, "output": 0.1, "bidirectional": 0.25, "passive": -0.75}
CAPTION, STAGE = 45.0, 2.0  # mm, width of the words beside some parts of a circuit, and height of a block's title among others on one sheet


# ------------------------------------------------------------------------------------------------ KiCad's files

class Q(str):
    """A quoted string of a KiCad file."""


TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([()])|([^\s()"]+)')


def parse(text: str) -> list:
    stack: list = [[]]
    for quoted, bracket, word in TOKEN.findall(text):
        if bracket == "(":
            stack.append([])
        elif bracket == ")":
            done = stack.pop()
            stack[-1].append(done)
        elif word:
            stack[-1].append(word)
        else:
            stack[-1].append(Q(re.sub(r"\\(.)", lambda m: "\n" if m[1] == "n" else m[1], quoted)))
    return stack[0][0]


def kids(node: list, name: str) -> list:
    return [k for k in node if isinstance(k, list) and k and k[0] == name]


def kid(node: list, name: str) -> list | None:
    return next(iter(kids(node, name)), None)


def word(node: list, name: str, default: str = "") -> str:
    """The first value of the child ``name``."""
    found = kid(node, name)
    return str(found[1]) if found and len(found) > 1 else default


def closing(text: str, start: int) -> int:
    """The index just behind the bracket that closes the one at ``start``."""
    depth, i, n = 0, start, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("the brackets of the file do not match")


def pieces(text: str, start: int) -> list:
    """The bracketed children of the element that begins at ``start``, as text."""
    end, out, i = closing(text, start) - 1, [], start + 1
    while i < end:
        if text[i] == "(":
            j = closing(text, i)
            out.append(text[i:j])
            i = j
        else:
            i = re.compile(r'"(?:[^"\\]|\\.)*"|.', re.S).match(text, i).end()
    return out


def quoted(text: object) -> str:
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def read_symbol(raw: str, only: int = 0) -> lay.Symbol:
    """Pins and size of a symbol, in nodes; ``only``: of this unit of one that has several."""
    tree = parse(raw)
    pins, drawn = [], []

    def add(points: list) -> None:
        drawn.append((min(x for x, _ in points) / lay.CELL, min(y for _, y in points) / lay.CELL, max(x for x, _ in points) / lay.CELL, max(y for _, y in points) / lay.CELL))

    for part in kids(tree, "symbol"):
        unit, style = (int(v) for v in str(part[1]).rsplit("_", 2)[1:])
        if unit > 1 and not only:
            raise ValueError(f"{tree[1]} has more than one unit; ai-eda draws none of these")
        if style > 1 or only and unit not in (0, only):
            continue
        for item in part[2:]:
            kind = item[0] if isinstance(item, list) and item else ""
            if kind == "pin":
                x, y, angle = (float(v) for v in kid(item, "at")[1:4])
                turn = math.radians(angle)
                pins.append(lay.Pin(word(item, "number"), str(item[1]), x / lay.CELL, y / lay.CELL, (-round(math.cos(turn)), -round(math.sin(turn))), word(item, "name")))
            elif kind in ("rectangle", "arc"):
                add([(float(p[1]), float(p[2])) for p in (kid(item, key) for key in ("start", "mid", "end")) if p])
            elif kind in ("polyline", "bezier"):
                add([(float(x), float(y)) for _, x, y in kids(kid(item, "pts"), "xy")])
            elif kind == "circle":
                (_, x, y), r = kid(item, "center"), float(word(item, "radius"))
                add([(float(x) - r, float(y) - r), (float(x) + r, float(y) + r)])
    box = lay.around(drawn or [(p.x, p.y, p.x, p.y) for p in pins] or [(0.0, 0.0, 0.0, 0.0)])
    numbered, named = ("hide" not in told and ["hide", "yes"] not in told for told in (kid(tree, key) or [] for key in ("pin_numbers", "pin_names")))
    offset = kid(kid(tree, "pin_names") or [], "offset")
    return lay.Symbol(str(tree[1]), pins, box, numbered, tuple(drawn), named, offset is not None and float(offset[1]) == 0)


# ------------------------------------------------------------------------------------------------ the design as it is

LEADING = ("F", "FL", "FB", "D", "L", "SW", "S", "K", "JP", "NT", "Q", "R", "RS", "TH")  # parts that lead a supply on, by the letters of their references
LOADS = ("R", "RS", "C", "D", "L", "TP", "H", "RV", "TH", "K", "LS", "BZ", "M", "LED", "MK")  # parts that give no supply when nothing is known to lead there
SYMBOLS = ((r"Device:(Fuse|Polyfuse|CircuitBreaker)", "F"), ("Device:Thermistor", "TH"), ("Device:FerriteBead", "FB"), (r"Filter:|Device:L_\w*Coupled", "FL"),
           (r"Device:L(_|$)", "L"), (r"Device:(D|LED)(_(?!Bridge)|$)|Diode:", "D"), (r"Device:R(_(US|Small|Shunt|45deg)|$)", "R"), (r"Device:C(_|$)", "C"),
           ("Transistor_", "Q"), ("Relay:", "K"), ("Switch:", "SW"), ("Jumper:", "JP"), ("Device:NetTie", "NT"))


@dataclass
class Component:
    ref: str
    value: str
    symbol: str  # library:name
    uuid: str
    flags: str  # exclude_from_sim ... dnp, as in the file
    fields: list  # (name, value) without the reference
    unit: int = 0  # 1, 2: only this half of the part, whose reference is the letter less


@dataclass
class Design:
    name: str
    folder: Path
    parts: dict  # ref -> Component
    symbols: dict  # library:name -> its definition as text
    shapes: dict  # library:name -> sheet_layout.Symbol
    nets: dict  # net -> [(ref, pin number)]
    kinds: dict  # net -> ground, power, signal, ...
    near: list  # (ref, ref): a capacitor and the circuit it belongs to
    ir: dict
    source: Path  # the schematic it was read from
    halves: dict = field(default_factory=dict)  # ref of a dual potentiometer -> the refs of its two halves in ``parts``

    def __post_init__(self) -> None:
        self.net_of = {pin: net for net, pins in self.nets.items() for pin in pins}
        self.types = {(ref, p.number): p.kind for ref, c in self.parts.items() for p in self.shapes[c.symbol].pins}
        self.acts = {ref: acts_as(ref, c.symbol) for ref, c in self.parts.items()}

    def other(self, ref: str, number: str) -> str | None:
        """The net at the other end of a part with two pins."""
        pins = [p.number for p in self.shapes[self.parts[ref].symbol].pins]
        return self.net_of.get((ref, pins[pins[0] == number])) if len(pins) == 2 else None

    def across(self, ref: str, number: str) -> str | None:
        """The net at the other end of a transistor's channel: the pin that looks the opposite way in its symbol."""
        pins = {p.number: p.out for p in self.shapes[self.parts[ref].symbol].pins}
        out = pins.get(number, (0, 0))
        return next((self.net_of.get((ref, n)) for n, o in pins.items() if o == (-out[0], -out[1]) and n != number), None)

    def is_connector(self, ref: str) -> bool:
        return self.parts[ref].symbol.startswith("Connector") and not self.is_module(ref)

    def is_module(self, ref: str) -> bool:
        """Whether a part is a bought module that is drawn as the header it sits on."""
        return self.parts[ref].symbol.startswith("Connector") and re.match(r"(U|IC|A|PS|MOD)\d", ref) is not None


def acts_as(ref: str, symbol: str) -> str:
    """The letters by which the rules for supplies know a part: those of its reference, or for one such as PTC1 or RLY2 those of its symbol."""
    letters = re.match(r"[A-Z]*", ref)[0]
    return letters if letters in LEADING or letters == "C" else next((kind for start, kind in SYMBOLS if re.match(start, symbol)), letters)


def read(path: Path) -> str:
    """The text of one of the project's files; ValueError when it is not there."""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ValueError(f"there is no {path}") from None


def halves_of(parts: dict) -> dict:
    """The dual potentiometers among ``{ref: (the numbers of its pins, the name of its footprint)}``, each with the refs of its two halves."""
    return {ref: (f"{ref}A", f"{ref}B") for ref, (numbers, footprint) in parts.items() if numbers == set("123456") and re.search(r"Potentiometer.*(Dual|Double)", footprint)}


def read_design(folder: Path, called: str = "") -> Design:
    """``called``: the name of the new files, if not the project's own."""
    ir = json.loads(read(folder / "ir.json"))
    name = ir["project"].get("id") or ir["project"]["name"]
    source = folder / f"{name}.kicad_sch"
    text = read(source)
    symbols, parts = {}, {}
    for piece in pieces(text, text.index("(kicad_sch")):
        if piece.startswith("(lib_symbols"):
            symbols = {str(parse(p)[1]): p for p in pieces(piece, 0)}
        elif piece.startswith("(symbol"):
            tree = parse(piece)
            fields = [(str(p[1]), str(p[2])) for p in kids(tree, "property")]
            values = dict(fields)
            ref = values["Reference"]
            if ref.startswith("#"):
                continue
            flags = " ".join(f"({f} {word(tree, f, d)})" for f, d in (("exclude_from_sim", "no"), ("in_bom", "yes"), ("on_board", "yes"), ("dnp", "no")))
            parts[ref] = Component(ref, values.get("Value", ""), word(tree, "lib_id"), word(tree, "uuid"), flags, [f for f in fields if f[0] != "Reference"])
    shapes = {c.symbol: read_symbol(symbols[c.symbol]) for c in parts.values()}
    halves = halves_of({ref: ({p.number for p in shapes[c.symbol].pins}, dict(c.fields).get("Footprint", "")) for ref, c in parts.items()})
    if halves:
        try:
            symbols[DUAL] = library_symbol(ir, DUAL.split(":")[1], "Device")
        except NotHere:
            halves = {}  # it stays the symbol of the design
    for ref, both in halves.items():
        whole = parts.pop(ref)
        for unit, half in enumerate(both, 1):
            parts[half] = replace(whole, ref=half, symbol=f"{DUAL}/{unit}", unit=unit, uuid=whole.uuid if unit == 1 else str(uuid.uuid5(NAMESPACE, whole.uuid)))
            shapes[parts[half].symbol] = read_symbol(symbols[DUAL], unit)
    nets, kinds = {}, {}
    for net in ir["nets"]:
        pins = [(halves[p["component_ref"]][p["pin_number"] in "456"] if p["component_ref"] in halves else p["component_ref"], p["pin_number"]) for p in net["pins"]]
        nets[net["name"]] = [pin for pin in pins if pin[0] in parts]
        kinds[net["name"]] = "power" if net["kind"] == "signal" and SUPPLY.fullmatch(net["name"]) else net["kind"]
    near = [(a["terminal"]["component_ref"], a["ic_pin"]["component_ref"]) for a in (ir.get("topology") or {}).get("pin_associations") or ()]
    return Design(called or name, folder, parts, symbols, shapes, nets, kinds, near, ir, source, halves)


# ------------------------------------------------------------------------------------------------ the blocks

@dataclass
class Block:
    id: str
    title: str
    parts: list
    text: str = ""
    inputs: list = field(default_factory=list)
    outputs: list = field(default_factory=list)
    note: str = ""
    at: tuple | None = None  # column and row on the main sheet
    again: int = 1  # which of the arrangements that the search finds from different starts


@dataclass
class Plan:
    title: str
    blocks: list
    text: str = ""
    facts: list = field(default_factory=list)  # (name, value) for the main sheet
    supplies: list | None = None
    origin: dict = field(default_factory=dict)  # name of nets, * for any end -> the block or the blocks they come from
    meaning: dict = field(default_factory=dict)  # name of nets, * for any end -> what they say, in words
    captions: list = field(default_factory=list)  # (references, what these parts do), printed beside them
    pages: str | list = ""  # one, each, the ids of the blocks by sheet, or empty for the usual choice


@dataclass
class Page:
    """A sheet of the circuit: one block, or several small ones."""

    id: str
    title: str
    text: str
    notes: list
    blocks: list

    @property
    def parts(self) -> list:
        return [ref for block in self.blocks for ref in block.parts]

    @property
    def again(self) -> int:
        return 1 + sum(block.again - 1 for block in self.blocks)


KEYS = {"format": str, "title": str, "text": str, "facts": list, "supplies": list, "from": dict, "meaning": dict, "captions": dict, "pages": (str, list),
        "blocks": list, "files": dict}
NO_FILE = re.compile(r"con|prn|aux|nul|com\d|lpt\d|private|secrets|credentials", re.I)  # Windows' own names, and what deliver.py keeps out of the zip
BLOCK_KEYS = {"id": str, "title": str, "text": str, "in": list, "out": list, "note": str, "parts": list, "at": list, "try": int}


class Mistake(ValueError):
    """Something wrong with a blocks file: whoever wrote it has to correct it."""


def read_plan(path: Path, design: Design) -> Plan:
    """The blocks as the file names them; `Mistake` with everything that is wrong with it."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))  # some editors of Windows put a mark before the text
        json.dumps(data, ensure_ascii=False).encode("utf-8")  # no half characters
    except (OSError, ValueError) as e:
        raise Mistake(f"{path}: {getattr(e, 'strerror', None) or e}") from None
    outline = dia.HANGUL.search(str(data)) is not None or dia.FOREIGN.search(str(data)) is not None  # else the sheets are written in KiCad's own, wider letters
    wrong, names = [], {str: "a text", list: "a list", dict: "an object", int: "a number", (str, list): "a text or a list"}

    def check(node: object, known: dict, where: str) -> dict:
        if not isinstance(node, dict):
            wrong.append(f"{where}: an object is expected")
            return {}
        for key, value in node.items():
            if key not in known:
                wrong.append(f"{where}: unknown key {key!r}; known are {', '.join(known)}")
            elif not isinstance(value, known[key]):
                wrong.append(f"{where}.{key}: {names[known[key]]} is expected")
        return {k: v for k, v in node.items() if k in known and isinstance(v, known[k])}

    data = check(data, KEYS, "the file")
    if data.get("format") != FORMAT:
        wrong.append(f"format: {FORMAT!r} is expected")
    blocks, owner = [], {}

    def each(refs: list) -> list:
        return [part for ref in refs for part in design.halves.get(ref, [ref])]

    for i, node in enumerate(data.get("blocks") or []):
        node = check(node, BLOCK_KEYS, f"blocks[{i}]")
        block = Block(node.get("id", ""), node.get("title", ""), each([str(p) for p in node.get("parts", [])]), node.get("text", ""),
                      [str(v) for v in node.get("in", [])], [str(v) for v in node.get("out", [])], node.get("note", ""), again=node.get("try", 1))
        if not 1 <= block.again <= 99:
            wrong.append(f"blocks[{i}].try: 1, 2, 3 ... is expected, each another arrangement of its sheet")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,23}", block.id) or block.id.lower() in {b.id.lower() for b in blocks}:
            wrong.append(f"blocks[{i}].id: {block.id!r} must be a name of its own of up to 24 ASCII letters, digits, - and _ (it names the sheet's file)")
        elif NO_FILE.fullmatch(block.id):
            wrong.append(f"blocks[{i}].id: a file named {block.id} makes trouble on some computers or stays out of the zip; name it otherwise")
        if "at" in node:
            if len(node["at"]) == 2 and all(isinstance(v, int) and 0 <= v <= 5 for v in node["at"]):
                block.at = tuple(node["at"])
            else:
                wrong.append(f"blocks[{i}].at: [column, row] is expected, counted from 0")
        for ref in block.parts:
            if ref not in design.parts:
                wrong.append(f"blocks[{i}].parts: the design has no {ref}")
            elif ref in owner:
                wrong.append(f"blocks[{i}].parts: {ref} is already in {owner[ref]}")
            else:
                owner[ref] = block.id
        if not block.parts:
            wrong.append(f"blocks[{i}].parts: empty")
        elif len(block.parts) > MOST:
            wrong.append(f"blocks[{i}].parts: {len(block.parts)} parts; an A4 sheet shows up to {MOST} legibly, so make two blocks of it")
        blocks.append(block)
    if len(blocks) > CROWD:
        wrong.append(f"blocks: {len(blocks)}; the main sheet shows up to {CROWD} legibly, so join some of them")
    if len({b.at for b in blocks if b.at}) < sum(1 for b in blocks if b.at):
        wrong.append("blocks: two of them have the same place in at")
    missing = [ref for ref in design.parts if ref not in owner]
    if missing:
        wrong.append(f"blocks: in no block are {', '.join(missing)}")
    for net in data.get("supplies") or []:
        if not isinstance(net, str) or net not in design.nets:
            wrong.append(f"supplies: the design has no net {net!r}")
    for key in ("from", "meaning"):
        for net in data.get(key) or {}:
            if not any(fnmatch.fnmatchcase(n, net) for n in design.nets):
                wrong.append(f"{key}: the design has no net {net!r}")
    origin = {net: told if isinstance(told, list) else [told] for net, told in (data.get("from") or {}).items()}
    for net, told in origin.items():
        for block in told or [""]:
            if not isinstance(block, str) or block not in {b.id for b in blocks}:
                wrong.append(f"from.{net}: there is no block {block!r}")
    captions = [(each(re.split(r"[\s,]+", refs.strip())), words) for refs, words in (data.get("captions") or {}).items()]
    for refs, words in captions:
        if any(ref not in owner for ref in refs) or len({owner[ref] for ref in refs}) > 1:
            wrong.append(f"captions: {' '.join(refs)!r} must be one part or several of one block, as in \"R1 R2\"")
        if not isinstance(words, str) or not words.strip() or len(dia.wrap(words, CAPTION, LINE, outline)) > 2:
            wrong.append(f"captions.{' '.join(refs)}: a few words are expected (up to about 60 letters, 40 in Korean)")
    for net, words in (data.get("meaning") or {}).items():
        if not isinstance(words, str) or not 0 < dia.width_of(words, LINE, outline) <= 45:
            wrong.append(f"meaning.{net}: a few words are expected (up to about 30 letters, 18 in Korean)")
    pages = data.get("pages", "")
    if isinstance(pages, list) and all(isinstance(ids, list) for ids in pages):
        if sorted(str(name) for ids in pages for name in ids) != sorted(b.id for b in blocks):
            wrong.append("pages: every block has to stand on exactly one sheet, by its id")
        crowds = [sum(len(b.parts) for b in blocks if b.id in ids) for ids in pages]
    else:
        crowds = [len(design.parts)] if pages == "one" else []
        if pages not in ("", "one", "each"):
            wrong.append("pages: \"one\" (all blocks on one sheet), \"each\" (a sheet for each block) or the ids of the blocks by sheet, "
                         "[[\"input\", \"supply\"], [\"amp\"]], is expected")
    wrong += [f"pages: {crowd} parts do not fit on one A4 sheet" for crowd in crowds if crowd > MOST]
    facts = [tuple(str(v) for v in f) for f in data.get("facts") or [] if isinstance(f, list) and len(f) == 2]
    if len(facts) != len(data.get("facts") or []):
        wrong.append("facts: every entry is [name, value]")
    if len(facts) > FACTS or any(len(dia.wrap(value, 104.0, dia.FACT, outline)) > 2 for _, value in facts):
        wrong.append(f"facts: up to {FACTS} fit on the main sheet, each value on two lines (about 120 letters, 70 in Korean)")
    for where, node, sizes in [("", data, (TITLE, TEXT)), *((f"blocks[{i}].", {"title": b.title, "text": b.text}, (HEAD, LINE)) for i, b in enumerate(blocks))]:
        if dia.width_of(node.get("title", ""), sizes[0], outline) > ACROSS:
            wrong.append(f"{where}title: longer than the sheet is wide")
        if len(dia.wrap(node.get("text", ""), ACROSS, sizes[1], outline)) > 2:
            wrong.append(f"{where}text: more than the two lines that the sheet has for it")
    if wrong:
        raise Mistake(f"{path}:\n  " + "\n  ".join(wrong))
    for block in blocks:
        if block.id.lower() == design.name.lower():  # the main sheet has that name, and only the built project tells it
            taken, old = {b.id.lower() for b in blocks}, block.id
            block.id = next(name for name in (f"{old[:21]}_{n}" for n in range(1, 99)) if name.lower() not in taken)
            origin = {net: [block.id if name == old else name for name in told] for net, told in origin.items()}
            pages = [[block.id if name == old else name for name in ids] for ids in pages] if isinstance(pages, list) else pages
    return Plan(data.get("title") or design.name, blocks, data.get("text", ""), facts, data.get("supplies"), origin, data.get("meaning") or {}, captions, pages)


def plan_text(plan: Plan, files: dict) -> str:
    """The division as a file for --blocks, a block per line; ``files``: name -> SHA-256 of the drawing's files."""
    head = {"format": FORMAT, "title": plan.title, "text": plan.text, "facts": plan.facts, "supplies": plan.supplies,
            "from": {net: told if len(told) > 1 else told[0] for net, told in plan.origin.items()}, "meaning": plan.meaning,
            "captions": {" ".join(refs): words for refs, words in plan.captions}, "pages": plan.pages}
    lines = [f" {json.dumps(key)}: {json.dumps(value, ensure_ascii=False)}" for key, value in head.items() if value or key == "supplies" and value is not None]
    blocks = [{k: v for k, v in (("id", b.id), ("title", b.title), ("text", b.text), ("in", b.inputs), ("out", b.outputs), ("note", b.note), ("at", b.at),
                                 ("try", b.again if b.again > 1 else 0), ("parts", b.parts)) if v} for b in plan.blocks]
    lines.append(' "blocks": [\n  ' + ",\n  ".join(json.dumps(b, ensure_ascii=False) for b in blocks) + "\n ]")
    text = "{\n" + ",\n".join(lines)
    return text + ",\n" + f' "files": {json.dumps({**files, BLOCKS: division_hash(json.loads(text + "}"))})}' + "\n}\n"


def division_hash(data: dict) -> str:
    """The hash of a blocks file without its ``files``, however it is laid out."""
    return hashlib.sha256(json.dumps({k: v for k, v in data.items() if k != "files"}, sort_keys=True).encode("utf-8")).hexdigest()


def written_by_hand(path: Path) -> bool:
    """Whether somebody made this blocks file or changed it since the script wrote it."""
    data = deliver.load_json(path)
    files = data.get("files")
    return not isinstance(files, dict) or files.get(BLOCKS) != division_hash(data)


def choose(design: Design, blocks: Path | None, out: Path) -> tuple:
    """``(the blocks file to draw by, or None when the division is to be guessed; what to say about it)``: the one that is given, else that
    of the last drawing in ``out``. `Mistake` for one that cannot be used, but one that the script guessed itself and that no longer fits
    the design gives way to a new guess."""
    last = out / BLOCKS
    if blocks is not None or not last.is_file():
        return blocks, []
    try:
        read_plan(last, design)
    except Mistake:
        if written_by_hand(last):
            raise
        return None, ["the parts are no longer those of the last drawing, so the blocks were guessed anew"]
    return last, []


def earlier(out: Path) -> dict:
    """``{file: its hash then}`` of the drawing that lies in ``out``; ValueError when the folder holds something else."""
    if not out.is_dir() or not any(out.iterdir()):
        return {}
    written = deliver.load_json(out / BLOCKS).get("files")
    if not isinstance(written, dict):
        what = f"{out / BLOCKS} is not the one this script wrote there" if (out / BLOCKS).is_file() else f"{out} holds files and no drawing of this script"
        raise ValueError(f"{what}: move the folder away or name another one")
    return {out / name: value for name, value in written.items() if Path(name).name == name and name != BLOCKS and (out / name).is_file()}


def edited(out: Path, by: Path | None) -> bool:
    """Whether somebody changed the drawing in ``out`` since it was made: its sheets, its board, or its blocks.json, unless the new one is
    drawn ``by`` just that."""
    last = out / BLOCKS
    return (last.is_file() and written_by_hand(last) and (by is None or by.resolve() != last.resolve())
            or any(path.suffix in (".kicad_sch", ".kicad_pcb") and deliver.file_sha256(path) != value for path, value in earlier(out).items()))


def take_away(out: Path, to: Path) -> None:
    """Moves the earlier drawing from ``out`` into the new folder ``to``: all of it, or nothing when one of the files cannot be moved."""
    moved = []
    to.mkdir()
    try:
        for path in [p for p in (*earlier(out), *out.glob("sheet[0-9][0-9]_*.png"), out / BLOCKS) if p.is_file()]:
            path.rename(to / path.name)
            moved.append(path)
    except OSError:  # on Windows a PDF that a viewer holds open
        for path in moved:
            (to / path.name).rename(path)
        raise


def put(files: list, out: Path, by: Path | None) -> tuple:
    """Moves a finished drawing to ``out``, in the place of an earlier one: ``(its files there, the folder in which the earlier one is kept
    because somebody edited it, or an empty text)``."""
    kept = ""
    if edited(out, by):
        kept = next(p for p in (out.with_name(f"{out.name}_edited{n}") for n in range(1, 10 ** 6)) if not p.exists())
        out.rename(kept)
    else:
        take_away(out, files[0].parent / "earlier")
    out.mkdir(exist_ok=True)
    return [Path(shutil.move(str(p), str(out / p.name))) for p in files], str(kept)


def forget(wrong: Path, to: Path) -> None:
    """Removes a rejected drawing of an earlier call, once there is a right one."""
    try:
        if (wrong / BLOCKS).is_file() and not edited(wrong, None):
            take_away(wrong, to)
            wrong.rmdir()
    except (OSError, ValueError):  # it stays, and its name says what it is
        pass


def equals(design: Design, plan: Plan) -> tuple:
    """The blocks with the same circuit, such as the phases of an inverter: ``((their ids), ...)``."""
    groups: dict = {}
    for b in plan.blocks:
        shapes = {ref: design.shapes[design.parts[ref].symbol] for ref in b.parts}
        pins = {ref: [(i, design.net_of[(ref, p.number)]) for i, p in enumerate(shape.pins) if (ref, p.number) in design.net_of] for ref, shape in shapes.items()}
        here = Counter(net for joined in pins.values() for _, net in joined)
        form = sorted((shapes[ref].name, sorted((i, here[net], here[net] < len(design.nets[net]), design.kinds[net]) for i, net in joined))
                      for ref, joined in pins.items())
        groups.setdefault(repr(form), []).append(b)
    return tuple(tuple(b.id for b in blocks) for blocks in groups.values() if len(blocks) > 1 and len(blocks[0].parts) > 2)


def together(design: Design, plan: Plan) -> list:
    """The blocks by sheet, as the file says it. Else a small circuit stays on one, where the eye can follow it from end to end, and in a
    larger one small blocks that follow each other share one: as few sheets as possible, then as few signals as possible between them.
    Equal blocks look alike there: all of them stand on one sheet, or as many on each of theirs and nothing else."""
    if isinstance(plan.pages, list):
        return [[next(b for b in plan.blocks if b.id == name) for name in ids] for ids in plan.pages if ids]
    if plan.pages == "one" or not plan.pages and len(design.parts) <= SMALL:
        return [plan.blocks]
    if plan.pages == "each":
        return [[b] for b in plan.blocks]

    def size(group: list) -> float:
        """The parts, a chip with many pins as several of them."""
        return sum(max(1, len(design.shapes[design.parts[ref].symbol].pins) / 8) for b in group for ref in b.parts)

    def leaving(group: list) -> int:
        """The signals that go from these blocks to others."""
        parts = {ref for b in group for ref in b.parts}
        return sum(1 for net, pins in design.nets.items() if design.kinds[net] not in ("ground", "power") and 0 < sum(1 for ref, _ in pins if ref in parts) < len(pins))

    same = [set(ids) for ids in equals(design, plan)]

    def alike(group: list) -> bool:
        ids = {b.id for b in group}
        return all(not ids & equal or equal <= ids or ids <= equal and len(equal) % len(ids) == 0 for equal in same)

    best: list = [(0, 0, 0, [])]  # for the first 0, 1, 2 ... blocks: sheets, signals between them, how uneven they are, the blocks by sheet
    for end in range(1, len(plan.blocks) + 1):
        ways = []
        for start, (sheets, signals, uneven, groups) in enumerate(best):
            group = plan.blocks[start:end]
            if len(group) == 1 or size(group) <= SMALL and alike(group):
                ways.append((sheets + 1, signals + leaving(group), uneven + size(group) ** 2, [*groups, group]))
        best.append(min(ways, key=lambda way: way[:3]))
    return best[-1][3]


def pages_of(design: Design, plan: Plan, words: dict) -> list:
    """The sheets of the circuit, behind the main sheet."""
    pages, taken = [], {design.name.lower()}
    groups = together(design, plan)
    for group in groups:
        first, titles = group[0], [b.title or b.id for b in group]
        if len(group) == 1:
            pages.append(Page(first.id, titles[0], first.text, [first.note] if first.note else [], group))
        else:
            name, title = "-".join(b.id for b in group), " · ".join(titles)
            name = "circuit" if len(groups) == 1 else name if len(name) <= 40 else f"{first.id[:18]}-to-{group[-1].id[:18]}"
            whole = len(groups) == 1 or dia.width_of(title, HEAD, True) > ACROSS
            holes = {ref for b in group for ref in b.parts if (symbol := design.parts[ref].symbol).startswith("Mechanical:")
                     or re.fullmatch(r"M?H\d+", ref) and len(design.shapes[symbol].pins) < 2}  # no part of what a block does
            named = [*((t, set(b.parts) - holes) for t, b in zip(titles, group)), (words["holes"], holes)]
            listed = " · ".join(f"{t} ({' '.join(sorted(refs, key=lay.natural))})" for t, refs in named if refs)
            pages.append(Page(name, plan.title if whole else title, f"{words['blocks']}: {listed}", [f"{t}: {b.note}" for t, b in zip(titles, group) if b.note], group))
        while pages[-1].id.lower() in taken:
            pages[-1].id += "_1"
        taken.add(pages[-1].id.lower())
    return pages


# ------------------------------------------------------------------------------------------------ what goes from where to where

def driven(design: Design, net: str) -> bool:
    """Whether an output pin is on the net: KiCad's rule check takes the symbol of a supply there for a clash of two sources."""
    return bool({design.types.get(pin, "") for pin in design.nets[net]} - {"power_in", "power_out", "input", "passive"})


def supplies_of(design: Design, plan: Plan) -> dict:
    """``{net: ground, supply or negative}``: the nets drawn as symbols, not as wires through the whole drawing."""
    block_of = {ref: b.id for b in plan.blocks for ref in b.parts}
    grounds = {net for net, kind in design.kinds.items() if kind == "ground"}
    roles = {net: "ground" for net in grounds if design.nets[net]}
    feeds = feeders(design, plan)
    for net, kind in design.kinds.items():
        pins = design.nets[net]
        if kind != "power" or not pins or driven(design, net):
            continue
        if plan.supplies is not None:
            is_supply = net in plan.supplies
        else:
            filtered = any(ref.startswith("C") and design.other(ref, number) in grounds for ref, number in pins)
            is_supply = (len(pins) >= 3 or len({block_of[ref] for ref, _ in pins}) > 1) and (
                filtered or any(design.types.get(pin) in ("power_in", "power_out") for pin in pins)
                or re.search(r"^[+-]|^\d|^V|BAT|SUPPLY|SWITCHED|[+-]$", net.upper()) is not None) and not is_load_end(design, net, feeds)
        if is_supply:
            roles[net] = "negative" if is_negative(net) else "supply"
    return roles


def is_negative(net: str) -> bool:
    """Whether the name of a supply says that it lies below ground, or is the return of one."""
    return net[0] == "-" or net[-1] == "-" or net.upper() in ("VEE", "VSS")


def is_load_end(design: Design, net: str, feeds: dict) -> bool:
    """Whether a net such as FAN- is the lower end of a load that a transistor switches; BAT- is not, when the connector it is on also
    brings BAT+ in. ``feeds``: see `feeders`."""
    if net[-1] != "-" or not switched_low(design, net):
        return False
    for ref in {ref for ref, _ in design.nets[net] if design.is_connector(ref)}:
        others = {design.net_of.get((ref, p.number)) for p in design.shapes[design.parts[ref].symbol].pins} - {net, None}
        fed = {other for other in others if feeds.get(other) == (ref, None)}
        if net[:-1] + "+" in fed or fed and len(others) == 1:
            return False
    return True


def drive(kind: str) -> int:
    """Whether a pin of this type gives a signal (1), takes it (-1) or may do both (0)."""
    return 1 if kind in ("output", "power_out", "open_collector", "open_emitter", "tri_state") else -1 if kind in ("input", "power_in") else 0


def gives(design: Design, net: str, parts: list, before: tuple = ()) -> int:
    """1 when ``parts`` give the net its signal, -1 when they take it, 0 when neither their pins nor what follows a series part says so."""
    pins = [(ref, number) for ref, number in design.nets[net] if ref in parts and ref not in before]
    kinds = {drive(design.types.get(pin, "")) for pin in pins}
    if kinds & {1, -1}:
        return 1 if 1 in kinds else -1
    if any(ref[0] == "Q" for ref, _ in pins):  # what hangs on the output of a transistor is switched by it
        return 1
    behind, series, filtered = set(), False, False
    for ref, number in pins:
        other = design.other(ref, number)
        if other is None:
            continue
        if design.kinds[other] == "ground":
            filtered |= ref.startswith("C")
        elif design.kinds[other] != "power" and len(before) < 4:
            series |= not ref.startswith("C")
            behind.add(gives(design, other, parts, (*before, ref)))
    if behind & {1, -1}:
        return 1 if 1 in behind else -1
    return int(series and filtered)  # a low-pass filter


def holds(design: Design, net: str, parts: list) -> bool:
    """Whether ``parts`` only set the level of a net, such as a divider or a pull-up: all they have on it leads to a supply or to ground."""
    others = [None if design.is_connector(ref) else design.other(ref, number) for ref, number in design.nets[net] if ref in parts]
    return bool(others) and all(design.kinds.get(other or "") in ("ground", "power") for other in others)


def named_in(text: str) -> list:
    """The references in an entry of ``in`` or ``out``."""
    return re.findall(r"[A-Z]+\d+", text)


def plugs(design: Design, plan: Plan) -> tuple:
    """``(connectors that bring something in, connectors that take something out)`` as the texts ``in`` and ``out`` of the blocks name them."""
    into, out = ({ref for b in plan.blocks for text in getattr(b, side) for ref in named_in(text) if ref in design.parts} for side in ("inputs", "outputs"))
    return into - out, out - into


def common(contacts: list) -> list:
    """Where the common contacts of a switch, relay or jumper lie: of three the one as far from the one other as from the other, of two poles
    that KiCad names A, B and C the pins B, else those of the side with fewer; a part with two contacts has one as well."""
    places = {(p.x, p.y): p for p in contacts}  # two pins at one place are one contact
    if len(places) < 4:
        found = [at for at in places if len({round(math.dist(at, other), 2) for other in places if other != at}) == 1]
        return found[:1] if len(places) == 2 or len(found) == 1 else []
    if len(places) == 6 and {p.name for p in contacts} == {"A", "B", "C"}:
        return [at for at, p in places.items() if p.name == "B"]
    sides = [[at for at, p in places.items() if p.out == out] for out in dict.fromkeys(p.out for p in contacts)]
    return min(sides, key=len) if len(sides) == 2 else []


def through(acts: str, pins: list, here: lay.Pin) -> list:
    """The pins of a part between two supplies where a current that comes in at ``here`` can leave: a diode leads from A to K only, a
    transistor or a resistor from end to end, a switch or relay between a common contact and those nearest to it, and nothing from the
    coil of a relay, whose pins KiCad calls A1 and A2 or draws farthest left. ``acts``: the letters of the part in `Design.acts`."""
    if acts in ("Q", "R", "RS"):  # not from the gate, nor to where a shunt is measured
        return [p for p in pins if p.out == (-here.out[0], -here.out[1])]
    if acts == "D" and any(p.name for p in pins):  # else a dual diode, whose common pin is like the common contact of a switch
        return [] if here.name.startswith("K") or len(pins) > 3 else [p for p in pins if not p.name.startswith("A")]
    aside = {"SH", "MP", "PE"}  # a shield
    if acts == "K":
        aside |= {"A1", "A2", "B1", "B2"} & {p.number for p in pins} or {p.number for p in pins if p.x == min(q.x for q in pins)}
    elif acts in ("S", "SW") and "K" in {p.name for p in pins}:  # the lamp in a switch
        aside |= {p.number for p in pins if p.name in ("A", "K")}
    contacts = [p for p in pins if p.number not in aside]
    hubs = common(contacts)
    if here not in contacts or not hubs:
        return []

    def hub(p: lay.Pin) -> tuple:
        return min(hubs, key=lambda at: math.dist(at, (p.x, p.y)))

    return [p for p in contacts if hub(p) == hub(here) and ((p.x, p.y) in hubs) != ((here.x, here.y) in hubs)]


BATTERY = re.compile(r"(\bBAT(T|TERY|TERIES)?|\bA(CC|KK)U|18650|\bCR\d{4}|\bLI-?(ION|PO|FEPO4)|\bSUPER-?CAP(ACITOR)?S?|\d ?M?AH"
                     r"|(^|(COIN|BUTTON|DRY|PROTECTED|AAA?|ION|PO|LIPO|FEPO4|18650|LITHIUM|ALKALINE|BATTERY|POUCH|ACID|MH|CD|\d ?V) )CELLS?"
                     r"|\bNI-?(MH|CD)|\bLEAD[- ]ACID|\bSLA|배터리|(?<![운양료광])전지|(^|(18650|리튬|이온|폴리머|코인|버튼|\d ?V) ?)셀|리포|리튬 ?(이온|폴리머)"
                     r"|슈퍼 ?(캡|커패시터))\d?( ?(PACK|HOLDER|CLIP|IN(PUT)?|SUPPLY|POWER|CONNECTOR|TERMINALS?|PLUG|SOCKET|JACK|LEADS?|CABLE|WIRES?"
                     r"|팩|홀더|클립|입력|전원|커넥터|연결|(연결 ?)?단자|플러그|소켓|잭|케이블))?(( [\d.]+ ?(V|X|S|P|M?AH|개)\b)+.{0,6})?$",
                     re.IGNORECASE)
BRINGS = re.compile(r"SUPPLY|POWER|ADAPT|전원|어댑터|\d ?V(DC|AC)?(?![A-Z])", re.IGNORECASE)
SPAN = re.compile(r"(?<![\d.])0(\.\d+)? ?V? ?(-|–|~|to|\.\.+) ?\d[\d.]* ?V", re.IGNORECASE)  # the signal of a sensor, such as 0.5-4.5 V
VOLTS = r"\+?\d[\d.]* ?V"
SAYS = re.compile(rf"([AD]C |직류 ?|교류 ?)?{VOLTS}( ?[AD]C)?( IN(PUT)?| ?입력)?|({VOLTS}([AD]C)? |(USB|[AD]C|MAINS|WALL|EXTERNAL) |외부 ?|직류 ?|교류 ?)*"
                  rf"(POWER( (SUPPLY|INPUT|ADAPT[EO]R))?|SUPPLY|ADAPT[EO]R|전원( ?(입력|어댑터))?|어댑터)( {VOLTS}( ?[AD]C)?)?"
                  r"|(.* )?(CHARGER|(?<!CURRENT )TRANSFORMER)|.*(충전기|변압기)", re.IGNORECASE)  # words that say nothing but that a plug brings a supply
HOLDS = re.compile(r"[-+\d.]*(V|S|P|S\d+P)?(DC)?|DC|MAIN|POWER|SUPPLY|INPUT|SCREW|BARREL|PLUG|SOCKET|JACK|CONNECTOR|TERMINALS?|CABLE|WIRES?|LEADS?|HOLDER|CLIP|PACK"
                   r"|JST\S*|XT\d+|(주|전원|입력|플러그|소켓|커넥터|단자|케이블|전선|홀더|팩)+", re.IGNORECASE)  # words that only say that something is plugged in
CHARGES = re.compile(r"(?<!DIS)CHARG|충전|TP(405\d|5\d00)|IP5306", re.IGNORECASE)  # a bought module that charges a battery
CONVERTS = re.compile(r"CONVERT|REGULAT|\b(BUCK|BOOST|[UB]EC|HLK)|STEP[- ]?(UP|DOWN)|\b[AD]C ?[-/]? ?DC|SUPPLY|\b(LM25\d\d|MP1584|MP2307|MT3608|XL\d{4})"
                      r"|78M?\d\d|1117|컨버터|레귤레이터|강압|승압|전원", re.IGNORECASE)  # a bought module that makes one supply of another
METERS = re.compile(r"METER|\bINA\d|SENS|DISPLAY|MONITOR|GAUGE|미터|전압계|전류계|측정|표시|센서", re.IGNORECASE)  # and one that only takes both
MAINS = re.compile(r"\bMAINS\b|\b[AD]C\b|\d ?VAC|LINE VOLTAGE|교류|상용|콘센트", re.IGNORECASE)
BOARD = re.compile(r"\+?(3V|3\.3V|5V|VBUS|VUSB|USB$|VBAT$)", re.IGNORECASE)  # pins at which a development board gives a supply


def brings_in(text: str) -> bool:
    """Whether an entry of ``in`` says that a plug brings a supply."""
    return BRINGS.search(SPAN.sub("", text)) is not None


def texts_at(plan: Plan, ref: str, side: str) -> list:
    """The entries of ``inputs`` or ``outputs`` that name a part, without the bracket that does."""
    return [re.sub(rf"\s*\([^()]*\b{ref}\b[^()]*\)", "", text) for b in plan.blocks for text in getattr(b, side) if ref in named_in(text)]


def called(text: str, links: str) -> list:
    """What the words at a plug say that it is: those before the first of ``links`` or a bracket, and those behind it only when the first say
    no more than that something is plugged in. A "sensor on the battery" is no battery, a "plug of the battery" or "12 V (battery)" is one."""
    head, *rest = re.split(rf"\s(?:{links})\s(?:the\s|an?\s)?|\s?\(", re.sub(r"^(.+)의\s(.+)$", r"\2 of \1", text.strip(" -)")), maxsplit=1)
    return [head.strip(" -)"), *(called(rest[0], links) if rest and all(HOLDS.fullmatch(word) for word in head.split()) else [])]


def on(design: Design, ref: str) -> list:
    """The nets on a part, in the order of its pins."""
    return list(dict.fromkeys(net for p in design.shapes[design.parts[ref].symbol].pins if (net := design.net_of.get((ref, p.number)))))


def ends_on(design: Design, ref: str) -> list:
    """The nets on a connector but for the one of a barrel jack that only leads a battery on when nothing is plugged in."""
    idle = {p.number for p in design.shapes[design.parts[ref].symbol].pins if p.y == 0} if "Jack_Switch" in design.parts[ref].symbol else set()
    return [net for net in on(design, ref) if not {number for other, number in design.nets[net] if other == ref} <= idle]


def is_link(design: Design, plan: Plan, ref: str) -> bool:
    """Whether a connector leads to a switch or a meter on wires. It carries supplies only, two or more, and is called a switch, which may
    have a lamp to ground, or has nothing they return by. The two ends of an alternating supply look alike, but lead to a transformer or a
    bridge."""
    if not design.is_connector(ref) or is_battery(design, plan, ref):
        return False
    nets = [net for net in on(design, ref) if design.kinds[net] != "ground"]
    if len(nets) < 2 or any(design.kinds[net] != "power" or is_negative(net) for net in nets):
        return False
    said = [design.parts[ref].value, *(text for b in plan.blocks for text in b.inputs + b.outputs if ref in named_in(text))]
    return re.search("SWITCH|스위치", " ".join(said), re.IGNORECASE) is not None or len(nets) == len(on(design, ref)) and not any(
        re.search("Transf|TRANSF|Bridge", design.parts[other].symbol) for net in nets for other, _ in design.nets[net])


def is_battery(design: Design, plan: Plan, ref: str) -> bool:
    """Whether a part is a battery, or the plug of one by the last word of what its value or its text in ``in`` calls it: a battery gauge is
    none, nor is a sensor on the battery."""
    if not design.is_connector(ref):
        return re.search(r":(Battery|Solar_Cell)", design.parts[ref].symbol) is not None
    texts = texts_at(plan, ref, "inputs")
    said = [re.split(r"\s(?:with|and|및)\s|[와과]\s", text)[0] for text in (*texts, design.parts[ref].value)] if texts else []
    return any(BATTERY.search(words) for text in said for piece in re.split("[,;&+/]", text) for words in called(piece, "on|of|in|at|near|for|from|to"))


def says_supply(design: Design, plan: Plan, ref: str) -> int:
    """How many supplies the text of a plug in ``in`` calls, or its value, alone or beside signals: "5 V and PWM", no SD card adapter. A
    charger is one. Of a plug that ``out`` names as well only a text counts that does not stand there too, and only when none there says so."""
    texts, out = (texts_at(plan, ref, side) for side in ("inputs", "outputs"))
    if any(brings_in(text) for text in out):
        return 0
    said = [[called(piece, "of|from") for piece in re.split(r"[,;&/]|\s(?:with|and|및)\s|[와과]\s", text)] for text in texts if text not in out]
    return max(sum(any(map(SAYS.fullmatch, words)) for words in some) for some in (*said, [] if out else [[design.parts[ref].value.strip()]]))


def converts(design: Design, plan: Plan, ref: str) -> set | None:
    """The plugs and batteries that the signals of a bought module lead to when it may be a converter, a charger or a battery of its own: over
    no more than fuses, coils and switches they lead to plugs that bring a supply, such as the mains, if anywhere. Else None: something works
    with them, such as the controller that reads a sensor."""
    todo, found = [net for net in on(design, ref) if design.kinds[net] == "signal"], set()
    if not design.is_module(ref):
        return None
    for net in todo:
        for other, _ in design.nets[net]:
            if design.is_connector(other) or is_battery(design, plan, other):
                found.add(other)
            elif other != ref and design.acts[other] in (*LEADING, "C", "RV"):
                todo += [n for n in on(design, other) if design.kinds[n] == "signal" and n not in todo]
            elif other != ref:
                return None
    return found if all(is_battery(design, plan, plug) or any(brings_in(text) or MAINS.search(text) for text in texts_at(plan, plug, "inputs")) for plug in found) else None


def is_host(design: Design, ref: str) -> bool:
    """Whether a USB-C connector feeds what is plugged in: a resistor leads its pins CC1 and CC2 to a supply."""
    nets = {design.net_of.get((ref, p.number)) for p in design.shapes[design.parts[ref].symbol].pins if p.name in ("CC1", "CC2")} - {None}
    return any(design.acts[other] == "R" and design.kinds.get(design.other(other, number) or "") == "power" for net in nets for other, number in design.nets[net])


def suppliers(design: Design, plan: Plan) -> tuple:
    """``(the batteries, and the connectors that ``in`` names whose supply comes from outside whatever leads to it on the board; those that
    bring one in where nothing on the board gives it)``. The first bring in nothing else, or are where a USB device is plugged in, or a
    battery or a supply by their name, such as a cell with a thermistor; the others are named in ``out`` as well."""
    into, out = plugs(design, plan)
    named = dict.fromkeys(ref for b in plan.blocks for text in b.inputs for ref in named_in(text) if ref in design.parts and design.is_connector(ref))
    first, then = {ref: 0 for ref in design.parts if not design.is_connector(ref) and is_battery(design, plan, ref)}, []
    for ref in named:
        only = carries(design, [ref]) - {"ground"} == {"power"}
        if is_link(design, plan, ref):
            continue
        if is_battery(design, plan, ref) or only and ref in into:
            first[ref] = 1 if only else 2
        elif re.search(r":USB(3?_[BC]|_OTG)", design.parts[ref].symbol) and not is_host(design, ref) or says_supply(design, plan, ref) >= max(
                1, sum(design.kinds[net] == "power" for net in on(design, ref))):
            first[ref] = 3
        elif only:
            then.append(ref)
    return sorted(first, key=lambda ref: (first[ref], lay.natural(ref))), then


FREE, SWITCHED, NEVER = 0, 1, 2  # how a current that went from one supply to another could come back: as through a fuse, a switch or a diode
GIVES = re.compile(r"V?(OUT|SYS)\d?", re.IGNORECASE)  # pins that give a supply where KiCad calls them passive


def rests(design: Design, ref: str) -> bool:
    """Whether nothing switches a transistor: its gate goes to ground or to its own ends only, as where it guards against wrong polarity."""
    pins = design.shapes[design.parts[ref].symbol].pins
    gates = [p for p in pins if (-p.out[0], -p.out[1]) not in {q.out for q in pins}]
    ends = {design.net_of.get((ref, p.number)) for p in pins if p not in gates}
    for net in {design.net_of.get((ref, p.number)) for p in gates} - ends:
        for other, number in design.nets[net] if net and design.kinds[net] != "ground" else ():
            end = design.other(other, number) if design.acts[other] in ("R", "RS", "C", "D") else None
            if design.acts[other] != "Q" and end not in ends and design.kinds.get(end or "") != "ground":
                return False
    return bool(gates)


def barrier(design: Design, ref: str) -> int:
    """How a current that a part has led on could come back through it."""
    acts = design.acts[ref]
    if acts not in LEADING and not design.is_connector(ref) or acts == "D":
        return FREE if is_shunt(design, ref) or acts == "C" else NEVER
    return SWITCHED if acts in ("S", "SW", "K", "JP") or design.is_connector(ref) or acts == "Q" and not rests(design, ref) else FREE


def is_shunt(design: Design, ref: str) -> bool:
    """Whether a part is a chip that measures the current through it, such as an ACS712."""
    return {"IP+", "IP-"} <= {p.name for p in design.shapes[design.parts[ref].symbol].pins}


def volts(net: str) -> float | None:
    """The voltage that the name of a supply says."""
    m = re.match(r"\+?(\d+)(?:\.(\d+))?V(\d*)", net)
    return float(f"{m[1]}.{m[2] or m[3] or 0}") if m else 5.0 if net == "VBUS" else None


@dataclass
class Supplies:
    """Where the nets of kind power come from."""

    feeder: dict  # net -> (the part that feeds it, the net before that part or None)
    others: dict  # net -> [(another part that can feed it, the net before that, how a current could come back there)]
    level: dict  # net -> how a current could come back over the way from the net before it
    joined: dict  # net -> the supplies that fuses, switches and the like join with it
    loops: set  # the nets that something gives which gets its own supply from them, as over the battery of a reserve
    raw: dict  # net that the design file calls a signal, though it is a supply -> see `raw_supplies`
    bought: dict  # bought module that may be a converter -> see `converts`
    stored: set  # the nets with a battery on them
    outward: dict  # net that another source leads to as well, such as a battery that is charged over it -> its entry of ``others``

    def start(self, part: str, supply: str | None, level: int) -> tuple:
        """``(the part where a way onto a supply begins, how a current could come back all along it)``. What a part takes from a net that
        it feeds comes from the battery behind that."""
        seen = set()
        while supply in self.feeder and supply not in seen:
            seen.add(supply)
            if part == self.feeder[supply][0] and supply in self.outward:
                part, before, step = self.outward[supply]
            else:
                part, before = self.feeder[supply]
                step = self.level.get(supply, NEVER) if before else FREE
            level, supply = max(level, step), before
        return part, level


def leads_on(design: Design, feeder: dict, supply: str, to: str) -> bool:
    """Whether a supply only leads on to another one: no chip, plug or module takes it, and nothing else comes from it."""
    return not any(design.types[pin] == "power_in" or pin[0] != feeder[supply][0] and (design.is_connector(pin[0]) or design.is_module(pin[0]))
                   for pin in design.nets[supply]) and not any(before == supply and net != to for net, (_, before) in feeder.items())


def raw_supplies(design: Design, plan: Plan) -> list:
    """``[(plug or battery, net, part, supply, sure)]``: nets of kind signal that come in there and that a fuse, a switch or a diode leads on to
    a supply. It is ``sure`` when the words at the plug call it a supply, or when nothing else takes it and a diode is between them, or only a
    fuse and the plug has no signals beside it. Else it may be a signal, such as that of a sensor or an antenna: a diode keeps it below the supply
    of the board, or a coil or a fuse feeds what is plugged in."""
    into, found = plugs(design, plan)[0], []

    def idle(ref: str, number: str, net: str) -> bool:
        """Whether a part on a net only leads to ground, also with an LED, or measures the voltage there."""
        end = design.other(ref, number) if design.acts[ref] in ("C", "D", "R", "RV") else None
        if len(design.shapes[design.parts[ref].symbol].pins) == 1 or design.kinds.get(end or "") == "ground":
            return True
        return design.acts[ref] == "R" and end is not None and (senses(design, net, [ref]) or all(
            other == ref or design.acts[other] == "D" and design.kinds.get(design.other(other, n) or "") == "ground" for other, n in design.nets[end]))

    for ref in design.parts:
        battery = is_battery(design, plan, ref)
        if not battery and not (ref in into and design.is_connector(ref)):
            continue
        nets = ends_on(design, ref)
        said = (battery or says_supply(design, plan, ref)) and not any(design.kinds[net] == "power" and not is_negative(net) for net in nets)
        signals = [net for net in nets if design.kinds[net] == "signal"]
        ways, reached = [(net, net, [ref], True) for net in signals], set()
        for net, here, way, only in ways:
            before = {net, *(n for part in way[1:] for n in on(design, part))}
            for by, number in design.nets[here]:
                acts, pins = design.acts[by], design.shapes[design.parts[by].symbol].pins
                if by in way or acts not in LEADING or acts in ("R", "RS") and ohms(design.parts[by].value) > 1:
                    continue
                if acts == "D" and any(p.name == "A" and design.kinds.get(design.net_of.get((by, p.number), "")) == "ground" for p in pins):
                    continue  # two diodes in one part, which hold a signal between ground and a supply
                ends = {design.net_of.get((by, p.number)) for p in through(acts, pins, next(p for p in pins if p.number == number))} - {here, None}
                beside = before if acts == "D" else before | ends  # where a second fuse leads as well
                alone = only and all(other in (*way, by) or idle(other, n, here) or design.acts[other] in LEADING and design.other(other, n) in beside
                                     for other, n in design.nets[here])
                sure = bool(said) or alone and (acts == "D" or len(signals) == 1 and acts != "TH" and barrier(design, by) == FREE)
                found += [(ref, net, by, to, sure) for to in sorted(ends) if design.kinds[to] == "power" and not is_negative(to)]
                new = [to for to in sorted(ends) if acts in ("F", "FB") and design.kinds[to] == "signal" and (net, to) not in reached]
                reached |= {(net, to) for to in new}
                ways += [(net, to, [*way, by], alone) for to in new]
    return found


def trace(design: Design, plan: Plan) -> Supplies:
    """The supplies, followed from the outputs of regulators, from batteries and from the connectors that bring one in, through fuses, diodes,
    coils, shunts and transistors. Between a fuse and a switch, or a switching regulator and its coil, may be a net that the file calls a
    signal: it is passed, not told."""
    (into, out), first = plugs(design, plan), suppliers(design, plan)[0]
    power = {net for net, kind in design.kinds.items() if kind == "power"}
    coils = {net for net, pins in design.nets.items() if design.kinds[net] == "signal" and any(design.acts[ref] == "L" for ref, _ in pins)}
    batteries = {ref for ref in first if is_battery(design, plan, ref)}
    stores = {ref for ref in batteries if "Solar" not in design.parts[ref].symbol}
    regulators = regulated(design)
    bought = {ref: ends for ref, ends in ((ref, converts(design, plan, ref)) for ref in design.parts) if ends is not None}
    guards = {ref for ref, ends in bought.items() if ends & batteries and sum(net in power and not is_negative(net) for net in on(design, ref)) == 2}
    lower = {net for net in power if switched_low(design, net)}  # the ends of loads, which feed nothing
    below = {net for net in power - lower if is_negative(net)}

    def back(ref: str) -> int:
        """How a current that a part has led on could come back through it: also through a bought module that protects a battery."""
        return FREE if ref in guards else barrier(design, ref)

    def supplied(ref: str) -> list:
        """The nets that supply a chip."""
        return [design.net_of.get((ref, p.number)) for p in design.shapes[design.parts[ref].symbol].pins if p.kind == "power_in"]

    def leaving(ref: str, number: str, net: str, most: float = 10, deep: bool = False) -> list:
        """The nets a current of ``net`` can go to in a part, through a resistor of at most ``most`` ohms. A net that the file calls a signal
        is one of them behind a fuse or a shunt, not in a divider; when ``deep``, behind any such resistor and behind a transistor as well."""
        pins, acts = design.shapes[design.parts[ref].symbol].pins, design.acts[ref]
        if design.is_module(ref):
            nets = {n for n in on(design, ref) if n in power and not is_negative(n)} if ref in bought else set()
            return sorted(n for n in nets - {net} if (net, n) not in regulators or CONVERTS.search(design.parts[ref].value))
        if is_shunt(design, ref):
            far = {"IP+": "IP-", "IP-": "IP+"}.get(next(p.name for p in pins if p.number == number))
            return list(dict.fromkeys(n for p in pins if p.name == far and (n := design.net_of.get((ref, p.number))) in power and n != net))
        if design.types.get((ref, number)) == "power_in" and not design.is_connector(ref):  # of some converters KiCad calls the pin at the coil an input
            return [n for p in pins if p.kind != "power_in" and (n := design.net_of.get((ref, p.number))) and (n in coils or p.kind == "power_out" and design.kinds[n] == "signal")]
        ohm = ohms(design.parts[ref].value) if acts in ("R", "RS") else 0.0
        if acts not in (*LEADING, "C") and (ref in out or not is_link(design, plan, ref)) or acts == "R" and ohm > most:
            return []
        here, found = next(p for p in pins if p.number == number), []
        for p in pins:
            n = design.net_of.get((ref, p.number))
            if n is None or n == net or not (here in through(acts, pins, p) if {n, net} & below else p in through(acts, pins, here)):
                continue  # below ground the current flows the other way
            passes = design.kinds[n] == "signal" and acts != "TH" and (deep or ohm <= 1 and acts != "Q")
            if deep and ohm > 1000 and (passes or net not in power):  # a pull-up, no way to charge a battery
                continue
            if n in coils and net in coils if acts == "C" else n in power or n in coils or passes:
                found.append(n)
        return found

    def way_to(net: str | None, found: dict) -> list:
        """A supply and those it comes from."""
        way: list = []
        while net and net not in way:
            way.append(net)
            net = found.get(net, ("", None))[1]
        return way

    def follow(found: dict, deep: bool = False) -> tuple:
        """``(found and what its supplies lead to, {signal that is passed: the last supply before it})``. Nothing leads back to where it
        comes from: the diode that protects a regulator does not feed its input."""
        found, passed = dict(found), {}
        for most in (10, math.inf) if not deep else (math.inf,):
            todo = [(net, net, found[net][0]) for net in sorted(found, key=lambda n: not design.is_connector(found[n][0]))]  # from outside first
            todo += [(net, supply, "") for net, supply in passed.items()]
            while todo:
                net, supply, by = todo.pop(0)
                for ref, number in design.nets[net]:
                    for other in leaving(ref, number, net, most, deep) if ref != by else ():
                        if other in power and other not in found and other not in way_to(supply, found):
                            found[other] = ref, supply
                            todo.append((other, other, ref))
                        elif other not in power and other not in passed:
                            passed[other] = supply
                            todo.append((other, supply, ref))
        return found, passed

    def alternates(net: str | None) -> bool:
        """Whether a net carries alternating current: that of a transformer, or what has nothing but diodes behind the plug or, in a charge
        pump, the capacitor that brings it."""
        others = {ref for ref, _ in design.nets.get(net or "", ()) if design.acts[ref] != "D"}
        only = bool(others) and all(design.acts[ref] == "C" or ref in into for ref in others)
        return design.kinds.get(net or "") == "signal" and only or any("TRANSF" in design.parts[ref].symbol.upper() for ref in others)

    def driven(net: str) -> set:
        """The chips and boards that feed a supply from a pin for signals, as a controller feeds a sensor, and get their own, no lower one,
        elsewhere. A controller at 3.3 V only senses the 5 V of a plug."""
        return {ref for ref, number in design.nets[net]
                if design.types[(ref, number)] in ("bidirectional", "tri_state") and not design.is_connector(ref) and net not in supplied(ref)
                and (is_board(design, ref) or any(n in found and (volts(n) or 99) >= (volts(net) or 0) for n in supplied(ref)))}

    def of_usb(ref: str, net: str) -> bool:
        """Whether a supply is what a development board gets from its own USB port."""
        return is_board(design, ref) and any(re.match("VBUS|VUSB|USB$", p.name) and design.net_of.get((ref, p.number)) == net
                                             for p in design.shapes[design.parts[ref].symbol].pins)

    def brings(ref: str) -> list:
        """The supplies that a battery or a connector may bring in."""
        return [net for net in ends_on(design, ref) if net in power]

    def charger(cell: str, found: dict) -> str | None:
        """The module that charges a battery: of those on its net the one that a plug, which brings a supply from outside, leads to first. One
        that is called a charger only has to get its supply from elsewhere."""
        near = {}
        for ref in {ref for ref, _ in design.nets[cell] if design.is_module(ref)}:
            lengths = [len(way) for n in on(design, ref) if n != cell and n in found and (way := way_to(n, found)) and cell not in way
                       and (CHARGES.search(design.parts[ref].value) or way[-1] in found and found[way[-1]][0] in first)]
            near.update({ref: min(lengths)} if lengths else {})
        best = [ref for ref, length in near.items() if length == min(near.values())]
        return best[0] if len(best) == 1 else None

    def charges(result: Supplies, supply: str, other: str, step: int) -> bool:
        """Whether what leads from one supply to another charges a battery there: that is on the other one or behind a fuse, and the first
        comes from elsewhere. Over a diode, a fuse or a resistor it does; what a switch leads to a supply with a load comes from the battery."""
        store, far = result.start("", other, FREE)
        return store in stores and far == FREE and result.start("", supply, FREE)[0] not in stores and (step != SWITCHED or leads_on(design, result.feeder, supply, other))

    def ways(found: dict) -> Supplies:
        """All that leads to a supply without coming from it. A battery is a source of its own: what lies behind it does not come from its charger."""
        result, links = Supplies(found, {}, {}, {net: set() for net in found}, loops, raw, bought, {net for ref in stores for net in on(design, ref)}, {}), {}
        for net, more in twice.items():
            result.others[net] = [(ref, source, NEVER if source else FREE) for ref, source in more]
        cells = {net for ref in batteries for net in on(design, ref)}
        charge = {net: charger(net, found) for net in cells & set(found)}
        near = [net for ref in stores for net in on(design, ref) if net in found]
        for net in near:
            leads = dict.fromkeys(other for ref, number in design.nets[net] for other in leaving(ref, number, net))
            near += [other for other in leads if other in found and other not in near]
        cells |= {net for net in near if found.get(way_to(net, found)[-1], ("",))[0] not in stores}  # behind the fuse of a battery, though its charger feeds it
        for supply in found:
            way = way_to(supply, found)
            behind = way[:next((i for i, net in enumerate(way, 1) if net in cells), len(way))]
            for deep in (False, True):  # then also over what may only sense or pull up, but counts where it charges a battery
                todo, seen = [(supply, FREE, "")], {supply}
                while todo:
                    net, level, by = todo.pop(0)
                    for ref, number in design.nets[net]:
                        if by and net in coils and design.acts[ref] == "Q" or not by and ref == found[net][0] and design.is_connector(ref):
                            continue  # backwards through a converter, or from the middle pin of a jumper to the supply that is not chosen
                        step = max(level, back(ref))
                        for other in leaving(ref, number, net, 1e4 if deep else 10, deep):
                            if other not in power and other not in seen:
                                seen.add(other)
                                todo.append((other, step, ref))
                            if other not in found or design.acts[ref] == "L" and by and other in supplied(by):  # or the coil at the input of a converter
                                continue
                            if step < NEVER and not deep:
                                result.joined[supply].add(other)
                            if found[other] == (ref, supply):
                                result.level[other] = min(step, result.level.get(other, NEVER))
                            elif found[other][0] != ref and other not in behind:
                                onward = ref not in (charge.get(net), found.get(net, ("",))[0]) and charge.get(other) in (None, ref)  # the way of the charger, not back
                                if not design.is_module(ref) or ref in guards or onward and (volts(net) or 99) >= (volts(other) or 0):  # most converters step down
                                    links.setdefault((other, ref, supply), (step, not deep and (step == NEVER or len(way) <= len(way_to(other, found)))))
        for (other, ref, supply), (step, sure) in links.items():
            if sure or charges(result, supply, other, step):
                result.others.setdefault(other, []).append((ref, supply, step))
        todo = list(result.others)
        for net in todo:  # what another source leads to, such as a battery behind a fuse and a transistor, it feeds and what that comes from as well
            (ref, before), first = found[net], result.start("", net, FREE)[0]
            way = next((way for way in result.others[net] if result.start(*way)[0] != first), None) if first not in stores else None
            if way and net not in result.outward:
                result.outward[net] = way
                step = back(ref)
                if before in found and step < NEVER and (found[before][1] or not leads_on(design, found, before, net)) and any(
                        before in leaving(ref, number, net) for part, number in design.nets[net] if part == ref):
                    result.others.setdefault(before, []).append((ref, net, step))
                    todo.append(before)
        return result

    found, made, twice, loops, raw = {}, [], {}, set(), {}
    for ref, part in design.parts.items():
        pins, sources = design.shapes[part.symbol].pins, [net for net in supplied(ref) if net in power]
        gives = [net for p in pins if (net := design.net_of.get((ref, p.number))) in power
                 and (p.kind in ("power_out", "output") or p.kind == "passive" and GIVES.fullmatch(p.name))]
        if "Bridge" in part.symbol:
            gives, sources = [design.net_of.get((ref, p.number)) for p in pins if p.name in ("+", "-")], [net for net in on(design, ref) if net in power]
        elif design.acts[ref] == "D" and len(pins) == 2:
            ends = {p.name: net for p in pins if (net := design.net_of.get((ref, p.number)))}
            gives = [ends[to] for by, to in (("A", "K"), ("K", "A")) if to in ends and alternates(ends.get(by)) and (to == "K" or is_negative(ends[to]))]
        if is_board(design, ref) or ref in out:
            continue
        for net in gives:
            source = next((n for n in sources if n not in gives), None)
            if net in power and (source or "Bridge" in part.symbol) and net not in way_to(source, found):
                if found.setdefault(net, (ref, source))[0] != ref:
                    twice.setdefault(net, []).append((ref, source))
            elif net in power and net not in sources:  # else the output of a chip that is bridged, since its supply is as low
                made.append((ref, net))
    given = set(found)
    for ref in first:
        for net in brings(ref):
            if net in given and "USB" in design.parts[ref].symbol and ref not in into and volts(found[net][1] or "") == 5:
                continue  # where a device is plugged in, whose data go in and out, behind a power switch
            if found.setdefault(net, (ref, None))[0] != ref:
                twice.setdefault(net, []).append((ref, None))
    found, passed = follow(found)  # before the outputs of what has no supply of its own: it may get one where it could give one
    unnamed = raw_supplies(design, plan)
    for ref, net, by, to, sure in unnamed:
        if sure and (to not in found or ref in batteries):  # the design file calls what comes in at a plug a signal, up to its fuse
            found[net] = ref, None
            raw[net] = ref, by, to
    found, passed = follow(found)
    for ref in (ref for ref, ends in bought.items() if ends and ref not in out):  # a module at the mains or a battery whose nets the file calls signals
        gives = [net for net in on(design, ref) if net in power and not is_negative(net)]
        if (len(gives) > 1 and bought[ref] & batteries) or any(net in on(design, end) for net in gives for end in bought[ref]):
            continue  # it may protect that battery, or charge it from one of them
        for net in gives:
            if net in found:
                twice.setdefault(net, []).append((ref, None))
            else:
                made.append((ref, net))
    boards = [(ref, net) for ref in design.parts if is_board(design, ref) for p in design.shapes[design.parts[ref].symbol].pins
              if BOARD.match(p.name) and (net := design.net_of.get((ref, p.number))) in power]
    for some in (made, boards):  # a module at the mains feeds the board, not the board that
        fed = set(found)
        for ref, net in some:
            if net not in found:
                found[net] = ref, next((n for n in on(design, ref) if n in found and n in power and found[n][0] != ref and net not in way_to(n, found)), None)
            elif net not in fed and found[net][0] != ref:
                twice.setdefault(net, []).append((ref, None))
        found, passed = follow(found)
    found, passed = follow(found, deep=True)
    rest = [ref for ref in design.parts if design.is_connector(ref) and ref not in out]
    says = {ref for b in plan.blocks for text in b.inputs if brings_in(text) for ref in named_in(text)}
    while rest:  # one after the other: what the first feeds needs no second one; named in "in" alone is a sensor rather than a host
        ways_on = {ref: (new, *follow({**found, **new})) for ref in rest
                   if (new := {net: (ref, None) for net in brings(ref) if net not in found and (ref in says or not driven(net))})}
        if not ways_on:
            break
        best = min(ways_on, key=lambda r: (r not in says, r in into, len(found) + len(ways_on[r][0]) - len(ways_on[r][1]), -len(ways_on[r][1]), lay.natural(r)))
        found, passed, rest = ways_on[best][1], ways_on[best][2], [ref for ref in ways_on if ref != best]
    for net in sorted(power - lower):  # what one part alone can give comes from that part, such as a module whose pins tell nothing
        pins = design.nets[net] if net not in found else ()
        takes = {ref for ref, number in pins if design.types[(ref, number)] == "power_in"}
        come = [(ref, signal, by) for ref, signal, by, to, _ in unnamed if to == net and pins]
        able = driven(net) if pins else set()
        able = able or {ref for ref, number in pins if design.acts[ref] not in (*LOADS, *LEADING) and design.types[(ref, number)] != "input"} - takes - out
        hosts = {ref for ref, _ in pins if ref in out and {"ground", "signal"} <= carries(design, [ref])}  # the plug to a controller may bring it
        if hosts and any("signal" in {design.kinds[n] for n in on(design, ref)} for ref in able):
            continue
        if come and not able:  # then it comes in over that diode or switch, though the design file calls it a signal up to there
            for ref, signal, by in come:
                found[signal], raw[signal] = (ref, None), (ref, by, net)
            found, passed = follow(found)
            continue
        able = able or hosts or {ref for ref in takes if is_board(design, ref)}  # at last what a board has at its VIN, from its own jack
        if len(able) == 1:
            ref = min(able)
            found[net] = ref, next((n for n in on(design, ref) if n in found and net not in way_to(n, found)), None) if ref not in hosts and not is_board(design, ref) else None
            found, passed = follow(found)
    for net, (ref, source) in found.items():
        if source is None and not design.is_connector(ref):  # a regulator behind a fuse, or a board that a plug with signals feeds
            before = [n if n in found else passed.get(n) for n in supplied(ref)]
            found[net] = ref, next((n for n in before if n and found[n][0] != ref and net not in way_to(n, found)), None)
            loops |= {net} if found[net][1] is None and not of_usb(ref, net) and any(n and n != net and net in way_to(n, found) for n in before) else set()
    for _ in tuple(found):  # what has its supply from elsewhere feeds a board, not the board that, nor a battery what charges it
        now = ways(found)
        for net, ref, before, level in ((net, *one) for net, more in now.others.items() for one in more if one[1] and net not in way_to(one[1], found)):
            by = found[net][0]
            if level == NEVER and is_board(design, by) and now.start("", before, FREE)[0] != by or found[net][1] and charges(now, before, net, level):
                found[net] = ref, before
                break
        else:
            return now
    return ways(found)


def is_board(design: Design, ref: str) -> bool:
    """Whether a part is a development board, which has a regulator and a USB port or a battery of its own."""
    part = design.parts[ref]
    names = [p.name for p in design.shapes[part.symbol].pins]
    return part.symbol.startswith(("MCU_Module:", "RF_Module:")) and any(re.match(r"\+?(3V|3\.3V)", n) for n in names) and any(
        re.match(r"\+?(5V|VIN|VBUS|VUSB|VSYS|USB$|VBAT)", n, re.IGNORECASE) for n in names)


def regulated(design: Design) -> set:
    """``{(supply, other supply)}``: what a development board makes of its supply at VIN, so that no bought module between the two does."""
    found = set()
    for ref in (ref for ref in design.parts if is_board(design, ref)):
        pins = [(p.name, net) for p in design.shapes[design.parts[ref].symbol].pins if (net := design.net_of.get((ref, p.number)))]
        found |= {(net, to) for name, net in pins if re.match("VIN|VSYS", name, re.IGNORECASE) for other, to in pins if BOARD.match(other)}
    return found


def feeders(design: Design, plan: Plan) -> dict:
    """``{net of kind power: (the part that feeds it, the net before that part or None)}``."""
    return trace(design, plan).feeder


def carries(design: Design, refs: list) -> set:
    """The kinds of the nets on some connectors, but for the signals that the board only holds at a level, such as CC1 and CC2 of USB-C, or
    leaves open, such as its data lines where it only takes the supply."""
    found = set()
    for net, pins in design.nets.items():
        rest = [ref for ref, _ in pins if ref not in refs]
        opened = not rest and any("USB" in (design.parts[ref].symbol + design.parts[ref].value).upper() for ref, _ in pins)
        if len(rest) < len(pins) and (design.kinds[net] in ("ground", "power") or not opened and not holds(design, net, rest)):
            found.add(design.kinds[net])
    return found


def main_way(design: Design, plan: Plan, feeder: dict) -> set:
    """The supplies on the way from the input to what leaves the board; all of them when no connector is an output."""
    into, out = plugs(design, plan)
    out = out or {ref for ref in design.parts if design.is_connector(ref) and ref not in into and ref not in {f[0] for f in feeder.values()}}
    out = {ref for ref in out if carries(design, [ref]) - {"ground"} == {"power"}} or out  # a motor's terminals say more than a header with a supply pin
    todo = [net for net, pins in design.nets.items() if net in feeder and any(ref in out for ref, _ in pins)]
    way = set()
    while todo:
        net = todo.pop()
        if net and net not in way:
            way.add(net)
            todo.append(feeder.get(net, ("", None))[1])
    return way or set(feeder)


@dataclass
class Flow:
    """Where a net of several blocks comes from."""

    sources: list  # the blocks, the main one first
    known: bool = True
    both: bool = False  # the sources send to each other as well; of a supply: the others charge the last one, a battery
    users: tuple = ()  # the blocks among those that charge a battery that it feeds as well


def senses(design: Design, supply: str, parts: list) -> bool:
    """Whether ``parts`` only measure a supply: a resistor leads it to a node with another one or a capacitor to ground, and no signal
    comes to that node through a capacitor, as it does where the divider sets a bias. A node with a switch or a connector and no other
    resistor is pulled up, not measured."""
    for ref, number in design.nets[supply]:
        node = design.other(ref, number) if ref[0] == "R" else None
        if ref not in parts:
            continue
        if node is None or design.kinds[node] in ("ground", "power") or "power_in" in {design.types[pin] for pin in design.nets[node]}:
            return False
        ends = [(r[0], design.kinds.get(design.other(r, n) or "")) for r, n in design.nets[node] if r != ref and r[0] in "RC"]
        if "ground" not in {kind for _, kind in ends} or any(r == "C" and kind != "ground" for r, kind in ends):
            return False
        if ("R", "ground") not in ends and any(r[0] not in "RCU" for r, _ in design.nets[node]):
            return False
    return any(ref in parts for ref, _ in design.nets[supply])


def of_net(told: dict, net: str) -> object:
    """What a table of the blocks file, whose names of nets may have a ``*``, says of a net."""
    return next((value for name, value in told.items() if fnmatch.fnmatchcase(net, name)), None)


def origins(design: Design, plan: Plan, rails: dict) -> dict:
    """``{net: Flow}`` for the nets of more than one block; of a supply also of one."""
    found, supplies, (into, out), home = {}, trace(design, plan), plugs(design, plan), {ref: b.id for b in plan.blocks for ref in b.parts}
    feeder, order = supplies.feeder, [b.id for b in plan.blocks]
    sure = {ref for refs in suppliers(design, plan) for ref in refs}
    cells = {ref for ref in design.parts if is_battery(design, plan, ref) and "Solar" not in design.parts[ref].symbol}
    own = {ref for ref in design.parts if is_battery(design, plan, ref) or is_board(design, ref) or design.is_module(ref)}
    may = {ref for ref in design.parts if design.is_connector(ref) and ref not in out and any(design.kinds[net] == "power" for net in on(design, ref))}
    brought = {ref for net, (ref, before) in feeder.items() if before is None and design.is_connector(ref) and not is_negative(net)}
    only_way = len({home[ref] for ref in may | own}) == 1 and len(brought) == 1

    def besides(ref: str, net: str) -> list:
        """The other supplies above ground on a part that do not come from this one."""
        def comes(other: str | None) -> bool:
            seen = set()
            while other in feeder and other not in seen and other != net:
                seen.add(other)
                other = feeder[other][1]
            return other == net
        return [n for n in on(design, ref) if n != net and design.kinds[n] == "power" and not is_negative(n) and not comes(n)]

    def claimed(net: str, ref: str) -> bool:
        """Whether the text of a connector in another block says that it brings a supply."""
        return any(brings_in(text) and any(plug in may and home[plug] != home[ref] and net in ends_on(design, plug) for plug in named_in(text))
                   for b in plan.blocks for text in b.inputs)

    def read(net: str, plug: str) -> bool:
        """Whether a plug of another block, an output for signals, has a supply too: it may be that of the board which reads a sensor and
        feeds it."""
        return any(ref in out and home[ref] != home[plug] and {"ground", "signal"} <= carries(design, [ref])
                   for n in (net, *supplies.joined.get(net, ())) for ref, _ in design.nets[n])

    def alone(net: str, ref: str) -> bool:
        """Whether nothing but a plug can give a supply, also behind its fuses and switches."""
        todo, seen = [net], {net}

        def rival(other: str, number: str, here: str) -> bool:
            """Whether a part can give it as well: a connector, a battery, a module or a board of another block, unless this is the VIN of the
            board, or a chip with a second supply, which may be a regulator that KiCad does not call one."""
            if other in may | own and home[other] != home[ref]:
                return not is_board(design, other) or any(BOARD.match(p.name) for p in design.shapes[design.parts[other].symbol].pins if p.number == number)
            pins = {n: {design.types[pin] for pin in design.nets[n] if pin[0] == other} for n in (here, *besides(other, here))}
            return design.acts[other] not in (*LEADING, *LOADS) and not design.is_connector(other) and design.types[(other, number)] in ("power_in", "passive") and any(
                kinds & {"power_in", "passive"} and n not in seen and supplies.start("", n, FREE)[0] not in cells for n, kinds in pins.items())

        while todo:
            here = todo.pop()
            if any(rival(other, number, here) for other, number in design.nets[here]):
                return False
            new = supplies.joined.get(here, set()) - seen
            seen |= new
            todo += new
        return True

    def either_way(part: str, before: str | None) -> bool:
        """Whether a part could lead a supply the other way as well."""
        acts = design.acts[part]
        return design.is_connector(part) or design.is_module(part) or acts in LEADING and acts not in ("D", "L") or acts == "L" and before in on(design, part)

    def rivals(net: str, beyond: bool) -> set:
        """The bought modules that may give the supply of a board as well, such as a battery shield: nothing works with their signals, and they
        lead it nowhere. They lie on it, unless ``beyond``, or behind what could lead the other way."""
        nets = [net]
        for here in nets:
            nets += [to for to, (part, before) in feeder.items() if before == here and to not in nets and either_way(part, here)]
        return {ref for here in nets[int(beyond):] for ref, _ in design.nets[here] if ref in supplies.bought} - {way[0] for way in feeder.values()} - out

    def certain(net: str, beyond: bool = False) -> bool:
        """Whether the connections tell what feeds a supply. A plug that carries signals too may bring it as well as take it, such as that
        of a sensor, which a module feeds, unless nothing else can; and so may what lies behind it, up to a part that leads one way only.
        For what lies ``beyond`` a supply it does not matter which of the parts on it gives it."""
        ref, before = feeder[net]
        if before is None and design.is_connector(ref):
            return ref in sure or not (ref in into and read(net, ref)) and (
                only_way or alone(net, ref) or any(design.types[pin] == "power_out" for pin in design.nets[net] if pin[0] == ref) and not claimed(net, ref))
        rest = rivals(net, beyond) if is_board(design, ref) else set()
        if before is None and (rest or not beyond and (claimed(net, ref) or is_board(design, ref) and any(
                design.is_module(r) and any(feeder.get(n, ("",))[0] != ref for n in besides(r, net)) for r, _ in design.nets[net]))):
            return False  # a board that a plug, a converter or a battery shield feeds, or one that is fed over its own USB port
        if before is None and design.is_module(ref) and not supplies.bought.get(ref) and not alone(net, ref):
            return False
        if any(before in on(design, r) and not METERS.search(design.parts[r].value) for r in rest):  # a converter beside a board that has the same input
            return False
        if net in supplies.loops:  # something else feeds it first
            return False
        if design.acts[ref] == "JP" and any(plug in may and home[plug] != home[ref] for plug, _ in design.nets[net]):  # which may be open
            return False
        if design.is_module(ref) and CHARGES.search(design.parts[ref].value) and any(is_board(design, other) for other, _ in design.nets[net]):
            return False  # it may charge a battery from the board
        return not either_way(ref, before) or before not in feeder or of_net(plan.origin, before) is not None or certain(before, True)

    def straight(supply: str | None) -> bool:
        """Whether a supply comes from a plug that brings nothing else, or that of a USB cable, over no more than fuses, diodes and switches."""
        while supply in feeder and feeder[supply][1] and design.acts[feeder[supply][0]] in LEADING and (
                design.acts[feeder[supply][0]] != "L" or feeder[supply][1] in on(design, feeder[supply][0])):
            supply = feeder[supply][1]
        return supply in feeder and feeder[supply][0] in sure - cells

    def serves(net: str, by: str) -> bool:
        """Whether anything takes a supply that a battery leads to from the supply ``by``, there or farther on."""
        todo, seen = [(net, by)], {by}
        while todo:
            net, by = todo.pop()
            if not leads_on(design, feeder, net, by):
                return True
            seen.add(net)
            todo += [(to, net) for to, (_, supply, _) in supplies.outward.items() if supply == net and to not in seen]
        return False

    def charged(net: str, names: list, ways: list) -> Flow:
        """The last block, a battery, charged by the others over ``ways``, as (part, the supply before it): it feeds the rest and what else
        is in those blocks, but for the chip that charges it."""
        by, before = ({way[i] for way in ways} for i in (0, 1))
        by |= {ref for supply in before - {None} for ref, number in design.nets[supply] if design.types[(ref, number)] == "power_in"}
        led = [*feeder.values(), *((ref, supply) for more in supplies.others.values() for ref, supply, _ in more if ref not in by),
               *(way[:2] for to, way in supplies.outward.items() if serves(to, way[1]))]
        chips = {home[ref] for ref, number in design.nets[net] if ref not in by and (ref in out or design.types[(ref, number)] == "power_in" and not design.is_connector(ref))}
        return Flow(names, True, True, tuple(name for name in names[:-1] if name in chips | {home[ref] for ref, supply in led if supply == net}))

    def flow_of(net: str) -> Flow:
        """The block that feeds a supply. Where others can as well, they charge a battery that lies there, or nobody knows which of them does."""
        ref, before = feeder[net]
        ways = [(part, supply, *supplies.start(part, supply, level))
                for part, supply, level in ((ref, before, supplies.level.get(net, NEVER) if before else FREE), *supplies.others.get(net, ()))]
        store = {home[part] for part, _, root, level in ways if root in cells and level == FREE}
        more, twin = set(), False
        for part, supply, root, level in ways:
            if root in cells and level == FREE:
                continue
            over = store and supply and barrier(design, part) == SWITCHED
            charges = over and leads_on(design, feeder, supply, net)
            if over and root in cells and home[root] not in store:  # two batteries: one that feeds nothing else charges the other
                twin |= charges == leads_on(design, feeder, net, supply)
                if not charges:
                    continue
            elif over and not (charges or straight(supply) and feeder[supply][1] is None):
                continue  # from the battery to a load
            more.add(home[part])
        idle = {n for part, supply, *_ in ways if not supply and design.is_connector(part) for n in {*on(design, part)} - {*ends_on(design, part)}}
        doubt = twin or any(root in cells and idle & {*on(design, root)} for _, _, root, _ in ways)  # a jack that takes a battery out of the circuit does not charge it
        near = dict.fromkeys(part for part, _ in design.nets[net]) if store else {}
        outside = {part for part in near if any(straight(n) for n in besides(part, net))}
        for part in near:  # a charger whose pin for the battery KiCad does not call an output
            if design.is_module(part) and CHARGES.search(design.parts[part].value) or design.parts[part].symbol.startswith("Battery_Management:") and part in outside:
                more.add(home[part])
                ways.append((part, None, part, FREE))
        doubt |= any(design.is_module(part) and home[part] not in more and sum(design.kinds[n] == "signal" for n in on(design, part)) in (1, 2) for part in outside)
        if len(store) == 1 and more - store and not doubt:
            return charged(net, [*sorted(more - store, key=order.index), *store], ways)
        return Flow([home[ref]], len(store | more) == 1 and not doubt and certain(net))

    batteries = {b.id for b in plan.blocks if any(BATTERY.search(text) for text in (b.title.strip(), re.sub("[-_]", " ", b.id)))}
    for net, pins in design.nets.items():
        blocks = {b.id: b.parts for b in plan.blocks if any(ref in b.parts for ref, _ in pins)}
        told = [name for name in of_net(plan.origin, net) or () if name in blocks]
        if told and net in rails or told and design.kinds[net] == "power":  # a battery among them is charged by the others
            store = [name for name in told if any(ref in cells for ref in blocks[name])] or [name for name in told if name in batteries]
            ways = [feeder.get(net, ("", None)), *supplies.others.get(net, ())]
            found[net] = charged(net, [name for name in told if name not in store] + store, ways) if len(store) == 1 < len(told) else Flow(told)
        elif told:
            found[net] = Flow(told, True, len(told) > 1)
        elif len(blocks) < 2 and net not in rails or not blocks:
            continue
        elif net in feeder:
            found[net] = flow_of(net) if len(blocks) > 1 else Flow([home[feeder[net][0]]])
        elif net in rails:
            found[net] = Flow([next((name for name, parts in blocks.items() if any(not ref.startswith("C") and ref not in out and design.types.get((ref, number)) != "power_in"
                                                                                   for ref, number in pins if ref in parts)), next(iter(blocks)))],
                              len(blocks) < 2 or rails[net] == "ground")
        else:
            says: dict = {}
            for name, parts in blocks.items():
                says.setdefault(gives(design, net, parts) or (None if holds(design, net, parts) else 0), []).append(name)
            sources = says.get(1) or (says.get(0, []) if -1 in says else [])
            if len(sources) > 1 or not sources and not (-1 in says and None in says):
                found[net] = Flow([(sources or list(blocks))[0]], False)
            else:  # what sets the level of an input belongs to its sources
                found[net] = Flow(sources + (says.get(None, []) if -1 in says else []))
    for net in [net for net in found if design.kinds[net] == "power" and is_negative(net) and of_net(plan.origin, net) is None]:
        for ref in dict.fromkeys(ref for ref, _ in design.nets[net] if ref in cells):  # the return of a battery goes with its supply
            mate = next((n for n in on(design, ref) if n != net and n in found and {home[r] for r, _ in design.nets[n]} == {home[r] for r, _ in design.nets[net]}), net)
            found[net] = found[mate]
    return found


def connector_sides(design: Design, plan: Plan, page: Page) -> dict:
    """Connectors that bring something in stand at the left, those that take something out at the right; for the others their place in
    the order of the parts counts."""
    into, out = plugs(design, plan)
    feeding = {ref for ref, _ in feeders(design, plan).values()}
    sides = {}
    for i, ref in enumerate(page.parts):
        if not design.is_connector(ref):
            continue
        place = i / max(1, len(page.parts) - 1)
        if ref in into or ref not in out and ref in feeding:
            sides[ref] = lay.LEFT
        elif ref in out:
            sides[ref] = lay.RIGHT
        elif (place <= 0.4 or place >= 0.6) and len(design.shapes[design.parts[ref].symbol].pins) > 1:
            sides[ref] = lay.LEFT if place <= 0.4 else lay.RIGHT
    return sides


def measured(design: Design) -> set:
    """The nets whose voltage the simulation judges: the reader of its results looks for them in the drawing."""
    vectors = [str(e.get(k)) for e in (design.ir.get("simulation") or {}).get("expectations") or () for k in ("vector", "reference_vector")]
    return {net.strip() for v in vectors for names in re.findall(r"v\(([^()]*)\)", v, re.IGNORECASE) for net in names.split(",")} & set(design.nets)


def sheet_of(design: Design, page: Page, pages: list, rails: dict, origin: dict, blocks: list, sides: dict, supplies: Supplies) -> lay.Sheet:
    """What sheet_layout.py has to draw on one page."""
    roles, ways, parts, flags = {}, {}, {}, set()
    words = {ref: re.sub(r"\s*\([^()]*\)\s*$", "", text) for b in blocks for text in b.inputs + b.outputs for ref in named_in(text)}
    mates = {ref: refs[0] for b in blocks for refs in (named_in(text) for text in b.inputs + b.outputs) for ref in refs[1:]}
    homes = {ref: b.id for b in blocks for ref in b.parts if ref in page.parts}
    home = {b.id: set(b.parts) <= set(page.parts) for b in blocks}
    felt = {net for net, role in rails.items() if role == "supply" and not home[origin[net].sources[0]] and senses(design, net, page.parts)}
    others = {net: [p.parts for p in pages if p is not page and any(ref in p.parts for ref, _ in design.nets[net])] for net in rails}
    told = {net for net, role in rails.items() if role == "supply" and home[origin[net].sources[0]] and others[net]
            and all(senses(design, net, there) for there in others[net]) and sum(1 for ref, _ in design.nets[net] if ref in page.parts) <= FEW}
    rails = {net: role for net, role in rails.items() if net not in felt | told}  # what is only measured comes in like a signal, and so it leaves
    for ref in page.parts:
        c = design.parts[ref]
        nets = {p.number: design.net_of[(ref, p.number)] for p in design.shapes[c.symbol].pins if (ref, p.number) in design.net_of}
        plain = c.symbol.startswith("Connector") and c.value == c.symbol.split(":")[1]
        parts[ref] = lay.Part(ref, design.shapes[c.symbol], nets, "" if plain else c.value, words.get(ref, "") if plain else "")
    for net in dict.fromkeys(net for part in parts.values() for net in part.nets.values()):
        pins = design.nets[net]
        here = sum(1 for ref, _ in pins if ref in parts)
        whole, mine = here == len(pins), net in origin and home[origin[net].sources[0]]
        kinds = {design.types.get(pin, "") for pin in pins}
        fed = "power_out" in kinds or not kinds <= {"power_in", "input", "passive"}
        role = rails.get(net)
        if role is None:
            large = [ref for ref in dict.fromkeys(ref for ref, _ in pins if ref in parts) if design.is_connector(ref) or len(design.shapes[design.parts[ref].symbol].pins) > 4]
            role = "wire" if whole else "ports" if len(large) > 1 and len(large) == len({ref for ref, _ in pins if ref in parts}) else "port"
            if here > MANY:
                role = "tag" if whole else "ports"
            if not whole and origin[net].known:
                ways[net] = "both" if origin[net].both else "out" if any(home[b] for b in origin[net].sources) else "in"
            if "power_in" in kinds and not fed and (whole or mine):  # KiCad's rule check wants to know what feeds it
                flags.add(net)
        else:
            if role != "ground" and whole and here <= 3 and (fed or "power_in" not in kinds):
                role = "wire"
            elif role == "supply" and mine and here <= FEW:
                role = "line"
            if role != "wire" and not fed and mine:
                flags.add(net)
        roles[net] = "tag" if role == "wire" and len(pins) == 1 else role  # its name tells that it is no forgotten pin
    high = {net for net in roles if rails.get(net) == "supply" or design.kinds[net] == "power" and net not in {*rails, *felt} and not switched_low(design, net)}
    source = {net: {ref for b in blocks if b.id in origin[net].sources[:1] for ref in b.parts} for net in felt}
    leads = {net: "(" + ",".join(str(i + 2) for i, p in enumerate(pages) if p is not page and any(ref in p.parts for ref, _ in design.nets[net]
                                                                                                 if ref in source.get(net, p.parts))) + ")"
             for net, role in roles.items() if role in ("port", "ports")}
    low = {net for net, role in rails.items() if role in ("ground", "negative")} | returns(design, rails)
    wired = {net for net, role in roles.items() if role == "wire"}
    names = measured(design) | {net for net in wired if design.kinds[net] == "power" or net in origin}  # the main sheet names those between blocks
    joins = {net: {ref for ref, _ in design.nets[net]} for net in wired}
    also = {net for net, refs in joins.items() if (len(refs) > 2 or any(design.is_connector(ref) for ref in refs)) and telling(design, net)}
    serves = served(design, homes, roles)
    onward = {(net, ref) for ref, net, _ in supplies.outward.values()}  # over these parts a battery feeds what lies beyond, also where it is charged over them
    onward |= {(net, ref) for ways in ([*supplies.feeder.values()], *supplies.others.values()) for ref, net, *_ in ways if net in supplies.stored}
    feeds = {net: [ref, *(other for other, *_ in supplies.others.get(net, ()))] for net, (ref, _) in supplies.feeder.items()}
    feeds = {net: [ref for ref in refs if (net, ref) not in onward] or refs for net, refs in feeds.items()}
    for net in [net for net, role in roles.items() if role == "line"]:
        chips = {ref for ref, number in design.nets[net] if ref in parts and design.types.get((ref, number)) == "power_in" and not design.is_connector(ref)}
        if len(chips) > 1 and any(chip in chips and design.net_of[(chip, number)] == net for chip, number in serves.values()):
            roles[net] = "supply"  # at a wire that several chips share nothing would tell whose bypass capacitor it is
    return lay.Sheet(parts, roles, ways, flags, sides, high, leads, names, low, paths_of(design, rails, felt), feeds, also, mates,
                     homes if len(set(homes.values())) > 1 else {}, page.again, serves)


def served(design: Design, homes: dict, roles: dict) -> dict:
    """``{bypass capacitor: (chip, the pin of it at that supply)}`` for the capacitors of a sheet between a supply and ground and the chips of
    their blocks: as the design file associates them, else the only chip there that this supply feeds, or the only transistor. One whose chip
    is elsewhere belongs to none here. ``homes``: the parts of the sheet and their blocks."""
    found, elsewhere, supplies = {}, set(), {"supply", "negative", "line"}
    pins = {ref: design.shapes[design.parts[ref].symbol].pins for ref in homes}
    for entry in (design.ir.get("topology") or {}).get("pin_associations") or ():
        small, chip = ((entry[end]["component_ref"], entry[end]["pin_number"]) for end in ("terminal", "ic_pin"))
        if (small[0] in homes and chip[0] in design.parts and len(design.shapes[design.parts[chip[0]].symbol].pins) > 2  # another capacitor is no chip
                and roles.get(design.net_of.get(small, "")) in supplies and design.net_of.get(chip) == design.net_of[small]):
            if homes.get(chip[0]) == homes[small[0]]:
                found.setdefault(small[0], chip)
            else:
                elsewhere.add(small[0])
    for ref, block in homes.items():
        ends = {roles[net] for net in {design.net_of.get((ref, p.number)) for p in pins[ref]} if net}
        if ref[0] != "C" or not design.shapes[design.parts[ref].symbol].two_ended or "ground" not in ends or not ends & supplies:
            found.pop(ref, None)
        elif ref not in found and ref not in elsewhere:
            supply = next(net for net in (design.net_of[(ref, p.number)] for p in pins[ref]) if roles[net] != "ground")
            there = [pin for pin in design.nets[supply] if homes.get(pin[0]) == block and len(pins[pin[0]]) > 2
                     and not design.is_connector(pin[0]) and not re.match(r"(SW|S|K|JP|RV)\d", pin[0])]  # what a supply only passes is no chip
            fed = dict([pin for pin in there if design.types[pin] in ("power_in", "power_out")] or there)
            if len(fed) == 1:
                found[ref], = fed.items()
    return found


def telling(design: Design, net: str) -> bool:
    """Whether the name of a net says more than that it is one: not N12, R3_C4 or the name that is printed at a pin on it anyway."""
    symbols = [(design.shapes[design.parts[ref].symbol], number) for ref, number in design.nets[net]]
    pins = {re.sub(r"\W", "", p.name).upper() for symbol, number in symbols if symbol.named for p in symbol.pins if p.number == number}
    return not (re.fullmatch(r"(N|NET|NODE)?[-_$(]*\d*\)?", net.upper()) or any(part in design.parts for part in re.split(r"[^A-Za-z0-9]+", net))
                or re.sub(r"\W", "", net).upper() in pins)


def paths_of(design: Design, rails: dict, felt: set) -> lay.Paths:
    """The parts of the whole design that direct current passes through, and those that only a signal does; ``felt``: supplies that count as
    signals on this sheet, whatever they are connected to elsewhere."""
    links, sign = [], {net: 1 if role == "supply" else -1 for net, role in rails.items()}
    loads = {net: -1 if is_negative(net) else 1 for net, kind in design.kinds.items() if kind == "power" and net not in {*sign, *felt} and not switched_low(design, net)}
    level = {**loads, **sign}
    for ref, part in design.parts.items():
        pins = [p for p in design.shapes[part.symbol].pins if (ref, p.number) in design.net_of]
        nets = {p.number: design.net_of[(ref, p.number)] for p in pins}
        if ref[0] == "Q":
            links += [(ref, nets[p.number], other, True) for p in pins for other in [design.across(ref, p.number)] if other]
        elif not design.is_connector(ref) and (len(pins) == 2 or re.match(r"(R|RV|F|L|SW|S|K|JP)\d", ref) and len(pins) <= 4):
            links += [(ref, nets[a.number], nets[b.number], ref[0] != "C") for i, a in enumerate(pins) for b in pins[i + 1:] if nets[a.number] != nets[b.number]]
        elif design.is_connector(ref) and len(pins) == 2:  # a lamp from a supply to a signal, or a motor from one to ground
            one, two = nets.values()
            loads.update({net: level[rail] for net, rail in ((one, two), (two, one)) if rail in level and net not in {*level, *felt}})
    holders = {net: sorted({"J" if design.is_connector(ref) else ref for ref, _ in pins}) for net, pins in design.nets.items()}
    return lay.Paths([link for link in links if not felt & {*link[1:3]}], sign, holders, loads)


def returns(design: Design, rails: dict) -> set:
    """The nets that transistors join to two rails on the level of ground and to none above: the return path of a protected battery."""
    found = set()
    for start in design.nets:
        if start in rails:
            continue
        seen, todo, ends = {start}, [start], set()
        while todo:
            for ref, number in design.nets[todo.pop()]:
                net = design.across(ref, number) if ref[0] == "Q" else None
                if net in rails:
                    ends.add(net)
                elif net and net not in seen:
                    seen.add(net)
                    todo.append(net)
        if len(ends) > 1 and all(rails[net] != "supply" for net in ends):
            found.add(start)
    return found


def ohms(value: str) -> float:
    """What a resistor's value says: 0.24R, 0R1, R005, 5m, 4k7; infinite where it is no number."""
    m = re.match(r"\s*(\d*)([.,RrmkKM]?)(\d*)\s*([mkKM]?)", value)
    return float(f"{m[1] or 0}.{m[3] or 0}") * {"m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6}.get(m[4] or m[2], 1.0) if m[1] or m[3] else math.inf


def switched_low(design: Design, net: str) -> bool:
    """Whether a transistor joins the net to ground, directly or over the small resistor that measures its current: such a net, a load's
    lower end or the middle of a half bridge, stands below the supplies."""
    if SUPPLY.fullmatch(net):
        return False
    ends = {design.across(ref, number) or "" for ref, number in design.nets[net] if ref[0] == "Q"}
    over = {design.other(ref, number) or "" for end in ends if design.kinds.get(end, "power") != "power" for ref, number in design.nets[end]
            if re.match(r"RS?\d", ref) and ohms(design.parts[ref].value) < 100}
    return any(design.kinds.get(end) == "ground" for end in ends | over)


# ------------------------------------------------------------------------------------------------ a first division without a file

def own_plan(design: Design) -> Plan:
    """Blocks found from the connections alone: what a file by hand names better."""
    refs = sorted(design.parts, key=lay.natural)
    if len(refs) <= 14:
        return with_ends(design, Plan(design.name, [Block("circuit" if design.name.lower() != "circuit" else "circuit_1", design.name, refs)]))
    pins = {ref: len(design.shapes[design.parts[ref].symbol].pins) for ref in refs}
    bond: dict = {}

    def tie(a: str, b: str, weight: float) -> None:
        if a != b:
            bond.setdefault(a, {})[b] = bond.setdefault(a, {}).get(b, 0) + weight
            bond.setdefault(b, {})[a] = bond[a][b]

    for net, ends in design.nets.items():
        members = sorted({ref for ref, _ in ends}, key=lay.natural)
        weight = {"ground": 0.02, "power": 0.2}.get(design.kinds[net], 1.0) / max(1, len(members) - 1)
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                tie(a, b, weight)
    for a, b in design.near:
        if a in design.parts and b in design.parts:
            tie(a, b, 1.0)
    groups = [{ref} for ref in refs]

    def between(a: set, b: set) -> float:
        return math.fsum(bond.get(x, {}).get(y, 0) for x in a for y in b) / (len(a) * len(b)) ** 0.5

    for full, wanted in ((16, math.ceil(len(refs) / 11)), (MOST, CROWD)):  # blocks that read well, then as large as they must be
        while len(groups) > wanted:
            pairs = [(between(a, b), -len(a) - len(b), -i, -j) for i, a in enumerate(groups) for j, b in enumerate(groups) if i < j and len(a) + len(b) <= full]
            best = max(pairs, default=(0, 0, 0, 0))
            if best[0] <= 0 and (full < MOST or not pairs):
                break
            i, j = -best[2], -best[3]
            groups = [g for k, g in enumerate(groups) if k not in (i, j)] + [groups[i] | groups[j]]
    large, small = [g for g in groups if len(g) > 2], {}
    for group in [g for g in groups if len(g) < 3]:  # no sheet for a part or two: those at the same block go into it, or together into one beside it
        small.setdefault(max(range(len(large)), key=lambda i: between(large[i], group), default=None), []).extend(sorted(group, key=lay.natural))
    groups = large[:]
    for i, rest in small.items():
        if i is not None and len(large[i]) + len(rest) <= 18:
            large[i] |= set(rest)
        else:
            groups += [set(rest[k:k + 16]) for k in range(0, len(rest), 16)]
    if len(groups) > CROWD:
        raise ValueError(f"no division of the {len(refs)} parts into {CROWD} blocks of up to {MOST} was found: write a blocks file and give it with --blocks")
    groups.sort(key=lambda g: min(lay.natural(r) for r in g))
    blocks = []
    for i, group in enumerate(groups):
        head = max(sorted(group, key=lay.natural), key=lambda r: (not design.parts[r].symbol.startswith("Connector"), pins[r]))
        blocks.append(Block(f"block{i + 1}", f"{head} {design.parts[head].value}", sorted(group, key=lay.natural)))
    return with_ends(design, Plan(design.name, blocks))


COMES = re.compile(r"(?<![A-Z])IN(PUT)?(?![A-Z])|BAT|ADAPT|SUPPLY|POWER|USB|V(IN|BUS|CC|DD)\b|전원|배터리|건전지|어댑터|입력", re.IGNORECASE)
GOES = re.compile(r"(?<![A-Z])OUT(PUT)?(?![A-Z])|출력", re.IGNORECASE)


def with_ends(design: Design, plan: Plan) -> Plan:
    """The connectors as what comes in and what goes out, where their values or the connections tell which."""
    plug = {ref: design.parts[ref] for block in plan.blocks for ref in block.parts if design.is_connector(ref)}
    names = {ref: ref if part.value == part.symbol.split(":")[1] else f"{part.value} ({ref})" for ref, part in plug.items()}
    way = {ref: -1 if GOES.search(names[ref]) else 1 for ref, part in plug.items() if GOES.search(names[ref]) or COMES.search(names[ref]) or BATTERY.search(part.value)}

    def tell() -> None:
        for block in plan.blocks:
            block.inputs, block.outputs = ([names[ref] for ref in block.parts if way.get(ref) == sign] for sign in (1, -1))

    tell()
    feeding = {ref for net, (ref, _) in feeders(design, plan).items() if not switched_low(design, net)}  # not the lower end of a load
    for ref in plug.keys() - way.keys():
        rest = [r for r in design.parts if r != ref]
        nets = {design.net_of.get((ref, p.number)) for p in design.shapes[plug[ref].symbol].pins} - {None}
        out = sum(1 if design.kinds[net] == "power" else gives(design, net, rest) for net in nets if design.kinds[net] != "ground")
        way[ref] = 1 if ref in feeding or out < 0 or not feeding and COMES.search(" ".join(sorted(nets))) else -1 if out > 0 else 0
    tell()
    return plan


# ------------------------------------------------------------------------------------------------ writing KiCad's files

NAMESPACE = uuid.UUID("3b0c2f0e-5a7d-5c51-9a55-0d1f5c0a4e11")
SHEET = 12, 222, 153  # nodes: left, right and lower limit of what is drawn; the frame of KiCad's A4 sheet is just outside
CORNER = 86, 26  # nodes: the title block at the lower right
FRAME = 4  # nodes around the blocks of the main sheet when they share one sheet
INK = {"title": (26, 43, 87), "text": (70, 70, 70), "signal": (60, 88, 130), "supply": (170, 30, 30), "box": (232, 240, 250), "edge": (70, 95, 140)}
GROUNDS = {"GNDA": r"AGND|GNDA|GND_A|A_GND", "GNDD": r"DGND|GNDD|GND_D|D_GND", "GNDPWR": r"PGND|GNDPWR|GND_P|P_GND"}
FACES = {"win32": ["Malgun Gothic"], "darwin": ["Apple SD Gothic Neo"]}
WORDS = {
    "en": {"takes": "Supplied by", "gives": "Supplies other blocks with", "page": "page {n}", "ground": "{names} is common to all sheets.",
           "how": "Arrows follow the connections of the detail sheets{ink}: signals by global labels, supplies by symbols of the same name.",
           "one": "Arrows follow the connections of the circuit on page 2{ink}.", "supply": "thick red: supply", "signal": "blue: signal", "senses": "voltage of",
           "blocks": "Blocks", "holes": "mounting holes", "circuit": "Circuit", "overview": "Block diagram", "whole": "The whole circuit",
           "flags": "PWR_FLAG only tells KiCad's rule check that a net has power. It is no part."},
    "ko": {"takes": "받는 전원", "gives": "다른 블록에 보내는 전원", "page": "{n}쪽", "ground": "{names}는 모든 시트에 공통입니다.",
           "how": "화살표는 세부 시트의 연결을 옮긴 것입니다{ink}. 신호는 전역 라벨, 전원은 같은 이름의 전원 기호로 이어집니다.",
           "one": "화살표는 2쪽 회로도의 연결을 옮긴 것입니다{ink}.", "supply": "굵은 빨강: 전원", "signal": "파랑: 신호", "senses": "전압 측정",
           "blocks": "블록", "holes": "고정 구멍", "circuit": "회로도", "overview": "전체 블록도", "whole": "전체 회로",
           "flags": "PWR_FLAG는 이 선에 전원이 있다고 KiCad 검사에 알리는 표시일 뿐, 부품이나 입력이 아닙니다."},
}


def mm(nodes: float) -> str:
    return f"{nodes * lay.CELL:.4f}".rstrip("0").rstrip(".")


def forms_of(words: str, size: float, outline: bool) -> list:
    """The words beside some parts in one line, unless it is too long, in two and in three of about the same length; a number keeps its unit."""
    parts, forms = re.split(r"(?<!\d) ", " ".join(words.split())), []
    for n in range(1, min(3, len(parts)) + 1):
        ways = [[" ".join(parts[a:b]) for a, b in zip((0, *cuts), (*cuts, len(parts)))] for cuts in itertools.combinations(range(1, len(parts)), n - 1)]
        long = [max(dia.width_of(line, size, outline) for line in lines) for lines in ways]
        k = min(range(len(ways)), key=lambda k: long[k] * (1 + 0.2 * sum(line[-1] not in ",;:." for line in ways[k][:-1])))  # rather behind a comma
        if long[k] <= CAPTION:
            forms.append(ways[k])
    return forms or [dia.wrap(words, CAPTION, size, outline)]


def find_face(texts: str) -> str:
    """An installed outline font for scripts that KiCad's own font has no letters for; empty when none is needed or known."""
    if not (dia.HANGUL.search(texts) or dia.FOREIGN.search(texts)):
        return ""
    if os.environ.get("EDA_DRAWING_FONT"):
        return os.environ["EDA_DRAWING_FONT"]
    known = FACES.get(sys.platform)
    if known:
        return known[0]
    code, said = deliver.run(["fc-list", ":lang=ko" if dia.HANGUL.search(texts) else "", "family"], 20.0)
    families = sorted({line.split(",")[0].replace("\\", "").strip() for line in said.splitlines() if line.strip()}) if code == 0 else []
    for wish in ("Noto Sans CJK KR", "Noto Sans KR", "NanumGothic", "Nanum Gothic", "UnDotum", "WenQuanYi Zen Hei"):
        if wish in families:
            return wish
    return next((f for f in families if "mono" not in f.lower() and "unifont" not in f.lower()), "")


class Writer:
    """The elements of a .kicad_sch file as text."""

    def __init__(self, project: str, face: str) -> None:
        self.project, self.face, self.count = project, face, 0

    @staticmethod
    def uid(*names: object) -> str:
        return str(uuid.uuid5(NAMESPACE, "/".join(str(n) for n in names)))

    def new(self) -> str:
        self.count += 1
        return self.uid(self.project, "item", self.count)

    def effects(self, size: float, justify: str = "", ink: str = "", bold: bool = False, text: str = "") -> str:
        face = f"(face {quoted(self.face)}) " if self.face and (ink or dia.HANGUL.search(text) or dia.FOREIGN.search(text)) else ""
        color = " (color {} {} {} 1)".format(*INK[ink]) if ink else ""
        return f"(effects (font {face}(size {size} {size}){' (bold yes)' if bold else ''}{color}){f' (justify {justify})' if justify else ''})"

    def text(self, text: str, x: float, y: float, size: float, ink: str, justify: str = "left top", bold: bool = False) -> str:
        if self.face and "top" in justify:  # KiCad sets the letters of an outline font higher than those of its own
            y += 0.35 * size / lay.CELL
        return (f"(text {quoted(text)} (exclude_from_sim no) (at {mm(x)} {mm(y)} 0) {self.effects(size, justify, ink, bold, text)} (uuid {quoted(self.new())}))")

    def field(self, name: str, value: str, x: float, y: float, angle: int = 0, justify: str = "", hide: bool = False) -> str:
        return (f"(property {quoted(name)} {quoted(value)} (at {mm(x)} {mm(y)} {angle}){' (hide yes)' if hide else ''} "
                f"{self.effects(lay.SIZE, justify, text=value)})")

    def wire(self, x1: float, y1: float, x2: float, y2: float) -> str:
        return (f"(wire (pts (xy {mm(x1)} {mm(y1)}) (xy {mm(x2)} {mm(y2)})) (stroke (width 0) (type default)) (uuid {quoted(self.new())}))")

    def line(self, points: list, width: float, ink: str, fill: bool = False) -> str:
        red, green, blue = INK[ink]
        pts = " ".join(f"(xy {mm(x)} {mm(y)})" for x, y in points)
        filled = f"(fill (type color) (color {red} {green} {blue} 1))" if fill else "(fill (type none))"
        return f"(polyline (pts {pts}) (stroke (width {width}) (type solid) (color {red} {green} {blue} 1)) {filled} (uuid {quoted(self.new())}))"

    def dot(self, x: float, y: float, radius: float, ink: str) -> str:
        color = "(color {} {} {} 1)".format(*INK[ink])
        return (f"(circle (center {mm(x)} {mm(y)}) (radius {radius}) (stroke (width 0.1) (type solid) {color}) (fill (type color) {color}) "
                f"(uuid {quoted(self.new())}))")

    def head(self, x: float, y: float, way: tuple, ink: str) -> str:
        """An arrow head whose tip is at (x, y)."""
        (dx, dy), long, half = way, 2.1, 0.85
        bx, by = x - dx * long, y - dy * long
        return self.line([(x, y), (bx - dy * half, by - dx * half), (bx + dy * half, by + dx * half), (x, y)], 0.1, ink, True)

    def power(self, library: str, net: str, x: int, y: int, rot: int, path: str, number: str, value_at: tuple | None) -> str:
        """A supply or ground symbol: its value is the name of the net."""
        value = self.field("Value", net, *(value_at or (x, y)), 90 if rot in (90, 270) else 0, hide=value_at is None)
        hidden = " ".join(self.field(n, "", x, y, hide=True) for n in ("Footprint", "Datasheet", "Description"))
        return (f"(symbol (lib_id {quoted(library)}) (at {mm(x)} {mm(y)} {rot}) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no) "
                f"(uuid {quoted(self.new())}) {self.field('Reference', number, x, y, hide=True)} {value} {hidden} (pin \"1\" (uuid {quoted(self.new())})) "
                f"(instances (project {quoted(self.project)} (path {quoted(path)} (reference {quoted(number)}) (unit 1)))))")

    def sheet(self, own: str, title: str, date: str, comments: list, symbols: list, items: list, tail: str = "") -> str:
        notes = "".join(f" (comment {i + 1} {quoted(c)})" for i, c in enumerate(comments) if c)
        return ("(kicad_sch\n\t(version 20260101)\n\t(generator \"eeschema\")\n\t(generator_version \"10.0\")\n"
                f"\t(uuid {quoted(own)})\n\t(paper \"A4\")\n\t(title_block (title {quoted(title)}) (date {quoted(date)}){notes})\n"
                f"\t(lib_symbols\n" + "\n".join(symbols) + "\n\t)\n\t" + "\n\t".join(items) + f"\n\t{tail}(embedded_fonts no)\n)\n")


def library_symbol(ir: dict, name: str, library: str = "power") -> str:
    """A symbol of one of KiCad's libraries, from the folder the design's own symbols came from."""
    folders = [Path(p).parent for c in ir["components"] for p in [(c.get("symbol") or {}).get("library_path")] if p]
    folders += [Path(v) for v in (os.environ.get("KICAD10_SYMBOL_DIR"), os.environ.get("KICAD_SYMBOL_DIR")) if v]
    for folder in dict.fromkeys(folders):
        path = folder / f"{library}.kicad_sym"
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            start = text.find(f'(symbol "{name}"')
            if start >= 0:
                return text[start:closing(text, start)].replace(f'(symbol "{name}"', f'(symbol "{library}:{name}"', 1)
    raise NotHere(f"KiCad's symbol library has no {library}:{name} (looked in {', '.join(str(f) for f in dict.fromkeys(folders)) or 'no folder'})")


def ground_symbol(net: str) -> str:
    return next((name for name, pattern in GROUNDS.items() if re.fullmatch(pattern, net.upper())), "GND")


class Book:
    """All sheets of the new schematic."""

    def __init__(self, design: Design, plan: Plan, lang: str) -> None:
        self.design, self.plan, self.words, self.lang = design, plan, WORDS[lang], lang
        design.kinds.update({net: "power" for net in plan.supplies or () if design.kinds[net] != "ground"})  # whatever the design file calls them
        every = "".join([plan.title, plan.text, *(v for f in plan.facts for v in f), *(b.title + b.text + b.note + "".join(b.inputs + b.outputs) for b in plan.blocks),
                         *plan.meaning.values(), *(words for _, words in plan.captions), *(c.value for c in design.parts.values())]) + (self.words["how"] if lang == "ko" else "")
        self.face = find_face(every)
        self.blank = not self.face and bool(dia.HANGUL.search(every) or dia.FOREIGN.search(every))
        self.out = Writer(design.name, self.face)
        self.root = self.out.uid(design.name, "main")
        self.pages = pages_of(design, plan, self.words)
        self.sheet_id = {p.id: self.out.uid(design.name, "sheet", p.id) for p in self.pages}
        self.file_id = {p.id: self.out.uid(design.name, "file", p.id) for p in self.pages}
        self.number_of = {p.id: i + 2 for i, p in enumerate(self.pages)}
        self.page_of = {b.id: p for p in self.pages for b in p.blocks}
        self.numbers = {"#PWR": 0, "#FLG": 0}
        self.wordless: list = []  # notes about the words that found no place on the circuit sheets
        self.power: dict = {}
        self.rails = supplies_of(design, plan)
        supplies = trace(design, plan)
        self.origin, self.way = origins(design, plan, self.rails), main_way(design, plan, supplies.feeder)
        self.sheets = {p.id: sheet_of(design, p, self.pages, self.rails, self.origin, plan.blocks, connector_sides(design, plan, p), supplies) for p in self.pages}
        self.date = str((design.ir.get("project") or {}).get("created_at") or "")[:10]
        self.ascii = plan.title if plan.title.isascii() else design.name

    def symbol(self, name: str) -> str:
        if name not in self.power:
            self.power[name] = library_symbol(self.design.ir, name)
        return self.power[name]

    def number(self, kind: str) -> str:
        self.numbers[kind] += 1
        return f"{kind}{self.numbers[kind]:03d}"

    def note_lines(self, page: Page) -> list:
        return [line for note in page.notes for line in dia.wrap(note, 150.0, dia.FACT, bool(self.face))]

    def area(self, page: Page) -> tuple:
        """``(top, wide, high)`` of the drawing on a sheet, in nodes."""
        left, right, low = SHEET
        notes = self.note_lines(page)
        return 21, right - left, low - 21 - (2 * len(notes) + 2 if notes else 0)

    def detail(self, page: Page, drawing: lay.Drawing) -> str:
        """The file of one sheet of the circuit."""
        w, design, sheet = self.out, self.design, self.sheets[page.id]
        ox, oy, path = SHEET[0], self.area(page)[0], f"/{self.root}/{self.sheet_id[page.id]}"
        items, used, notes = [], {}, self.note_lines(page)
        items.append(w.text(page.title, SHEET[0], 12, HEAD, "title", bold=True))
        if page.text:
            items.append(w.text("\n".join(dia.wrap(page.text, ACROSS, LINE, bool(self.face))[:2]), SHEET[0], 16, LINE, "text"))
        for i, line in enumerate(notes):
            items.append(w.text(line, SHEET[0], SHEET[2] - 2 * (len(notes) - i), dia.FACT, "text"))
        drawn = drawing.moved(ox, oy)
        shape = drawn.shape
        items += [w.wire(*line) for _, *line in drawn.wires]
        items += [f"(junction (at {mm(x)} {mm(y)}) (diameter 0) (color 0 0 0 0) (uuid {quoted(w.new())}))" for x, y in drawn.dots]
        items += [f"(no_connect (at {mm(x)} {mm(y)}) (uuid {quoted(w.new())}))" for x, y in shape.opens]
        texts = {(t.owner, t.what): t for t in shape.texts}
        for ref, x, y, rot, mirror in shape.parts:
            part, fields = design.parts[ref], []
            symbol, own = (DUAL, ref[:-1]) if part.unit else (part.symbol, ref)
            used[symbol] = design.symbols[symbol]
            for name, value in [("Reference", own), *part.fields]:
                t = texts.get((ref, name))
                if t is None:
                    fields.append(w.field(name, value, x, y, hide=True))
                    continue
                # KiCad turns a field with its symbol: angle and justification are given in the symbol's own frame
                angle, justify = 90 if rot in (90, 270) else 0, t.justify
                if justify and lay.turned(*((0, 1) if angle else (1, 0)), rot, mirror)[0] < 0:
                    justify = {"left": "right", "right": "left"}[justify]
                fields.append(w.field(name, value, t.x, t.y, angle, justify))
            pins = " ".join(f"(pin {quoted(p.number)} (uuid {quoted(w.uid(design.name, ref, p.number))}))" for p in design.shapes[part.symbol].pins)
            items.append(f"(symbol (lib_id {quoted(symbol)}) (at {mm(x)} {mm(y)} {rot}){f' (mirror {mirror})' if mirror else ''} (unit {part.unit or 1}) {part.flags} "
                         f"(uuid {quoted(part.uuid)}) {' '.join(fields)} {pins} (instances (project {quoted(design.name)} "
                         f"(path {quoted(path)} (reference {quoted(own)}) (unit {part.unit or 1})))))")
        items += [w.text(t.text, t.x, t.y + 0.25, lay.SIZE, "text", t.justify) for t in shape.texts if t.what == "Words"]
        for net, role, x, y, way in shape.rails:
            name = ground_symbol(net) if role == "ground" else "VCC"
            used[f"power:{name}"] = self.symbol(name)
            native = (0, -1) if role == "ground" else (0, 1)  # where the drawing of the library's symbol points, y up
            rot = next(r for r in (0, 90, 180, 270) if tuple(round(v) for v in lay.turned(*native, r, "")) == way)
            box = lay.rail_boxes(net, x, y, way, lay.is_named(net, role, way))[1]
            items.append(w.power(f"power:{name}", net, x, y, rot, path, self.number("#PWR"), ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2) if box else None))
        for net, x, y in shape.flags:
            used["power:PWR_FLAG"] = self.symbol("PWR_FLAG")
            items.append(w.power("power:PWR_FLAG", "PWR_FLAG", x, y, 0, path, self.number("#FLG"), (x, y + (lay.FLAG_NAME[1] + lay.FLAG_NAME[3]) / 2)))
        for net, role, x, y, way in shape.labels:
            angle, justify = {lay.RIGHT: (0, "left"), lay.LEFT: (180, "right"), lay.UP: (90, "left"), lay.DOWN: (270, "right")}[way]
            if role in ("tag", "name"):
                items.append(f"(label {quoted(net)} (at {mm(x)} {mm(y)} {angle}) {w.effects(lay.SIZE, justify + ' bottom')} (uuid {quoted(w.new())}))")
            else:
                form = {"in": "input", "out": "output", "both": "bidirectional"}.get(sheet.ways.get(net, ""), "passive")
                behind = lay.frame_length(net) + BEHIND[form]
                pages = sheet.leads[net] if net in self.rails else "${INTERSHEET_REFS}"  # KiCad knows the sheets of labels, not those of symbols
                items.append(f"(global_label {quoted(net)} (shape {form}) (at {mm(x)} {mm(y)} {angle}) {w.effects(lay.SIZE, justify)} (uuid {quoted(w.new())}) "
                             f"{w.field('Intersheetrefs', pages, x + way[0] * behind, y + way[1] * behind, angle % 180, justify, hide=True)})")
        if drawing.foot:
            items.append(w.text(self.words["flags"], ox + drawing.foot[0], oy + drawing.foot[1], 1.3, "text"))
        items += [w.text("\n".join(lines), ox + x, oy + y, size, "title", bold=size > LINE) for lines, size, x, y in self.captions(page, drawing)]
        return w.sheet(self.file_id[page.id], f"{self.ascii} - {page.id}", self.date, [], [used[k] for k in sorted(used)], items)

    def captions(self, page: Page, drawing: lay.Drawing) -> list:
        """``[(lines, height, x, y)]``: what groups of parts on a sheet do, in the words of the blocks file, and the titles of the blocks
        that share it."""
        shared, outline = [b for b in self.plan.blocks if b.title and set(b.parts) <= set(page.parts)], bool(self.face)
        told = [(refs, words, LINE) for refs, words in self.plan.captions if set(refs) <= set(page.parts)]
        told += [(b.parts, b.title, STAGE) for b in shared if len(shared) > 1]
        forms = [[forms_of(text, size, outline) for text in ((words,) if size > LINE else (words, words if refs[0] in named_in(words) else f"{words} ({' '.join(refs)})"))]
                 for refs, words, size in told]

        def sizes(some: list, size: float) -> list:
            wider = 1.1 if size > LINE else 1.06  # bold letters, and those of the widest font
            return [(wider * max(dia.width_of(line, size, outline) for line in lines) / lay.CELL, dia.line_of(size) * len(lines)) for lines in some]

        wanted = [(refs, sizes(plain, size), sizes(named[0], size) if named else [], size > LINE) for (refs, _, size), (plain, *named) in zip(told, forms)]
        _, wide, high = self.area(page)
        places = lay.beside(self.sheets[page.id], drawing, wanted, wide, high, CORNER)
        self.wordless += [f"{page.id}: no room for the words {words!r}" for (_, words, _), there in zip(told, places) if there is None]
        return [(some[there[3]][there[0]], size, *there[1:3]) for some, (*_, size), there in zip(forms, told, places) if there]

    def bundles(self) -> list:
        """What goes from block to block: signals and supplies apart, and what is known to go one way apart from the rest."""
        groups: dict = {}
        order = [b.id for b in self.plan.blocks]
        for net, flow in self.origin.items():
            on = [b.id for b in self.plan.blocks if any(ref in b.parts for ref, _ in self.design.nets[net])]
            if len(on) < 2 or self.rails.get(net) == "ground" or re.match(r"NC(\d|_|$)", net):  # NC: a pin that is not connected
                continue
            kind, (first, *more) = "supply" if net in self.rails or self.design.kinds[net] == "power" else "signal", flow.sources
            targets = tuple(b for b in on if b not in flow.sources)
            if flow.both and kind == "supply":  # such as a charger and the battery, which feeds the rest
                ways = [(one, tuple(more[-1:]), True, one in flow.users, ()) for one in (first, *more[:-1])] + [(more[-1], targets, True, False, (first, *more[:-1]))]
            elif flow.both:
                ways = [(first, tuple(more), True, True, ()), (first, targets, True, False, tuple(more))]
            elif more and not targets and kind == "supply":  # two that feed each other's parts
                ways = [(first, tuple(more), True, True, ())]
            elif not flow.known and len(targets) == 1:  # no direction: one line for the pair, whichever block comes first
                one, two = sorted((first, *targets), key=order.index)
                ways = [(one, (two,), False, False, ())]
            else:
                ways = [(source, targets, flow.known, False, ()) for source in flow.sources]
            for source, to, *rest in ways:
                taps = tuple(b.id for b in self.plan.blocks if kind == "supply" and b.id in to and b.id not in flow.sources and senses(self.design, net, b.parts))
                for style, some in ((kind, tuple(b for b in to if b not in taps)), ("signal", taps)):
                    if some:
                        groups.setdefault((style, source, some, *rest), []).append(net)

        def said(kind: str, nets: list) -> dict:
            words = {net: of_net(self.plan.meaning, net) or (self.words["senses"] if kind == "signal" and net in self.rails else "") for net in nets}
            return {net: text for net, text in words.items() if text}

        return [dia.Bundle(kind, source, list(targets), nets, known, any(net in self.way for net in nets), both, list(more), said(kind, nets))
                for (kind, source, targets, known, both, more), nets in groups.items()]

    def told(self) -> list:
        """The red lines of the main sheet in words."""
        return [f"supply {', '.join(b.names)}: {b.source} {'<->' if b.both else '->' if b.sure else '--'} {', '.join(b.targets)}" for b in self.bundles() if b.kind == "supply"]

    def supplying(self) -> tuple:
        """The entries of ``in`` and ``out`` that are a supply: their connectors carry nothing else, or a load hangs on them that is
        switched on its way to ground, or they name no connector but a voltage, such as the 5 V of a module's own USB connector."""
        def is_supply(text: str, out: bool) -> bool:
            refs = [ref for ref in named_in(text) if ref in self.design.parts]
            if not refs:
                return re.search(r"\d\s?V\b", text) is not None and SIGNAL.search(text) is None
            kinds = carries(self.design, refs)
            if not out and all(self.design.acts[ref] in ("S", "SW", "JP", "RV", "K") for ref in refs):  # a switch on the board
                return False
            return kinds - {"ground"} == {"power"} or out and "power" in kinds and "ground" not in kinds

        return tuple(dict.fromkeys(text for b in self.plan.blocks for texts in (b.inputs, b.outputs) for text in texts if is_supply(text, texts is b.outputs)))

    def brought(self) -> dict:
        """``{block: [text]}``: the supplies that a plug among its inputs brings beside signals, such as the 5 V of USB or of the board this
        one is plugged on. They get an arrow of their own, as that of the plug is one for signals, but not where nobody knows who brings them."""
        design, found, supplies, power = self.design, {}, trace(self.design, self.plan), self.supplying()
        into, sure = plugs(design, self.plan)[0], suppliers(design, self.plan)[0]
        sure = {ref for ref in sure if ref in into or "USB" not in design.parts[ref].symbol}  # a battery, or USB but for one whose data go both ways
        for b in self.plan.blocks:
            comes = {ref for text in b.inputs for ref in named_in(text)}
            own = any(text in power and not named_in(text) for text in b.inputs)  # "USB 5 V": a board with a USB port of its own is not fed by a plug in "out"
            for text in b.inputs + [text for text in b.outputs if text not in b.inputs]:
                refs = [ref for ref in named_in(text) if ref in design.parts and design.is_connector(ref) and (text in b.inputs or ref not in comes)]
                nets = {}
                if text in power or text not in b.inputs and own:
                    continue
                for net, (part, before) in supplies.feeder.items():
                    here, flow = [ref for ref in refs if any(one == ref for one, _ in design.nets[net])], self.origin.get(net) or Flow([b.id])
                    if text not in b.inputs or of_net(self.plan.origin, net) is None and not any(ref in sure for ref in here):
                        here = here if flow.known and part in refs and before is None and not supplies.others.get(net) else []  # else it brings the supply whatever else does
                    if here and (b.id in flow.sources or of_net(self.plan.origin, net) is None):
                        nets.setdefault(", ".join(here), []).append(net)
                found.setdefault(b.id, []).extend(f"{dia.short_names(some)} ({at})" for at, some in nets.items())
        return found

    def doubts(self) -> list:
        """What the sheets cannot show because the blocks file does not say it, or because KiCad does not allow it."""
        said = [f"supplies: {net} has an output pin on it, which KiCad's rule check allows no supply symbol beside; it is drawn as a signal"
                for net in self.plan.supplies or () if self.design.nets[net] and self.design.kinds[net] != "ground" and driven(self.design, net)]
        if self.blank:
            said.append("this computer has no font for the Korean or other letters of the titles, so these texts stay blank: "
                        "install one (Noto Sans CJK KR) or give its name in EDA_DRAWING_FONT")
        for net, (plug, by, to) in trace(self.design, self.plan).raw.items():
            said.append(f"design file: {net} comes in at {plug} and goes on over {by} to {to}, so it is a supply too; with its kind power instead of signal it is drawn as one")
        if len(self.plan.blocks) < 2:
            return said
        lost = [net for net, flow in self.origin.items() if not flow.known]
        told = {ref for b in self.plan.blocks for text in b.inputs + b.outputs for ref in named_in(text)}
        used = {ref for net, pins in self.design.nets.items() if self.design.kinds[net] != "ground" and any(not self.design.is_connector(r) for r, _ in pins) for ref, _ in pins}
        loose = [ref for ref in sorted(used - told, key=lay.natural) if self.design.is_connector(ref)]
        return said + ([f"main sheet: the connections do not tell where these come from, so a line has no arrow head, or a box may name the wrong source "
                 f"(name the block in \"from\", two blocks when both send): {', '.join(lost)}"] if lost else []) + (
                [f"main sheet: no block names these connectors in \"in\" or \"out\", so what is plugged in there is not shown: {', '.join(loose)}"] if loose else [])

    def box(self, name: str, x: float, y: float, wide: float, high: float, filled: bool, graphic: bool = False) -> str:
        """The symbol of a sheet, or a plain rectangle for a block that shares its sheet with others."""
        w, edge = self.out, " ".join(map(str, INK["edge"]))
        stroke = f"(stroke (width {0.3 if filled else 0.2}) (type {'solid' if filled else 'dash'}) (color {edge} 1))"
        blue = " ".join(map(str, INK["box"]))
        if graphic:
            return (f"(rectangle (start {mm(x)} {mm(y)}) (end {mm(x + wide)} {mm(y + high)}) {stroke} (fill (type color) (color {blue} 1)) (uuid {quoted(w.new())}))")
        fill = f"(fill (color {blue} 1))" if filled else "(fill (color 0 0 0 0))"
        return (f"(sheet (at {mm(x)} {mm(y)}) (size {mm(wide)} {mm(high)}) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no) {stroke} {fill} "
                f"(uuid {quoted(self.sheet_id[name])}) {w.field('Sheetname', name, x, y - 0.5, hide=True)} "
                f"{w.field('Sheetfile', name + '.kicad_sch', x, y + high + 0.5, hide=True)} "
                f"(instances (project {quoted(self.design.name)} (path {quoted('/' + self.root)} (page {quoted(self.number_of[name])})))))")

    def main(self) -> tuple:
        """The file of the main sheet, and what is not good about it."""
        w, plan, words, outline = self.out, self.plan, self.words, bool(self.face)
        left, right, low = SHEET
        items = [w.text(plan.title, left, 12, TITLE, "title", bold=True)]
        top = 20
        if plan.text:
            lines = dia.wrap(plan.text, ACROSS, TEXT, outline)[:2]
            items.append(w.text("\n".join(lines), left, 17, TEXT, "text"))
            top = 19 + 2 * len(lines)
        grounds = [net for net, role in self.rails.items() if role == "ground"]
        whole = len(self.pages) == 1 < len(plan.blocks)  # one sheet holds the whole circuit: it is the frame around the blocks
        notes = [words["one"]] if len(self.pages) == 1 else [words["how"]] + ([words["ground"].format(names=", ".join(grounds))] if grounds else [])
        rows = [(name, dia.wrap(value, 104.0, dia.FACT, outline)) for name, value in plan.facts]
        table = math.fsum(len(lines) * 2 + 0.4 for _, lines in rows) + (2 if rows else 0)

        def noted(kinds: set) -> list:
            """The lines below, which explain the kinds of arrows that are there."""
            ink = ", ".join(words[kind] for kind in ("supply", "signal") if kind in kinds)
            return [line for note in notes for line in dia.wrap(note.replace("{ink}", ("(" if self.lang == "ko" else " (") + ink + ")" if ink else ""), 155.0, 1.3, outline)]

        floor = low - 1.7 * len(noted({"supply", "signal"})) - 0.6
        low = min(int(floor - table - 1), 128)
        extra = self.brought()
        blocks = [replace(b, inputs=b.inputs + extra.get(b.id, [])) for b in plan.blocks]
        power = (*self.supplying(), *(text for some in extra.values() for text in some))
        diagram = dia.draw(blocks, self.bundles(), (left, top, right, low), outline, words, FRAME if whole else 0, equals(self.design, plan), power)
        for i, line in enumerate(noted({kind for kind, _ in diagram.lines})):
            items.append(w.text(line, left, floor + 1.7 * i, 1.3, "text"))
        if rows:
            y = floor - table
            column = max(dia.width_of(name, dia.FACT, outline) for name, _ in rows) / lay.CELL + 3
            items.append(w.line([(left, y - 0.9), (left + 122, y - 0.9)], 0.15, "edge"))
            for name, lines in rows:
                items.append(w.text(name, left, y + 0.3, dia.FACT, "title", bold=True))
                for line in lines:
                    items.append(w.text(line, left + column, y + 0.3, dia.FACT, "text"))
                    y += 2
                y += 0.4
        title, body, name = diagram.sizes
        if whole:
            x0, y0 = min(b.x for b in diagram.boxes) - FRAME, min(b.y for b in diagram.boxes) - FRAME - 1
            x1, y1 = max(b.x + b.w for b in diagram.boxes) + FRAME, max(b.y + b.h for b in diagram.boxes) + FRAME
            items.append(self.box(self.pages[0].id, x0, y0, x1 - x0, y1 - y0, False))
            items.append(w.text(f"{words['circuit']}: {words['page'].format(n=2)}", x0 + 0.8, y0 + 0.9, 1.4, "text"))
        for box in diagram.boxes:
            home = self.page_of[box.id]
            items.append(self.box(home.id, box.x, box.y, box.w, box.h, True, graphic=whole or home.blocks[0].id != box.id))
            y = box.y + 1.4
            for line in box.title:
                items.append(w.text(line, box.x + 1.6, y, title, "title", bold=True))
                y += dia.line_of(title)
            for line in box.text:
                items.append(w.text(line, box.x + 1.6, y + 0.3, body, "text"))
                y += dia.line_of(body)
            y = box.y + box.h - 0.9 - dia.line_of(body) * len(box.foot)
            for line, kind in box.foot:
                items.append(w.text(line, box.x + 1.6, y, body, kind))
                y += dia.line_of(body)
            if not whole:  # in the upper corner, or in the lower one when a long title reaches into it
                page = words["page"].format(n=self.number_of[home.id])
                wide = [dia.width_of(line, size, outline) for line, size in ((box.title[0], title), (box.foot[-1][0] if box.foot else "", body))]
                below = wide[0] > max(wide[1], (box.w - 3.5) * lay.CELL - dia.width_of(page, 1.2, outline))
                items.append(w.text(page, box.x + box.w - 0.9, box.y + (box.h - 0.9 if below else 0.9), 1.2, "text", "right bottom" if below else "right top"))
        for kind, points in diagram.lines:
            items.append(w.line(points, 0.7 if kind == "supply" else 0.4, kind))
        for kind, x, y, way in diagram.heads:
            items.append(w.head(x, y, way, kind))
        for kind, x, y in diagram.dots:
            items.append(w.dot(x, y, 0.8 if kind == "supply" else 0.6, kind))
        for kind, x, y, justify, lines in diagram.texts:
            items += [w.text(line, x, y + dia.line_of(name) * i, name, kind, f"{justify} top".strip()) for i, line in enumerate(lines)]
        tail = "(sheet_instances (path \"/\" (page \"1\")))\n\t"
        doubts = [f"main sheet: {count} {what}" for count, what in ((diagram.unplaced, "name(s) found no free place"), (diagram.lost, "arrow(s) found no way")) if count]
        doubts += [f"main sheet: the blocks are {diagram.over * lay.CELL:.0f} mm too high for an A4 sheet: fewer blocks or shorter names"] if diagram.over else []
        return w.sheet(self.root, self.ascii, self.date, [], [], items, tail), doubts


# ------------------------------------------------------------------------------------------------ the board that belongs to it, and the checks

def net_groups(cli: str, schematic: Path, folder: Path) -> tuple:
    """``({net: pins}, {ref: {field: text}})`` as KiCad's own netlist of a schematic states them."""
    target = folder / f"{schematic.stem}.net"
    code, said = deliver.run([cli, "sch", "export", "netlist", "-o", str(target), str(schematic)])
    if not target.is_file():
        raise NotHere(f"kicad-cli wrote no netlist of {schematic.name} (exit {code}): {deliver.one_line(said, 300)}")
    tree = parse(target.read_text(encoding="utf-8"))
    nets = {word(net, "name"): frozenset((word(n, "ref"), word(n, "pin")) for n in kids(net, "node")) for net in kids(kid(tree, "nets"), "net")}
    parts = {}
    for c in kids(kid(tree, "components"), "comp"):
        fields = {word(f, "name"): (str(f[2]) if len(f) > 2 else "") for f in kids(kid(c, "fields") or [], "field")}
        parts[word(c, "ref")] = {**fields, "Value": word(c, "value"), "Footprint": word(c, "footprint")}
    target.unlink()
    return nets, parts


def board_for(design: Design, book: Book, names: dict, text: str) -> str:
    """The project's board with the names the new schematic gives its nets and the place of every part in the new sheets. Nothing
    else is touched, so tracks, pads and outline are those that were checked."""
    def net(m: re.Match) -> str:
        old = parse(f"(x {m[3]})")[1]
        return f"({m[1]}{m[2] or ''}{quoted(names.get(old, old))})"

    text = re.sub(r'\((net |net_name )(\d+ )?("(?:[^"\\]|\\.)*")\)', net, text)
    page_of = {design.parts[ref].uuid: p.id for p in book.pages for ref in p.parts}
    out, i = [], 0
    while True:
        start = text.find("(footprint ", i)
        if start < 0:
            return "".join(out) + text[i:]
        end = closing(text, start)
        piece = text[start:end]
        m = re.search(r'\(path "/([^"/]+)"\)', piece)
        page = page_of.get(m[1]) if m else None
        if page:
            piece = piece.replace(m[0], f'(path "/{book.sheet_id[page]}/{m[1]}")', 1)
            piece = re.sub(r'\(sheetname "[^"]*"\)', lambda _: f"(sheetname {quoted('/' + page + '/')})", piece, count=1)
            piece = re.sub(r'\(sheetfile "[^"]*"\)', lambda _: f"(sheetfile {quoted(page + '.kicad_sch')})", piece, count=1)
        out.append(text[i:start] + piece)
        i = end


def violations(cli: str, kind: str, path: Path, target: Path) -> list:
    """What KiCad's rule check of a schematic (``sch``) or of a board and its schematic (``pcb``) finds, warnings included; ``target``: a
    file for its report."""
    check = ["erc"] if kind == "sch" else ["drc", "--schematic-parity"]
    code, said = deliver.run([cli, kind, *check, "--severity-all", "--format", "json", "-o", str(target), str(path)], 900.0)
    if not target.is_file():
        raise NotHere(f"kicad-cli checked nothing in {path.name} (exit {code}): {deliver.one_line(said, 300)}")
    data = json.loads(target.read_text(encoding="utf-8"))
    target.unlink()
    found = [v for sheet in data.get("sheets", []) for v in sheet.get("violations", [])]
    for key in ("violations", "unconnected_items", "schematic_parity"):
        found += data.get(key, [])
    return [f"{v['type']}: {v['description']}" + "".join(f"; {i['description']}" for i in v.get("items", [])[:2]) for v in found]


def added(before: list, after: list) -> list:
    """The violations of kinds that there are more of than before. A computer without KiCad's library tables has one for every symbol:
    that is no matter of the drawing."""
    def kind(violation: str) -> str:
        return violation.split(":")[0]

    count = Counter(map(kind, after)) - Counter(map(kind, before))
    return [v for v in after if kind(v) in count and not (kind(v) == "lib_symbol_issues" and kind(v) in map(kind, before))]


def end_with_parent() -> None:
    """For a process that helps with the sheets: it ends when this program is gone. After one that was killed it would sleep for good."""
    def watch() -> None:
        multiprocessing.parent_process().join()
        os._exit(1)

    threading.Thread(target=watch, daemon=True).start()


def draw_all(jobs: list) -> list:
    """The sheets, on several cores where that is possible."""
    if (os.cpu_count() or 1) > 1:
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"  # for processes that start anew, as on Windows
        try:
            with ProcessPoolExecutor(min(os.cpu_count() or 1, 8), initializer=end_with_parent) as pool:
                return lay.draw_sheets(jobs, pool.map)
        except (OSError, RuntimeError, ImportError):  # no processes here: one after the other
            pass
    return lay.draw_sheets(jobs)


def drawn(design: Design, plan: Plan, lang: str) -> tuple:
    """The sheets and their drawings. Blocks that share a sheet by the script's own choice and do not fit on it together get one each; where
    a sheet is still too full, its bypass capacitors stand in one row, which takes less room than a place for each at its chip."""
    book = Book(design, plan, lang)
    jobs, own = [(book.sheets[page.id], *book.area(page)[1:], CORNER) for page in book.pages], not plan.pages and len(book.pages) < len(plan.blocks)
    try:
        drawings = draw_all(jobs)
    except ValueError:
        if not own:
            raise
        drawings = []
    full = [i for i, (drawing, (_, wide, high, _)) in enumerate(zip(drawings, jobs)) if drawing.size[0] > wide or drawing.size[1] > high]
    if own and (full or not drawings):
        return drawn(design, replace(plan, pages="each"), lang)
    full = [i for i in full if jobs[i][0].serves]
    if full:
        for i in full:
            jobs[i][0].serves = {}
        for i, drawing in zip(full, draw_all([jobs[i] for i in full])):
            drawings[i] = drawing
    return book, drawings


class NotHere(Exception):
    """Something this computer lacks."""


def write(files: list, path: Path, text: str) -> Path:
    path.write_bytes(text.encode("utf-8"))  # the same line ends everywhere
    files.append(path)
    return path


def write_sheets(design: Design, book: Book, drawings: list, folder: Path, files: list) -> tuple:
    """All sheets and the project file in ``folder``, added to ``files``: ``(problems, notes)``."""
    problems, notes = [], []
    for page, drawing in zip(book.pages, drawings):
        _, wide, high = book.area(page)
        if drawing.size[0] > wide or drawing.size[1] > high:
            problems.append(f"{page.id}: {len(page.parts)} parts do not fit on an A4 sheet; divide the block")
        refs = [ref for ref, *_ in drawing.shape.parts]
        problems += [f"{page.id}: {ref} is drawn {refs.count(ref)} times" for ref in page.parts if refs.count(ref) > 1]  # KiCad's netlist takes them for one
        if drawing.clashes:
            notes.append(f"{page.id}: {drawing.clashes} text(s) touch something")
        write(files, folder / f"{page.id}.kicad_sch", book.detail(page, drawing))
    text, doubts = book.main()
    write(files, folder / f"{design.name}.kicad_sch", text)
    notes += book.wordless + doubts + book.doubts()
    settings = design.source.with_suffix(".kicad_pro")
    project = json.loads(settings.read_text(encoding="utf-8")) if settings.is_file() else {}
    project.setdefault("schematic", {}).setdefault("drawing", {}).update(
        intersheets_ref_show=True, intersheets_ref_own_page=False, intersheets_ref_short=False, intersheets_ref_prefix="(", intersheets_ref_suffix=")")
    deliver.show_wires(project)
    project["meta"] = {"filename": f"{design.name}.kicad_pro", "version": 3}
    project["sheets"] = [[book.root, "Root"]] + [[book.sheet_id[p.id], p.id] for p in book.pages]
    write(files, folder / f"{design.name}.kicad_pro", json.dumps(project, indent=2) + "\n")
    return problems, notes


def check(cli: str, design: Design, book: Book, folder: Path, files: list) -> tuple:
    """The sheets in ``folder`` against the checked schematic, by KiCad itself: ``(problems, {rule check: how much it finds})``. On the way
    the board that belongs to them and the PDF are written and added to ``files``."""
    problems, counts, main, pdf = [], {}, folder / f"{design.name}.kicad_sch", folder / f"{design.name}_schematic.pdf"
    settings, board = design.source.with_suffix(".kicad_pro"), design.source.with_suffix(".kicad_pcb")
    scratch = folder / "check"
    scratch.mkdir()
    for path in (design.source, settings, board):  # copies, because KiCad writes files of its own beside what it reads
        if path.is_file():
            shutil.copyfile(path, scratch / path.name)
    old, old_parts = net_groups(cli, scratch / design.source.name, scratch)
    new, new_parts = net_groups(cli, main, scratch)
    if set(old.values()) != set(new.values()):
        lost = [f"{name} ({', '.join(f'{r}.{p}' for r, p in sorted(pins))})" for name, pins in old.items() if pins not in set(new.values())]
        problems.append(f"the connections differ from the checked schematic: {'; '.join(lost[:6])}")
    for ref in sorted(old_parts.keys() | new_parts.keys(), key=lay.natural):
        was, now = old_parts.get(ref), new_parts.get(ref)
        if was is None or now is None:
            problems.append(f"{ref} is {'missing' if now is None else 'not in the checked schematic'}")
        elif was != now:
            what = ", ".join(f"{k} {was.get(k, '')!r} became {now.get(k, '')!r}" for k in sorted(was.keys() | now.keys()) if was.get(k) != now.get(k))
            problems.append(f"{ref} is not the part of the checked schematic: {what}")
    jobs = [("ERC", "sch", scratch / design.source.name), ("ERC", "sch", main)]
    if board.is_file() and not problems:
        by_pins = {pins: name for name, pins in new.items()}
        names = {name: by_pins[pins] for name, pins in old.items()}
        copy = write(files, folder / f"{design.name}.kicad_pcb", board_for(design, book, names, board.read_text(encoding="utf-8")))
        jobs += [("DRC", "pcb", scratch / board.name), ("DRC", "pcb", copy)]
    with ThreadPoolExecutor(len(jobs) + 1) as pool:  # each is a program of its own, and KiCad starts slowly
        printed = pool.submit(deliver.run, [cli, "sch", "export", "pdf", "--no-background-color", "-o", str(pdf), str(main)])
        found = list(pool.map(lambda job: violations(cli, *job[1:], scratch / f"{job[1]}{jobs.index(job)}"), jobs))
    for (name, _, _), before, after in zip(jobs[::2], found[::2], found[1::2]):
        counts[name] = len(after)
        problems += [f"{name} {v}" for v in added(before, after)][:8]
    code, said = printed.result()
    if not pdf.is_file():
        problems.append(f"kicad-cli wrote no PDF (exit {code}): {deliver.one_line(said, 300)}")
    else:
        files.append(pdf)
        if pdf.stat().st_size > HEAVY:
            lighter_pdf(pictures(cli, main, [p.id for p in book.pages], scratch), pdf)
    return problems, counts


def make(folder: Path, out: Path, blocks: Path | None = None, lang: str = "", called: str = "") -> dict:
    """Draws the project in ``folder`` again in ``out`` and checks the result; one that a check finds wrong goes into ``out``_rejected.
    ``blocks``: see `choose`; ``lang``: of the script's own words, else that of the blocks file; ``called``: see `read_design`. Returned are
    the ``files``, the ``main`` one, the ``pdf``, the ``sheets`` as (name, what it shows), the ``problems`` the checks found, what the rule
    checks ``found``, ``notes``, and where an edited earlier drawing is ``kept``."""
    cli = deliver.find_kicad_cli()
    if cli is None or shutil.which(cli) is None:
        raise NotHere("kicad-cli was not found (set KICAD_CLI)" if cli is None else f"there is no program {cli} (KICAD_CLI)")
    design = read_design(folder, called)
    blocks, said = choose(design, blocks, out)
    plan = read_plan(blocks, design) if blocks else own_plan(design)
    for path in earlier(out):  # a folder of somebody else's is refused before the work, and so is a file that another program holds open
        with path.open("r+b"):
            pass
    lang = lang or ("ko" if dia.HANGUL.search(plan.title + plan.text + "".join(b.title + b.text for b in plan.blocks)) else "en")
    (book, drawings), files = drawn(design, plan, lang), []
    out.parent.mkdir(parents=True, exist_ok=True)
    fresh = Path(tempfile.mkdtemp(prefix=".drawing_", dir=str(out.parent)))  # the earlier drawing stays until this one is complete
    try:
        problems, notes = write_sheets(design, book, drawings, fresh, files)
        more, found = check(cli, design, book, fresh, files)
        problems += more
        write(files, fresh / BLOCKS, plan_text(book.plan, {p.name: deliver.file_sha256(p) for p in files}))
        wrong = out.with_name(f"{out.name}_rejected")
        if problems:
            out = wrong
        else:
            forget(wrong, fresh / "wrong")
        files, kept = put(files, out, blocks)
    finally:
        shutil.rmtree(fresh, ignore_errors=True)
    sheets = [(design.name, book.words["overview"]), *((p.id, p.title if len(book.pages) > 1 else book.words["whole"]) for p in book.pages)]
    return {"files": files, "main": out / f"{design.name}.kicad_sch", "pdf": out / f"{design.name}_schematic.pdf", "sheets": sheets,
            "problems": problems, "found": found, "notes": said + notes, "kept": kept, "supplies": book.told()}


HEAVY = 2_000_000  # bytes: KiCad puts all letters of an outline font into its PDF, with Korean text 10 MB and more


def lighter_pdf(sheets: list, pdf: Path) -> None:
    """The same sheets printed by the browser in place of KiCad's PDF, where that makes the file smaller."""
    page, small = sheets[0].with_name("sheets.html"), sheets[0].with_name("sheets.pdf")
    page.write_text("<!doctype html><meta charset='utf-8'><style>@page { size: A4 landscape; margin: 0 } body { margin: 0 } svg { display: block; width: 297mm; height: 209.8mm; "
                    "break-after: page }</style>" + "".join(deliver.fill_width(deliver.inline_svg(p) or "") for p in sheets), encoding="utf-8")
    if deliver.print_pdf(page, small, deliver.find_browser()) is None and small.stat().st_size < pdf.stat().st_size:
        shutil.copyfile(small, pdf)


def pictures(cli: str, main: Path, names: list, folder: Path) -> list:
    """An SVG of the main sheet and of each of the sheets ``names``, written by KiCad into ``folder``."""
    code, said = deliver.run([cli, "sch", "export", "svg", "--no-background-color", "-o", str(folder), str(main)])
    main.with_suffix(".kicad_prl").unlink(missing_ok=True)
    paths = [folder / f"{main.stem}.svg", *(folder / f"{main.stem}-{name}.svg" for name in names)]
    lost = [p.name for p in paths if not p.is_file()]
    if lost:
        raise NotHere(f"kicad-cli drew no {', '.join(lost)} (exit {code}): {deliver.one_line(said, 200)}")
    return paths


def png(svg: Path, target: Path, browser: str) -> str:
    """A picture of a whole sheet, 8 pixels per mm, by the browser that prints deliver.py's reports; why there is none, or an empty text."""
    page = svg.with_suffix(".html")
    page.write_text(f'<body style="margin:0;background:#fff"><div style="width:1188px">{deliver.fill_width(deliver.inline_svg(svg) or "")}</div>', encoding="utf-8")
    target.unlink(missing_ok=True)
    code, said = deliver.run([browser, *deliver.PRINT_FLAGS, f"--user-data-dir={svg.with_suffix('.browser')}", "--hide-scrollbars", "--force-device-scale-factor=2",
                              "--window-size=1188,840", f"--screenshot={target.resolve()}", page.resolve().as_uri()], 180.0)
    page.unlink()
    return "" if target.is_file() else f"the browser wrote none (exit {code}): {deliver.one_line(said, 200)}"


def previews(made: dict, folder: Path) -> tuple:
    """``(pictures, notes)``: a PNG of every sheet in ``folder``, numbered in their order."""
    browser = deliver.find_browser()
    if browser is None:
        return [], [f"no pictures of the sheets: {deliver.TEXT['en']['no_browser']}"]
    done, notes, scratch = [], [], Path(tempfile.mkdtemp(prefix="sheets_"))
    try:
        names = [name for name, _ in made["sheets"]]
        sheets = pictures(deliver.find_kicad_cli() or "", made["main"], names[1:], scratch)
        targets = [folder / f"sheet{i:02d}_{name}.png" for i, name in enumerate(names, 1)]
        with ThreadPoolExecutor(3) as pool:
            for target, why in zip(targets, pool.map(lambda job: png(*job, browser), zip(sheets, targets))):
                if why:
                    notes.append(f"no picture {target.name}: {why}")
                else:
                    done.append(target)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return done, notes


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # a character the console's code page lacks is printed escaped, not a stop
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="backslashreplace", line_buffering=True)
            except (ValueError, OSError):
                pass
    parser = argparse.ArgumentParser(description="An ai-eda project's schematic drawn again on A4 sheets: a block diagram, then textbook-style circuits",
                                     epilog="Exit codes: 0 drawn and checked, 1 a check found a PROBLEM, 2 usage error or a mistake in the blocks file, 3 not possible here.")
    parser.add_argument("project", help="the project folder or its ir.json")
    parser.add_argument("--blocks", metavar="FILE.json", help="how the circuit is divided and what the blocks are called")
    parser.add_argument("--out", metavar="DIR", help="folder for the new files (default: PROJECT/deliverables/schematic)")
    parser.add_argument("--lang", choices=sorted(WORDS), default="", help="language of the words the script adds (default: that of the blocks file)")
    parser.add_argument("--png", action="store_true", help="also a picture of every sheet")
    args = parser.parse_args(argv)
    given = Path(args.project).resolve()
    folder = given.parent if given.is_file() else given
    out = Path(args.out).resolve() if args.out else folder / deliver.OUT_DIR / "schematic"
    if out == folder:
        parser.error("--out is the project's own folder: its files would be overwritten")
    try:
        made = make(folder, out, Path(args.blocks) if args.blocks else None, args.lang)
        shots, notes = previews(made, made["main"].parent) if args.png else ([], [])
        changed = deliver.changed_since_checks(folder, deliver.load_json(folder / "ir.json"), deliver.load_json(folder / "pipeline.json"), deliver.TEXT["en"])
    except NotHere as e:
        print(f"not drawn: {e}", file=sys.stderr)
        return 3
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as e:
        print(f"not drawn: {deliver.os_error_message(e) if isinstance(e, OSError) else e if isinstance(e, ValueError) else f'{type(e).__name__}: {e}'}", file=sys.stderr)
        return 2
    if made["kept"]:
        notes.append(f"the earlier drawing was edited since it was made; it is kept in {made['kept']}")
    for i, (name, title) in enumerate(made["sheets"], 1):
        print(f"sheet {i}: {title} ({name}.kicad_sch)")
    for path in [p for p in made["files"] if p.suffix in (".kicad_pro", ".pdf")] + shots:
        print(f"written: {path}")
    for line in made["supplies"]:
        print(line)
    if changed:
        print(f"WARNING: {changed}")
    for note in made["notes"] + notes:
        print(f"note: {note}")
    for problem in made["problems"]:
        print(f"PROBLEM: {problem}")
    found = ", ".join(f"{name} finds {count or 'nothing'}" + (", as in the checked files" if count else "") for name, count in made["found"].items())
    like = "the schematic in the project folder" if changed else "the checked schematic"
    print("RESULT: " + ("a check found problems; do not use these files." if made["problems"] else f"the same parts and connections as in {like}; {found}."))
    return 1 if made["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
