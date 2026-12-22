# Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE.
"""Pre-check of a design file, before the user is asked to confirm it: what ai-eda's own simulation, ERC, DRC and review say about it.

    python <skill>/scripts/precheck.py FILE.json [--answer KEY=VALUE ...] [--pictures DIR] [--python PATH]

`ai-eda run` simulates and lays out a design only after the user confirmed its table, and never replaces a confirmed one. This
script runs the same stages on FILE in a temporary folder and prints the outcome, so that a wrong value, pin order or
expectation is corrected in the file first. It confirms nothing: it types no answer for the user, refuses `confirm_*` and
`accept_*` answers, writes nothing into a project and keeps no design file (only pictures, with --pictures). Its result is not
the project's verdict; the user still has to see and confirm the table of `ai-eda run`.

--answer    the answers the project's run gets (requirements, pcb.placement_policy), so that the review can trace them
--pictures  also draw the schematic and the board into DIR (SVG, and PNG to look at), before the confirmation
--python    the Python that has ai-eda; without it this one, else the one behind the `ai-eda` on PATH

Exit codes: 0 simulation, ERC and DRC PASS and nothing FAILs; 1 something did not pass, the lines say what; 2 usage error, or
ai-eda refused the file; 3 the pre-check could not be made here (no ai-eda, or it stopped on an error).
Python 3.8 or newer can start it, the work is done by ai-eda's own Python; standard library only.
"""

from __future__ import annotations

import argparse
import importlib.util
import ntpath
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

#: the project's name in the temporary folder
NAME = "precheck"
#: set for the second start, with ai-eda's Python: that one never starts a third
CHILD = "EDA_PRECHECK_CHILD"
#: the pipeline's stages from the applied design to the review: every one that can FAIL after the user's confirmation
STAGES = ("PLACEMENT", "FAB_CAPABILITY", "IR_BUILD", "CALCULATION", "SPICE", "SCHEMATIC", "ERC", "PCB", "DRC", "MANUFACTURABILITY",
          "MANUFACTURING_OUTPUTS", "INDEPENDENT_REVIEW")
#: SPICE's names for a device's nodes, in the order it reads them; a subcircuit's are on its .subckt line
TERMINALS = {"D": ["anode", "cathode"], "Q": ["collector", "base", "emitter", "substrate"], "M": ["drain", "gate", "source", "bulk"]}
PREFIXES = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
UNITS = {"R": "R|[oO]hms?|Ω|Ω", "C": "F", "L": "H"}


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
    """One line per part but R, C and L: pin number, the library's name for it, its net, and what the model takes it for. A part the
    simulation leaves out (a connector, a button) is listed too: no simulation sees how it is wired.
    """
    net_of, node_of, lines = nets_of_pins(ir), model_nodes(ir), []
    for part in ir.components:
        # a node that is only a number is no pin number: the card's comments say what it is
        roles = {p.number: f"node {n}" if n.isdigit() else n for p in part.pins for n in [node_of.get((part.ref, p.number))] if n is not None}
        named = {p.number: p.name for p in part.pins if p.name not in ("", "~", p.number, f"Pin_{p.number}")}
        if not named and part.symbol is not None and part.symbol.name.startswith("C_Polarized"):
            named = {"1": "+", str(len(part.pins)): "-"}  # KiCad draws the + at the first pin, the last one is the other end, and names neither
        if roles or named or ((part.spice is None or part.spice.exclude) and part.pins):
            lines.append(f"{part.ref} {part.value}: " + ", ".join(
                p.number + (f" ({named[p.number]})" if p.number in named else "") + f" on {net_of.get((part.ref, p.number), 'NO NET')}"
                + (f" as {roles[p.number]}" if p.number in roles else "") for p in sorted(part.pins, key=lambda p: (len(p.number), p.number))))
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
        elif stated and abs(stated - used) > 1e-3 * abs(used):  # a 0 ohm link may stand for a small resistance
            different.append(f"{part.ref}: value {part.value!r} is {stated:.6g}, but {simulated} is simulated")
    return different, unread


