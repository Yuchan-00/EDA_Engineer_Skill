# Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE.
"""The main sheet as a block diagram: where the blocks stand, how the arrows between them run and where their names go
(used by draw_schematic.py).

Input are the blocks and the bundles (what goes from one block to others, taken from the connections of the design); output are
boxes, lines, arrow heads and texts. As in sheet_layout.py, coordinates are nodes of 1.27 mm, y grows downwards, the random numbers
have a fixed start, and nothing here knows KiCad's files. Standard library only, Python 3.8 or newer.
"""

from __future__ import annotations

import heapq
import math
import random
import re
from dataclasses import dataclass, field

from sheet_layout import CELL, WAYS, text_width

HANGUL = re.compile("[\u1100-\u11ff\u3130-\u318f\ua960-\ua97f\uac00-\ud7ff]")
#: other scripts KiCad's own font has no letters for: Hebrew to Myanmar, Ethiopic to Mongolian
FOREIGN = re.compile("[\u0590-\u109f\u1200-\u1cff]")
SIZES = 2.2, 1.45, 1.35  # mm, heights of the titles and texts of the boxes and of the names at the arrows on a full sheet
FACT = 1.5  # mm, height of the table on the main sheet and of notes on the others
EDGE = 3  # nodes from the corner of a box to the first arrow
ROW = 30.0  # what it costs when two equal blocks do not stand one after the other
BACK = 8.0  # and when a signal goes down to a block that has one output, and up again behind it
BEHIND = 4.0  # and when the name of an arrow stands behind its first branch


def width_of(text: str, size: float, outline: bool) -> float:
    """mm that ``text`` needs, in KiCad's font or in an outline font."""
    if not outline:
        return text_width(text, size)
    return size * math.fsum(1.36 if ord(c) >= 0x1100 else 0.4 if c in " .,:;'|!ilI()[]" else 0.92 if c in "MWmw@%" else 0.76 if c.isupper() or c.isdigit() else 0.66
                      for c in text)


def line_of(size: float) -> float:
    """Nodes from one line of a text of this height to the next."""
    return size * (1.23 if size > 2 else 1.3)


def wrap(text: str, width: float, size: float, outline: bool) -> list:
    """``text`` in lines of at most ``width`` mm."""
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        for part in paragraph.split():
            longer = f"{line} {part}" if line else part
            if line and width_of(longer, size, outline) > width:
                lines.append(line)
                line = part
            else:
                line = longer
            while width_of(line, size, outline) > width and len(line) > 1:  # one long word
                cut = next(n for n in range(len(line) - 1, 0, -1) if n == 1 or width_of(line[:n], size, outline) <= width)
                lines.append(line[:cut])
                line = line[cut:]
        lines.append(line)
    return lines


def short_names(names: list) -> str:
    """HALL_U, HALL_V, HALL_W as HALL_U/V/W."""
    groups: dict = {}
    for name in names:
        m = re.fullmatch(r"(.*?[A-Za-z_])(\d{1,2})|(.*[_.\-])([A-Za-z0-9+\-]{1,3})", name)
        head, tail = (m[1] or m[3], m[2] or m[4]) if m else (name, "")
        groups.setdefault(head, []).append(tail)
    out = []
    for head, tails in groups.items():
        numbers = [int(t) for t in tails if t.isdigit()]
        if len(numbers) == len(tails) > 2 and sorted(numbers) == list(range(min(numbers), max(numbers) + 1)):
            out.append(f"{head}{min(numbers)}–{max(numbers)}")
        else:
            out.append(head + "/".join(tails))
    return ", ".join(out) if len(out) <= 7 else ", ".join(out[:5]) + f" … (+{len(out) - 5})"


@dataclass
class Bundle:
    """What one block gives to others: signals or one supply."""

    kind: str  # signal or supply
    source: str
    targets: list
    names: list
    sure: bool = True  # the direction is known, so the line gets its arrow heads
    main: bool = True  # of a supply: it is on the way from the input to an output, not one for the board's own use
    both: bool = False  # the targets send as well, so the line has a head at either end
    more: list = field(default_factory=list)  # other blocks that feed the same supply
    meaning: dict = field(default_factory=dict)  # net -> what it says, in words

    @property
    def label(self) -> str:
        groups: dict = {}
        for name in self.names:
            groups.setdefault(self.meaning.get(name, ""), []).append(name)
        return ", ".join(f"{words} {short_names(names)}".strip() for words, names in groups.items())


