# Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE.
"""Where the parts of one schematic sheet stand and how their wires run, in the style of a textbook (used by draw_schematic.py).

What a reader expects of such a sheet, and what the search below pays for: the signal runs from the left to the right, a supply
points up, ground points down, a branch to either stands upright, a part in a signal lies, wires have few corners and cross
rarely, and no text lies on a wire, on a part or on another text.

1. Two-ended parts become chains and groups side by side (`reduce_two`), so that three equal LED branches stay three equal branches.
2. Everything joined by wires is one group. Simulated annealing places it on the 2.54 mm grid (`Placement`) and pulls equal
   channels (`channels_of`) to the same look; the random numbers have a fixed start, so the same circuit always gives the same sheet.
3. `Wiring` finds the wires on the 1.27 mm grid (shortest path with a price for corners, crossings and texts) and improves them.
4. `settle_texts` moves references and values off the wires, `pack` puts the groups on the A4 sheet, equal ones in rows and columns.

Nothing here knows KiCad's files and nothing here decides what is connected: that is the given `nets`. Coordinates are grid nodes
(1 node = 1.27 mm = 50 mil), y grows downwards. Standard library only, Python 3.8 or newer.
"""

from __future__ import annotations

import copy
import heapq
import itertools
import math
import random
import re
from dataclasses import dataclass, field

CELL = 1.27  # mm per node
SIZE = 1.27  # mm, height of the texts of a part
RIGHT, DOWN, LEFT, UP = (1, 0), (0, 1), (-1, 0), (0, -1)
WAYS = (RIGHT, DOWN, LEFT, UP)
CLEAR = 0.45  # nodes that a wire keeps off a part
OFF = 1.25  # nodes from a part to the middle of a text over it: the text is 1.2 high and keeps off what a wire keeps off
RAILS = ("ground", "supply", "negative")  # drawn as a symbol at every pin
LEVEL = {"supply": 2, "line": 2, "wire": 1, "port": 1, "tag": 1, "ports": 1, "ground": 0, "negative": -1}  # what stands above what
IN_PINS, OUT_PINS = ("input", "power_in"), ("output", "power_out", "tri_state", "open_collector", "open_emitter")
#: how wide the letters of KiCad's own font are, in heights, as KiCad 10 measures them
LETTERS = {0.4: "`", 0.49: "!',.:;Iij", 0.54: "l", 0.59: "^ft–", 0.64: "r", 0.68: "()[]{}\\", 0.73: "~", 0.77: ' "*JT_vy°·²³', 0.83: "Lksxz", 0.87: "?AFVYceΔ",
           0.92: "Eabdghnopqu", 0.97: "$0123456789SXZ|", 1.02: "#BCDGKPR", 1.06: "/HNOQUwµ", 1.16: "%MWΩ", 1.21: "√", 1.25: "&+-<=>×±→≤≥", 1.3: "@", 1.35: "m"}
WIDTH = {letter: wide for wide, letters in LETTERS.items() for letter in letters}


def text_width(text: str, size: float = SIZE) -> float:
    """mm that ``text`` needs in KiCad's own font."""
    return size * math.fsum(WIDTH.get(c, 1.6 if ord(c) >= 0x1100 else 1.0) for c in text)


def natural(ref: str) -> tuple:
    """Sort key: R2 before R10."""
    return tuple((1, int(t), "") if t.isdigit() else (0, 0, t) for t in re.split(r"(\d+)", ref) if t)


# ------------------------------------------------------------------------------------------------ parts and what they look like

TURN = {0: ((1, 0), (0, -1)), 90: ((0, -1), (-1, 0)), 180: ((-1, 0), (0, 1)), 270: ((0, 1), (1, 0))}


def turned(x: float, y: float, rot: int, mirror: str) -> tuple:
    """A point of the library's symbol (y up) on the sheet (y down), for a symbol placed with this rotation and mirror."""
    (a, b), (c, d) = TURN[rot]
    x, y = a * x + b * y, c * x + d * y
    return (-x if mirror == "y" else x), (-y if mirror == "x" else y)


def around(boxes: list) -> tuple:
    """The box around some boxes."""
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


@dataclass
class Pin:
    number: str
    kind: str
    x: float
    y: float
    out: tuple  # away from the body, in the library's frame
    name: str = ""


@dataclass
class Symbol:
    name: str
    pins: list
    box: tuple  # of all that is drawn, in the library's frame
    numbered: bool = True  # whether the numbers of its pins are printed
    drawn: tuple = ()  # the boxes of its lines, to tell the body from what stands beside it, such as the arrows of a LED
    named: bool = True  # whether the names of its pins are printed
    over: bool = False  # whether these stand over the pins, as at a bridge rectifier, and not in the body

    @property
    def two_ended(self) -> bool:
        """Two pins on one line that point away from each other: such a part can stand in a wire."""
        if len(self.pins) != 2:
            return False
        a, b = self.pins
        return a.out == (-b.out[0], -b.out[1]) and (a.y == b.y if a.out[0] else a.x == b.x) and (a.x, a.y) != (b.x, b.y)

    @property
    def bare(self) -> bool:
        """Nothing is printed at its pins, so it may be turned."""
        return not self.numbered and not self.named

    def placed(self, rot: int, mirror: str) -> tuple:
        """``({number: (node, outward)}, body box)`` relative to the origin."""
        pins = {}
        for p in self.pins:
            x, y = turned(p.x, p.y, rot, mirror)
            ox, oy = turned(p.out[0], p.out[1], rot, mirror)
            pins[p.number] = ((round(x), round(y)), (round(ox), round(oy)))
        x0, y0 = turned(self.box[0], self.box[1], rot, mirror)
        x1, y1 = turned(self.box[2], self.box[3], rot, mirror)
        return pins, (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

    def solid(self, rot: int, mirror: str) -> set:
        """The nodes that wires keep off: those of the body, and apart from it those of what is drawn beside a part with two ends."""
        xs, ys = [p.x for p in self.pins], [p.y for p in self.pins]
        beside = [b for b in self.drawn if b[0] > max(xs) or b[2] < min(xs) or b[1] > max(ys) or b[3] < min(ys)] if self.two_ended else []
        body = [b for b in self.drawn if b not in beside] if beside else []
        found = set()
        for x0, y0, x1, y1 in [*beside, around(body)] if body else [self.box]:
            (ax, ay), (bx, by) = turned(x0, y0, rot, mirror), turned(x1, y1, rot, mirror)
            found |= nodes_in((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)), CLEAR)
        return found

    def numbers(self, rot: int, mirror: str) -> set:
        """The nodes of the numbers of its pins: over a lying pin, to the left of an upright one; on the other side when its name stands there.
        The number of a pin as short as that of a potentiometer reaches to its end."""
        pins, body = self.placed(rot, mirror)
        said, found = {p.number for p in self.pins if p.name.strip("~")} if self.named and self.over else set(), set()
        for number, (end, out) in pins.items():
            nodes = pin_nodes(end, out, body)
            for side in ((-1,) if self.numbered or number in said else ()) + ((1,) if self.numbered and number in said else ()):
                found |= {(x, y + side) if out[0] else (x + side, y) for x, y in (nodes - {end} if len(nodes) > 2 else nodes)}
        return found


@dataclass
class Part:
    ref: str
    symbol: Symbol
    nets: dict  # pin number -> net; a pin that is missing stays open
    shown: str = ""  # its value as printed
    words: str = ""  # what is plugged in there, printed when the value does not tell

    @property
    def connector(self) -> bool:
        return self.symbol.name.startswith("Connector") or re.match(r"(J|P|TB|CN|X)\d", self.ref) is not None and not self.symbol.two_ended


@dataclass
class Text:
    owner: str
    what: str
    text: str
    x: float
    y: float
    justify: str
    box: tuple


@dataclass
class Shape:
    """What stands on the sheet for one item in one orientation, relative to its origin."""

    parts: list = field(default_factory=list)  # (ref, x, y, rot, mirror)
    wires: list = field(default_factory=list)  # (net, x1, y1, x2, y2), drawn with the item
    rails: list = field(default_factory=list)  # (net, role, x, y, way): supply and ground symbols
    flags: list = field(default_factory=list)  # (net, x, y): KiCad's PWR_FLAG
    labels: list = field(default_factory=list)  # (net, role, x, y, way the text runs)
    texts: list = field(default_factory=list)
    ends: list = field(default_factory=list)  # (net, group, x, y, outward): where wires begin
    solid: set = field(default_factory=set)
    print: set = field(default_factory=set)
    opens: list = field(default_factory=list)  # pins that stay open
    cost: float = 0.0
    look: tuple | None = None  # the side a connector or a label looks to
    line: list = field(default_factory=list)  # the columns or rows of a group side by side

    def moved(self, dx: int, dy: int) -> Shape:
        def nodes(points: set) -> set:
            return {(x + dx, y + dy) for x, y in points}

        return Shape(
            parts=[(r, x + dx, y + dy, rot, m) for r, x, y, rot, m in self.parts],
            wires=[(n, a + dx, b + dy, c + dx, d + dy) for n, a, b, c, d in self.wires],
            rails=[(n, r, x + dx, y + dy, w) for n, r, x, y, w in self.rails],
            flags=[(n, x + dx, y + dy) for n, x, y in self.flags],
            labels=[(n, r, x + dx, y + dy, w) for n, r, x, y, w in self.labels],
            texts=[Text(t.owner, t.what, t.text, t.x + dx, t.y + dy, t.justify, shifted(t.box, dx, dy)) for t in self.texts],
            ends=[(n, g, x + dx, y + dy, o) for n, g, x, y, o in self.ends],
            solid=nodes(self.solid), print=nodes(self.print), opens=[(x + dx, y + dy) for x, y in self.opens],
            cost=self.cost, look=self.look, line=self.line)

    def add(self, other: Shape) -> None:
        for name in ("parts", "wires", "rails", "flags", "labels", "texts", "ends", "opens"):
            getattr(self, name).extend(getattr(other, name))
        self.solid |= other.solid
        self.print |= other.print
        self.cost += other.cost

    def extent(self) -> tuple:
        nodes = self.solid | self.print
        return min(p[0] for p in nodes), min(p[1] for p in nodes), max(p[0] for p in nodes), max(p[1] for p in nodes)


def shifted(box: tuple, dx: float, dy: float) -> tuple:
    return box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy


def nodes_in(box: tuple, margin: float = 0.05) -> set:
    """The nodes a wire must keep off when ``box`` is drawn there."""
    x0, y0, x1, y1 = box
    return {(x, y) for x in range(math.ceil(x0 - margin), math.floor(x1 + margin) + 1) for y in range(math.ceil(y0 - margin), math.floor(y1 + margin) + 1)}


def run_of(x1: int, y1: int, x2: int, y2: int) -> list:
    """All nodes of a straight line."""
    if x1 == x2:
        step = 1 if y2 >= y1 else -1
        return [(x1, y) for y in range(y1, y2 + step, step)]
    step = 1 if x2 >= x1 else -1
    return [(x, y1) for x in range(x1, x2 + step, step)]


def frame_length(name: str) -> float:
    """How long the pointed frame of a sheet connection is."""
    return (text_width(name) + 2.4) / CELL


def label_box(x: float, y: float, way: tuple, name: str, flag: bool, sheets: str = "") -> tuple:
    """The box of a label at (x, y) whose text runs to ``way``; ``flag``: the pointed frame of a sheet connection, behind it the
    numbers of the ``sheets`` it leads to. A plain name stands over its wire, or to the left of an upright one."""
    if flag:
        length, before, behind = frame_length(name) + (text_width(sheets) / CELL + 1.5 if sheets else 0), 1.0, 1.0
    else:
        length, before, behind = (text_width(name) + 0.8) / CELL, 1.7, -0.2
    if way[0]:
        return (x, y - before, x + length, y + behind) if way[0] > 0 else (x - length, y - before, x, y + behind)
    return (x - before, y, x + behind, y + length) if way[1] > 0 else (x - before, y - length, x + behind, y)


def rail_boxes(net: str, x: float, y: float, way: tuple, named: bool) -> tuple:
    """``(symbol, name or None)``: the boxes of a supply or ground symbol whose pin is at (x, y)."""
    reach = 2.0
    if way[1]:
        body = (x - 1, y - reach, x + 1, y) if way[1] < 0 else (x - 1, y, x + 1, y + reach)
        if not named:
            return body, None
        half = text_width(net) / CELL / 2
        return body, ((x - half, y - reach - 1.5, x + half, y - reach - 0.3) if way[1] < 0 else (x - half, y + reach + 0.3, x + half, y + reach + 1.5))
    body = (x - reach, y - 1, x, y + 1) if way[0] < 0 else (x, y - 1, x + reach, y + 1)
    if not named:
        return body, None
    width = text_width(net) / CELL
    return body, ((x - reach - 0.5 - width, y - 0.6, x - reach - 0.5, y + 0.6) if way[0] < 0 else (x + reach + 0.5, y - 0.6, x + reach + 0.5 + width, y + 0.6))


def name_nodes(name: tuple, way: tuple) -> set:
    """The nodes that wires keep off the name of a symbol, with more air beyond it: else it reads as the name of the wire there."""
    x0, y0, x1, y1 = name
    return nodes_in((x0 - 0.3, y0 - (0.55 if way == UP else 0.3), x1 + 0.3, y1 + (0.55 if way == DOWN else 0.3)), 0)


def is_named(net: str, role: str, way: tuple = DOWN) -> bool:
    """A ground symbol needs no name when the net is called GND anyway, unless it lies: then it looks like an arrow."""
    return bool(way[0]) or not (role == "ground" and net.upper() in ("GND", "GROUND"))


class Paths:
    """How the current gets through the whole design, from the supplies to ground: that tells which end of a part is the upper one,
    also where neither end is a supply, and whether a signal passes through it.

    ``links``: ``[(ref, net, net, whether direct current passes)]`` for the parts with two ends and the channels of the transistors;
    ``rails``: net -> 1 for a supply, -1 for ground and what lies below it; ``holders``: net -> the parts on it, all connectors as one;
    ``loads``: net -> the same number for a supply that is drawn as a wire, and for what something outside joins to a supply or to
    ground, such as a lamp at a connector."""

    def __init__(self, links: list, rails: dict, holders: dict, loads: dict | None = None) -> None:
        self.rails, self.holders, self.loads, self.near = rails, holders, loads or {}, {}
        for ref, a, b, direct in links:
            self.near.setdefault(a, []).append((ref, b, direct))
            self.near.setdefault(b, []).append((ref, a, direct))

    def ends(self, net: str, without: set, outside: bool = False) -> set:
        """Which of supply (1) and ground (-1) direct current reaches from a net, not through the parts ``without``; ``outside``: the
        ``loads`` count too."""
        found, todo, seen = set(), [net], {net}
        while todo:
            at = todo.pop()
            if outside and at in self.loads:
                found.add(self.loads[at])
            if at in self.rails:
                found.add(self.rails[at])
                continue
            for ref, other, direct in self.near.get(at, ()):
                if direct and ref not in without and other not in seen:
                    seen.add(other)
                    todo.append(other)
        return found

    def upper(self, a: str, b: str, refs: set) -> int:
        """1 when ``a`` is the upper end of ``refs``, -1 when ``b`` is, 0 when nothing tells. A capacitor has an upper end only between
        two pins of one part: elsewhere a signal passes through it."""
        if any(ref in refs and not direct for ref, _, direct in self.near.get(a, ())) and not (set(self.holders[a]) & set(self.holders[b])) - refs:
            return 0
        one, two = self.ends(a, refs), self.ends(b, refs)
        return (1 in one and -1 in two) - (1 in two and -1 in one)

    def drain(self, a: str, b: str, ref: str) -> int:
        """The same for the two ends of a transistor's channel, which often switches something outside."""
        one, two = self.ends(a, {ref}, True), self.ends(b, {ref}, True)
        return (1 in one and -1 in two) - (1 in two and -1 in one)

    def series(self, a: str, b: str, refs: set) -> bool:
        """Whether a signal passes through ``refs``: at one end nothing but one thing hangs on them, beside branches to the rails."""
        for net in (a, b):
            branches = {ref for ref, other, _ in self.near.get(net, ()) if other in self.rails}
            if len(set(self.holders.get(net, ())) - refs - branches) < 2:
                return True
        return False


def is_large(part: Part) -> bool:
    """A chip or a plug with many pins, at which a reader does not mind a name instead of a wire."""
    return len(part.symbol.pins) >= (4 if part.connector else 8)