def joined_in_simulation_only(ir) -> tuple[list[str], list[str]]:
    """What connects two nets of the board in the simulation and, as far as the file says, not on the board, where every check still
    PASSes: ``(open, to look at)``.

    A stimulus or an element (a supply, a load, a push button; on through private nodes) stands for something at a part the
    simulation leaves out, so one such part has a pin on both nets. A 0 V source is an ammeter that splits one net, unless it stands
    for such a part that can join the two (a fuse, a jumper, a closed switch; a connector only with two pins). A ``.subckt`` port named
    ``gnd`` or ``0`` is ngspice's ground on whatever net its pin is.
    """
    if ir.simulation is None:
        return [], []
    most = {p.ref: 2 if p.symbol is not None and p.symbol.library.startswith("Connector") else 3 for p in ir.components if p.spice is None or p.spice.exclude}
    parts = {n.name: {p.component_ref for p in n.pins} for n in ir.nets}
    left_out = {net: refs & set(most) for net, refs in parts.items()}
    ground = {n.name for n in ir.nets if n.kind.value == "ground"}
    swept = {a.params["source"].value for a in ir.simulation.analyses if "source" in a.params}
    net_of = nets_of_pins(ir)
    grounded = [(pin, net_of.get(pin, "NO NET"), node) for pin, node in model_nodes(ir).items() if node.lower() in ("gnd", "0")]
    apart = [f"{pin[0]}.{pin[1]} is on {net}, but the model's port {node} is the ground in the simulation, whatever the net" for pin, net, node in grounded if net not in ground]
    look, paths = [], []
    for item in (*ir.simulation.stimuli, *ir.simulation.elements):
        nodes, names = {item.net, item.reference_net}, [item.id]
        ammeter = (getattr(item, "source", "") == "voltage" and item.kind.value == "dc" and item.value is not None and item.value.value == 0
                   and "ac" not in item.params and item.id not in swept)
        if not ammeter or not nodes <= set(parts):
            for path in [path for path in paths if path[0] & nodes - set(parts)]:  # they meet at a private node
                paths.remove(path)
                nodes, names = nodes | path[0], path[1] + names
            paths.append((nodes, names))
        elif not any(sum(ref in refs for refs in left_out.values()) <= most[ref] for ref in left_out[item.net] & left_out[item.reference_net]):
            said = f"the 0 V stimulus {item.id} joins the nets {item.net} and {item.reference_net} in the simulation"
            outside = sorted(set().union(*(left_out[net] for net in nodes - ground))) if ground & nodes else []
            if outside:  # an input held low from outside, or a way back that only the ammeter closes
                look.append(f"{said}; on the board only {' or '.join(outside)} can")
            else:
                apart.append(f"{said} only; no copper joins them")
    for nodes, names in paths:
        nets = sorted(nodes & set(parts))
        signals = [net for net in nets if net not in ground]
        if len(nets) < 2 or set.intersection(*(left_out[net] for net in nets)) or (ground & nodes and all(left_out[net] & left_out[g] for net in signals for g in ground)):
            continue
        said = f"{' + '.join(names)} between {' and '.join(nets)} is in the simulation only: "
        bare, beside = [net for net in nets if not left_out[net]], sorted(set.intersection(*(parts[net] for net in nets)))
        if bare and not beside:
            apart.append(f"{said}no part left out of it (a connector, a button) has a pin on {' or '.join(bare)}")
        elif beside:
            look.append(f"{said}right if it belongs to {' or '.join(beside)}, which has pins there; a load or a supply needs a connector")
        else:
            look.append(f"{said}no single part left out of it has pins on all of them (" + "; ".join(f"{net}: {', '.join(sorted(left_out[net]))}" for net in nets) + ")")
    return apart, look


def requirements_not_given(ir) -> list[str]:
    """The requirement ids the file names that no answer created: in the project's run they are typed with --answer."""
    named = [r for item in (*ir.components, *ir.nets) for r in item.serves_requirements]
    named += [e.requirement_id for e in (ir.simulation.expectations if ir.simulation is not None else []) if e.requirement_id]
    return sorted(set(named) - {r.id for r in ir.requirements.requirements})