@dataclass
class Box:
    id: str
    x: int
    y: int
    w: int
    h: int
    title: list
    text: list
    foot: list  # (text, kind) at the lower edge
    wide: float = 0.0  # nodes that the title takes


@dataclass
class Diagram:
    boxes: list
    lines: list = field(default_factory=list)  # (kind, [(x, y)])
    heads: list = field(default_factory=list)  # (kind, x, y, way)
    dots: list = field(default_factory=list)  # (kind, x, y): where an arrow leaves another one of the same signal
    texts: list = field(default_factory=list)  # (kind, x, y, justify, lines)
    unplaced: int = 0  # names of arrows that found no free place
    lost: int = 0  # arrows that found no way between the boxes
    over: int = 0  # nodes that the boxes are too high for the sheet, also with the smallest letters
    sizes: tuple = ()  # mm, heights of titles, texts and names: a sheet with few blocks has room for larger ones


def arrange(ids: list, bundles: list, wished: dict, ins: set, outs: set, equal: list) -> list:
    """``[(columns, rows, {id: (column, row)})]``, the best first: linked blocks near each other, the flow from the left to the right, and
    ``equal`` ones, such as the phases of an inverter, one below the other or side by side in their order."""
    number, best, index = len(ids), [], {name: i for i, name in enumerate(ids)}
    edges = [(index[b.source], index[t], b.sure, 1 + 0.25 * min(4, len(b.names) - 1)) for b in bundles for t in b.targets]
    chains = [[index[name] for name in group] for group in equal]
    signals = {(index[b.source], index[t]) for b in bundles if b.kind == "signal" and b.sure for t in b.targets}
    through = [(a, b, d) for a, b in signals for d in [d for c, d in signals if c == b] if a != d and sum(c == b for c, _ in signals) == 1]

    def price_of(a: tuple, b: tuple, sure: bool) -> int:
        dc, dr = b[0] - a[0], abs(b[1] - a[1])
        return 5 * abs(dc) + 5 * dr + (3 if dc and dr else 0) + (4 if dc < 0 and sure else 0) + (0 if dc else 5 if sure else 2)

    def cross(a: tuple, b: tuple, c: tuple, d: tuple) -> bool:
        (ax, ay), (bx, by), (cx, cy), (dx, dy) = a, b, c, d
        return ((bx - ax) * (cy - ay) - (by - ay) * (cx - ax)) * ((bx - ax) * (dy - ay) - (by - ay) * (dx - ax)) < 0 and \
            ((dx - cx) * (ay - cy) - (dy - cy) * (ax - cx)) * ((dx - cx) * (by - cy) - (dy - cy) * (bx - cx)) < 0

    long = max(map(len, chains), default=0)  # so many rows let the equal ones stand in one column
    grids = [(c, r) for c in range(1, 5) for r in range(1, 5) if c * r >= number and (c - 1) * r < number + r and
             (c * (r - 1) < number and r <= c + 1 or c > 1 and r == long)]
    if wished:
        c, r = max(p[0] for p in wished.values()) + 1, max(p[1] for p in wished.values()) + 1
        grids = [(max(a, c), max(b, r)) for a, b in grids] or [(c, r)]
    for columns, rows in sorted(set(grids)):
        cells = [(c, r) for r in range(rows) for c in range(columns)]
        size = len(cells)
        if size < number:
            continue
        # of the way from cell a to cell b, number a * size + b: its price, the cells in it, and the ways that cross it
        ways = [(a, b) for a in cells for b in cells]
        prices = {sure: [price_of(a, b, sure) for a, b in ways] for sure in (True, False)}
        between = [[k for k, (c, r) in enumerate(cells) if min(a[0], b[0]) <= c <= max(a[0], b[0]) and min(a[1], b[1]) <= r <= max(a[1], b[1]) and
                    (c, r) not in (a, b)] if a[0] == b[0] or a[1] == b[1] else [] for a, b in ways]
        crossed = [{k for k, (c, d) in enumerate(ways) if cross(a, b, c, d)} for a, b in ways]
        spot = [[0.4 * abs((c + r * 0.4) / max(1, columns - 1 + (rows - 1) * 0.4) - i / max(1, number - 1)) * 4 for c, r in cells] for i in range(number)]
        edge = [[4 * (min(c, 1 if r in (0, rows - 1) else 3) if name in ins else  # it has a way to the edge above or below as well
                      min(columns - 1 - c, 1 if r in (0, rows - 1) else 3) if name in outs else 0) for c, r in cells] for name in ids]

        def cost(at: list) -> float:
            """``at``: the cell of every block."""
            total, used, drawn = 0.0, set(at), []
            for a, b, sure, weight in edges:
                way = at[a] * size + at[b]
                total += weight * (prices[sure][way] + 9 * sum(k in used for k in between[way]))
                drawn.append(way)
            total += 6 * sum(len([1 for two in drawn[i:] if two in crossed[one]]) for i, one in enumerate(drawn, 1))
            for i, k in enumerate(at):
                total += spot[i][k]
                total += edge[i][k]
            total += BACK * sum((cells[at[b]][1] - cells[at[a]][1]) * (cells[at[d]][1] - cells[at[b]][1]) < 0 for a, b, d in through)
            for chain in chains:
                steps = [(cells[at[b]][0] - cells[at[a]][0], cells[at[b]][1] - cells[at[a]][1]) for a, b in zip(chain, chain[1:])]
                total += min(ROW * sum(step != way for step in steps) + extra for way, extra in (((0, 1), 0.0), ((1, 0), 4.0)))
            return total

        fixed = {index[name]: cells.index(cell) for name, cell in wished.items()}
        loose = [i for i in range(number) if i not in fixed]
        free = sorted((k for k in range(size) if k not in fixed.values()), key=lambda k: (cells[k][0] + cells[k][1] * 0.4, cells[k]))
        found = None
        for seed in range(4 if number > 3 else 1):
            rnd = random.Random(seed)
            places = {**fixed, **dict(zip(loose, free))}
            at, spare = [places[i] for i in range(number)], sorted(free[len(loose):])
            now = cost(at)
            keep = now, at[:]
            steps = 0 if not loose else 1500 * number
            for step in range(steps):
                heat = 20 * 0.02 ** (step / steps)
                a, b = rnd.choice(loose), rnd.randrange(len(loose) + len(spare))

                def swap(a: int = a, b: int = b) -> None:  # done twice it changes nothing
                    if b < len(loose):
                        at[a], at[loose[b]] = at[loose[b]], at[a]
                    else:
                        at[a], spare[b - len(loose)] = spare[b - len(loose)], at[a]

                swap()
                new = cost(at)
                if new <= now or rnd.random() < math.exp((now - new) / heat):
                    now = new
                    if now < keep[0] - 1e-9:
                        keep = now, at[:]
                else:
                    swap()
            if found is None or keep[0] < found[0] - 1e-9:
                found = keep
        best.append((found[0] + 3 * columns * rows + (6 if rows > 3 else 0), columns, rows, {name: cells[k] for name, k in zip(ids, found[1])}))
    return [one[1:] for one in sorted(best, key=lambda one: one[:3])]