class Sheet:
    """One block: its parts and the role of each of its nets.

    ``ground``, ``supply``, ``negative``: a symbol at every pin. ``wire``: joined by wires. ``port``: joined by wires and led to the
    other sheets by a label. ``tag``, ``ports``: no wires, a label at every pin, of a net of this sheet or of one that leaves it.
    ``line``: a supply this block draws as a wire with one symbol on it. ``cuts``: wired nets that would be a knot. At the pins of
    their large parts stands the name instead; the small ones, such as a divider with its capacitor, stay joined, and the name leads there.
    ``ways``: whether a port brings its signal ("in") or takes it away ("out"). ``flags``: nets that need KiCad's PWR_FLAG.
    """

    def __init__(self, parts: dict, roles: dict, ways: dict | None = None, flags: set | None = None, sides: dict | None = None, high: set | None = None,
                 leads: dict | None = None, names: set | None = None, low: set | None = None, paths: Paths | None = None,
                 feeds: dict | None = None, also: set | None = None, mates: dict | None = None, homes: dict | None = None, again: int = 1,
                 serves: dict | None = None) -> None:
        self.parts, self.roles, self.ways, self.flags = parts, roles, ways or {}, flags or set()
        self.leads = leads or {}  # port -> the numbers of the other sheets it is on, as printed beside its label
        self.names = names or set()  # wired nets whose name the reader wants to find
        self.also = also or set()  # wired nets that get their name where there is room for it
        self.feeds = feeds or {}  # supply -> the parts that can feed it, first the one it comes from: what it feeds stands to the right of that
        self.sides = sides or {}  # connector -> LEFT or RIGHT, where it had better stand
        self.mates = mates or {}  # connector -> another one for the same thing, such as the two wires of a battery
        self.homes = homes or {}  # part -> its block, where several blocks share the sheet: their parts keep together
        self.serves = serves or {}  # bypass capacitor, nothing but a supply and ground at its ends -> (the chip it belongs to, the supply pin of that)
        self.high = high or set()  # nets on the level of a supply, drawn as wires or not
        self.low = low or set()  # nets on the level of ground: the return path through a protection circuit belongs to them
        self.paths = paths or Paths([], {}, {})
        self.again = again  # 2, 3 ...: another arrangement, found from other random numbers
        self.cuts: dict = {}  # net -> those large parts
        self.pins_of: dict = {}
        for ref, part in parts.items():
            for number, net in part.nets.items():
                self.pins_of.setdefault(net, []).append((ref, number))

    def level(self, net: str) -> int:
        """How high on the sheet a net belongs: a supply above the signals, ground below them."""
        return 2 if net in self.high else LEVEL[self.roles[net]]

    def cut_at(self, net: str) -> set:
        """The parts at whose pins a net is cut: the large ones, but one small part that is left alone keeps its wire to the smallest of
        these. None when only connectors are left, or nothing to be joined."""
        size = {ref: len(self.parts[ref].symbol.pins) for ref, _ in self.pins_of[net]}
        refs = sorted(size, key=lambda ref: (-size[ref], natural(ref)))
        large = [ref for ref in refs if is_large(self.parts[ref])] or [ref for ref in refs[:1] if size[ref] > 2]
        small = [ref for ref, _ in self.pins_of[net] if ref not in large]
        if all(self.parts[ref].connector for ref in small):
            return set()
        return set(large[:-1] if len(small) == 1 else large)

    def show(self, roles: dict) -> None:
        """Draws nets otherwise from now on: ``{net: its new role, or "cut"}``."""
        for net, role in roles.items():
            self.cuts.pop(net, None)
            if role == "cut":
                self.cuts[net] = self.cut_at(net)
            else:
                self.roles[net] = role

    def seen_from(self, ref: str) -> Sheet:
        """The sheet as it is at the pins of one part."""
        here = {net: "tag" for net, large in self.cuts.items() if ref in large}
        if not here:
            return self
        seen = copy.copy(self)
        seen.roles = {**self.roles, **here}
        return seen


# ------------------------------------------------------------------------------------------------ the shape of an item

WRONG = 34  # what a supply below its part or a ground above it costs, such as an emitter that looks up
BACKWARD = 20  # what a transistor or a switch costs that leads a supply on to the left or upwards
OVER_HEAD = 14.0  # what a connector costs that stands with its first pin below
LIES = 6.0  # what the symbol of a supply or of ground costs at a pin that looks to the side, when it cannot stand upright there
SERIES = 16.0  # what it costs when a part stands though a signal passes through it, or lies though it is a branch from supply to ground


def attach_wire(shape: Shape, net: str, nodes: list) -> tuple:
    """A wire of a shape through some nodes: its last node."""
    for (x1, y1), (x2, y2) in zip(nodes, nodes[1:]):
        if (x1, y1) != (x2, y2):
            shape.wires.append((net, x1, y1, x2, y2))
            shape.solid |= set(run_of(x1, y1, x2, y2))
    return nodes[-1]


def attach_rail(shape: Shape, net: str, role: str, x: int, y: int, out: tuple, room: int) -> None:
    """The symbol of a supply or of ground at the pin end (x, y): upright at the end of a wire of ``room`` nodes to the side, or in the
    direction ``out`` of the pin."""
    way = UP if role == "supply" else DOWN
    if out[0] and room:
        x, y = attach_wire(shape, net, [(x, y), (x + room * out[0], y)])
    elif out != way:
        way = out
        shape.cost += 0 if out[0] else WRONG
    body, name = rail_boxes(net, x, y, way, is_named(net, role, way))
    shape.rails.append((net, role, x, y, way))
    shape.solid |= nodes_in(body) | {(x, y)}
    if name:
        shape.print |= name_nodes(name, way)


def boxes_at(lines: list, place: list) -> list:
    """The boxes of the texts ``[(what, text)]`` at ``[(x, y, justify)]``."""
    out = []
    for (_, text), (x, y, justify) in zip(lines, place):
        width = text_width(text) / CELL
        left = x if justify == "left" else x - width if justify == "right" else x - width / 2
        out.append((left, y - 0.6, left + width, y + 0.6))
    return out


def covered(boxes: list, apart: float = 0.0) -> set:
    """The nodes of some texts; ``apart``: with the room on the left and right without which two texts on one line read as one."""
    return set().union(*(nodes_in((x0 - apart, y0, x1 + apart, y1), 0.3) for x0, y0, x1, y1 in boxes))


def touched(boxes: list, solid: set, others: set) -> int:
    """How many nodes some texts cover: of parts, which are ``solid`` with a margin of their own, and of ``others``."""
    return len(set().union(*(nodes_in(box, 0.15) for box in boxes)) & solid) + len(covered(boxes) & others)


def text_lines(part: Part) -> list:
    return [("Reference", part.ref)] + ([("Value", part.shown)] if part.shown else [("Words", part.words)] if part.words else [])


def text_places(part: Part, body: tuple, sides: set) -> list:
    """Where reference and value may stand, the usual place first: beside an upright part, above and below a lying one, over the
    corner of an integrated circuit."""
    x0, y0, x1, y1 = body
    cx, cy, n = (x0 + x1) / 2, (y0 + y1) / 2, len(text_lines(part))

    def beside(shift: float) -> list:
        heights = [cy + shift - 0.95, cy + shift + 0.95] if n == 2 else [cy + shift]
        return [[(x1 + 0.7, y, "left") for y in heights], [(x0 - 0.7, y, "right") for y in heights]]

    def above(x: float, justify: str, lift: float = 0.0) -> list:
        return [(x, y0 - lift - OFF - 1.8 * (n - 1 - i), justify) for i in range(n)]

    def below(x: float, justify: str, drop: float = 0.0) -> list:
        return [(x, y1 + drop + OFF + 1.8 * i, justify) for i in range(n)]

    upright, lying = UP in sides or DOWN in sides, RIGHT in sides or LEFT in sides
    split = [(cx, y0 - OFF, ""), (cx, y1 + OFF, "")][:n]
    if part.symbol.two_ended:
        if upright:
            return [p for shift in (0, -1.5, 1.5, -3, 3) for p in beside(shift)]
        places = [split, above(cx, ""), below(cx, "")]
        for shift in (2, -2, 4, -4):
            places += [[(x + shift, y, j) for x, y, j in split], above(cx + shift, ""), below(cx + shift, "")]
        return places
    places = []
    if len(part.symbol.pins) <= 4 or part.connector:
        right, left = beside(0)
        places += ([right] if RIGHT not in sides else []) + ([left] if LEFT not in sides else [])
        for shift in (-2.5, 2.5, -4, 4):
            right, left = beside(shift)
            places += [right, left]
    for x, justify in ((x0, "left"), (x1, "right"), (cx, "")):
        places += [above(x, justify), below(x, justify)]
    if n == 2:  # beside a corner without pins
        places += [[(x, y + 0.6, justify), (x, y + 2.4, justify)] for y in (y1 - 3, y0) for x, justify in ((x1 + 0.7, "left"), (x0 - 0.7, "right"))]
    for lift in range(2, 14, 2):
        places += [above(x0, "left", lift), below(x0, "left", lift), above(x1, "right", lift), below(x1, "right", lift)]
    return places if lying or upright else places[::-1]


def put_texts(shape: Shape, part: Part, body: tuple, sides: set, others: tuple = ((), ())) -> None:
    """Reference and value at the first place that is free of the part itself and of the ``others``, as `printed` tells. Other things
    leave room for a reference of three letters whatever its number: with R4 and R10 in them equal circuits look alike."""
    lines, best = text_lines(part), None
    for place in text_places(part, body, sides):
        boxes = boxes_at(lines, place)
        clash = touched(boxes, shape.solid, shape.print) + (meet(((), boxes), others) > 0)
        if best is None or clash < best[0]:
            best = (clash, place, boxes)
        if not clash:
            break
    clash, place, boxes = best
    shape.texts += [Text(part.ref, what, text, x, y, justify, box) for (what, text), (x, y, justify), box in zip(lines, place, boxes)]
    shape.print |= covered(boxes_at([(what, text.ljust(3, "0") if what == "Reference" else text) for what, text in lines], place), 0.7)
    shape.cost += 4 * clash


def pin_nodes(end: tuple, out: tuple, body: tuple) -> set:
    """The nodes of a pin between its connection point and the body."""
    (x, y), nodes = end, set()
    for _ in range(16):
        nodes.add((x, y))
        if body[0] - 0.05 <= x <= body[2] + 0.05 and body[1] - 0.05 <= y <= body[3] + 0.05:
            break
        x, y = x - out[0], y - out[1]
    return nodes


class Two:
    """Something with two ends, at net ``a`` and net ``b``: a part, a chain (``series``) or things side by side (``side``)."""

    def __init__(self, kind: str, a: str, b: str, members: list, ref: str = "") -> None:
        self.kind, self.a, self.b, self.members, self.ref = kind, a, b, members, ref

    def flipped(self) -> Two:
        if self.kind == "part":
            return Two("part", self.b, self.a, self.members[::-1], self.ref)
        inner = [m.flipped() for m in self.members]
        return Two(self.kind, self.b, self.a, inner[::-1] if self.kind == "series" else inner)

    def refs(self) -> list:
        return [self.ref] if self.kind == "part" else [r for m in self.members for r in m.refs()]

    def key(self) -> tuple:
        return natural(self.refs()[0])


GAP = 4  # nodes of wire between two parts of a chain


def draw_two(sheet: Sheet, two: Two, upright: bool) -> tuple:
    """``(shape, node of b)``: ``a`` at the origin, on top (upright) or on the left; ``b`` below or on the right of it, in line."""
    s = Shape()
    if two.kind == "part":
        part = sheet.parts[two.ref]
        for rot in (0, 90, 180, 270):
            pins, body = part.symbol.placed(rot, "")
            if pins[two.members[0]][1] == (UP if upright else LEFT):
                break
        (ax, ay), (bx, by) = pins[two.members[0]][0], pins[two.members[1]][0]
        s.parts.append((part.ref, 0, 0, rot, ""))
        s.solid |= part.symbol.solid(rot, "") | set(run_of(ax, ay, bx, by))
        put_texts(s, part, body, {UP, DOWN} if upright else {LEFT, RIGHT})
        return s.moved(-ax, -ay), (bx - ax, by - ay)
    drawn = [draw_two(sheet, m, upright) for m in two.members]
    if two.kind == "series":
        x = y = 0
        for i, (inner, (bx, by)) in enumerate(drawn):
            inner = inner.moved(x, y)
            s.add(inner)
            x, y = x + bx, y + by
            if i < len(drawn) - 1:
                if upright:
                    nx, ny = x, y + GAP
                else:  # the texts above and below may be wider than the part
                    room = inner.extent()[2] + 2 - drawn[i + 1][0].extent()[0]
                    nx, ny = max(x + GAP, room + room % 2), y
                s.wires.append((two.members[i].b, x, y, nx, ny))
                s.solid |= set(run_of(x, y, nx, ny))
                x, y = nx, ny
        return s, (x, y)
    reach = max(b[1] if upright else b[0] for _, b in drawn)
    at, places, before = 0, [], None
    for inner, _ in drawn:
        x0, y0, x1, y1 = inner.extent()
        if before is not None:
            at = before + 2 - (x0 if upright else y0)
            at += at % 2
        places.append(at)
        before = at + (x1 if upright else y1)

    def hit(level: int) -> bool:
        """Whether the line that joins them at this level runs through what is drawn beside one of them, such as the arrows of a LED."""
        sides = [[side for side in (-2, -1, 1, 2) if (i if side < 0 else len(drawn) - 1 - i)] for i in range(len(drawn))]
        return any(((side, level) if upright else (level, side)) in inner.solid for (inner, _), there in zip(drawn, sides) for side in there)

    lift, drop = 2 * hit(0), 2 * hit(reach)  # room above the parts and below them
    reach += lift + drop
    for (inner, b), at in zip(drawn, places):
        s.add(inner.moved(at, lift) if upright else inner.moved(lift, at))
        for net, start, stop in ((two.a, 0, lift), (two.b, lift + (b[1] if upright else b[0]), reach)):
            if start != stop:
                line = (at, start, at, stop) if upright else (start, at, stop, at)
                s.wires.append((net, *line))
                s.solid |= set(run_of(*line))
    for p, q in zip(places, places[1:]):
        for net, level in ((two.a, 0), (two.b, reach)):
            line = (p, level, q, level) if upright else (level, p, level, q)
            s.wires.append((net, *line))
            s.solid |= set(run_of(*line))
    s.line = places
    return s, ((0, reach) if upright else (reach, 0))


def channel_of(part: Part) -> tuple | None:
    """The nets at the two ends of a transistor's channel, which lie opposite each other; None for other parts."""
    if part.ref[0] != "Q" or len(part.symbol.pins) > 4:
        return None
    pins = [p for p in part.symbol.pins if p.number in part.nets]
    return next(((part.nets[p.number], part.nets[q.number]) for p in pins for q in pins if p.out == (-q.out[0], -q.out[1])), None)


def beside_channel(sheet: Sheet, a: str, b: str) -> int:
    """1 when ``a`` belongs above ``b``, -1 the other way round, for what leads from the gate of a transistor to an end of its channel, such
    as the resistor that keeps a MOSFET off: it stands beside the transistor. 0 for all else."""
    for ref in sorted({ref for ref, _ in sheet.pins_of.get(a, ())} & {ref for ref, _ in sheet.pins_of.get(b, ())}, key=natural):
        ends = channel_of(sheet.parts[ref]) or ()
        way = sheet.paths.drain(*ends, ref) if (a in ends) != (b in ends) else 0
        if way:
            end, upper = a if a in ends else b, ends[0] if way > 0 else ends[1]
            return 1 if (end == upper) == (end == a) else -1
    return 0


def hangs(sheet: Sheet, two: Two) -> int:
    """Whether something in a group side by side only hangs beside the way of the current: 2 for a capacitor, 1 for a diode, but not a LED."""
    ref = two.refs()[0]
    return 2 if ref[0] == "C" else int(ref[0] == "D" and "LED" not in sheet.parts[ref].symbol.name.upper())


def signals_of(sheet: Sheet, part: Part) -> tuple:
    """``(nets at the inputs, nets at the outputs)`` of an amplifier or a comparator, as far as they are wires; nothing for other parts."""
    if not part.symbol.name.startswith(("Amplifier", "Comparator")):
        return set(), set()
    ins, outs = ({net for p in part.symbol.pins if p.kind in kinds and (net := part.nets.get(p.number)) and sheet.roles[net] in ("wire", "port") and net not in sheet.cuts}
                 for kinds in (IN_PINS, OUT_PINS))
    return ins - outs, outs


def goes_back(sheet: Sheet, a: str, b: str) -> bool:
    """Whether what lies between two nets leads from the output of an amplifier or a comparator to an input of it."""
    return any(a in outs and b in ins or b in outs and a in ins for ins, outs in (signals_of(sheet, part) for part in sheet.parts.values()))