def placement_notes(message: str) -> list[str]:
    """What the long line of the PLACEMENT stage says was not reached: parts not placed or not routed, supply capacitors no pin
    association places, distances missed, connectors whose opening may face inwards. A note about the title is left out: it is the
    temporary project's name.
    """
    return [note for note in re.split(r"; (?![^()]*\))", message)
            if re.search(r"\bnot (?:placed|routed)\b|\bunrouted\b|: unassociated$|^constraint not met: |\bmating direction\b", note) and not note.startswith("silkscreen title")]


def unlabelled_pins(message: str, ir, place) -> list[str]:
    """The connector pins that line says got no printed name, with what a text of the file's own needs: the pad's ``place`` and the board's size.

    Not those of a connector that such a text (``board.silk_texts`` with its ``ref``) already labels.
    """
    skipped = re.search(r"pin label\(s\) skipped \([^()]*\): (.*)", message)
    if skipped is None:
        return []
    labelled = {text.component_ref for text in ir.pcb.silkscreen if text.kind == "user"}
    pins = [pin for pin in re.findall(r"(?:^|; )([A-Z]+\d+)\.(\S+) ([^:;]+):", skipped.group(1)) if pin[0] not in labelled]
    where = ", ".join("{}.{} {} (pad at {:g}, {:g} mm)".format(ref, number, net, *place(ref, number)) for ref, number, net in pins)
    return [f"no printed label at {where} on the {ir.pcb.outline.width_mm:g} x {ir.pcb.outline.height_mm:g} mm board: print it with board.silk_texts, or tell the user which pad is which"] if pins else []


def violations(result) -> list[str]:
    """What an ERC or DRC result found, one line per item: its type, KiCad's sentence, the places."""
    items = [i for key in ("errors", "warnings", "other_severity") for i in result.details.get(key) or []]
    return [f"{i.get('type', '?')}: {i.get('description', '')} [" + "; ".join(str(x.get("description", "")) for x in i.get("items") or []) + "]" for i in items]


def findings(ir, outcomes: dict, place) -> tuple[list[str], list[str]]:
    """What the stages' ``outcomes`` and the readings above say, as lines to print, and what of it keeps the file from passing."""
    latest, placed = ir.validation.latest_by_check(), outcomes["PLACEMENT"].message
    lines, bad = [f"PLACEMENT {note}" for note in placement_notes(placed) + unlabelled_pins(placed, ir, place)], []
    for name in ("SPICE", "ERC", "DRC"):
        outcome, result = outcomes[name], latest.get(f"kicad.{name.lower()}")
        lines.append(f"{name} {outcome.status.value}: {outcome.message}")
        if name == "SPICE":
            lines += [f"  {r.status.value:<12} {check[6:]}: {r.message}" for check, r in latest.items() if check.startswith("spice.")]
        elif result is not None:
            lines += [f"  {line}" for line in violations(result)]
        if outcome.status.value != "PASS":
            bad.append(f"{name} {outcome.status.value}")
    failed = [r for check, r in latest.items() if r.status.value == "FAIL" and not check.startswith(("spice", "kicad."))]
    lines += [f"FAIL {r.check_id}: {r.message}" for r in failed]
    bad += [r.check_id for r in failed]
    (different, unread), (apart, look), missing = value_texts(ir), joined_in_simulation_only(ir), requirements_not_given(ir)
    lines += [f"VALUE {line}" for line in different + unread] + [f"OPEN {line}" for line in apart] + [f"OPEN? {line}" for line in look]
    if missing:
        lines.append(f"REQUIREMENTS the file names and no --answer gave here: {', '.join(missing)}. Give the answers the project's run gets.")
    return lines, bad + ["value texts"] * bool(different) + ["open on the board"] * bool(apart) + ["requirements not given"] * bool(missing)


def verdict(bad: list[str], answers: dict[str, str]) -> tuple[int, str]:
    """The exit code and the last line. The board answers are repeated there: the run that confirms the table needs them again."""
    if bad:
        return 1, f"RESULT: not passed ({', '.join(bad)}). Correct the file, or know why it is right, before the user is shown its table."
    board = " ".join(f"--answer {key}={value}" for key, value in answers.items() if key.startswith("pcb."))
    return 0, ("RESULT: simulation, ERC and DRC PASS and nothing FAILs. This is not the project's verdict: run ai-eda with the file, show the user its table and wait for the answer."
               + (f" The run that confirms it needs {board} again, else it builds another board." if board else ""))