class Roads:
    """The arrows between the boxes, found one after the other and then improved."""

    TURN, OVER, BRANCH = 9.0, 14.0, 6.0

    def __init__(self, area: tuple, boxes: dict, blocked: list) -> None:
        self.x0, self.y0, self.x1, self.y1 = area
        self.boxes, self.solid, self.close = boxes, set(), set()
        for x, y, w, h in [(b.x, b.y, b.w, b.h) for b in boxes.values()] + blocked:
            self.solid |= {(a, b) for a in range(math.floor(x), math.ceil(x + w) + 1) for b in range(math.floor(y), math.ceil(y + h) + 1)}
            self.close |= {(a, b) for a in range(math.floor(x) - 2, math.ceil(x + w) + 3) for b in range(math.floor(y) - 2, math.ceil(y + h) + 3)}
        self.used: dict = {}  # node -> {bundle: flat 1, steep 2 or corner 3}
        self.doors: dict = {}  # bundle -> [border nodes]
        self.paths: dict = {}

    def border(self, name: str) -> dict:
        """``{node: (outward, price)}`` of a box's edges; arrows prefer the sides and the middle."""
        b, out = self.boxes[name], {}
        for k in range(EDGE, b.h - EDGE + 1):
            price = 0.12 * abs(k - b.h / 2)
            out[(b.x + b.w, b.y + k)] = ((1, 0), price)
            out[(b.x, b.y + k)] = ((-1, 0), price)
        for k in range(EDGE, b.w - EDGE + 1):
            price = 3 + 0.12 * abs(k - b.w / 2)
            out[(b.x + k, b.y + b.h)] = ((0, 1), price)
            out[(b.x + k, b.y)] = ((0, -1), price + 4 * (k < b.wide))  # beside the title
        return out

    def free_doors(self, bundle: int, name: str, room: int) -> dict:
        taken = [d for i, doors in self.doors.items() if i != bundle for d in doors]
        return {node: v for node, v in self.border(name).items() if all(abs(node[0] - x) + abs(node[1] - y) >= room for x, y in taken)}

    def search(self, bundle: int, source: str, target: str, tree: list) -> tuple | None:
        goal, box = self.free_doors(bundle, target, 5) or self.free_doors(bundle, target, 3), self.boxes[target]
        heap, seen, came = [], {}, {}

        def left(x: int, y: int) -> float:
            return max(box.x - x, 0, x - box.x - box.w) + max(box.y - y, 0, y - box.y - box.h)

        def push(node: tuple, d: int, price: float, before: tuple | None) -> None:
            if price < seen.get((node, d), 1e9):
                seen[(node, d)] = price
                came[(node, d)] = before
                heapq.heappush(heap, (price + left(*node), price, node, d))

        if tree:
            ends = {node for path in tree if len(path) > 5 for node in path[:3] + path[-3:]} - set(branches(tree))
            legs = {(a, (b[0] - a[0], b[1] - a[1])) for path in tree for line in (path, path[::-1]) for a, b in zip(line, line[1:])}
            bent, heads = {node for path in tree for node in path if self.used[node][bundle] == 3}, {node for path in tree for node in path[-6:]}
            for node in {node for path in tree for node in path} - ends:
                if len(self.used[node]) == 1:  # one dot for two branches, or two that stand well apart, and not right before an arrow head
                    crowded = node not in bent and any(0 < abs(node[0] - x) + abs(node[1] - y) < 4 for x, y in bent)
                    for d in range(4):
                        if (node, WAYS[d]) not in legs:
                            push(node, d, self.BRANCH + (self.TURN if crowded else 0) + (4 if node in heads else 0), None)
        for node, (out, price) in (self.free_doors(bundle, source, 5) or self.free_doors(bundle, source, 3)).items():
            push(node, WAYS.index(out), price + (12 if tree else 0), None)
        while heap:
            _, price, node, d = heapq.heappop(heap)
            if seen[(node, d)] < price:
                continue
            if node in goal and came[(node, d)] is not None:
                path, state = [node], (node, d)
                while came[state] is not None:
                    state = came[state]
                    path.append(state[0])
                return price, path[::-1]
            crossing = len(self.used.get(node, {})) and came[(node, d)] is not None and set(self.used[node]) != {bundle}
            for turn in (0,) if came[(node, d)] is None or crossing else (0, 1, 3):
                way = (d + turn) % 4
                dx, dy = WAYS[way]
                new = node[0] + dx, node[1] + dy
                final = new in goal and goal[new][0] == (-dx, -dy)
                if not (self.x0 <= new[0] <= self.x1 and self.y0 <= new[1] <= self.y1) or new in self.solid and not final:
                    continue
                cost = price + 1 + (self.TURN if turn else 0) + (goal[new][1] if final else 0) + (0.7 if new in self.close and not final else 0)
                other = self.used.get(new, {})
                if bundle in other or any(v != (2 if dx else 1) for v in other.values()):
                    continue
                cost += self.OVER * len(other)
                for far, price_near in ((1, 9), (2, 6), (3, 3)):
                    for side in (far, -far):
                        beside = self.used.get((new[0] + dy * side, new[1] + dx * side))
                        if beside and any(n != bundle and v in (1 if dx else 2, 3) for n, v in beside.items()):
                            cost += price_near
                push(new, way, cost, (node, d))
        return None

    def mark(self, bundle: int, path: list) -> None:
        for i, node in enumerate(path):
            before, after = path[max(0, i - 1)], path[min(len(path) - 1, i + 1)]
            bits = (1 if before[0] != after[0] else 0) | (2 if before[1] != after[1] else 0)
            here = self.used.setdefault(node, {})
            here[bundle] = here.get(bundle, 0) | bits

    def connect(self, bundle: int, source: str, targets: list) -> float:
        total, self.paths[bundle], self.doors[bundle] = 0.0, [], []
        near = sorted(targets, key=lambda t: abs(self.boxes[t].x - self.boxes[source].x) + abs(self.boxes[t].y - self.boxes[source].y))
        for target in near:
            found = self.search(bundle, source, target, self.paths[bundle])
            if found is None:
                total += 1000
                continue
            price, path = found
            total += price
            self.mark(bundle, path)
            self.paths[bundle].append(path)
            self.doors[bundle] += [n for n in (path[0], path[-1]) if n in self.border(source) or n in self.border(target)]
        return total

    def clear(self, bundle: int) -> None:
        for node in [n for n, here in self.used.items() if bundle in here]:
            del self.used[node][bundle]
            if not self.used[node]:
                del self.used[node]
        self.paths[bundle], self.doors[bundle] = [], []

    def run(self, bundles: list, rounds: int = 4) -> float:
        def far(i: int) -> int:
            a = self.boxes[bundles[i].source]
            return math.fsum(abs(self.boxes[t].x - a.x) + abs(self.boxes[t].y - a.y) for t in bundles[i].targets)

        costs = {i: self.connect(i, bundles[i].source, bundles[i].targets) for i in sorted(range(len(bundles)), key=lambda i: (far(i), i))}
        for _ in range(rounds):
            before = math.fsum(costs.values())
            for i in sorted(costs, key=lambda i: (-costs[i], i)):
                self.clear(i)
                costs[i] = self.connect(i, bundles[i].source, bundles[i].targets)
            if math.fsum(costs.values()) >= before - 1e-9:
                break
        return math.fsum(costs.values())


