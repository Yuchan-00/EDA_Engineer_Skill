# Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE.
"""Pre-check of a design file, before the user is asked to confirm it: what ai-eda's own simulation, ERC, DRC and review say about it.

    python <skill>/scripts/precheck.py FILE.json [--answer KEY=VALUE ...] [--pictures DIR] [--python PATH]

`ai-eda run` simulates and lays out a design only after the user confirmed its table, and never replaces a confirmed one. This
script runs the same stages on FILE in a temporary folder and prints the outcome, so that a wrong value, pin order or
expectation is corrected in the file first. It confirms nothing: it types no answer for the user, refuses `confirm_*` and
`accept_*` answers, writes nothing into a project and keeps no design file (only pictures, with --pictures). Its result is not
the project's verdict; the user still has to see and confirm the table of `ai-eda run`.

--answer    the answers the project's run gets (requirements, pcb.placement_policy), so that the review can trace them
--pictures  also draw the schematic and the board into DIR (SVG; PNG views of the board), to look at before the confirmation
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
#: the pipeline's stages from the applied design to the review; the manufacturing files take long and say nothing new about the circuit
STAGES = ("PLACEMENT", "FAB_CAPABILITY", "IR_BUILD", "CALCULATION", "SPICE", "SCHEMATIC", "ERC", "PCB", "DRC", "INDEPENDENT_REVIEW")
#: SPICE's names for a device's nodes, in the order it reads them; a subcircuit's are on its .subckt line
TERMINALS = {"D": ["anode", "cathode"], "Q": ["collector", "base", "emitter", "substrate"], "M": ["drain", "gate", "source", "bulk"]}
PREFIXES = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
UNITS = {"R": "R|ohm|Ohm|Ω|Ω", "C": "F", "L": "H"}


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
    """The number a part's value text starts with (``4k7``, ``100n 50V``, ``8.2 kohm``), or ``None`` when that is no value of this device."""
    end = r"(?=$|[\s/,;(±])"
    plain = re.match(rf"\s*(\d+(?:\.\d+)?)\s*([{''.join(PREFIXES)}]?)(?:{UNITS[device]})?{end}", text)
    if plain:
        return float(plain.group(1)) * PREFIXES.get(plain.group(2), 1.0)
    inside = re.match(rf"\s*(\d+)([{''.join(PREFIXES)}{'R' if device == 'R' else ''}])(\d+){end}", text)  # the prefix in place of the point
    return float(f"{inside.group(1)}.{inside.group(3)}") * PREFIXES.get(inside.group(2), 1.0) if inside else None


def ports(card: str) -> list[str]:
    """The port names on the card's ``.subckt`` line, continuation lines included."""
    line = re.search(r"^\s*\.subckt\s+\S+[ \t]*(.*)$", re.sub(r"\r?\n\+", " ", card), re.I | re.M)
    return re.split(r"\bparams:|\S+\s*=", line.group(1), maxsplit=1, flags=re.I)[0].split() if line else []


def wiring(ir) -> list[str]:
    """One line per part whose pins have names or roles: pin number, the library's name for it, its net, and what the model takes it for."""
    net_of = {(p.component_ref, p.pin_number): n.name for n in ir.nets for p in n.pins}
    lines = []
    for part in ir.components:
        spice, roles = part.spice, {}
        if spice is not None and not spice.exclude and spice.device is not None:
            device = spice.device.value
            names = ports(str(spice.model_card.value)) if device == "X" and spice.model_card is not None else TERMINALS.get(device, [])
            roles = dict(zip(spice.pin_order, names))
        named = {p.number: p.name for p in part.pins if p.name not in ("", "~", p.number, f"Pin_{p.number}")}
        if roles or named:
            lines.append(f"{part.ref} {part.value}: " + ", ".join(
                p.number + (f" ({named[p.number]})" if p.number in named else "") + f" on {net_of.get((part.ref, p.number), 'NO NET')}"
                + (f" as {roles[p.number]}" if p.number in roles else "") for p in sorted(part.pins, key=lambda p: (len(p.number), p.number))))
    return lines


def value_differences(ir) -> list[str]:
    """R, C and L whose value text, which the BOM orders, is not the value that is simulated; nothing in ai-eda compares the two."""
    lines = []
    for part in ir.components:
        spice = part.spice
        if spice is None or spice.exclude or spice.device is None or spice.device.value not in UNITS or spice.value is None:
            continue
        stated, used = printed_value(spice.device.value, part.value), spice.value.value
        if stated and isinstance(used, (int, float)) and abs(stated - used) > 1e-3 * abs(used):  # a 0 ohm link may stand for a small resistance
            unit = f" {spice.value.unit}" if spice.value.unit else ""
            lines.append(f"{part.ref}: value {part.value!r} is {stated:.6g}, but {used:.6g}{unit} is simulated")
    return lines


def joined_in_simulation_only(ir) -> list[str]:
    """A 0 V source (an ammeter) between two nets of the board: it closes the circuit for SPICE, on the board the two stay apart and every check PASSes."""
    ground = {n.name for n in ir.nets if n.kind.value == "ground"}
    board = {n.name for n in ir.nets} - ground
    return [f"the 0 V stimulus {s.id} joins the nets {s.net} and {s.reference_net} in the simulation only; no copper joins them"
            for s in (ir.simulation.stimuli if ir.simulation is not None else [])
            if s.source == "voltage" and s.kind.value == "dc" and s.value is not None and s.value.value == 0 and "ac" not in s.params and {s.net, s.reference_net} <= board]


