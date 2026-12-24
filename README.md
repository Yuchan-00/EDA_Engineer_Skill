<div align="center">

# EDA Engineer Skill

**Verification-first electronics design for AI agents**

[![License: MIT + Commons Clause](https://img.shields.io/badge/license-MIT%20%2B%20Commons%20Clause-blue)](LICENSE)
[![Agent Skill](https://img.shields.io/badge/Agent%20Skill-SKILL.md-black)](.agents/skills/eda-engineer/SKILL.md)
[![Hosts](https://img.shields.io/badge/hosts-Claude%20Code%20%7C%20Codex-555)](#supported-hosts)

[Skill](.agents/skills/eda-engineer/SKILL.md) / [Pipeline](.agents/skills/eda-engineer/references/pipeline.md) / [Answers](.agents/skills/eda-engineer/references/answers.md) / [한국어](README.ko.md)

</div>

The `eda-engineer` skill lets an AI agent design, simulate and check small electronic circuits through the
`ai-eda` CLI of the AI EDA Engineer reference system - KiCad schematic and PCB, ngspice simulation, ERC/DRC,
BOM/CPL and an independent review. Every number has a provenance, every verdict comes from a tool, and
"we could not check" is its own status.

## Quick start

Copy the skill into the folder your agent loads skills from:

```bash
# Claude Code
cp -r .claude/skills/eda-engineer <your-project>/.claude/skills/
# Codex (and other Agent Skills loaders)
cp -r .agents/skills/eda-engineer <your-project>/.agents/skills/
```

- The skill drives the `ai-eda` CLI; install the [AI EDA Engineer](https://github.com/Yuchan-00/AI_EDA_Engineer) reference system first ([what the skill expects](.agents/skills/eda-engineer/SKILL.md)).
- ERC / DRC need `kicad-cli` (KiCad 10+); SPICE needs a shared ngspice library ([details](.agents/skills/eda-engineer/references/pipeline.md)).
- No CLI at hand: [working without the CLI](.agents/skills/eda-engineer/references/without-cli.md).

Then ask in plain words - "design a 12 V to 5 V divider", "회로 설계해 줘". Under the hood the skill runs:

```bash
ai-eda new divider --dir ./divider --request "12 V to 5 V unloaded divider"
ai-eda run ./divider/ir.json --answer application="<your use>" --answer jurisdiction="<KR, EU or US>" \
  --answer input_voltage="12 V" --answer output_voltage="5 V" --no-pdf      # stops at the design table
ai-eda run ./divider/ir.json --answer confirm_design=yes --no-pdf            # only after you confirm it
ai-eda stage-reports ./divider/ir.json && ai-eda report ./divider/ir.json
python <skill>/scripts/deliver.py ./divider --lang en --blocks ./divider_blocks.json   # A4 schematic, two PDF reports, one zip
```

The agent asks you what the circuit is for and where it will be sold or used; it does not fill these in for you. A circuit
it designs itself goes through [scripts/precheck.py](.agents/skills/eda-engineer/scripts/precheck.py) first: the same
simulation, ERC and DRC in a temporary folder, so that mistakes are corrected before you are shown the table. The agent also
writes the blocks file, from which the block diagram and the sheets behind it are drawn.

## What to expect

- Most stages of a good offline run read NOT_VERIFIED, not PASS: the divider above gives PASS for SPICE, ERC, DRC and the board, and NOT_VERIFIED for 12 of the 19 stages. That means "no evidence was looked at" (parts, datasheets, regulations), not that something failed.
- RELEASE stays `not releasable` on every design: the system never assesses regulatory compliance. The zip is material for your own review, not an approval to order.
- The BOM has no manufacturer part numbers unless you choose them.
- A simulation PASS is against target values, most of them chosen by the agent, at nominal part values and one temperature. With a generic model it shows that the topology works, not that the chosen part does.
- Each part of a circuit the agent designs needs a one-unit KiCad symbol without a not-connected pin (no dual or quad op-amps, not every regulator), and a circuit changed after the build is a new project with a new confirmation.
- On a board the agent designs itself, an IC's small parts are normally placed near it and, from 4 cm² on, four M3 mounting holes (H1 to H4) are added; the board of a generic template is laid out by the tool's general placer, which does not know which part belongs to which pin. After the build only you can move parts, in KiCad: do it in the project from the zip, because the next `ai-eda run` writes the board in the project folder again over your edits, without a word.
- The boards are for low voltage and small currents. Every net gets 0.25 mm of space and tracks 0.4 mm wide (about 1.2 A), on a board with a pad pitch below 1 mm 0.2 mm and 0.25 mm (about 0.9 A), whatever its voltage and current, and no check looks at it or at how hot a regulator gets. The agent keeps mains off the board, estimates that heat and tells you which tracks to widen in KiCad.
- The tool chooses the number of copper layers and the kinds of vias, which decide the price; the agent tells you what it chose. Nor does the tool know which way a USB socket, a jack or a screw terminal opens: the agent turns it to the outside before you confirm, and that board then has no mounting holes. At a USB socket the board's edge still has to move in to the socket's face, for most of them 0.5 to 2 mm, before you order: in KiCad, or by the agent on a copy if you ask for it. The zip holds the board before that change. Look at the board picture before you order.
- The A4 sheets of the schematic are arranged by a search, at most 26 parts on one. Their connections are compared with the checked design; how well they read, no tool judges: the agent looks at every sheet, and you can move things in KiCad.
- Check the pinout of every diode, transistor and IC against its datasheet before ordering: no stage does it for you. Without a datasheet the agent asks you for one, or for your decision to go on with the KiCad library's pin numbers, and marks them as not checked.

## Description

- Requirements to KiCad project in one confirmed step: the agent designs the circuit itself as a design file (`ai-eda run --design FILE.json`), or uses a template where one fits the whole request; either is shown as a table you confirm before anything enters the design. A design file is simulated and checked before you see that table.
- A schematic to read, all on A4: the main sheet is a block diagram, the sheets behind it show the circuits in textbook style (input left, output right, supplies up, ground down). The skill draws it from the checked design as a KiCad project and hands it over only when KiCad finds the same parts and connections in both and ERC and DRC find nothing new.
- The drawing setting of `ai-eda` stays yours: the skill never sets `topology.schematic_layout`, so the tool's own sheet, which the checks are about, is drawn by its default or your own choice.
- Purchasable part values: resistors, capacitors and inductors placed at IEC 60063 E-series values, and the circuit judged with them.
- Simulation with ngspice against stated expectations; waveforms in the reports.
- ERC and DRC from `kicad-cli`, never from the model.
- Deterministic placement and routing in the reference system, with every track and via traceable to its rule.
- Hand-over: a summary report and a detailed report (PDF, Korean or English) and one zip with the KiCad project (the A4 sheets; in `ai-eda/` the files the checks are about), Gerbers, drill files, BOM, CPL and reports.
- Hard limits: no installing, buying, uploading or pushing on the agent's own; no confirming a design for the user; part facts read from the manufacturer's datasheet, never from memory.

## Supported hosts

| Host | Skill folder | Notes |
|---|---|---|
| Claude Code | `.claude/skills/eda-engineer/` | byte-identical copy of the `.agents` folder |
| Codex | `.agents/skills/eda-engineer/` | `agents/openai.yaml` for Codex-only metadata |
| Other Agent Skills loaders | `.agents/skills/eda-engineer/` | loads `SKILL.md` by its description |

## Documentation

#### Skill

- [SKILL.md](.agents/skills/eda-engineer/SKILL.md) - what the agent may and may not do, the happy path
- [references/pipeline.md](.agents/skills/eda-engineer/references/pipeline.md) - stages, statuses, exit codes, external actions
- [references/answers.md](.agents/skills/eda-engineer/references/answers.md) - answer keys for `--answer`
- [references/design-file.md](.agents/skills/eda-engineer/references/design-file.md) - the design file the agent writes: the pre-check, a complete measured example, pin order, the simulation grammar and the placement
- [references/drawing.md](.agents/skills/eda-engineer/references/drawing.md) - the blocks file from which the A4 sheets are drawn, and what to look at on them
- [references/without-cli.md](.agents/skills/eda-engineer/references/without-cli.md) - what to do without the CLI
- [scripts/precheck.py](.agents/skills/eda-engineer/scripts/precheck.py) - simulation, ERC and DRC of a design file before you are asked to confirm it
- [scripts/draw_schematic.py](.agents/skills/eda-engineer/scripts/draw_schematic.py) - the A4 sheets, and their comparison with the checked schematic; [sheet_layout.py](.agents/skills/eda-engineer/scripts/sheet_layout.py) places parts and wires, [block_diagram.py](.agents/skills/eda-engineer/scripts/block_diagram.py) the main sheet
- [scripts/deliver.py](.agents/skills/eda-engineer/scripts/deliver.py) - the A4 sheets, reports and zip at the end of a run

#### Tools

- [tools/check_skill_portable.py](tools/check_skill_portable.py) - portability checks (`--sync` refreshes the `.claude` copy)
- [tools/check_report.py](tools/check_report.py) - checks that a report has the promised section titles
- [tests/](tests/) - tests of the tools and of `precheck.py`, `draw_schematic.py` and `deliver.py` (`python -m unittest discover -s tests`, stdlib only; `pytest` works too). The tests that run the real `ai-eda` and KiCad are skipped without an installed `ai-eda`, as in CI
- [tests/test_contract.py](tests/test_contract.py) - the skill's facts (external actions, stages, LLM providers, confirmation words, subcommands, flags, templates, the design-file example's keys and the tables of stimulus, analysis and reduction parameters, devices, the figure titles `deliver.py` reuses, what `precheck.py` calls) against an AI EDA Engineer checkout: `AI_EDA_ENGINEER_SRC=<checkout> python -m unittest tests.test_contract`
- [.github/workflows/ci.yml](.github/workflows/ci.yml) - CI, on pull requests and pushes to `main`: the tests on Python 3.8 to 3.13 (Linux) and 3.12 (Windows, macOS), and the contract tests against the reference commit named in `references/pipeline.md`

## Contributing

- Keep `.agents/skills/eda-engineer/` and `.claude/skills/eda-engineer/` identical: run `python tools/check_skill_portable.py --sync`.
- A "measured" claim needs its command, versions and result on record.
- Part facts (pinout, pin function, rating) come from the manufacturer's datasheet, cited; never from memory.
- Never widen a tolerance to make a test pass.
- A fact read from a newer AI EDA Engineer: update the commit at the top of `references/pipeline.md` and `AI_EDA_ENGINEER_COMMIT` in the CI workflow together, and keep `tests/test_contract.py` green.

## Acknowledgements

- [AI EDA Engineer](https://github.com/Yuchan-00/AI_EDA_Engineer) reference system - the `ai-eda` CLI the skill drives (MIT + Commons Clause)
- [KiCad](https://www.kicad.org/) - schematic, PCB, ERC, DRC, Gerber export, run as an external tool (GPL-3.0-or-later)
- [ngspice](https://ngspice.sourceforge.io/) - circuit simulation, loaded as a shared library (license: see the project)
- [aklofas/kicad-happy](https://github.com/aklofas/kicad-happy) and [fxp/ee-skills](https://github.com/fxp/ee-skills) - studied as references for structure and method, no file copied (MIT; see [NOTICE](NOTICE))

## License

MIT License with the Commons Clause ([LICENSE](LICENSE)): free to use, copy, modify and share, including loading the skill into your own agent; not for sale, nor a product or service whose value comes substantially from it, without a separate agreement. Source-available, not OSI open source. This repository is an Agent Skill, not an MCP server; listings of it on third-party directories were not created by the author.

Copyright (c) 2026 Yuchan ([github.com/Yuchan-00](https://github.com/Yuchan-00)).