def corners(path: list) -> list:
    """The points of a path where it begins, turns and ends."""
    return [p for i, p in enumerate(path) if i in (0, len(path) - 1) or (path[i - 1][0] != path[i + 1][0] and path[i - 1][1] != path[i + 1][1])]


def tip(points: list) -> tuple:
    """``(x, y, way)`` of an arrow head at the end of a line."""
    (ax, ay), (bx, by) = points[-2:]
    return bx, by, ((bx > ax) - (bx < ax), (by > ay) - (by < ay))


def meet(a: tuple, b: tuple, room: float = 0.0) -> bool:
    """Whether two rectangles (x0, y0, x1, y1) overlap."""
    return a[0] < b[2] + room and b[0] < a[2] + room and a[1] < b[3] + room and b[1] < a[3] + room


def branches(paths: list) -> list:
    """The nodes where an arrow of a signal leaves another one, in the order of the arrows, each once."""
    return list(dict.fromkeys(path[0] for path in paths if any(path[0] in other for other in paths if other is not path)))


def name_places(paths: list, wide: float, high: float) -> list:
    """Where the name of an arrow may stand, best first: ``[(price, rectangle, justify)]``. Behind the first branch it would read as the
    name of that branch alone."""
    places, apart, before = [], branches(paths), set()
    for path in paths:
        if path[0] not in apart:
            before |= set(path[:min((i for i, node in enumerate(path) if node in apart), default=len(path)) + 1])
    for path in paths:
        points = corners(path)
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            a, b = (x1, x2) if y1 == y2 else (y1, y2)
            a, b = min(a, b), max(a, b)
            middle, along = (a + b) / 2, a + 0.5
            while along <= b:
                off = 0.06 * abs(along - middle) + (0 if ((int(along), y1) if y1 == y2 else (x1, int(along))) in before else BEHIND)
                if y1 == y2:
                    over = max(0.0, wide - (b - a)) * 0.15
                    places += [(off + over, (along - wide / 2, y1 - 0.7 - high, along + wide / 2, y1 - 0.7), ""),
                               (off + over + 1, (along - wide / 2, y1 + 1.0, along + wide / 2, y1 + 1.0 + high), "")]
                else:
                    over = max(0.0, high - (b - a)) * 0.15
                    places += [(off + over + 1, (x1 + 0.9, along - high / 2, x1 + 0.9 + wide, along + high / 2), "left"),
                               (off + over + 1.2, (x1 - 0.9 - wide, along - high / 2, x1 - 0.9, along + high / 2), "right")]
                along += 1
    return sorted(places, key=lambda p: p[0])