def two_shapes(sheet: Sheet, two: Two) -> list:
    """The ways a two-ended thing may stand: upright with its supply on top and ground below, or lying in a signal."""
    roles = {sheet.roles[two.a], sheet.roles[two.b]}
    rails = [sheet.roles[n] for n in (two.a, two.b) if sheet.roles[n] in RAILS]
    ways, refs = [], set(two.refs())
    upper, series = sheet.paths.upper(two.a, two.b, refs), sheet.paths.series(two.a, two.b, refs)
    if not any(ref[0] == "C" for ref in refs):
        upper = upper or beside_channel(sheet, two.a, two.b)
    if goes_back(sheet, two.a, two.b):  # feedback lies over its amplifier, also where a pull-up at the output makes it the middle of a divider
        upper, series = 0, True
    for thing, sign in ((two, 1), (two.flipped(), -1)):
        top, bottom = sheet.level(thing.a), sheet.level(thing.b)
        if top > bottom or top == bottom and (sheet.roles[thing.a] == "supply" or sheet.roles[thing.b] != "supply"):  # its symbol looks up
            # between two signals: in the way from a supply to ground, in a signal, or across two lines
            ways.append((thing, True, 0.0 if top > bottom or upper == sign else 25.0 if upper else SERIES if series else 3.0))
        if not rails or roles == {"supply"}:
            ways.append((thing, False, 45.0 if top != bottom and thing.refs()[0][0] in "RCD" else SERIES if upper and top == bottom else 0.0))
        elif len(rails) == 1 and rails[0] == "supply":
            ways.append((thing, False, 34.0))
    shapes = []
    first, last = (hangs(sheet, thing) for thing in (two.members[0], two.members[-1])) if two.kind == "side" else (0, 0)
    for thing, upright, cost in ways:
        s, b = draw_two(sheet, thing, upright)
        s.cost += cost
        line = s.line or [0]
        for net, (x, y), out in ((thing.a, (0, 0), UP if upright else LEFT), (thing.b, b, DOWN if upright else RIGHT)):
            role = sheet.roles[net]
            if role in RAILS:
                middle = line[len(line) // 2] if len(line) % 2 else (line[len(line) // 2 - 1] + line[len(line) // 2]) // 2
                x, y = (middle, y) if upright else (x, middle)
                attach_rail(s, net, role, x, y, out, 2)
            elif role in ("tag", "ports"):
                room = role == "ports" or not nodes_in(label_box(x, y, out, net, False), 0.1) & s.solid - {(x, y)}
                attach_name(s, sheet, net, x, y, out, 0 if out[0] and room else 2, out if out[0] else RIGHT)
            else:
                s.ends.append((net, net, x, y, out))
                if len(line) > 1 and (last < 2 or last == first):  # what follows stands under the first, not under what hangs beside it
                    s.ends.append((net, net, line[-1], y, RIGHT if last > first else out) if upright else (net, net, x, line[-1], out))
        shapes.append(s)
    return shapes


def attach_name(shape: Shape, sheet: Sheet, net: str, x: int, y: int, out: tuple, lead: int = 0, way: tuple | None = None, framed: bool | None = None) -> None:
    """The name of a net at a pin end: a plain label, or the framed one that leads to other sheets. ``lead``: length of a wire from
    the pin to it; ``way``: where its text runs, if not away from the pin."""
    framed = sheet.roles[net] != "tag" if framed is None else framed
    way = way or out
    if lead:
        x, y = attach_wire(shape, net, [(x, y), (x + lead * out[0], y + lead * out[1])])
        if out == DOWN and way[0] and not framed:  # its text stands over the end of the wire: beside where that comes down
            x, y = attach_wire(shape, net, [(x, y), (x + way[0], y)])
    shape.labels.append((net, "port" if framed else "tag", x, y, way))
    shape.solid.add((x, y))
    if framed:
        shape.solid |= nodes_in(label_box(x, y, way, net, True, sheet.leads.get(net, "")), 0.1)
    else:
        shape.print |= nodes_in(label_box(x, y, way, net, False), 0.1)


def part_shapes(sheet: Sheet, ref: str) -> list:
    """A part that is not two-ended, in the orientations a reader expects: a transistor and a small part without names at its pins in all,
    an integrated circuit as in the library or turned over, a connector with its pins to the left or to the right."""
    part = sheet.parts[ref]
    pins = part.symbol.pins
    if part.connector:
        ways = [(0, "", 0), (0, "y", 0)] + ([(180, "", OVER_HEAD), (180, "y", OVER_HEAD)] if len(pins) > 3 else [])
    elif len(pins) == 1:
        ways = [(r, "", 0) for r in (0, 90, 180, 270)]
    elif len(pins) <= 4 and len({p.out for p in pins}) > 1 and (ref[0] in "QTRXYKS" or part.symbol.name.startswith("Transistor") or part.symbol.bare):
        through = [p for p in pins if (-p.out[0], -p.out[1]) in {q.out for q in pins}]
        path = [part.nets.get(p.number) for p in through]
        if not any(p.out[0] for p in through):  # a transistor in a supply or a return path lies, one between them stands
            turn = len(path) > 1 and (sheet.high.issuperset(path) or sheet.low.issuperset(path))
        else:  # a switch lies as it is drawn in the library, a reference such as the TL431 stands between a supply and ground
            turn = part.symbol.bare and ref[0] not in "TRXYKS" and len({*path}) == 2 and None not in path and bool(sheet.paths.upper(*dict.fromkeys(path), {ref}))
        ways = [(r, m, (30 if (r in (90, 270)) != turn else 0) + WRONG * overturned(sheet, part, r, m) + BACKWARD * leads_back(sheet, part, r, m))
                for m in ("", "y") for r in (0, 90, 180, 270)]
    else:
        ways = [(0, "", 0), (0, "y", 80)]
    shapes = []
    for rot, mirror, cost in ways:
        shapes.append(one_part(sheet, part, rot, mirror, not any(r % 180 for r, _, _ in ways)))
        shapes[-1].cost += cost
        if sheet.sides.get(ref) and shapes[-1].look == sheet.sides[ref]:
            shapes[-1].cost += 80  # its pins look to the edge it had better stand at
    return shapes


def overturned(sheet: Sheet, part: Part, rot: int, mirror: str) -> bool:
    """Whether a transistor would stand with the end towards ground on top; an end at a symbol of its own is charged there."""
    ends = {out: part.nets.get(number) for number, (_, out) in part.symbol.placed(rot, mirror)[0].items()}
    top, bottom = ends.get(UP), ends.get(DOWN)
    return bool(top and bottom) and sheet.roles[top] not in RAILS and sheet.roles[bottom] not in RAILS and sheet.paths.drain(top, bottom, part.ref) < 0


def leads_back(sheet: Sheet, part: Part, rot: int, mirror: str) -> bool:
    """Whether a part would lead a supply on to the left, or up to the symbol of what it feeds, as if that fed it."""
    ends = [(out, part.nets.get(number)) for number, (_, out) in part.symbol.placed(rot, mirror)[0].items()]
    fed = {out for out, net in ends if part.ref in sheet.feeds.get(net, ())}
    return LEFT in fed and RIGHT not in fed or UP in fed and DOWN not in fed and any(out == DOWN and net in sheet.high for out, net in ends)


def led_out(sheet: Sheet, nets: dict, upright, framed, before) -> dict:
    """The pins of a supply or of ground between other pins from which a wire leads out beyond the names of these, to one upright symbol:
    ``{(node, outward): (length of the wire, [the pins that share the symbol])}``. ``nets``: of every pin; ``upright``, ``framed``: see
    `one_part`; ``before``: how long the wire is that leads from a pin to its name. Where a wire leaves a pin in between, there is no
    way to such a symbol."""
    led: dict = {}

    def reach(end: tuple, out: tuple) -> float | None:
        """How far what stands at a pin reaches; None when nobody knows, because its wire goes on."""
        net = nets[(end, out)]
        if (end, out) in led:
            return led[(end, out)][0] + 1 + (text_width(net) / CELL / 2 if is_named(net, sheet.roles[net]) else 0)
        if net is None:
            return 1
        if framed(net, out):
            return label_box(0, 0, RIGHT, net, True, sheet.leads.get(net, ""))[2]
        return before(end, out) + label_box(0, 0, RIGHT, net, False)[2] if sheet.roles[net] == "tag" else None

    for side in (RIGHT, LEFT):
        ends, placed = sorted((end for end, out in nets if out == side), key=lambda e: e[1]), []
        if len({x for x, _ in ends}) > 1:
            continue
        for i, end in enumerate(ends):
            net = nets[(end, side)]
            role = sheet.roles.get(net, "")
            if role not in RAILS or (end, side) in led or upright(role, end):
                continue
            joined, k = [end], i + 1
            while k < len(ends) and (nets[(ends[k], side)] == net or reach(ends[k], side) is not None):
                joined += [ends[k]] if nets[(ends[k], side)] == net else []
                k += 1
            first, last, tall = joined[0][1], joined[-1][1], 4 if is_named(net, role) else 2
            rows = (first - tall, last) if role == "supply" else (first, last + tall)
            others = [reach(other, side) for other in ends if rows[0] <= other[1] <= rows[1] and other not in joined]
            if None in others:
                continue
            half = max(1, text_width(net) / CELL / 2) if is_named(net, role) else 1
            facing = [there + wide for there, wide, top, bottom in placed if top <= rows[1] and rows[0] <= bottom]
            far = math.ceil(max([*others, *facing, 1]) + half + 0.6)
            far += far % 2
            placed.append((far, half, *rows))
            for other in joined:
                led[(other, side)] = far, joined
    return led


#: what it costs when two things at the pins of a part stand too near to each other, when a name covers something, and when lines touch
NEARBY, COVERED, JOINED = 20.0, 80.0, 300.0


def printed(sheet: Sheet, shape: Shape) -> tuple:
    """``(lines, texts)``: the boxes of the wires, symbols, frames and crosses at the pins of a part, and those of the names."""
    lines, texts = [(min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)) for _, x1, y1, x2, y2 in shape.wires], []
    lines += [(x - 0.6, y - 0.6, x + 0.6, y + 0.6) for x, y in shape.opens]
    for net, role, x, y, way in shape.rails:
        (x0, y0, x1, y1), name = rail_boxes(net, x, y, way, is_named(net, role, way))
        slim = 0.35 if role == "supply" and way[1] else 0  # an arrow is narrower than its box
        lines.append((x0 + slim, y0, x1 - slim, y1))
        texts += [name] if name else []
    for net, role, x, y, way in shape.labels:
        (texts if role == "tag" else lines).append(label_box(x, y, way, net, role != "tag", sheet.leads.get(net, "")))
    return lines, texts


def meet(one: tuple, two: tuple) -> float:
    """What it costs that something of ``one`` touches something of ``two``, both as `printed` tells, or stands too near to it."""
    worst = 0.0
    for i, first in enumerate(one):
        for k, second in enumerate(two):
            dx, dy = (0.8, 0.9) if i and k else (0.25, 0.1)  # two texts need more room: one right above the other reads as belonging to it
            for a in first:
                for b in second:
                    if a[0] < b[2] + dx and b[0] < a[2] + dx and a[1] < b[3] + dy and b[1] < a[3] + dy:
                        over = a[0] < b[2] + 0.02 and b[0] < a[2] + 0.02 and a[1] < b[3] + 0.02 and b[1] < a[3] + 0.02
                        worst = max(worst, NEARBY if not over else COVERED if i or k else JOINED)
    return worst