def requirements_not_given(ir) -> list[str]:
    """The requirement ids the file names that no answer created: in the project's run they are typed with --answer."""
    named = [r for item in (*ir.components, *ir.nets) for r in item.serves_requirements]
    named += [e.requirement_id for e in (ir.simulation.expectations if ir.simulation is not None else []) if e.requirement_id]
    return sorted(set(named) - {r.id for r in ir.requirements.requirements})


def placement_notes(message: str) -> list[str]:
    """What the long line of the PLACEMENT stage says was not done: parts not placed or not routed, parts no pin association places."""
    return [note for note in message.split("; ") if re.search(r"\bnot (?:placed|routed)\b|\bunrouted\b|: unassociated$", note)]


def violations(result) -> list[str]:
    """What an ERC or DRC result found, one line per item: its type, KiCad's sentence, the places."""
    items = [i for key in ("errors", "warnings", "other_severity") for i in result.details.get(key) or []]
    return [f"{i.get('type', '?')}: {i.get('description', '')} [" + "; ".join(str(x.get("description", "")) for x in i.get("items") or []) + "]" for i in items]


def precheck(design: str, answers: dict[str, str], pictures: Path | None) -> int:
    """Run the stages on ``design`` in a temporary folder and print what they say. Needs ai-eda importable."""
    from ai_eda.agents import AgentContext, IRProposal
    from ai_eda.cli import new_project
    from ai_eda.design.design_file import DesignFileError, load_design_file
    from ai_eda.ir import CircuitIR
    from ai_eda.tools.kicad import KicadCli, KicadLibrary
    from ai_eda.tools.spice import NgspiceShared
    from ai_eda.workflow import Orchestrator, Stage

    library, kicad = KicadLibrary(), KicadCli()
    try:
        plan = load_design_file(design, library)
    except DesignFileError as e:
        print(e, file=sys.stderr)
        return 2
    print(f"PRE-CHECK of {design} ({plan.sha256}) in a temporary folder. Nothing is confirmed and nothing is stored in a project.")
    with tempfile.TemporaryDirectory(prefix="precheck_", ignore_cleanup_errors=True) as temporary:
        folder = Path(temporary).resolve() / NAME

        def say(text: str) -> None:
            print(text.replace(str(folder) + os.sep, "").replace(str(folder), "the temporary folder"))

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
                say("WIRING, pin number (the library's name for it) on net as what the model takes it for - compare it with the datasheet:")
            say(f"  {line}")
        outcomes = {}
        for name in STAGES:
            outcomes[name] = pipeline.stages[Stage[name]](ir, ctx)
        for note in placement_notes(outcomes["PLACEMENT"].message):
            say(f"PLACEMENT {note}")
        latest = ir.validation.latest_by_check()
        bad = []
        for name in ("SPICE", "ERC", "DRC"):
            outcome = outcomes[name]
            say(f"{name} {outcome.status.value}: {outcome.message}")
            if name == "SPICE":
                for check, result in latest.items():
                    if check.startswith("spice."):
                        say(f"  {result.status.value:<12} {check[6:]}: {result.message}")
            elif latest.get(f"kicad.{name.lower()}") is not None:
                for line in violations(latest[f"kicad.{name.lower()}"]):
                    say(f"  {line}")
            if outcome.status.value != "PASS":
                bad.append(f"{name} {outcome.status.value}")
        others = [r for check, r in latest.items() if r.status.value == "FAIL" and not check.startswith(("spice", "kicad."))]
        for r in others:
            say(f"FAIL {r.check_id}: {r.message}")
        differences, apart, missing = value_differences(ir), joined_in_simulation_only(ir), requirements_not_given(ir)
        for line in differences:
            say(f"VALUE {line}")
        for line in apart:
            say(f"OPEN {line}")
        if missing:
            say(f"REQUIREMENTS the file names and no --answer gave here: {', '.join(missing)}. Give the answers the project's run gets.")
        bad += [r.check_id for r in others] + ["value texts"] * bool(differences) + ["open on the board"] * bool(apart) + ["requirements not given"] * bool(missing)
        if pictures is not None:
            draw(kicad, folder, pictures)
    if bad:
        print(f"RESULT: not passed ({', '.join(bad)}). Correct the file, or know why it is right, before the user is shown its table.")
        return 1
    print("RESULT: simulation, ERC and DRC PASS and nothing FAILs. This is not the project's verdict: run ai-eda with the file, show the user its table and wait for the answer.")
    return 0


def draw(kicad, folder: Path, out: Path) -> None:
    """The schematic and the board as pictures in ``out``: the SVG files deliver.py draws, and views of the board's two sides as PNG."""
    sys.dont_write_bytecode = True  # no cache folder in the skill's own
    import deliver  # beside this file

    out.mkdir(parents=True, exist_ok=True)
    for key, path in deliver.draw(folder, NAME, folder).items():
        print(f"picture: {shutil.copyfile(path, out / f'{key}.svg')}")
    for side in ("top", "bottom") if (folder / f"{NAME}.kicad_pcb").exists() else ():
        try:
            print(f"picture: {kicad.render(folder / f'{NAME}.kicad_pcb', out / f'board_{side}.png', side)}")
        except Exception as e:  # noqa: BLE001 - a view less is no reason to lose the results printed above
            print(f"no view of the {side} side: {e}")


def main(argv: list[str] | None = None) -> int:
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
        python = args.python or ai_eda_python(shutil.which("ai-eda"))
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