@dataclass
class Laid:
    """The boxes of a block diagram and what comes to them from outside."""

    boxes: dict
    outside: list  # (block, side, ways, kind, the lines of its text); ways: inward, outward or both
    left: int  # nodes for the arrows and texts beside the boxes
    right: int
    over: int  # nodes that the whole is too high
    cut: int  # places where words of the titles are cut, because they are longer than a line in their box
    scale: float
    sizes: tuple


def lay_out(blocks: list, drawn: list, named: list, plan: tuple, area: tuple, outline: bool, says: dict, frame: int, power: tuple, scale: float,
            brief: bool) -> Laid:
    """The boxes in the columns and rows of ``plan``, as wide and high as their texts and arrows need. ``drawn``, ``named``: the bundles
    that are drawn as arrows and those that are named in the boxes; ``brief``: without the texts below the titles; the others as for `draw`."""
    columns, rows, place = plan
    title_size, body_size, name_size = sizes = tuple(round(size * scale, 2) for size in SIZES)
    x0, y0, x1, y1 = area

    # what comes from outside or leaves the board, at the outer edges
    outside, feet = [], {b.id: [] for b in blocks}
    for b in blocks:
        c, r = place[b.id]
        sides = (["left"] if c == 0 else []) + (["right"] if c == columns - 1 else []) + (["top"] if r == 0 else []) + (["bottom"] if r == rows - 1 else [])
        for entry in dict.fromkeys(b.inputs + b.outputs):
            ways = [way for way, entries in (("in", b.inputs), ("out", b.outputs)) if entry in entries]
            wish = ("left", "top", "bottom", "right") if "in" in ways else ("right", "bottom", "top", "left")
            side, kind = next((s for s in wish if s in sides), None), "supply" if entry in power else "signal"
            if side is None:
                feet[b.id].append((("→ " if "in" in ways else "") + entry + (" →" if "out" in ways else ""), kind))
            else:
                outside.append((b.id, side, ways, kind, entry))
    for b in named:
        for name in (b.source, *b.more):
            feet[name].append((f"{says['gives']} {b.label}", "supply"))
        for t in b.targets:
            feet[t].append((f"{says['takes']} {b.label}", "supply"))
    for name, lines in feet.items():  # one line for all supplies a block takes
        merged: dict = {}
        for text, kind in lines:
            head = next((says[k] for k in ("gives", "takes") if kind == "supply" and text.startswith(says[k] + " ")), None)
            merged.setdefault((head, kind) if head else (text, kind), []).append(text[len(head) + 1:] if head else "")
        feet[name] = [(f"{head} {', '.join(dict.fromkeys(rest))}" if any(rest) else head, kind) for (head, kind), rest in merged.items()]

    def margin(side: str, room: float) -> int:  # and the texts there in lines of at most room mm
        there = [i for i, o in enumerate(outside) if o[1] == side]
        for i in there:
            beside = sum(1 for o in outside if o[:2] == outside[i][:2]) if side in ("top", "bottom") else 1
            text, wide = outside[i][4], room / beside - (1.5 if beside > 1 else 0)
            refs = re.search(r"\([^()]*\)$", text)
            if refs and width_of(refs[0].replace(" ", "\0"), name_size, outline) <= wide:  # the connectors at its end stay together
                text = text[:refs.start()] + refs[0].replace(" ", "\0")
            outside[i] = *outside[i][:4], [line.replace("\0", " ") for line in wrap(text, wide, name_size, outline)]
        if side in ("top", "bottom"):
            return frame + (5 + math.ceil(0.9 + line_of(name_size) * max(len(outside[i][4]) for i in there)) if there else 0)
        return frame + (max(9, math.ceil(max(width_of(t, name_size, outline) for i in there for t in outside[i][4]) / CELL) + 3) if there else 2)

    left, right = (margin(side, 24.0 * scale) for side in ("left", "right"))
    gap = {1: 0, 2: 34, 3: 27}.get(columns, 21)
    w = min(50, (x1 - x0 - left - right - gap * (columns - 1)) // columns)
    top, bottom = (margin(side, max(24.0 * scale, w * CELL)) for side in ("top", "bottom"))
    if columns > 1:
        gap = min(44, (x1 - x0 - left - right - w * columns) // (columns - 1))
    sx = x0 + left + (x1 - x0 - left - right - w * columns - gap * (columns - 1)) // 2

    doors = {b.id: [0, 0] for b in blocks}  # arrows on the two sides, at most
    for b in drawn:
        for t in b.targets:
            c = place[t][0] - place[b.source][0]
            doors[t][0 if c > 0 else 1] += 1
        doors[b.source][1 if any(place[t][0] >= place[b.source][0] for t in b.targets) else 0] += 1
    faces, heights, room = {}, [0] * rows, w * CELL - 5
    cut = sum(len(wrap(word, room, title_size, outline)) - 1 for b in blocks for word in (b.title or b.id).split())
    for b in blocks:
        title = wrap(b.title or b.id, room, title_size, outline)
        text = wrap(b.text, room, body_size, outline) if b.text and not brief else []
        foot = [(line, kind) for entry, kind in feet[b.id] for line in wrap(entry, room, body_size, outline)]
        faces[b.id] = title, text, foot
        need = 3.6 + line_of(title_size) * len(title) + line_of(body_size) * len(text) + (1 + line_of(body_size) * len(foot) if foot else 0) + 1
        heights[place[b.id][1]] = max(heights[place[b.id][1]], math.ceil(need), 14, 2 * EDGE + 5 * (max(doors[b.id]) - 1))
        for side in ("left", "right"):  # each arrow from outside has its text over it, below the arrow before
            high = [math.ceil(line_of(name_size) * len(o[4]) + 1.6) for o in outside if o[:2] == (b.id, side)]
            if len(high) > 1:
                heights[place[b.id][1]] = max(heights[place[b.id][1]], (len(high) + 1) * max(high))
    free = y1 - y0 - top - bottom - sum(heights)
    between = min(20, max(6, free // max(1, rows - 1))) if rows > 1 else 0
    if rows > 1 and free - between * (rows - 1) > 0:  # what is left makes the boxes a little higher
        more = min(8, (free - between * (rows - 1)) // rows)
        heights = [h + more for h in heights]
    elif rows == 1:
        heights = [max(h, 18) for h in heights]
    used = sum(heights) + between * (rows - 1)
    sy = y0 + top + max(0, (y1 - y0 - top - bottom - used) // 3)
    boxes = {}
    for b in blocks:
        c, r = place[b.id]
        long = max(width_of(line, title_size, outline) for line in faces[b.id][0]) / CELL + 3
        boxes[b.id] = Box(b.id, sx + c * (w + gap), sy + sum(heights[:r]) + r * between, w, heights[r], *faces[b.id], long)
    return Laid(boxes, outside, left, right, max(0, y0 + top + used + bottom - y1), cut, scale, sizes)


def draw(blocks: list, bundles: list, area: tuple, outline: bool, says: dict, frame: int = 0, equal: tuple = (), power: tuple = ()) -> Diagram:
    """The block diagram on ``area`` (x0, y0, x1, y1). ``blocks`` have id, title, text, inputs, outputs and at (see draw_schematic.Block);
    ``says``: the words 'takes' and 'gives' of the supplies that are named in the boxes instead of drawn; ``frame``: room to keep
    free around the boxes for a frame that holds them all; ``equal``: lists of blocks with the same circuit; ``power``: the inputs
    and outputs that are a supply. What a block has as input and as output is one arrow with two heads."""
    ids = [b.id for b in blocks]
    scale = 1.35 if len(ids) <= 4 else 1.15 if len(ids) <= 6 else 1.0
    drawn, named = [], []
    for b in bundles:  # the way of the power through the board is drawn; what only feeds its circuits is named in the boxes
        aside = b.kind == "supply" and not b.both and (len(b.targets) > 3 or not b.main and len(b.targets) > (2 if len(ids) <= 6 else 1))
        (named if aside else drawn).append(b)
    plans = arrange(ids, drawn, {b.id: tuple(b.at) for b in blocks if b.at}, {b.id for b in blocks if b.inputs}, {b.id for b in blocks if b.outputs}, equal)
    laid = None
    for brief, plan, smaller in ((brief, plan, smaller) for brief in (False, True) for plan in plans for smaller in (1.0, 0.9, 0.8)):
        now = lay_out(blocks, drawn, named, plan, area, outline, says, frame, power, scale * smaller, brief)
        if laid is None or (now.over, now.cut) < (laid.over, laid.cut):
            laid = now
        if not laid.over and not laid.cut:  # else with smaller letters, in other rows and columns, or without the texts, which stand on the other sheets as well
            break
    x0, y0, x1, y1 = area
    boxes, outside, left, right, scale, (_, _, name_size) = laid.boxes, laid.outside, laid.left, laid.right, laid.scale, laid.sizes
    diagram = Diagram([boxes[name] for name in ids], sizes=laid.sizes, over=laid.over)

    # the outside arrows
    blocked, taken = [], {}
    for name, side, ways, kind, lines in outside:
        box, high = boxes[name], line_of(name_size) * len(lines)
        wide = max(width_of(t, name_size, outline) for t in lines) / CELL
        same = [o for o in outside if o[0] == name and o[1] == side]
        i = taken[(name, side)] = taken.get((name, side), -1) + 1
        if side in ("left", "right"):
            y = box.y + (box.h * (i + 1)) // (len(same) + 1) if len(same) > 1 else box.y + min(box.h // 2, 9)
            reach = left if side == "left" else right
            near, far = (box.x, box.x - reach + 1) if side == "left" else (box.x + box.w, box.x + box.w + reach - 1)
            path = [(far, y), (near, y)] if "in" in ways else [(near, y), (far, y)]
            diagram.texts.append((kind, far if side == "left" else near + frame + 1.5, y - 0.8 - high, "left", lines))
            blocked.append((min(near, far) + (0 if side == "left" else 1), y - 1 - high, reach - 2, high + 2))
        else:
            x = box.x + (box.w * (2 * i + 1)) // (2 * len(same))
            near, far = (box.y, box.y - 5 - frame) if side == "top" else (box.y + box.h, box.y + box.h + 5 + frame)
            path = [(x, far), (x, near)] if "in" in ways else [(x, near), (x, far)]
            diagram.texts.append((kind, x, far - 0.4 - high if side == "top" else far + 0.9, "", lines))
            blocked.append((x - max(1, wide / 2), min(near, far) + (1 if side == "bottom" else -high - 0.5), max(2, wide), abs(far - near) - 1 + high))
        diagram.lines.append((kind, path))
        diagram.heads += [(kind, *tip(points)) for points in (path, path[::-1])[:len(ways)]]

    roads = Roads((x0, y0, x1, y1), boxes, blocked)
    roads.run(drawn)
    for i, b in enumerate(drawn):
        for path in roads.paths[i]:
            points = corners(path)
            diagram.lines.append((b.kind, points))
            if b.sure:
                diagram.heads.append((b.kind, *tip(points)))
            if b.both and path is roads.paths[i][0]:
                diagram.heads.append((b.kind, *tip(points[::-1])))
        diagram.dots += [(b.kind, *node) for node in branches(roads.paths[i])]

    # the names, those with the fewest free places first
    walls = [(b.x, b.y, b.x + b.w, b.y + b.h) for b in boxes.values()] + [(x, y, x + bw, y + bh) for x, y, bw, bh in blocked]
    strokes = [(min(p[0], q[0]) - 0.3, min(p[1], q[1]) - 0.3, max(p[0], q[0]) + 0.3, max(p[1], q[1]) + 0.3, points)
               for _, points in diagram.lines for p, q in zip(points, points[1:])]
    options, trees = {}, {}  # arrows of one bundle that leave its box apart from each other have the name twice
    for i in range(len(drawn)):
        grown: list = []
        for path in roads.paths[i]:
            tree = next((t for t in grown if any(path[0] in p for p in t)), None)
            if tree is None:
                grown.append([path])
            else:
                tree.append(path)
        trees.update({(i, k): t for k, t in enumerate(grown)})
    for key, paths in trees.items():
        b, choices, own = drawn[key[0]], [], [corners(path) for path in paths]
        names = b.label
        longest = max(width_of(name, name_size, outline) for name in names.split())
        for limit in dict.fromkeys(max(longest, size * scale) for size in (30.0, 20.0, 12.0, 45.0)):  # a name is never cut in two
            lines = wrap(names, limit, name_size, outline)
            wide, high = max(width_of(t, name_size, outline) for t in lines) / CELL + 1.2, line_of(name_size) * len(lines)
            for price, box, justify in name_places(paths, wide, high):
                hits = sum(meet(box, r, 0.5) for r in walls) + sum(meet(box, r, 0.1 if r[4] in own else 0.6) for r in strokes)
                price += 6 * any(r[4] not in own and r[3] - r[1] < 1 and meet(box, r, 1.8) for r in strokes)  # it would read as the name of that line
                outside_area = box[0] < x0 or box[1] < y0 or box[2] > x1 or box[3] > y1
                choices.append((price + 1.5 * (len(lines) - 1) + 30 * hits + 60 * outside_area, box, justify, lines))
        options[key] = sorted(choices, key=lambda c: c[0])[:160]
    chosen: dict = {}
    for _ in range(3):
        for i in sorted(options, key=lambda i: (sum(1 for c in options[i] if c[0] < 30), i)):
            others = [c[1] for j, c in chosen.items() if j != i]
            if options[i]:
                chosen[i] = min(options[i], key=lambda c: c[0] + 25 * sum(meet(c[1], o, 0.3) for o in others))
    free = {key for key, choice in chosen.items() if choice[0] < 30}
    for (i, k), (_, box, justify, lines) in chosen.items():
        named = any(j == i for j, _ in free)
        if (i, k) in free or not named and k == 0:
            x = box[0] if justify == "left" else box[2] if justify == "right" else (box[0] + box[2]) / 2
            diagram.texts.append((drawn[i].kind, x, box[1], justify, lines))
            diagram.unplaced += not named
    diagram.lost = sum(len(b.targets) - len(roads.paths[i]) for i, b in enumerate(drawn))
    return diagram