def fan_out(sheet: Sheet, nets: dict, out: tuple, body: tuple, framed, shape: Shape) -> Shape:
    """The symbols and names at the pins on the upper or on the lower side of a part, each where it touches none of the others and
    nothing of ``shape``: at the pin, farther out, or led to the side. ``nets``: of every pin ``(node, outward)``."""
    row = sorted(end for end, facing in nets if facing == out)
    things, taken, ways_on, up = [], [([body], []), printed(sheet, shape)], [], out[1]

    def column(x0: float, x1: float, one: float, two: float) -> tuple:
        return x0, min(one, two), x1, max(one, two)

    for i, (x, y) in enumerate(row):
        net = nets[((x, y), out)]
        role = sheet.roles.get(net, "")
        taken.append(([], [column(x - 1.2, x, y - 0.4 * up, body[1] if up < 0 else body[3])]))  # its line and its number
        if net is None:
            continue
        if role in RAILS:
            if not i or nets[(row[i - 1], out)] != net or row[i - 1][1] != y:
                things.append((net, role, []))
            things[-1][2].append((x, y))
        elif role == "tag" or framed(net, out):
            things.append((net, role, [(x, y)]))
        else:
            taken.append(([column(x, x, y, y + 2.2 * up)], []))
            ways_on.append(([column(x, x, y, y + 6 * up)], []))

    def shapes(net: str, role: str, run: list) -> list:
        """``[(cost, shape, its boxes)]``: the places one thing may take, the usual one first."""
        (x, y), found, usual = run[len(run) // 2], [], UP if role == "supply" else DOWN
        if role in RAILS and out == usual:
            places = [(k and 2 + k, [(x, y), (x, y + k * up)], usual) for k in (0, 2, 4, 6, 8)]
            places += [(6 + far + (side < 0) / 2, [(x, y), (x, y + 2 * up), (x + far * side, y + 2 * up)], usual) for far in (2, 4, 6, 8) for side in (1, -1)]
        elif role in RAILS:  # led round to where it stands upright, or else upside down
            places = [(WRONG + 2 * deep + far - 8 + (side < 0) / 2, [(x, y), (x, y + deep * up), (x + far * side, y + deep * up)], usual)
                      for deep in (2, 4) for far in (4, 6, 8, 10) for side in (1, -1)]
            places += [(10 + k, [(x, y), (x, y + k * up)], out) for k in (0, 2, 4, 6, 8)]
        else:  # lying over the part or under it, or else upright
            places = [(k - 2 + (way == LEFT) / 2, k, way) for k in (2, 4, 6, 8) for way in (RIGHT, LEFT)] + [(1 + 1.5 * k, k, out) for k in (0, 2, 4, 6, 8)]
        for cost, path, way in places:
            shape = Shape(cost=cost)
            if role in RAILS:
                attach_wire(shape, net, run)
                attach_rail(shape, net, role, *attach_wire(shape, net, path), way, 0)
            else:
                attach_name(shape, sheet, net, x, y, out, path, way)
            boxes = printed(sheet, shape)
            shape.cost += math.fsum(meet(boxes, other) for other in taken) + 4 * sum(meet(boxes, other) > 0 for other in ways_on)
            found.append((shape.cost, shape, boxes))
        return found

    offers = [shapes(*thing) for thing in things]
    known: dict = {}

    def clash(*pair: tuple) -> float:
        if pair not in known:
            known[pair] = meet(*(offers[i][k][2] for i, k in pair))
        return known[pair]

    best: list = [(0.0, ())]
    for i, offer in enumerate(offers):
        kept: dict = {}  # the best for every place of the last two: what comes next touches hardly anything before them
        for cost, picked in best:
            for k, (price, _, _) in enumerate(offer):
                now = cost + price + math.fsum(clash((j, m), (i, k)) for j, m in enumerate(picked)), (*picked, k)
                if picked[-1:] + (k,) not in kept or now < kept[picked[-1:] + (k,)]:
                    kept[picked[-1:] + (k,)] = now
        best = sorted(kept.values())
        best = [one for one in best if one[0] < best[0][0] + 2 * COVERED]
    whole = Shape()
    for offer, k in zip(offers, best[0][1]):
        whole.add(offer[k][1])
    whole.cost = best[0][0]
    return whole


def one_part(sheet: Sheet, part: Part, rot: int, mirror: str, fixed: bool) -> Shape:
    """``fixed``: the part is never turned, so a label of its own can stand at a pin that looks to the side."""
    s = Shape()
    pins, body = part.symbol.placed(rot, mirror)
    s.parts.append((part.ref, 0, 0, rot, mirror))
    s.solid |= part.symbol.solid(rot, mirror)
    at: dict = {}  # (node, outward) -> pin numbers: some symbols stack pins of one net
    for number, (end, out) in pins.items():
        s.solid |= pin_nodes(end, out, body)
        at.setdefault((end, out), []).append(number)
    order, busy, done = sorted(at, key=lambda k: (k[1], k[0] if k[1][1] else k[0][::-1])), {end for end, _ in at}, set()  # along each side
    small = len(part.symbol.pins) <= 4 and not part.connector

    def upright(role: str, end: tuple) -> bool:
        """Whether a supply or ground symbol has room beside a pin that looks to the side: no pin above or below it."""
        return not any((end[0], end[1] + (-k if role == "supply" else k)) in busy for k in range(1, 5))

    def framed(net: str, out: tuple) -> bool:
        """Whether the label to the other sheets stands at the pin itself."""
        role = sheet.roles.get(net, "")
        return role == "ports" or role == "port" and fixed and bool(out[0]) and len(sheet.pins_of[net]) == 1 and net not in sheet.flags

    lead = {LEFT: 2, RIGHT: 2}  # names stand beyond the symbols that lie between them
    above = {}  # and beyond a framed label in the row over them
    nets = {key: part.nets.get(numbers[0]) for key, numbers in at.items()}
    for (end, out), net in nets.items():
        if net and out[0] and framed(net, out):
            box = label_box(0, 0, RIGHT, net, True, sheet.leads.get(net, ""))
            above[(end[0], end[1] + 2, out)] = math.ceil(box[2] + 0.5)

    def before(end: tuple, out: tuple) -> int:
        return max(lead[out], above.get((*end, out), 0))

    led = led_out(sheet, nets, upright, framed, before)
    for (end, out), net in nets.items():
        role = sheet.roles.get(net, "")
        if role in RAILS and out[0] and not upright(role, end) and (end, out) not in led:
            lead[out] = max(lead[out], 3 + math.ceil(text_width(net) / CELL + 0.5))
    led = led_out(sheet, nets, upright, framed, before)  # the same pins, now beyond the names where these really end
    for i, (end, out) in enumerate(order):
        net = nets[(end, out)]
        role = sheet.roles.get(net, "")
        if net is None:
            s.opens.append(end)
        elif (end, out) in done or not out[0] and (role in RAILS or role == "tag" or framed(net, out)):
            continue
        elif (end, out) in led:
            far, joined = led[(end, out)]
            done |= {(other, out) for other in joined}
            x = end[0] + far * out[0]
            for line in [(other, (x, other[1])) for other in joined] + [((x, one[1]), (x, two[1])) for one, two in zip(joined, joined[1:])]:
                attach_wire(s, net, line)
            attach_rail(s, net, role, x, joined[0 if role == "supply" else -1][1], UP if role == "supply" else DOWN, 0)
        elif role in RAILS:
            run = [end]  # neighbours on one side with the same supply share one symbol
            for other, facing in order[i + 1:]:
                if facing != out or nets[(other, facing)] != net or other[0] != end[0]:  # some symbols have longer pins between others
                    break
                run.append(other)
                done.add((other, facing))
            attach_wire(s, net, run)
            x, y = run[0] if role == "supply" else run[-1]
            half = text_width(net) / CELL / 2 if is_named(net, role) else 1
            room = max(2, math.ceil(half + 0.4 - (x - body[2] if out == RIGHT else body[0] - x))) if upright(role, (x, y)) else 0
            attach_rail(s, net, role, x, y, out, room)
            if small or not room:
                s.cost += LIES
        elif role == "tag" or framed(net, out):
            attach_name(s, sheet, net, *end, out, before(end, out) if role == "tag" else 0)
        else:
            s.ends.append((net, end, *end, out))
    for out in (UP, DOWN):
        s.add(fan_out(sheet, nets, out, body, framed, s))
    s.print = (s.print | part.symbol.numbers(rot, mirror)) - s.solid
    put_texts(s, part, body, {out for _, out in at}, printed(sheet, s))
    if part.connector:
        s.look = order[0][1]
    return s


def label_shapes(sheet: Sheet, net: str) -> list:
    """The label that leads ``net`` to the other sheets, or its name where it is cut: what comes in stands on the left, what goes out on
    the right, where a label is also expected when nothing tells the direction; on the other side only where its wire would else go
    round something."""
    large, shapes = [sheet.parts[ref] for ref in sorted(sheet.cuts.get(net, ()))], []
    fed = sheet.ways.get(net) == "in" or any(p.kind in OUT_PINS and part.nets.get(p.number) == net for part in large for p in part.symbol.pins)
    usual = LEFT if fed else RIGHT
    for side in (usual, (-usual[0], 0)):
        s = Shape(ends=[(net, net, 0, 0, (-side[0], 0))], look=(-side[0], 0), cost=0.0 if side == usual else 12.0)
        attach_name(s, sheet, net, 0, 0, side, framed=not large)
        shapes.append(s)
    return shapes


def symbol_shapes(net: str, negative: bool) -> list:
    """The one symbol of a supply that this block draws as a line."""
    way = DOWN if negative else UP
    s = Shape(rails=[(net, "negative" if negative else "supply", 0, 0, way)], ends=[(net, net, 0, 0, (0, -way[1]))])
    body, name = rail_boxes(net, 0, 0, way, True)
    s.solid |= nodes_in(body)
    s.print |= name_nodes(name, way)
    s.look = LEFT  # it is made here, so it had better stand to the right
    return [s]


FLAG_NAME = (-3.7, -3.7, 3.7, -2.5)  # the box of the text PWR_FLAG over the symbol


def reduce_two(sheet: Sheet, refs: list) -> tuple:
    """Two-ended parts joined to chains and groups: ``([Two], [refs of the other parts])``."""
    links, others = [], []
    for ref in sorted(refs, key=natural):
        part = sheet.parts[ref]
        if part.symbol.two_ended and len(set(part.nets.values())) == 2 and not part.connector:
            a, b = part.symbol.pins[0].number, part.symbol.pins[1].number
            links.append(Two("part", part.nets[a], part.nets[b], [a, b], ref))
        else:
            others.append(ref)
    fixed = {net for ref in others for net in sheet.parts[ref].nets.values()} | sheet.flags
    while True:
        pairs: dict = {}
        for two in links:
            pairs.setdefault((*sorted((two.a, two.b)), sheet.serves.get(two.refs()[0], ("",))[0]), []).append(two)
        group = next((g for g in pairs.values() if len(g) > 1), None)
        if group:
            a, b = group[0].a, group[0].b
            if sheet.level(a) < sheet.level(b):
                a, b = b, a
            members = []
            for two in sorted(group, key=lambda t: (hangs(sheet, t), t.key())):
                two = two if two.a == a else two.flipped()
                members += two.members if two.kind == "side" else [two]
            links = [t for t in links if t not in group] + [Two("side", a, b, members)]
            continue
        touching: dict = {}
        for two in links:
            touching.setdefault(two.a, []).append(two)
            touching.setdefault(two.b, []).append(two)
        chain = next(((net, both) for net, both in sorted(touching.items())
                      if sheet.roles[net] == "wire" and net not in fixed and len(both) == 2 and both[0] is not both[1]), None)
        if chain is None:
            return [part for two in links for part in in_rows(two)], others
        net, (one, two) = chain[0], sorted(chain[1], key=Two.key)
        one, two = one if one.b == net else one.flipped(), two if two.a == net else two.flipped()
        members = (one.members if one.kind == "series" else [one]) + (two.members if two.kind == "series" else [two])
        links = [t for t in links if t not in chain[1]] + [Two("series", one.a, two.b, members)]


def in_rows(two: Two, most: int = 7, long: int = 10) -> list:
    """A long row of parts between the same two nets, or a long string of parts such as LEDs, cut into pieces that fit the sheet."""
    parts = two.members
    if two.kind == "side" and any(part.kind == "series" and len(part.members) > long for part in parts):
        return [piece for part in parts for piece in in_rows(part)]
    limit = {"side": most, "series": long}.get(two.kind, len(parts))
    if len(parts) <= limit:
        return [two]
    size = math.ceil(len(parts) / math.ceil(len(parts) / limit))
    pieces = [parts[i: i + size] for i in range(0, len(parts), size)]
    return [piece[0] if len(piece) == 1 else Two("side", two.a, two.b, piece) if two.kind == "side" else Two("series", piece[0].a, piece[-1].b, piece) for piece in pieces]


# ------------------------------------------------------------------------------------------------ where the items stand

class Mask:
    """A set of nodes as one number per row and per column: quick to move and to compare."""

    def __init__(self, nodes: set, grow: int = 0) -> None:
        if grow:
            nodes = {(x + a, y + b) for x, y in nodes for a in range(-grow, grow + 1) for b in range(-grow, grow + 1)}
        self.x0, self.y0 = min(p[0] for p in nodes), min(p[1] for p in nodes)
        self.x1, self.y1 = max(p[0] for p in nodes), max(p[1] for p in nodes)
        rows, columns = {}, {}
        for x, y in nodes:
            rows[y] = rows.get(y, 0) | 1 << (x - self.x0)
            columns[x] = columns.get(x, 0) | 1 << (y - self.y0)
        self.rows, self.columns = sorted(rows.items()), sorted(columns.items())


class Item:
    """One thing that is placed as a whole, with the shapes it may take. Items move in steps of two nodes, so every shape is
    shifted until most of its pins stand on even nodes."""

    def __init__(self, key: str, shapes: list) -> None:
        self.key, self.shapes, self.masks, self.halos, self.cores = key, [], [], [], []
        for s in shapes:
            level = [e[3] % 2 for e in s.ends if e[4][0]]
            upright = [e[2] % 2 for e in s.ends if e[4][1]]
            shift = int(sum(upright) * 2 > len(upright)), int(sum(level) * 2 > len(level))
            s = s.moved(*shift) if any(shift) else s
            self.shapes.append(s)
            self.masks.append(Mask(s.solid | s.print))
            self.halos.append(Mask(s.solid | s.print, 1))
            self.cores.append(tuple(sum(p[i] for p in s.parts) / len(s.parts) if s.parts else 0 for i in (1, 2)))
        self.nets = {e[0] for s in self.shapes for e in s.ends}
        self.refs = {p[0] for p in self.shapes[0].parts}
        least = min(s.cost for s in self.shapes)
        self.usual = [k for k, s in enumerate(self.shapes) if s.cost < least + 5]  # tried more often than the others

    def middle(self, k: int) -> tuple:
        """The middle of a shape, relative to its origin, on even nodes."""
        m = self.masks[k]
        return (m.x0 + m.x1) // 4 * 2, (m.y0 + m.y1) // 4 * 2


def flow_pairs(sheet: Sheet, items: list) -> list:
    """``[(left, right)]``: what feeds an input of a part stands to its left, what hangs on its outputs to its right."""
    holders: dict = {}
    for item in items:
        for net in item.nets:
            holders.setdefault(net, set()).add(item.key)
    by_key = {item.key: item for item in items}
    signals = {n for n in holders if sheet.roles[n] in ("wire", "port", "line")}

    def reach(net: str, without: set) -> set:
        found, todo, seen = set(), [net], {net}
        while todo:
            for key in holders.get(todo.pop(), ()):
                if key in without or key in found:
                    continue
                found.add(key)
                for other in by_key[key].nets & signals - seen:
                    seen.add(other)
                    todo.append(other)
        return found

    def feeding(net: str) -> set:
        """What feeds a supply."""
        return {item.key for item in items if {item.key, *item.refs} & {*sheet.feeds.get(net, ())}}

    onward = {net: {key for key in holders[net] - feeding(net) if any(key in feeding(other) for other in by_key[key].nets - {net})}
              for net in signals if sheet.feeds.get(net)}  # the parts that lead a supply on to another one: they lie beside what takes it, not before
    pairs, labels = set(), {item.key for item in items if item.key.startswith("port ")}  # labels have their sides anyway
    for item in items:
        part = sheet.parts.get(item.key)
        if part is None or part.symbol.two_ended or len(part.symbol.pins) < 3 or part.connector:
            continue
        ins = {part.nets[p.number] for p in part.symbol.pins if p.kind in IN_PINS and p.number in part.nets} & signals
        ends = {part.nets[p.number] for p in part.symbol.pins if p.kind == "passive" and p.number in part.nets} if ins and len(part.symbol.pins) <= 4 else set()
        outs = {part.nets[p.number] for p in part.symbol.pins if p.kind in OUT_PINS and p.number in part.nets} | ends
        outs -= {net for net in outs if sheet.feeds.get(net) and not {*sheet.feeds[net]} & {*item.refs}}  # there a transistor or a board takes its supply
        left = set().union(*(reach(n, {item.key} | onward.get(n, set())) for n in sorted(ins))) - labels
        right = set().union(*(reach(n, {item.key} | feeding(n)) for n in sorted((outs & signals) - ins))) - labels  # not what else feeds that supply
        pairs |= {(key, item.key) for key in left - right} | {(item.key, key) for key in right - left}
    for net, (ref, *_) in sheet.feeds.items():
        source = next((item for item in items if ref == item.key or ref in item.refs), None)
        if source and net in signals:  # what a supply feeds stands to the right of the part it comes from, not what lies beside that
            pairs |= {(source.key, key) for key in holders[net] if key != source.key and not (by_key[key].nets - {net}) & source.nets}
            users = {key for key in holders[net] & set(sheet.parts)
                     if any(p.kind == "power_in" and sheet.parts[key].nets.get(p.number) == net for p in sheet.parts[key].symbol.pins)}
            pairs |= {(key, user) for user in users for key in holders[net] - users if by_key[key].nets == {net} and by_key[key].refs}  # its capacitors first
    return sorted((a, b) for a, b in pairs if (b, a) not in pairs)


def channels_of(sheet: Sheet, items: list) -> list:
    """The equal channels of a group, such as the filters of three sensors at one connector or the two amplifiers of a stereo signal:
    ``[[[numbers of a channel's items]]]``. A channel is what still hangs together without the symbols of the supplies and without the
    parts that the channels share: the large ones, the connectors or both, whichever leaves the most in equal channels."""
    def without(shared) -> list:
        apart: list = []
        for i, item in enumerate(items):
            if item.key.startswith("rail ") or item.key in sheet.parts and shared(sheet.parts[item.key]):
                continue
            nets = {net for net in item.nets if sheet.roles[net] != "line"}
            hit = [c for c in apart if nets & c[1]]
            apart = [c for c in apart if c not in hit] + [([n for c in hit for n in c[0]] + [i], nets.union(*(c[1] for c in hit)))]
        equal: dict = {}
        for numbers in sorted(sorted(c[0]) for c in apart if len(c[0]) > 1):
            equal.setdefault(pattern(sheet, [items[i] for i in numbers]), []).append(numbers)
        return [channels for channels in equal.values() if len(channels) > 1]

    found = [without(shared) for shared in (lambda part: len(part.symbol.pins) > 4, lambda part: part.connector, lambda part: len(part.symbol.pins) > 8,
                                            lambda part: part.connector or len(part.symbol.pins) > 4, lambda part: part.connector or len(part.symbol.pins) > 8)]
    return max(found, key=lambda channels: sum(len(numbers) for equal in channels for numbers in equal))


def fed_back(sheet: Sheet, items: list) -> list:
    """``[(amplifier, (net, items))]``: the amplifiers and comparators with a part between output and input, and what else is on these nets
    and leads on: no part to ground, but the plug of a load."""
    found, plug = [], {i for i, item in enumerate(items) if item.key in sheet.parts and sheet.parts[item.key].connector and len(sheet.parts[item.key].symbol.pins) > 1}
    for i, item in enumerate(items):
        ins, outs = signals_of(sheet, sheet.parts[item.key]) if item.key in sheet.parts else (set(), set())
        back = {j for j, other in enumerate(items) if other.refs and len(other.nets) == 2 and other.nets & outs and other.nets & ins
                and (other.key not in sheet.parts or sheet.parts[other.key].symbol.two_ended)}
        for net in sorted(ins | outs) if back else ():
            rest = [j for j, other in enumerate(items) if j not in back | {i} and net in other.nets and (len(other.nets) > 1 or not other.refs or j in plug)]
            found += [(i, (net, rest))] if rest else []
    return found


def ties_of(sheet: Sheet, items: list, channels: list) -> list:
    """What a reader wants to see together, as ``[(how, one, other)]`` with the numbers of the items. "over": two transistors through
    which one current flows, such as a half bridge. "level": two equal ones that both stand on ground. "near": two connectors for the
    same thing. "beside": a bypass capacitor and its chip, where the supply is a wire. "straight": an amplifier with feedback and what
    its signal comes from or goes to, see `fed_back`: this wire has no corner, the feedback goes round."""
    ends = {}
    for i, item in enumerate(items):
        channel = channel_of(sheet.parts[item.key]) if item.key in sheet.parts else None
        way = sheet.paths.drain(*channel, item.key) if channel else 0
        if way:
            ends[i] = channel if way > 0 else channel[::-1]
    ties = [("over", i, j) for i in ends for j in ends if i != j and ends[i][1] == ends[j][0] and sheet.roles[ends[j][0]] not in RAILS]
    if not channels:
        grounded: dict = {}
        for i, (_, below) in ends.items():
            if sheet.roles[below] in RAILS:
                grounded.setdefault(sheet.parts[items[i].key].symbol.name, []).append(i)
        ties += [("level", i, j) for equal in grounded.values() for i, j in zip(equal, equal[1:])]
    near = [("near", i, j) for i, one in enumerate(items) for j, two in enumerate(items[:i]) if mated(sheet, one, two)]
    ties += [("beside", i, j) for i, one in enumerate(items) for j, two in enumerate(items) if {sheet.serves.get(ref, ("",))[0] for ref in one.refs} == {two.key}]
    return ties + near + [("straight", i, others) for i, others in fed_back(sheet, items)]


GROUPS, ALIKE = 0.15, 0.25  # of all tries move several items as a whole, or the same item of all equal channels
USUAL = 0.75  # of the turned items get one of their usual shapes, the others any
#: at most, for two items that ought to stand one over the other, at one height, near each other
STACKED, UNEVEN, AWAY = 24.0, 10.0, 24.0
CROOKED = 6.0  # for the wire at an amplifier that goes round instead of its feedback
TOGETHER = 0.2  # for each node between a part and the middle of its block, where several blocks share a sheet
UNLIKE, ASKEW = 12.0, 40.0  # what an item costs that stands otherwise than its counterpart in an equal channel, and a channel out of line
BEND, CROSS, BLOCK, SHORT = 8.0, 14.0, 40.0, 4  # what a corner, a crossing and a thing in the way cost, in nodes of wire


class Placement:
    """Simulated annealing of one connected group on the lattice of every second node."""

    def __init__(self, items: list, wide: int, high: int, seed: int, flow: list, channels: list, at: list | None = None, ties: list = (),
                 homes: list = ()) -> None:
        self.items, self.wide, self.high, self.random, self.channels, self.ties, self.homes = items, wide, high, random.Random(seed), channels, ties, homes
        self.rows, self.columns = [0] * high, [0] * wide
        self.at: list = [None] * len(items)  # (shape number, x, y)
        self.holders: dict = {}
        for i, item in enumerate(items):
            for net in sorted(item.nets):
                self.holders.setdefault(net, []).append(i)
        self.costs: dict = {}
        self.routes: dict = {}
        self.spans: dict = {}  # net -> the box around its wires
        self.crossed = 0
        number = {item.key: i for i, item in enumerate(items)}
        self.flow = [(number[a], number[b]) for a, b in flow]
        if at:  # goes on from what another search found
            for i, place in enumerate(at):
                if not self.fits(i, *place):
                    raise ValueError("the places of the other group do not fit")
                self.at[i] = place
                self.toggle(i)
        else:
            self.start()

    # what stands where
    def fits(self, i: int, k: int, x: int, y: int) -> bool:
        mask, halo, rows = self.items[i].masks[k], self.items[i].halos[k], self.rows
        if x + mask.x0 < 0 or y + mask.y0 < 0 or x + mask.x1 >= self.wide or y + mask.y1 >= self.high:
            return False
        left = x + halo.x0
        for dy, bits in halo.rows:
            row = y + dy
            if 0 <= row < self.high and rows[row] & (bits << left if left >= 0 else bits >> -left):
                return False
        return True

    def toggle(self, i: int) -> None:
        k, x, y = self.at[i]
        mask = self.items[i].masks[k]
        for dy, bits in mask.rows:
            self.rows[y + dy] ^= bits << (x + mask.x0)
        for dx, bits in mask.columns:
            self.columns[x + dx] ^= bits << (y + mask.y0)

    def hidden(self, x1: int, y1: int, x2: int, y2: int) -> bool:
        """Whether something stands between the two points of a straight line."""
        if y1 == y2:
            a, b, line = min(x1, x2), max(x1, x2), self.rows[y1]
        else:
            a, b, line = min(y1, y2), max(y1, y2), self.columns[x1]
        return b - a > 1 and bool(line >> (a + 1) & ((1 << (b - a - 1)) - 1))

    # what the wires would cost
    def ends(self, net: str) -> list:
        """The groups of joined points of a net: ``[[(x, y, outward)]]``."""
        groups = []
        for i in self.holders[net]:
            k, x, y = self.at[i]
            found: dict = {}
            for n, group, ex, ey, out in self.items[i].shapes[k].ends:
                if n == net:
                    found.setdefault(group, []).append((x + ex, y + ey, out))
            groups += found.values()
        return groups

    def link(self, p: tuple, q: tuple, corner: float) -> tuple:
        """``(cost, lines)`` of a wire between two ends by the best of the usual patterns; leaving a pin sideways is a corner."""
        (x1, y1, o1), (x2, y2, o2) = p, q
        dx, dy = x2 - x1, y2 - y1
        length = abs(dx) + abs(dy)
        if not length:
            return 3.0 * SHORT, ()
        if length < SHORT:
            length = SHORT + 2 * (SHORT - length)
        sx, sy = (dx > 0) - (dx < 0), (dy > 0) - (dy < 0)

        def pins(first: tuple, last: tuple) -> float:
            cost = 0.0
            if first != o1:
                cost += 4 * BEND if first == (-o1[0], -o1[1]) else corner
            if last != (-o2[0], -o2[1]):
                cost += 4 * BEND if last == o2 else corner
            return cost

        if not dx or not dy:
            return length + pins((sx, sy), (sx, sy)) + BLOCK * self.hidden(x1, y1, x2, y2), ((x1, y1, x2, y2),)
        best, lines = 1e9, ()
        for first, (cx, cy) in (((sx, 0), (x2, y1)), ((0, sy), (x1, y2))):
            last = (0, sy) if first[0] else (sx, 0)
            cost = length + BEND + pins(first, last) + BLOCK * (
                (self.rows[cy] >> cx & 1) + self.hidden(x1, y1, cx, cy) + self.hidden(cx, cy, x2, y2))
            if cost < best:
                best, lines = cost, ((x1, y1, cx, cy), (cx, cy, x2, y2))
        for way in ((sx, 0), (0, sy)):  # a step: out, across, in
            cost = length + 2 * BEND + pins(way, way)
            if cost >= best:
                continue
            if way[0]:
                m = (x1 + x2) // 2
                path = ((x1, y1, m, y1), (m, y1, m, y2), (m, y2, x2, y2))
            else:
                m = (y1 + y2) // 2
                path = ((x1, y1, x1, m), (x1, m, x2, m), (x2, m, x2, y2))
            cost += BLOCK * sum(self.hidden(*line) for line in path)
            if cost < best:
                best, lines = cost, path
        return best, lines

    def route(self, net: str) -> tuple:
        """``(cost, lines)`` of a net: its groups joined one after the other to the nearest."""
        groups = self.ends(net)
        if len(groups) < 2:
            return 0.0, ()
        if len(groups) == 2:
            _, p, q = min(((abs(p[0] - q[0]) + abs(p[1] - q[1]), p, q) for q in groups[1] for p in groups[0]), key=lambda t: t[0])
            return self.link(p, q, 0.8 * BEND)
        joined, rest = list(groups[0]), groups[1:]
        total, lines = 0.0, []
        near = [min((abs(p[0] - q[0]) + abs(p[1] - q[1]), j, i) for j, q in enumerate(group) for i, p in enumerate(joined)) for group in rest]
        while rest:  # ``near``: of every group that is left the distance, its own end, and the joined one that is the nearest
            r = min(range(len(rest)), key=lambda k: near[k][0])
            _, j, i = near.pop(r)
            group = rest.pop(r)
            cost, path = self.link(joined[i], group[j], 1.0)
            total += cost
            lines += path
            for k, other in enumerate(rest):
                for j, (qx, qy, _) in enumerate(other):
                    for i, (px, py, _) in enumerate(group, len(joined)):
                        if (abs(px - qx) + abs(py - qy), j) < near[k][:2]:
                            near[k] = abs(px - qx) + abs(py - qy), j, i
            joined += group
        # what hangs from above and what stands below belong on one line, as in a divider
        above = [e[0] for g in groups for e in g if e[2] == DOWN]
        below = [e[0] for g in groups for e in g if e[2] == UP]
        if above and below:
            total += min(20, 2.5 * min(abs(a - b) for a in above for b in below))
        return total, tuple(lines)

    @staticmethod
    def crossings(one: tuple, two: tuple) -> int:
        n = 0
        for ax, ay, bx, by in one:
            flat = ay == by
            if ax > bx:
                ax, bx = bx, ax
            if ay > by:
                ay, by = by, ay
            for cx, cy, dx, dy in two:
                if flat:
                    if cy == dy:
                        if cy == ay and ax < max(cx, dx) and min(cx, dx) < bx:
                            n += 3  # one on the other
                    elif ax < cx < bx and min(cy, dy) <= ay <= max(cy, dy):
                        n += 1
                elif cx == dx:
                    if cx == ax and ay < max(cy, dy) and min(cy, dy) < by:
                        n += 3
                elif ay < cy < by and min(cx, dx) <= ax <= max(cx, dx):
                    n += 1
        return n

    def heights(self, i: int, net: str) -> set:
        """The rows in which an item has a lying end of a net."""
        k, _, y = self.at[i]
        return {y + ey for name, _, _, ey, out in self.items[i].shapes[k].ends if name == net and out[0]}

    def order(self) -> float:
        """What the drawing costs beside its wires: its size and shape, the way its parts stand, and what is on the wrong side."""
        x0 = y0 = 10 ** 6
        x1 = y1 = -1
        total, looks = 0.0, []
        for item, (k, x, y) in zip(self.items, self.at):
            s, m = item.shapes[k], item.masks[k]
            x0, y0, x1, y1 = min(x0, x + m.x0), min(y0, y + m.y0), max(x1, x + m.x1), max(y1, y + m.y1)
            total += s.cost
            if s.look:
                looks.append((s.look, x, 0.8 if s.parts else 0.4 if s.labels else 0.15))
        w, h = x1 - x0, y1 - y0
        total += 0.35 * (w + h) + 6 * max(0, w - 196) + 6 * max(0, h - 108) + 0.4 * max(0, h - 0.62 * w)
        for look, x, weight in looks:  # connectors and labels stand at the edge, a supply that is made here to the right
            total += weight * ((x - x0) if look == RIGHT else (x1 - x) if look == LEFT else 0)
        for a, b in self.flow:
            (ka, xa, _), (kb, xb, _) = self.at[a], self.at[b]
            back = xa + self.items[a].cores[ka][0] - xb - self.items[b].cores[kb][0]
            if back > 0:
                total += 4 + back
        for how, a, b in self.ties:
            if how == "straight":
                net, others = b
                total += CROOKED * all(self.heights(a, net).isdisjoint(self.heights(other, net)) for other in others)
                continue
            (ka, xa, ya), (kb, xb, yb) = self.at[a], self.at[b]
            (cxa, cya), (cxb, cyb) = self.items[a].cores[ka], self.items[b].cores[kb]
            dx, dy = abs(xa + cxa - xb - cxb), yb + cyb - ya - cya
            total += (min(STACKED, 3 * dx + (0 if dy > 0 else STACKED)) if how == "over" else min(UNEVEN, abs(dy)) if how == "level" else
                      min(AWAY, 0.5 * (dx + abs(dy))) if how == "near" else dx + abs(dy))
        for home in self.homes:
            xs, ys = [self.at[i][1] for i in home], [self.at[i][2] for i in home]
            x, y = sum(xs) / len(xs), sum(ys) / len(ys)
            total += TOGETHER * (math.fsum(abs(v - x) for v in xs) + math.fsum(abs(v - y) for v in ys) / 2)
        for first, *others in self.channels:
            _, x0, y0 = self.at[first[0]]
            for other in others:
                _, x1, y1 = self.at[other[0]]
                total += ASKEW * (x0 != x1 and y0 != y1)
                for a, b in zip(first, other):
                    (ka, xa, ya), (kb, xb, yb) = self.at[a], self.at[b]
                    total += UNLIKE * (ka != kb or xa - x0 != xb - x1 or ya - y0 != yb - y1)
        return total

    def lay(self, net: str) -> None:
        """Finds the wires of a net again and the box around them."""
        self.costs[net], lines = self.route(net)
        self.routes[net] = lines
        xs, ys = [v for line in lines for v in (line[0], line[2])], [v for line in lines for v in (line[1], line[3])]
        self.spans[net] = (min(xs), min(ys), max(xs), max(ys)) if lines else (0, 0, -1, -1)

    def refresh(self) -> float:
        for net in self.holders:
            self.lay(net)
        names = list(self.holders)
        self.crossed = sum(self.crossings(self.routes[a], self.routes[b]) for i, a in enumerate(names) for b in names[i + 1:])
        return math.fsum(self.costs.values()) + CROSS * self.crossed + self.order()

    # the search
    def start(self) -> None:
        """A first place for every item, near what it is joined to."""
        items, placed = self.items, []
        left = sorted(range(len(items)), key=lambda i: (-len(items[i].nets), items[i].key))
        while left:
            def bonds(j: int) -> tuple:
                return sum(1 for k in placed for n in items[j].nets if n in items[k].nets), len(items[j].nets), -j

            i = max(left, key=bonds) if placed else left[0]
            left.remove(i)
            near = [self.at[k] for k in placed if items[k].nets & items[i].nets]
            tx = sum(a[1] for a in near) // len(near) if near else self.wide // 2
            ty = sum(a[2] for a in near) // len(near) if near else self.high // 2
            for ring in range(0, 160, 4):
                spots = [(tx + dx, ty + dy) for dx in range(-ring, ring + 1, 4) for dy in range(-ring, ring + 1, 4) if max(abs(dx), abs(dy)) == ring]
                self.random.shuffle(spots)
                for x, y in spots:
                    count = len(items[i].shapes)
                    k = 0 if count == 2 and self.random.random() < 0.7 else self.random.randrange(count)
                    x, y = x // 2 * 2, y // 2 * 2
                    if self.fits(i, k, x, y):
                        self.at[i] = (k, x, y)
                        break
                if self.at[i]:
                    break
            if not self.at[i]:
                raise ValueError(f"{items[i].key} and what is joined to it find no room on an A4 sheet: divide the block")
            self.toggle(i)
            placed.append(i)

    def propose(self, i: int) -> tuple:
        rnd, item = self.random, self.items[i]
        k, x, y = self.at[i]
        pick, other = rnd.random(), rnd.choice(item.usual) if rnd.random() < USUAL else rnd.randrange(len(item.shapes))
        if pick < 0.5 and item.nets:  # in line with an end it is joined to
            k = other if rnd.random() < 0.5 else k
            net, _, ex, ey, out = rnd.choice(item.shapes[k].ends)
            others = [j for j in self.holders[net] if j != i]
            if others:
                j = rnd.choice(others)
                kj, xj, yj = self.at[j]
                _, _, fx, fy, away = rnd.choice([e for e in self.items[j].shapes[kj].ends if e[0] == net])
                gap = rnd.choice((2, 4, 4, 6, 6, 8, 10, 14))
                back = (-away[0], -away[1])
                way = rnd.choice((out, out, back, back, RIGHT, LEFT, UP, DOWN))
                return k, xj + fx - way[0] * gap - ex, yj + fy - way[1] * gap - ey
        if pick < 0.88:
            r = rnd.choice((2, 2, 4, 8, 16))
            return k, x + rnd.randrange(-r, r + 1, 2), y + rnd.randrange(-r, r + 1, 2)
        (ax, ay), (bx, by) = item.middle(k), item.middle(other)
        return other, x + ax - bx, y + ay - by

    def together(self) -> tuple:
        """``(items, their new places)``: a part with some of what hangs on it, or everything beyond a line, moved as a whole."""
        rnd, n = self.random, len(self.items)
        i, along = rnd.randrange(n), rnd.random() < 0.5
        step = rnd.choice((-8, -4, -2, 2, 4, 8))
        dx, dy = (step, 0) if along else (0, step)
        if rnd.random() < 0.5:
            line, beyond = self.at[i][1 if along else 2], rnd.random() < 0.5
            chosen = [j for j in range(n) if (self.at[j][1 if along else 2] >= line) == beyond]
        else:
            chosen, most = [i], rnd.randrange(2, max(3, n // 2 + 2))
            for j in chosen:
                for net in sorted(self.items[j].nets):
                    chosen += [k for k in self.holders[net] if k not in chosen and rnd.random() < 0.6]
                if len(chosen) >= most:
                    break
            dx, dy = dx + (rnd.choice((-4, -2, 0, 2, 4)) if dy else 0), dy + (rnd.choice((-4, -2, 0, 2, 4)) if dx and along else 0)
        return chosen, [(k, x + dx, y + dy) for k, x, y in (self.at[j] for j in chosen)]

    def alike(self) -> tuple:
        """``(items, their new places)``: the same item of all equal channels moved in the same way, or all channels drawn like one of
        them, where they are or at even distances."""
        rnd, channels = self.random, self.random.choice(self.channels)
        own = rnd.randrange(len(channels))
        model, corners = channels[own], [self.at[c[0]][1:] for c in channels]  # a channel is where its first item is
        x0, y0 = corners[own]
        if rnd.random() < 0.7:
            m = rnd.randrange(len(model))
            k, x, y = self.propose(model[m])
            return [c[m] for c in channels], [(k, x + cx - x0, y + cy - y0) for cx, cy in corners]
        if rnd.random() < 0.6:
            step = rnd.choice((-1, 1, 1)) * rnd.randrange(8, 34, 2)
            dx, dy = (step, 0) if rnd.random() < 0.3 else (0, step)
            corners = [(x0 + (n - own) * dx, y0 + (n - own) * dy) for n in range(len(channels))]
        places = [self.at[i] for i in model]
        return [i for c in channels for i in c], [(k, x + cx - x0, y + cy - y0) for cx, cy in corners for k, x, y in places]

    def run(self, steps: int, hot: float, cold: float) -> float:
        rnd, n = self.random, len(self.items)
        if n == 1:
            item = self.items[0]
            k = min(range(len(item.shapes)), key=lambda k: item.shapes[k].cost)
            self.at[0] = (k, *self.at[0][1:])
            return self.refresh()
        cost = self.refresh()
        best, keep = cost, list(self.at)
        for step in range(steps):
            heat = hot * (cold / hot) ** (step / steps)
            pick = rnd.random()
            if pick < GROUPS and n > 2:
                chosen, wishes = self.together()
                if not chosen or len(chosen) == n:
                    continue
            elif pick < GROUPS + 0.08:
                chosen = rnd.sample(range(n), 2)
                (ka, xa, ya), (kb, xb, yb) = self.at[chosen[0]], self.at[chosen[1]]
                wishes = [(ka, xb, yb), (kb, xa, ya)]
            elif self.channels and pick < GROUPS + 0.08 + ALIKE:
                chosen, wishes = self.alike()
            else:
                chosen = [rnd.randrange(n)]
                wishes = [self.propose(chosen[0])]
            before = [self.at[i] for i in chosen]
            if wishes == before or any((x | y) & 1 for _, x, y in wishes):
                continue
            if len(chosen) == 1:  # most tries end here: something stands in the way that is not the part itself
                i, (k, x, y), (kb, xb, yb) = chosen[0], wishes[0], before[0]
                new, own = self.items[i].halos[k], self.items[i].masks[kb]
                apart = x + new.x0 > xb + own.x1 or x + new.x1 < xb + own.x0 or y + new.y0 > yb + own.y1 or y + new.y1 < yb + own.y0
                if apart and not self.fits(i, k, x, y):
                    continue
            for i in chosen:
                self.toggle(i)
            done = []
            for i, wish in zip(chosen, wishes):
                if not self.fits(i, *wish):
                    break
                self.at[i] = wish
                self.toggle(i)
                done.append(i)
            if len(done) == len(chosen):
                old = self.crossed
                new, costs, routes, spans = self.after(chosen, before)
                if new <= cost or rnd.random() < math.exp((cost - new) / heat):
                    cost = new
                    if cost < best - 1e-9:
                        best, keep = cost, list(self.at)
                    continue
                self.costs.update(costs)
                self.routes.update(routes)
                self.spans.update(spans)
                self.crossed = old
            for i in done:
                self.toggle(i)
            for i, was in zip(chosen, before):
                self.at[i] = was
                self.toggle(i)
        for i in range(n):
            self.toggle(i)
        self.at = keep
        for i in range(n):
            self.toggle(i)
        return self.refresh()

    def after(self, chosen: list, before: list) -> tuple:
        """The cost after ``chosen`` moved, and what to put back if it is not kept: their nets, and those whose wire runs through
        an old or a new place, are drawn again."""
        touched = {net for i in chosen for net in self.items[i].nets}
        boxes, routes, spans = [], self.routes, self.spans
        for i, was in zip(chosen, before):
            for k, x, y in (was, self.at[i]):
                m = self.items[i].masks[k]
                boxes.append((x + m.x0, y + m.y0, x + m.x1, y + m.y1))
        for net, (nx0, ny0, nx1, ny1) in spans.items():
            if net in touched:
                continue
            near = [b for b in boxes if nx0 <= b[2] and nx1 >= b[0] and ny0 <= b[3] and ny1 >= b[1]]
            if near and any((ax if ax < bx else bx) <= x1 and (ax if ax > bx else bx) >= x0 and (ay if ay < by else by) <= y1 and (ay if ay > by else by) >= y0
                            for ax, ay, bx, by in routes[net] for x0, y0, x1, y1 in near):
                touched.add(net)
        old = {n: self.costs[n] for n in touched}, {n: routes[n] for n in touched}, {n: spans[n] for n in touched}
        self.crossed -= self.met(touched)
        for net in touched:
            self.lay(net)
        self.crossed += self.met(touched)
        return (math.fsum(self.costs.values()) + CROSS * self.crossed + self.order(), *old)

    def met(self, touched: set) -> int:
        """How often the wires of these nets cross those of any net."""
        total, routes, spans, crossings = 0, self.routes, self.spans, self.crossings
        for a in touched:
            ax0, ay0, ax1, ay1 = spans[a]
            for b, (bx0, by0, bx1, by1) in spans.items():
                if ax0 <= bx1 and bx0 <= ax1 and ay0 <= by1 and by0 <= ay1 and b != a and (a < b or b not in touched):
                    total += crossings(routes[a], routes[b])
        return total

    def shape(self) -> Shape:
        whole = Shape()
        for i, (item, (k, x, y)) in enumerate(zip(self.items, self.at)):
            one = item.shapes[k].moved(x, y)
            one.ends = [(net, (i, group), *rest) for net, group, *rest in one.ends]
            whole.add(one)
        return whole


# ------------------------------------------------------------------------------------------------ the wires

STEP, TURN_COST, OVER, PRINT, NEAR, SIDE, TWIN = 2, 14, 34, 40, 3, 9, 8
FAR = 160  # what a node of a text costs a wire once the text has found no better place
FLAT, STEEP = 1 | 4, 2 | 8  # the bits of a wire that passes through a node: to the right and left, down and up
LOST = 1e6


class Wiring:
    """Right-angled wires on the node grid, found one net after the other and then improved round by round."""

    def __init__(self, shape: Shape, wide: int, high: int) -> None:
        self.wide, self.high, self.text, self.print = wide, high, shape.print, PRINT
        self.wall = dict.fromkeys(shape.solid)  # node -> the net that may use it, None for no net
        self.at: dict = {}  # node -> {net: bits of the directions in which its wires leave}
        self.fixed: dict = {}
        for net, *line in shape.wires:
            path = run_of(*line)
            for node in path:
                self.wall[node] = net
            self.fixed.setdefault(net, []).append(path)
            self.draw(net, path)
        points: dict = {}
        self.out = {(x, y): WAYS.index(out) for _, _, x, y, out in shape.ends}
        for net, group, x, y, _ in shape.ends:
            self.wall[(x, y)] = net
            points.setdefault((net, group), set()).add((x, y))
        for net, x, y in [(r[0], r[2], r[3]) for r in shape.rails + shape.labels] + shape.flags:
            self.wall[(x, y)] = net
        self.groups: dict = {}
        for (net, _), nodes in points.items():
            grown = True
            while grown:  # the drawn wires that touch the ends belong to them
                more = [path for path in self.fixed.get(net, []) if nodes & set(path) and not set(path) <= nodes]
                nodes |= {node for path in more for node in path}
                grown = bool(more)
            self.groups.setdefault(net, []).append(nodes)
        self.paths: dict = {}
        self.costs: dict = {}

    def draw(self, net: str, path: list, remove: bool = False) -> None:
        for (x1, y1), (x2, y2) in zip(path, path[1:]):
            way = WAYS.index((x2 - x1, y2 - y1))
            for node, bit in (((x1, y1), 1 << way), ((x2, y2), 1 << (way + 2) % 4)):
                here = self.at.setdefault(node, {})
                bits = here.get(net, 0) & ~bit if remove else here.get(net, 0) | bit
                if bits:
                    here[net] = bits
                else:
                    here.pop(net, None)
                    if not here:
                        del self.at[node]

    def twin(self, net: str, node: tuple) -> bool:
        """Whether a joint of the net here would stand one node from another one, whose dot it would run into, or from the end of a pin."""
        here = self.at.get(node, {}).get(net, 0)
        beside = [(node[0] + dx, node[1] + dy) for way, (dx, dy) in enumerate(WAYS) if here >> way & 1]
        return any(bin(self.at[p][net]).count("1") + (p in self.out) >= 3 or p in self.out and node not in self.out for p in beside)

    def search(self, net: str, start: set, goal: set) -> tuple | None:
        """``(cost, nodes)`` of the cheapest way from one group to another."""
        wall, at, text, exits = self.wall, self.at, self.text, self.out
        gx0, gx1 = min(p[0] for p in goal), max(p[0] for p in goal)
        gy0, gy1 = min(p[1] for p in goal), max(p[1] for p in goal)

        def left(x: int, y: int) -> int:
            return STEP * (max(gx0 - x, 0, x - gx1) + max(gy0 - y, 0, y - gy1))

        heap, seen, came = [], {}, {}
        for node in sorted(start):
            here = at.get(node, {})
            if any(n != net for n in here):
                continue
            bits = here.get(net, 0)
            joint = 10 if bin(bits).count("1") >= 3 else TWIN if self.twin(net, node) else 0  # four wires in one point are easily misread
            for d in range(4):
                if bits >> d & 1:
                    continue
                base = joint + (SIDE if not bits and exits.get(node, d) != d else 0)
                seen[(node, d)] = base
                heapq.heappush(heap, (base + left(*node), base, node, d))
        while heap:
            _, cost, node, d = heapq.heappop(heap)
            state = (node, d)
            if seen.get(state, LOST) < cost:
                continue
            if node in goal and state in came:
                path = [node]
                while state in came:
                    state = came[state]
                    path.append(state[0])
                return cost, path[::-1]
            crossing = any(n != net for n in at.get(node, ()))
            for turn in ((0, 1, 3) if state in came and not crossing else (0,)):
                way = (d + turn) % 4
                dx, dy = WAYS[way]
                new = nx, ny = node[0] + dx, node[1] + dy
                if not (0 <= nx < self.wide and 0 <= ny < self.high) or wall.get(new, net) != net:
                    continue
                price, final, other = cost + STEP + (TURN_COST if turn else 0), new in goal, at.get(new)
                if other:
                    if net in other and not final and new not in start:
                        continue
                    strange = [bits for n, bits in other.items() if n != net]
                    if strange and (final or any(bits != (STEEP if dx else FLAT) for bits in strange)):
                        continue
                    price += OVER * len(strange)
                if new in text:
                    price += self.print
                if final and not other and exits.get(new, (way + 2) % 4) != (way + 2) % 4:
                    price += SIDE
                elif final and self.twin(net, new):
                    price += TWIN
                for side in ((nx + dy, ny + dx), (nx - dy, ny - dx)):
                    beside = at.get(side)
                    if beside and any(n != net and bits & (FLAT if dx else STEEP) for n, bits in beside.items()):
                        price += NEAR
                    if side in wall and wall[side] != net:
                        price += 3
                if price < seen.get((new, way), LOST):
                    seen[(new, way)] = price
                    came[(new, way)] = state
                    heapq.heappush(heap, (price + left(nx, ny), price, new, way))
        return None

    def connect(self, net: str) -> float:
        """Wires that join the groups of ``net``: their cost, or ``LOST`` when one stays apart."""
        joined, *rest = [set(g) for g in self.groups[net]]
        total, self.paths[net] = 0.0, []
        while rest:
            found = self.search(net, joined, set().union(*rest))
            if found is None:
                self.clear(net)
                return LOST
            cost, path = found
            total += cost
            self.draw(net, path)
            self.paths[net].append(path)
            joined |= set(path).union(*(g for g in rest if g & set(path)))
            rest = [g for g in rest if not g & joined]
        return total

    def clear(self, net: str) -> None:
        for path in self.paths.get(net, ()):
            self.draw(net, path, remove=True)
        self.paths[net] = []
        for path in self.fixed.get(net, ()):
            self.draw(net, path)

    def run(self, rounds: int = 4) -> float:
        def size(net: str) -> int:
            nodes = [min(g) for g in self.groups[net]]
            return sum(max(p[i] for p in nodes) - min(p[i] for p in nodes) for i in (0, 1))

        todo = sorted((net for net, groups in self.groups.items() if len(groups) > 1), key=lambda n: (size(n), n))
        for net in todo:
            self.costs[net] = self.connect(net)
        for _ in range(rounds):
            before = math.fsum(self.costs.values())
            for net in sorted(todo, key=lambda n: (-self.costs[n], n)):
                self.clear(net)
                self.costs[net] = self.connect(net)
            if math.fsum(self.costs.values()) >= before:
                break
        return math.fsum(self.costs.values())

    def around(self, text: set) -> float:
        """Another way for the wires that cross ``text``, the names where they stand in the end: now with a wide berth to it."""
        self.text, self.print = text, FAR
        crossing = [net for net, paths in self.paths.items() if any(not text.isdisjoint(path) for path in paths)]
        for net in crossing:
            self.clear(net)
        for net in sorted(crossing, key=lambda n: (self.costs[n], n)):
            self.costs[net] = self.connect(net)
        return math.fsum(self.costs.values())

    def lines(self, stops: dict) -> tuple:
        """``(wires, junctions)``: straight pieces between pins, corners and joints; ``stops``: node -> number of pins there."""
        wires, dots, nets = [], [], {}
        for node, here in self.at.items():
            for net, bits in here.items():
                nets.setdefault(net, {})[node] = bits
        for net, nodes in sorted(nets.items()):
            for node, bits in sorted(nodes.items()):
                if bin(bits).count("1") + stops.get(node, 0) >= 3:
                    dots.append(node)
                for way in (0, 1):  # to the right and down
                    if not bits >> way & 1 or bits in (FLAT, STEEP) and node not in stops:
                        continue
                    (x, y), (dx, dy) = node, WAYS[way]
                    while True:
                        x, y = x + dx, y + dy
                        if (x, y) in stops or nodes[(x, y)] not in (FLAT, STEEP):
                            break
                    wires.append((net, *node, x, y))
        return wires, dots


# ------------------------------------------------------------------------------------------------ a finished sheet

@dataclass
class Drawing:
    """A block as drawn, in nodes from the upper left corner of its area."""

    shape: Shape
    wires: list  # (net, x1, y1, x2, y2)
    dots: list
    size: tuple
    cost: float = 0.0
    clashes: int = 0  # texts that still touch something
    bad: list = field(default_factory=list)  # nets better shown by their name
    at: list = field(default_factory=list)  # the places Placement found, to go on from there
    shift: tuple = (0, 0)  # from those places to these
    nameless: int = 0  # wires whose name found no place
    foot: tuple | None = None  # where a note beside the row of flags has room

    def moved(self, dx: int, dy: int) -> Drawing:
        return Drawing(self.shape.moved(dx, dy), [(n, a + dx, b + dy, c + dx, d + dy) for n, a, b, c, d in self.wires],
                       [(x + dx, y + dy) for x, y in self.dots], self.size, self.cost, self.clashes, self.bad)

    def add(self, other: Drawing) -> None:
        self.shape.add(other.shape)
        for name in ("wires", "dots", "cost", "clashes", "bad"):
            setattr(self, name, getattr(self, name) + getattr(other, name))


def pins_at(sheet: Sheet, shape: Shape) -> dict:
    """``{node: how many parts and supply symbols end there}``."""
    nodes: dict = {}
    for ref, x, y, rot, mirror in shape.parts:
        for px, py in {end for end, _ in sheet.parts[ref].symbol.placed(rot, mirror)[0].values()}:
            nodes[(x + px, y + py)] = nodes.get((x + px, y + py), 0) + 1
    for x, y in [(r[2], r[3]) for r in shape.rails] + [f[1:] for f in shape.flags]:
        nodes[(x, y)] = nodes.get((x, y), 0) + 1
    for label in shape.labels:
        nodes.setdefault((label[2], label[3]), 0)
    return nodes


def close(one: list, two: list, apart: float) -> int:
    """How many boxes of ``one`` come nearer to one of ``two`` than ``apart`` nodes sideways or a fifth of a node in height."""
    return sum(1 for a in one for b in two if a[0] < b[2] + apart and b[0] < a[2] + apart and a[1] < b[3] + 0.2 and b[1] < a[3] + 0.2)


def settle_texts(sheet: Sheet, shape: Shape, wires: list) -> tuple:
    """References and values moved off the wires that were found after them, and away from each other: ``(how many still touch
    something, how many stand so close beside another that the two read as one)``."""
    lines = {node for _, *line in wires for node in run_of(*line)}
    names = set()
    for net, role, x, y, way in shape.rails:
        box = rail_boxes(net, x, y, way, is_named(net, role, way))[1]
        names |= name_nodes(box, way) if box else set()
    for net, role, x, y, way in shape.labels:
        names |= nodes_in(label_box(x, y, way, net, False), 0.1) if role == "tag" else set()
    for ref, x, y, rot, mirror in shape.parts:
        symbol = sheet.parts[ref].symbol
        names |= {(x + nx, y + ny) for nx, ny in symbol.numbers(rot, mirror)}
    marks, mine = printed(sheet, shape), {}
    for text in shape.texts:
        mine.setdefault(text.owner, []).append(text)

    def price(ref: str, boxes: list) -> float:
        others = [t.box for r, texts in mine.items() if r != ref for t in texts]
        return (10 * touched(boxes, shape.solid, lines | names) + meet(((), boxes), marks) / 4 + 30 * close(boxes, others, 0.3) + 6 * close(boxes, others, 2)
                + min(2, 0.4 * len(set().union(*(nodes_in(box, 0.6) for box in boxes)) & (lines | names))))

    for _ in range(3):
        changed = False
        for ref, x, y, rot, mirror in sorted(shape.parts, key=lambda p: natural(p[0])):
            now = [t.box for t in mine.get(ref, ())]
            if not now or not price(ref, now):
                continue
            part = sheet.parts[ref]
            pins, body = part.symbol.placed(rot, mirror)
            places = text_places(part, body, {out for _, out in pins.values()})
            boxes = [[shifted(b, x, y) for b in boxes_at(text_lines(part), place)] for place in places]
            k = min(range(len(places)), key=lambda k: price(ref, boxes[k]) + 0.4 * k)
            if boxes[k] != now:
                changed = True
                for text, (tx, ty, justify), box in zip(mine[ref], places[k], boxes[k]):
                    text.x, text.y, text.justify, text.box = tx + x, ty + y, justify, box
        if not changed:
            break
    shape.print = names | covered([t.box for t in shape.texts])
    clashes = sum(1 for net, role, x, y, way in shape.rails if is_named(net, role, way) and nodes_in(rail_boxes(net, x, y, way, True)[1], 0) & lines)
    clashes += sum(1 for net, role, x, y, way in shape.labels if role == "tag" and nodes_in(label_box(x, y, way, net, False), 0) & lines)
    beside = 0
    for ref, texts in mine.items():
        boxes, others = [t.box for t in texts], [t.box for t in shape.texts if t.owner != ref]
        clashes += bool(touched(boxes, shape.solid, lines | names) or meet(((), boxes), marks) >= COVERED or close(boxes, others, 0.3))
        beside += bool(close(boxes, others, 2))
    return clashes, beside


def name_room(net: str) -> int:
    """How many nodes long the name of a net is on its wire."""
    return math.ceil(text_width(net) / CELL + 0.6)


def straight(wires: list, net: str) -> list:
    """The straight lines of a net, whatever joins them on their way: ``[(upright, row or column, first, last)]``."""
    pieces: dict = {}
    for name, x1, y1, x2, y2 in wires:
        if name == net:
            pieces.setdefault((y1 != y2, x1 if y1 != y2 else y1), []).append((min(y1, y2), max(y1, y2)) if y1 != y2 else (min(x1, x2), max(x1, x2)))
    out = []
    for (upright, at), parts in sorted(pieces.items()):
        for a, b in sorted(parts):
            if out and out[-1][:2] == [upright, at] and a <= out[-1][3]:
                out[-1][3] = max(b, out[-1][3])
            else:
                out.append([upright, at, a, b])
    return out


def nameless(sheet: Sheet, shape: Shape, wires: list, nets: set) -> list:
    """Those of ``nets`` that are drawn as wires and have no name on them yet."""
    named = {label[0] for label in shape.labels if label[1] in ("name", "tag")}
    return sorted(net for net in nets & {w[0] for w in wires} if sheet.roles[net] == "wire" and net not in named)


def name_wires(sheet: Sheet, shape: Shape, wires: list, dots: list = ()) -> tuple:
    """The names of the nets in ``sheet.names``, then those of ``sheet.also``, written on their wires where they cover nothing, rather not
    over a joint nor where a symbol of ground would have its own name: ``(how many lie on their side, how many of the first found no
    place)``. A net whose PWR_FLAG stands elsewhere gets its name in any case."""
    lines, lying, missing = {node for _, *line in wires for node in run_of(*line)}, 0, 0
    frames = [label_box(x, y, way, net, True, sheet.leads.get(net, "")) for net, role, x, y, way in shape.labels if role == "port"]
    frames += [(t.box[0] - 0.5, t.box[1] - 0.3, t.box[2] + 0.5, t.box[3] + 0.3) for t in shape.texts]
    said = [rail_boxes(net, x, y, way, is_named(net, role, way))[1] for net, role, x, y, way in shape.rails]
    frames += [(box[0] - 0.5, box[1] - 0.1, box[2] + 0.5, box[3] + 0.1) for box in said if box]
    signs = [rail_boxes(net, x, y, way, True)[1] for net, role, x, y, way in shape.rails if not is_named(net, role, way)]
    wanted = sheet.names | sheet.flags

    def covers(box: tuple, some: list) -> int:
        return sum(1 for f in some if box[0] < f[2] and f[0] < box[2] and box[1] < f[3] and f[1] < box[3])

    for net in nameless(sheet, shape, wires, wanted) + nameless(sheet, shape, wires, sheet.also - wanted):
        room, best, any_place, long = name_room(net), None, None, text_width(net) / CELL + 0.3
        for upright, at, a, b in straight(wires, net):
            for start in range(b - a):
                over = max(0, start + long - (b - a))  # how far the name reaches beyond the wire
                x, y = (at, b - start) if upright else (a + start, at)
                text = {(x - 1, y - k) if upright else (x + k, y - 1) for k in range(math.ceil(long) + 1)}
                box = (x - 1.6, y - long, x - 0.3, y) if upright else (x, y - 1.6, x + long, y - 0.3)
                hits = len(text & (shape.solid | shape.print | lines)) + covers(box, frames)
                if any_place is None or 9 * hits + over < any_place[0]:
                    any_place = 9 * hits + over, (x, y), text, UP if upright else RIGHT
                if hits or over > (0.4 * room if net in wanted else 0.5):
                    continue
                joints = sum(1 for dx, dy in dots if (dx == x and 0 <= y - dy < long if upright else dy == y and 0 <= dx - x < long))
                price = 2 * over + 0.2 * abs(start + room / 2 - (b - a) / 2) + 6 * upright + 1.5 * joints + 3 * covers(box, signs)
                if best is None or price < best[0]:
                    best = price, (x, y), text, UP if upright else RIGHT
        if best is None:
            missing += net in wanted
            if net not in sheet.flags:
                continue
            best = any_place
        lying += best[3] == UP and net in wanted
        shape.labels.append((net, "name", *best[1], best[3]))
        shape.print |= best[2]
    return lying, missing


def step_out(sheet: Sheet, shape: Shape, wires: list, dots: list) -> None:
    """Moves a label away from a node where wires meet or turn, if there is room: its frame would hide the joint."""
    lines = {node for _, *line in wires for node in run_of(*line)}
    for i, (net, role, x, y, way) in enumerate(shape.labels):
        ends = {((c > a) - (c < a), (d > b) - (d < b)) for _, *line in wires for a, b, c, d in (line, line[2:] + line[:2]) if (a, b) == (x, y)}
        if role != "port" or ends <= {(-way[0], -way[1])}:
            continue
        own, busy = nodes_in(label_box(x, y, way, net, True, sheet.leads.get(net, "")), 0.1), shape.solid | shape.print | lines
        for at in ((x + 2 * way[0], y + 2 * way[1]), (x + way[0], y + way[1])):
            new = nodes_in(label_box(*at, way, net, True, sheet.leads.get(net, "")), 0.1)
            if not (new - own) & busy:
                shape.labels[i] = net, role, *at, way
                shape.solid |= new
                wires.append((net, x, y, *at))
                if len(ends) > 1 and (x, y) not in dots:
                    dots.append((x, y))
                break


def wider(sheet: Sheet, items: list, drawing: Drawing) -> list:
    """Places for the items of a drawing in which a wire has no name yet: as they are, but with everything beyond that wire moved on."""
    shape, found = drawing.shape, []
    busy = shape.solid | shape.print | {node for _, *line in drawing.wires for node in run_of(*line)}
    middles = [tuple(at[1 + i] + shift + (m0 + m1) / 2 for i, shift, m0, m1 in ((0, drawing.shift[0], m.x0, m.x1), (1, drawing.shift[1], m.y0, m.y1)))
               for at, m in ((at, item.masks[at[0]]) for at, item in zip(drawing.at, items))]
    for net in nameless(sheet, shape, drawing.wires, sheet.names | sheet.flags):
        lines = straight(drawing.wires, net)
        for way in (False, True):  # a level line for the name, or an upright one
            free = []
            for upright, at, a, b in lines:
                if upright == way:
                    first = None
                    for k in range(a, b + 2):
                        if k <= b and ((at - 1, k) if way else (k, at - 1)) not in busy:
                            first = k if first is None else first
                        elif first is not None:
                            free.append((first - k, first, k - 1))
                            first = None
            for _, a, b in sorted(free)[:1]:
                step = max(2, (name_room(net) + 1 - (b - a + 1) + 1) // 2 * 2)
                for cut in dict.fromkeys((a, (a + b) / 2, b)):
                    beyond = [middle[way] > cut for middle in middles]
                    if any(beyond) and not all(beyond):
                        found += [[(k, x + more * far * (not way), y + more * far * way) for (k, x, y), far in zip(drawing.at, beyond)] for more in (step, step + 2)]
    return found


CLASH = 100.0  # what a text costs that still touches something: a reader minds that more than a long way round
NAMELESS, WORTH = 12.0, 40.0  # what a name costs that found no place, and what may be spent to make one
#: short searches for a group, how many of the best go on, and how often each: for a small design and for one of many sheets
TRIES, FEWER = (24, 4, 3), (16, 4, 3)
AT_ONCE = 8  # of the short searches come first: two items need no more when these agree
STEPS = 1500, 1250  # moves tried in one short search: for any group, and for each of its items
#: how much dearer a move may be that is still taken, at the start and at the end of a short search and of one that goes on from there
SHORTER, LONGER = (35.0, 1.5), (8.0, 0.6)


def one_try(job: tuple) -> Drawing | None:
    """One search for a group of items joined by wires: ``job`` is ``(sheet, items, seed, places to go on from or None, STEPS)``. Without
    a seed the places are taken as they are; None when the group does not fit on them."""
    sheet, items, seed, at, (few, each) = job
    try:
        channels = channels_of(sheet, items)
        homes = {home: [i for i, item in enumerate(items) if {sheet.homes.get(ref) for ref in item.refs} == {home}] for home in dict.fromkeys(sheet.homes.values())}
        margin, place = 4, Placement(items, 240, 160, seed or 0, flow_pairs(sheet, items), channels, at, ties_of(sheet, items, channels),
                                     [there for there in homes.values() if len(there) > 1])
    except ValueError:
        if seed is None:
            return None
        raise
    steps = few + each * len(items)
    if seed is None:
        place.refresh()
    else:
        place.run(*((2 * steps, *LONGER) if at else (steps, *SHORTER)))
    extra = place.order()
    shape = place.shape()
    x0, y0, x1, y1 = shape.extent()
    shape = shape.moved(margin - x0, margin - y0)
    wiring = Wiring(shape, x1 - x0 + 2 * margin + 1, y1 - y0 + 2 * margin + 1)
    cost = wiring.run() + extra
    wires, dots = wiring.lines(pins_at(sheet, shape))
    clashes, beside = settle_texts(sheet, shape, wires)
    if clashes and (at or len(items) < 3):  # this may be the last word on the sheet: let the wires go round the texts
        places, names, first = [(t, t.x, t.y, t.justify, t.box) for t in shape.texts], shape.print, dict(wiring.costs)
        round_cost, (round_wires, round_dots) = wiring.around(names) + extra, wiring.lines(pins_at(sheet, shape))
        fewer, near = settle_texts(sheet, shape, round_wires)
        if round_cost + CLASH * fewer < cost + CLASH * clashes:
            cost, wires, dots, clashes, beside = round_cost, round_wires, round_dots, fewer, near
        else:
            shape.print, wiring.costs = names, first
            for t, *there in places:
                t.x, t.y, t.justify, t.box = there
    lying, missing = name_wires(sheet, shape, wires, dots)
    step_out(sheet, shape, wires, dots)
    cost += CLASH * clashes + 6 * beside + 3 * lying + NAMELESS * missing
    bad = [net for net, price in sorted(wiring.costs.items()) if price >= LOST]
    xs = [p[0] for p in shape.solid | shape.print] + [x for w in wires for x in (w[1], w[3])]
    ys = [p[1] for p in shape.solid | shape.print] + [y for w in wires for y in (w[2], w[4])]
    left, top = min(xs) // 2 * 2, min(ys) // 2 * 2
    drawing = Drawing(shape, wires, dots, (max(xs) - left + 1, max(ys) - top + 1), cost, clashes, bad).moved(-left, -top)
    drawing.at, drawing.shift, drawing.nameless = place.at, (margin - x0 - left, margin - y0 - top), missing
    return drawing


def search(groups: list, run) -> list:
    """The drawings of every ``(sheet, items, starts)``, the best first: many short searches, or a longer one from each of ``starts``.
    ``run`` is ``map`` or that of a pool of processes; the result does not depend on it."""
    jobs = [(i, (sheet, items, seed, at, STEPS)) for i, (sheet, items, starts) in enumerate(groups) for seed, at in starts]
    jobs.sort(key=lambda j: -len(j[1][1]))  # the longest first, so that none is left alone at the end
    found: list = [[] for _ in groups]
    for (i, _), drawing in zip(jobs, run(one_try, [job for _, job in jobs])):
        if drawing:
            found[i].append(drawing)
    return [sorted(drawings, key=lambda d: d.cost) for drawings in found]


def named(groups: list, found: list, run) -> None:
    """Moves the parts of the best drawings apart where a wire is too short for its name, as long as that is worth it."""
    def worth(drawing: Drawing) -> float:
        return drawing.cost + (WORTH - NAMELESS) * drawing.nameless

    left = [i for i in range(len(groups)) if found[i][0].nameless]
    while left:
        better = search([(*groups[i], [(None, at) for at in wider(*groups[i], found[i][0])]) for i in left], run)
        for i, drawings in zip(list(left), better):
            best = min(drawings, key=worth, default=None)
            if best and best.nameless < found[i][0].nameless and worth(best) < worth(found[i][0]):
                found[i].insert(0, best)
            if not best or best is not found[i][0] or not best.nameless:
                left.remove(i)


def settled(drawings: list) -> bool:
    """Whether three searches ended in the same drawing: with two items it is then the best there is."""
    return len(drawings) > 2 and drawings[2].cost - drawings[0].cost < 0.5


BY_NAME = {"wire": "tag", "port": "ports", "line": "supply"}  # how a net is shown when its wires are not
FAR = 70  # nodes, 9 cm: a wire from pin to pin that is longer and no direct way is given up for the name at both


def knots(sheet: Sheet, drawing: Drawing) -> dict:
    """``{net: its new role}``: the nets a reader finds sooner by their name than along their wires, because those cross many
    others, go a long way round or found no way at all."""
    named, lines, met = set(drawing.bad), {}, {}
    for net, *line in drawing.wires:
        lines.setdefault(net, []).append(tuple(line))
    for net in lines:
        ends, long = [(x, y) for n, _, x, y, _ in drawing.shape.ends if n == net], sum(abs(a - c) + abs(b - d) for a, b, c, d in lines[net])
        if sheet.roles[net] == "line" or sheet.roles[net] == "wire" and len(ends) == 2 and long > FAR:
            if long > 1.6 * sum(max(e[i] for e in ends) - min(e[i] for e in ends) for i in (0, 1)) + 10:
                named.add(net)
    nets = sorted(net for net in lines if sheet.roles[net] in BY_NAME and net not in named)
    for i, a in enumerate(nets):
        for b in nets[i + 1:]:
            times = Placement.crossings(lines[a], lines[b])
            if times:
                met.setdefault(a, {})[b] = times
                met.setdefault(b, {})[a] = times
    while sum(sum(m.values()) for m in met.values()) / 2 > 2 + len(drawing.shape.parts) // 6:
        worst = max(sorted(met), key=lambda n: sum(met[n].values()) / (1 if sheet.roles[n] == "line" else max(2, len(sheet.pins_of[n]))))
        named.add(worst)
        for other in met.pop(worst):
            del met[other][worst]
            if not met[other]:
                del met[other]
    chip = any(len(part.symbol.pins) >= 14 and not part.connector for part in sheet.parts.values())
    big = [ref for ref, part in sheet.parts.items() if is_large(part) and (chip or len(part.symbol.pins) >= 8)]
    for net in nets:  # between two of them more than a simple step
        flat = {line[1] == line[3] for line in lines[net]}
        if sheet.roles[net] == "wire" and len(flat) == 2 and len(lines[net]) > 3 and {ref for ref, _ in sheet.pins_of[net]} <= set(big):
            named.add(net)
    for i, a in enumerate(big):  # between two large parts all names or all wires
        for b in big[i + 1:]:
            both = {net for net in sheet.parts[a].nets.values() if sheet.roles[net] == "wire" and net not in sheet.cuts} & set(sheet.parts[b].nets.values())
            if both & named and len(both & named) * 3 >= len(both):
                named |= both
    return {net: "negative" if sheet.roles[net] == "line" and net.startswith("-") else
            "cut" if sheet.roles[net] == "wire" and net not in sheet.cuts and sheet.cut_at(net) else BY_NAME[sheet.roles[net]] for net in named}


def pair_shape(sheet: Sheet, net: str, role: str) -> Shape:
    """The symbol or the name of a net with KiCad's PWR_FLAG: the net is fed from outside."""
    s = Shape(flags=[(net, 8, 0)], wires=[(net, 0, 0, 8, 0)], solid=set(run_of(0, 0, 8, 0)) | nodes_in((7, -2.4, 9, 0)),
              print=nodes_in(shifted(FLAG_NAME, 8, 0), 0.3))
    if role in RAILS:
        attach_rail(s, net, role, 0, 0, UP if role == "supply" else DOWN, 0)
    else:
        attach_name(s, sheet, net, 0, 0, LEFT, framed=role in ("port", "ports"))
    return s


def groups_of(sheet: Sheet) -> tuple:
    """``([items joined by wires], [flags])`` of a sheet as its nets are drawn now."""
    twos, others = reduce_two(sheet, list(sheet.parts))
    items = [Item(t.refs()[0], two_shapes(sheet, t)) for t in twos] + [Item(ref, part_shapes(sheet.seen_from(ref), ref)) for ref in others]
    pairs = []
    for net in sorted(sheet.pins_of):
        role = sheet.roles[net]
        if role == "line":
            items.append(Item("rail " + net, symbol_shapes(net, net.startswith("-"))))
        elif net in sheet.cuts or role == "port" and not any(label[0] == net for item in items for label in item.shapes[0].labels):
            items.append(Item("port " + net, label_shapes(sheet, net)))
        if net in sheet.flags:
            pairs.append(pair_shape(sheet, net, "supply" if role == "line" else role))
    groups: list = []
    for item in items:
        hit = [g for g in groups if any(item.nets & other.nets or mated(sheet, item, other) for other in g)]
        groups = [g for g in groups if g not in hit] + [[item] + [other for g in hit for other in g]]
    return [sorted(g, key=lambda i: natural(i.key)) for g in groups], pairs


def mated(sheet: Sheet, one: Item, two: Item) -> bool:
    """Whether two connectors belong beside each other and at least one of them is joined to nothing, so that no wire tells."""
    return (sheet.mates.get(one.key) == two.key or sheet.mates.get(two.key) == one.key) and not (one.nets and two.nets)


def nets_of(items: list) -> list:
    """The nets of a group in the order in which its items have them: the n-th of one group is the n-th of an equal one."""
    return list(dict.fromkeys(end[0] for item in items for s in item.shapes for end in s.ends))


def pattern(sheet: Sheet, items: list) -> tuple:
    """The same for two groups that differ only in the names and values of their parts and nets, such as the phases of an inverter. The
    distances inside an item do not count, for they follow the width of its texts: R4 is narrower than R10."""
    names: dict = {}

    def wired(ref: str) -> tuple:
        part = sheet.parts[ref]
        nets = [(i, part.nets[p.number]) for i, p in enumerate(part.symbol.pins) if p.number in part.nets]  # the two of a dual part differ in the numbers
        return part.symbol.name, tuple((i, names.setdefault(net, len(names)), sheet.level(net)) for i, net in nets)

    return tuple((tuple(wired(ref) for ref, *_ in item.shapes[0].parts),
                  tuple((tuple(tuple(turn) for _, _, _, *turn in s.parts), tuple((names.setdefault(net, len(names)), out) for net, _, _, _, out in s.ends),
                         tuple((role, way) for _, role, _, _, way in s.rails), tuple((role, way) for _, role, _, _, way in s.labels), len(s.flags), s.look)
                        for s in item.shapes)) for item in items)


def draw_sheets(jobs: list, run=map) -> list:
    """The drawings of ``[(sheet, width, height, corner)]``: a sheet's area in nodes and the ``corner`` (width, height) at its lower
    right that belongs to the title. ``run``: see `search`."""
    sheets = [job[0] for job in jobs]
    plans = [groups_of(sheet) for sheet in sheets]
    for (_, wide, high, _), (groups, _) in zip(jobs, plans):
        for item in (item for group in groups for item in group):
            sizes = [(x1 - x0 + 1, y1 - y0 + 1) for x0, y0, x1, y1 in (shape.extent() for shape in item.shapes)]
            if not any(w <= wide and h <= high for w, h in sizes):
                w, h = min(sizes, key=lambda size: max(size[0] / wide, size[1] / high))
                raise ValueError(f"{item.key} with the names at its pins takes {w * CELL:.0f} x {h * CELL:.0f} mm, "
                                 f"but an A4 sheet has room for {wide * CELL:.0f} x {high * CELL:.0f} mm")
    first, best, more = TRIES if sum(len(g) for groups, _ in plans for g in groups) <= 40 else FEWER
    found: dict = {}  # a group as it is drawn now -> its drawings, the best first
    ready, alone, taken = set(), set(), {}  # alone: the drawing of the group it resembles does not fit it; taken: the places it got from there
    lead: dict = {}  # the pattern of equal groups -> the one that the others follow since the drawing of the first did not fit it

    def keyed() -> dict:
        return {(i, tuple(item.key for item in g), tuple(sorted((net, sheets[i].roles[net]) for item in g for net in item.nets))): (sheets[i], g)
                for i, (groups, _) in enumerate(plans) for g in groups}

    for turn in itertools.count():  # it ends: names come in twelve turns at most, and a group becomes the one that others follow, or stands alone, once
        groups, like = keyed(), {}
        for key, group in groups.items():
            like.setdefault(key if key in alone else pattern(*group), []).append(key)
        for form, keys in like.items():  # where the widest names have room, those of the others have it too
            keys.sort(key=lambda key: (key != lead.get(form), -sum(x1 - x0 for item in groups[key][1] for x0, _, x1, _ in (shape.extent() for shape in item.shapes))))
        for keys in like.values():  # a net that has its name on one of several equal groups has it on all
            for same in zip(*([(groups[key][0], net) for net in nets_of(groups[key][1])] for key in keys)):
                if any(net in sheet.names for sheet, net in same):
                    for sheet, net in same:
                        sheet.names.add(net)
        model = {key: keys[0] for keys in like.values() for key in keys}
        lot = {keys[0]: 1000 * (max(sheets[key[0]].again for key in keys) - 1) for keys in like.values()}  # where the random numbers start
        new = [key for key in groups if key not in found and model[key] == key]
        jobs_now = [(*groups[key], [(lot[key] + seed, None) for seed in range(min(AT_ONCE, first) if len(groups[key][1]) > 1 else 1)]) for key in new]
        found.update(zip(new, search(jobs_now, run)))
        done = [key for key in new if len(groups[key][1]) == 2 and settled(found[key])]
        named([groups[key] for key in done], [found[key] for key in done], run)
        ready |= set(done)
        new = [key for key in new if key not in ready and len(groups[key][1]) > 1]
        for key, drawings in zip(new, search([(*groups[key], [(lot[key] + seed, None) for seed in range(AT_ONCE, first)]) for key in new], run)):
            found[key] = sorted(found[key] + drawings, key=lambda d: d.cost)
        copies = [key for key in groups if model[key] != key and taken.get(key) != found[model[key]][0].at]
        misfits: dict = {}
        for key, drawings in zip(copies, search([(*groups[key], [(None, found[model[key]][0].at)]) for key in copies], run)):
            if drawings and drawings[0].cost < 1.2 * found[model[key]][0].cost + 60:
                found[key], taken[key] = drawings, found[model[key]][0].at
            else:
                misfits.setdefault(next(form for form, keys in like.items() if key in keys), []).append(key)
        for form, keys in misfits.items():
            if form in lead:
                alone.update(keys)
            else:
                lead[form] = keys[0]
                found.pop(keys[0], None)
                ready.discard(keys[0])
        if misfits:
            continue
        changed = set()
        for key, (sheet, _) in groups.items():
            names = knots(sheet, found[key][0]) if turn < 12 else {}
            if names:
                sheet.show(names)
                changed.add(key[0])
        if changed:
            for i in changed:
                plans[i] = groups_of(sheets[i])
            continue
        todo = [key for key, (_, g) in groups.items() if key not in ready and len(g) > 1 and model[key] == key]
        if not todo:
            break
        jobs_now = [(*groups[key], [(lot[key] + first + k, d.at) for d in found[key][:best] for k in range(more)]) for key in todo]
        for key, drawings in zip(todo, search(jobs_now, run)):
            found[key] = sorted(found[key] + drawings, key=lambda d: d.cost)
        named([groups[key] for key in todo], [found[key] for key in todo], run)
        ready |= set(todo)
    drawings: list = [{} for _ in jobs]
    for key in keyed():  # equal ones together
        drawings[key[0]].setdefault(key if key in alone else model[key], []).append(found[key][0])
    before: dict = {}
    return [pack(sheet, list(drawn.values()), plan[1], *area, before) for (sheet, *area), drawn, plan in zip(jobs, drawings, plans)]


def in_columns(drawings: list, columns: int, gap: int) -> Drawing:
    """Equal drawings in rows and columns, with their parts in line."""
    corners = [d.shape.parts[0][1:3] for d in drawings]
    left, top = (max(c[i] for c in corners) for i in (0, 1))
    wide, high = (max(d.size[i] - c[i] for d, c in zip(drawings, corners)) + most + gap for i, most in ((0, left), (1, top)))
    whole = Drawing(Shape(), [], [], (columns * wide - gap, math.ceil(len(drawings) / columns) * high - gap))
    for i, (d, (x, y)) in enumerate(zip(drawings, corners)):
        whole.add(d.moved(i % columns * wide + left - x, i // columns * high + top - y))
    return whole


ASIDE = 36  # nodes from the supply symbol of a chip to that of its bypass capacitor at most, one up or down counted as two
EVEN = 8  # nodes that a bypass capacitor may stand farther off than need be, to stand as those of equal chips do


def at_their_chips(sheet: Sheet, kinds: list, wide: int, high: int, before: dict) -> list:
    """``kinds`` with the bypass capacitors that nothing but symbols joins to their chip beside the supply symbol of that chip, best with
    nothing between the two, never nearer to that of another chip and rather well away from it, in one drawing with it. One that finds no
    room there stays a drawing of its own. ``before``: the places taken so far, on other sheets too, for those of equal chips to stand alike."""
    kinds = [list(kind) for kind in kinds]

    def body(part: tuple) -> tuple:
        ref, x, y, rot, mirror = part
        return shifted(sheet.parts[ref].symbol.placed(rot, mirror)[1], x, y)

    def supply_at(host: Drawing, part: tuple, number: str) -> tuple | None:
        """Where the symbol of the supply at this pin of a drawn part stands."""
        ref, x, y, rot, mirror = part
        net, end = sheet.parts[ref].nets[number], sheet.parts[ref].symbol.placed(rot, mirror)[0][number][0]
        return min(((a, b) for n, _, a, b, _ in host.shape.rails if n == net), key=lambda p: abs(p[0] - x - end[0]) + abs(p[1] - y - end[1]), default=None)

    def seat(one: Drawing) -> tuple | None:
        """``(kind, number of the drawing with the chip in it, the chip there, its pin, that supply symbol of the chip, and of the capacitor)``."""
        chip, number = sheet.serves[one.shape.parts[0][0]]
        kind, i, part = next(((kind, i, part) for kind in kinds for i, d in enumerate(kind) for part in d.shape.parts if part[0] == chip), (kinds, 0, None))
        at = supply_at(kind[i], part, number) if part else None
        return at and (kind, i, part, number, at, next((a, b) for n, _, a, b, _ in one.shape.rails if n == sheet.parts[chip].nets[number]))

    def places(one: Drawing) -> dict:
        """``{(sx, sy): how far that is}``: where it has room, from one supply symbol to the other."""
        there, found = seat(one), {}
        if not there:
            return found
        kind, i, part, number, at, own = there
        host, net = kind[i], sheet.parts[part[0]].nets[number]
        drawn = host.shape.solid | host.shape.print | {node for _, *line in host.wires for node in run_of(*line)}
        busy = {(x + dx, y + dy) for x, y in drawn for dx in range(-2, 3) for dy in range(-2, 3)}
        ends = [(part, n) for part in host.shape.parts for n, name in sheet.parts[part[0]].nets.items()
                if name == net and len(sheet.parts[part[0]].symbol.pins) > 2 and not sheet.parts[part[0]].connector]
        others = {supply_at(host, *end) for end in ends} - {at}
        chip, capacitor, strange = body(part), body(one.shape.parts[0]), [body(p) for p, _ in ends if p[0] != part[0]]
        for far, sx, sy in sorted((abs(sx) + 2 * abs(sy), sx, sy) for sx in range(-ASIDE, ASIDE + 1) for sy in range(-ASIDE // 2, ASIDE // 2 + 1)):
            x, y = at[0] + sx, at[1] + sy
            dx, dy = x - own[0], y - own[1]
            near = min((abs(x - a) + 2 * abs(y - b) for a, b in others), default=math.inf)
            if far > ASIDE or dx % 2 or dy % 2 or near <= far:  # a reader would take it for that chip's
                continue
            if (max(host.size[0], dx + one.size[0]) - min(0, dx) > wide or max(host.size[1], dy + one.size[1]) - min(0, dy) > high
                    or any((a + dx, b + dy) in busy for a, b in one.shape.solid | one.shape.print)):
                continue
            steps, seen = max(abs(sx), abs(sy)), shifted(capacitor, dx, dy)
            hidden = any((round(at[0] + sx * k / steps), round(at[1] + sy * k / steps)) in drawn for k in range(3, steps))
            found[sx, sy] = max(far, 2 * far + EVEN - near) + 12 * hidden + EVEN * any(gap_of(seen, one) <= gap_of(seen, chip) for one in strange)
        return found

    alike: dict = {}
    for one in sorted((d for kind in kinds for d in kind if {ref for ref, *_ in d.shape.parts} <= set(sheet.serves)), key=lambda d: natural(d.shape.parts[0][0])):
        there = seat(one)
        if there:
            looks = tuple((sheet.parts[ref].symbol.name, *turn) for ref, _, _, *turn in (there[2], *one.shape.parts))
            alike.setdefault((looks, there[3]), []).append(one)
    for key, ones in alike.items():
        room = [found for found in map(places, ones) if found]
        same = [place for place in room[0] if all(found.get(place, math.inf) <= min(found.values()) + EVEN for found in room)] if room else []
        if same and before.get(key) not in same:
            before[key] = min(same, key=lambda place: sum(found[place] for found in room))
        for one in ones:
            found = places(one)  # another one may stand there by now
            if not found:
                continue
            place = min(found, key=found.get)
            if found.get(before.get(key), math.inf) <= found[place] + EVEN:
                place = before[key]
            kind, i, _, _, at, own = seat(one)
            host, dx, dy = kind[i], at[0] + place[0] - own[0], at[1] + place[1] - own[1]
            left, top = min(0, dx), min(0, dy)
            kind[i] = host.moved(-left, -top)
            kind[i].add(one.moved(dx - left, dy - top))
            kind[i].size = max(host.size[0], dx + one.size[0]) - left, max(host.size[1], dy + one.size[1]) - top
            kinds = [[d for d in k if d is not one] for k in kinds]
    return [kind for kind in kinds if kind]


def pack(sheet: Sheet, kinds: list, pairs: list, wide: int, high: int, corner: tuple, before: dict) -> Drawing:
    """The groups on the sheet, with the bypass capacitors at their chips unless that makes the whole too large for it. ``before``: see
    `at_their_chips`."""
    if sheet.serves:
        whole = packed(sheet, at_their_chips(sheet, kinds, wide, high, before), pairs, wide, high, corner)
        if whole.size[0] <= wide and whole.size[1] <= high:
            return whole
    return packed(sheet, kinds, pairs, wide, high, corner)


def packed(sheet: Sheet, kinds: list, pairs: list, wide: int, high: int, corner: tuple, gap: int = 8) -> Drawing:
    """The groups on the sheet, ``kinds`` with the equal ones together: the largest first, every other where the whole stays small, and
    the whole in the middle; the flags ``pairs`` in a row below it at the left, or where a tall circuit leaves room for them."""
    row, foot, line = Shape(), 0, 0
    for pair in pairs:
        x0, y0, x1, _ = pair.extent()
        if foot and foot + x1 - x0 + 1 > wide:  # a second row
            foot, line = 0, (row.extent()[3] + 4) // 2 * 2
        pair = pair.moved((foot - x0 + 1) // 2 * 2, line - y0)
        row.add(pair)
        foot = pair.extent()[2] + 4
    if pairs:
        high -= row.extent()[3] + 4
    rank = {ref: i for i, ref in enumerate(sheet.parts)}

    def first(d: Drawing) -> int:
        return min((rank[p[0]] for p in d.shape.parts), default=10 ** 6)

    def badness(boxes: list) -> float:
        w, h = max(b[2] for b in boxes), max(b[3] for b in boxes)
        over = max(0, w - wide) + max(0, h - high)
        under = sum(1 for b in boxes if b[2] > wide - corner[0] and b[3] > high - corner[1])
        return 1e5 * over + 2e4 * under + max(w / wide, h / high) * 1000 + (w * h) / 50

    def placed(drawings: list, order: list) -> dict:
        """``{number of the group: box}``, one after the other where the whole stays small."""
        boxes: dict = {}
        for i in order:
            (w, h), others = drawings[i].size, list(boxes.values())
            spots = {(0, 0)}
            for b in others:
                for x in (b[0], b[2] + gap, max(0, b[2] - w)):
                    for y in (b[1], b[3] + gap, max(0, b[3] - h)):
                        spots.add(((x + 1) // 2 * 2, (y + 1) // 2 * 2))
                spots |= {(0, (b[3] + gap + 1) // 2 * 2), ((b[2] + gap + 1) // 2 * 2, 0)}
            free = [(x, y, x + w, y + h) for x, y in sorted(spots)
                    if all(x >= b[2] + gap or x + w + gap <= b[0] or y >= b[3] + gap or y + h + gap <= b[1] for b in others)]
            boxes[i] = min(free, key=lambda box: (badness([*others, box]), box[1], box[0]))
        return boxes

    def arranged(columns: list) -> tuple:
        """``(badness, drawings, their boxes)`` with the equal groups in so many columns."""
        drawings = sorted((in_columns(sorted(k, key=first), n, gap) if len(k) > 1 else k[0] for k, n in zip(kinds, columns)), key=first)
        numbers = list(range(len(drawings)))
        boxes = placed(drawings, numbers)  # as the parts were named, unless the largest first makes the whole clearly smaller
        tight = placed(drawings, sorted(numbers, key=lambda i: (-drawings[i].size[0] * drawings[i].size[1], i)))
        if badness(list(tight.values())) < 0.8 * badness(list(boxes.values())):
            boxes = tight
        return badness(list(boxes.values())), drawings, [boxes[i] for i in numbers]

    columns = [1] * len(kinds)
    for i, kind in enumerate(kinds):
        if len(kind) > 1:
            columns[i] = min(range(1, len(kind) + 1), key=lambda n: (arranged([*columns[:i], n, *columns[i + 1:]])[0], n))
    _, drawings, boxes = arranged(columns)
    w, h = max(b[2] for b in boxes), max(b[3] for b in boxes)
    if pairs:
        high += row.extent()[3] + 4
    dx, dy = max(0, (wide - w) // 2) // 2 * 2, max(0, (high - h) * 2 // 5) // 2 * 2
    while (dx or dy) and any(b[2] + dx > wide - corner[0] and b[3] + dy > high - corner[1] for b in boxes):
        dx, dy = max(0, dx - 2), max(0, dy - 2)
    whole = Drawing(Shape(), [], [], (w, h))
    boxes = [(x0 + dx, y0 + dy, x1 + dx, y1 + dy) for x0, y0, x1, y1 in boxes]
    for d, box in zip(drawings, boxes):
        whole.add(d.moved(*box[:2]))
    if any(x > wide - corner[0] and y > high - corner[1] for x, y in whole.shape.solid | whole.shape.print):
        whole.size = w, high + 1  # it runs into the title block: too large for the sheet
    if pairs:
        _, _, across, deep = row.extent()

        def free(x: int, y: int, long: int) -> bool:
            return (x + long <= wide - corner[0] or x + long <= wide and y + deep <= high - corner[1]) and all(
                x >= b[2] + 4 or x + long + 4 <= b[0] or y >= b[3] + 2 or y + deep + 2 <= b[1] for b in boxes)

        spot = next(((x, y) for y in range((high - deep) // 2 * 2, -1, -2) for x in range(0, wide - across + 1, 2) if free(x, y, across)), None)
        if spot is None:
            whole.size = w, high + 1  # it does not fit
        row = row.moved(*(spot or (0, (high - deep) // 2 * 2)))
        whole.shape.add(row)
        whole.wires += row.wires
        if spot and free(*spot, across + 65):
            whole.foot = row.extent()[2] + 3, row.flags[0][2] - 0.6
    return whole


NEAR, OVER, CLOSE = 10, 14, 6  # nodes between two parts that read as standing together, also under one heading, and from them to words about them


def gap_of(one: tuple, two: tuple) -> float:
    """How far apart two boxes are; 0 where they meet."""
    return math.hypot(max(0, one[0] - two[2], two[0] - one[2]), max(0, one[1] - two[3], two[1] - one[3]))


def between(one: tuple, two: tuple) -> set:
    """The nodes that lie between two boxes."""
    (_, x0, x1, _), (_, y0, y1, _) = (sorted((one[i], one[i + 2], two[i], two[i + 2])) for i in (0, 1))
    return nodes_in((x0, y0, x1, y1))


def beside(sheet: Sheet, drawing: Drawing, wanted: list, wide: int, high: int, corner: tuple) -> list:
    """Free places on a finished sheet for words that say what some of its parts do: for each ``(refs, sizes, named, heading)``, where the
    ``sizes`` are (width, height), in nodes, of the words in one line, in two ..., and ``named`` those of the words with the names of the
    parts behind them, ``(which of these, x, y of the upper left corner, whether the names belong to them)`` or None.

    The words stand clear of everything, nearer to these parts and the symbols at their pins than to any others, with no wire of others in
    between, and above them if they can; of parts that do not all stand together the largest group counts for a heading, else that of the
    part named first, close to which the words stand. Words without such a place get the names, and stand as near as there is room."""
    shape, whole, apart, ends = drawing.shape, {}, {}, []
    for ref, x, y, rot, mirror in shape.parts:
        pins, body = sheet.parts[ref].symbol.placed(rot, mirror)
        apart[ref] = [shifted(body, x, y), *(t.box for t in shape.texts if t.owner == ref)]
        whole[ref] = around(apart[ref])
        ends += [(sheet.parts[ref].nets.get(number), ref, x + px, y + py) for number, ((px, py), _) in pins.items()]
    marks = []  # (the parts whose symbol of a supply or of ground this is, its box)
    for net, role, x, y, way in shape.rails:
        far = [(abs(px - x) + abs(py - y), ref) for its, ref, px, py in ends if its == net]
        marks += [({ref for d, ref in far if d == min(far)[0]}, box) for box in rail_boxes(net, x, y, way, is_named(net, role, way)) if box]
    busy = shape.solid | shape.print | {node for _, *line in drawing.wires for node in run_of(*line)}
    busy |= {(x, y) for x in range(wide - corner[0], wide + 1) for y in range(high - corner[1], high + 1)}
    if drawing.foot:
        busy |= nodes_in((*drawing.foot, wide, drawing.foot[1] + 2))
    flags = [({ref for ref, _ in sheet.pins_of[net]}, label_box(x, y, way, net, role == "port", sheet.leads.get(net, "")))
             for net, role, x, y, way in shape.labels if role != "name"]
    said: list = []  # the boxes of the words that have their place

    def place(refs: list, sizes: list, heading: bool, named: bool) -> tuple | None:
        near, limit, below, aside, pull, centred = (OVER, OVER, 9, 9, 0.5, 0.25) if heading else (NEAR, wide if named else CLOSE, 2, 3, 1, 0.1)
        others = [(box, 0.5 if heading else 1.5) for ref in apart if ref not in refs for box in apart[ref]]  # and how much farther off one at a corner must be
        others += [(box, more) for some, more in ((marks, 0.5 if heading else 1.5), (flags * heading, 1.5)) for owners, box in some if not owners & set(refs)]
        groups, best = [], None
        for ref in refs:
            hit = [g for g in groups if any(gap_of(whole[ref], whole[one]) <= near for one in g)]
            groups = [g for g in groups if g not in hit] + [[ref] + [one for g in hit for one in g]]
        group = max(groups, key=lambda g: math.fsum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in map(whole.get, g)) if heading else refs[0] in g)
        x0, y0, x1, y1 = around([whole[ref] for ref in group])
        at_them = [box for owners, box in marks if owners & set(refs)]
        own = {net for ref in refs for net in sheet.parts[ref].nets.values()}
        foreign = {node for net, *line in drawing.wires if net not in own for node in run_of(*line)}
        for i, (w, h) in enumerate(sizes):
            for top in range(max(0, math.floor(y0 - limit - h)), math.floor(min(high - h, y1 + limit)) + 1):
                for left in range(max(0, math.floor(x0 - limit - w)), math.floor(min(wide - w, x1 + limit)) + 1):
                    box = left, top, left + w, top + h
                    off, side = abs(left + w / 2 - (x0 + x1) / 2), 0 if box[3] <= y0 else below if top >= y1 else aside
                    if heading:  # above the parts in its own columns, though others of them reach higher; over their middle or their left edge
                        under = [one[1] for one in map(whole.get, group) if left < one[2] and one[0] < box[2]]
                        side = max(0, box[3] - y0) / 2 if under and box[3] <= min(under) else side if left < x1 and x0 < box[2] else side + 3
                        off = min(off, abs(left - x0))
                    price = (5 if heading else 2) * i + centred * off + side
                    if best and price >= best[0]:
                        continue
                    far = {ref: min(gap_of(box, one) for one in apart[ref]) for ref in group}
                    away = min(far.values())
                    price += pull * away + (max(0, away - CLOSE) if heading else 0.7 * far[refs[0]])
                    if (away if heading or named else far[refs[0]]) > limit or best and price >= best[0] or nodes_in(box, 0.6) & busy:
                        continue
                    nearest = min([away, *(gap_of(box, one) for one in at_them)])
                    short = max((nearest - gap_of(box, one) + (more if (left >= one[2] or box[2] <= one[0]) and (top >= one[3] or box[3] <= one[1]) else 1.5)
                                 for one, more in others), default=0)
                    if short > 0 and not named:
                        continue
                    letters = [(gap_of(box, t.box), t.box) for t in shape.texts]
                    tight = any(gap < 0.7 for gap, _ in letters) or any(gap_of(box, one) < 0.7 for _, one in marks)
                    price += max(0, short) + 2 * tight + 3 * (sum(gap < 0.7 for gap in far.values()) > 1)  # squeezed in
                    if heading:  # not in one line with other letters, nor below words that have their place
                        price += 6 * (any(gap < 2.5 and top < one[3] and one[1] < box[3] for gap, one in letters) or any(gap_of(box, one) < 2.5 and top >= one[3] for one in said))
                    if not heading:  # not off its corner, and with no wire of others in between
                        first = whole[refs[0]]
                        price += 1.5 * ((left >= first[2] or box[2] <= first[0]) and (top >= first[3] or box[3] <= first[1]))
                        if not named and foreign & between(box, whole[min(group, key=far.get)]):
                            continue
                    if best is None or price < best[0]:
                        best = price, box, i
        if best:
            busy.update(nodes_in(best[1], 0.6))
            said.append(best[1])
        return best and (best[2], *best[1][:2], named)

    places = [place(refs, sizes, heading, False) for refs, sizes, _, heading in wanted]
    return [there or (place(refs, named, heading, True) if named else None) for there, (refs, _, named, heading) in zip(places, wanted)]