def precheck(design: str, answers: dict[str, str], pictures: Path | None) -> int:
    """Run the stages on ``design`` in a temporary folder and print what they say. Needs ai-eda importable."""
    from ai_eda.agents import AgentContext, IRProposal
    from ai_eda.cli import new_project
    from ai_eda.design.design_file import DesignFileError, load_design_file
    from ai_eda.ir import CircuitIR
    from ai_eda.tools.kicad import KicadCli, KicadLibrary
    from ai_eda.tools.kicad.geometry import pad_copper_center
    from ai_eda.tools.spice import NgspiceShared
    from ai_eda.workflow import Orchestrator, Stage

    library, kicad = KicadLibrary(), KicadCli()
    try:
        plan = load_design_file(design, library)
    except DesignFileError as e:
        print(e, file=sys.stderr)
        return 2
    if pictures is not None:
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

        def pad_place(ref: str, number: str) -> tuple[float, float]:
            part = next(p for p in ir.components if p.ref == ref)
            return pad_copper_center(ir.pcb.placement(ref), library.load_footprint(part.footprint).pad(number))

        ir = CircuitIR.load(new_project(NAME, None, folder))
        ctx = AgentContext(workdir=folder, tools={"kicad_cli": kicad, "kicad_library": library, "spice": NgspiceShared()}, answers=answers)
        pipeline = Orchestrator(ctx)
        analysed = pipeline.stages[Stage.REQUIREMENT_ANALYSIS](ir, ctx)
        said = analysed.message.replace("no LLM configured: free-text parsing skipped, baseline checklist only", "").strip(" ;")
        if said:
            say(f"ANSWERS {said}")
        pipeline.apply_proposals(ir, [IRProposal(description=c.description, target=c.target, operation=c.operation, payload=c.payload, rationale=c.rationale)
                                      for c in plan.for_board(ir.pcb).changes])
        for number, line in enumerate(wiring(ir)):
            if number == 0:
                say("WIRING, pin number (the library's name for it) on net as what the model takes it for - compare it with the datasheet and your circuit:")
            say(f"  {line}")
        lines, bad = findings(ir, {name: pipeline.stages[Stage[name]](ir, ctx) for name in STAGES}, pad_place)
        for line in lines:
            say(line)
        if pictures is not None:
            try:
                draw(kicad, folder, pictures)
            except Exception as e:  # noqa: BLE001 - a picture less is no reason to lose the results printed above
                print(f"no more pictures: {type(e).__name__}: {e}")
    code, last = verdict(bad, answers)
    print(last)
    return code


def draw(kicad, folder: Path, out: Path) -> None:
    """The schematic and the board in ``out``: the SVG files deliver.py draws, and to look at the circuit and the board's two sides as PNG."""
    sys.dont_write_bytecode = True  # no cache folder in the skill's own
    import deliver  # beside this file

    drawn = deliver.draw(folder, NAME, folder)
    for key, path in drawn.items():
        print(f"picture: {shutil.copyfile(path, out / f'{key}.svg')}")
    if "schematic" in drawn:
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
    for stream in (sys.stdout, sys.stderr):  # a character the console's code page lacks is printed escaped, not a stop
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="backslashreplace")
            except (ValueError, OSError):
                pass
    given = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0], epilog="Exit codes: 0 passed, 1 not passed, 2 usage error or refused file, 3 not possible here.")
    parser.add_argument("design", metavar="FILE.json", help="the design file, as for ai-eda run --design")
    parser.add_argument("--answer", action="append", default=[], metavar="KEY=VALUE", help="an answer the project's run gets; no confirm_* or accept_*")
    parser.add_argument("--pictures", metavar="DIR", help="draw the schematic and the board into DIR")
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
        return precheck(args.design, answers, Path(args.pictures) if args.pictures else None)
    except Exception as e:  # noqa: BLE001 - whatever stopped it, there is no result; ai-eda's own message says why
        print(f"no pre-check: stopped by {type(e).__name__}: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
