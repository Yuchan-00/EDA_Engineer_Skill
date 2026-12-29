<div align="center">

# EDA Engineer Skill

**One page of instructions for an AI agent that designs electronics**

[![License: MIT + Commons Clause](https://img.shields.io/badge/license-MIT%20%2B%20Commons%20Clause-blue)](LICENSE)
[![Agent Skill](https://img.shields.io/badge/Agent%20Skill-SKILL.md-black)](.agents/skills/eda-engineer/SKILL.md)
[![Hosts](https://img.shields.io/badge/hosts-Claude%20Code%20%7C%20Codex-555)](#install)

[Skill](.agents/skills/eda-engineer/SKILL.md) (Korean) / [한국어](README.ko.md)

</div>

`eda-engineer` tells an AI agent how to design a small electronic circuit and hand it over: KiCad schematic, board, order files and a build guide.
There is no program in it. The whole skill is one page, [SKILL.md](.agents/skills/eda-engineer/SKILL.md), written in Korean; the agent answers in the user's language. There are no templates either: the agent designs the circuit for the request.

Earlier versions drove the `ai-eda` CLI of [AI EDA Engineer](https://github.com/Yuchan-00/AI_EDA_Engineer). That program is no longer needed; the last such version is [commit 817e3ce](https://github.com/Yuchan-00/EDA_Engineer_Skill/tree/817e3ce).

## What it asks of the agent

- **Think about the device first.** A piano plays chords: list what anyone expects of such a device, ask before leaving a core expectation out, and name what was left out and why.
- **Ask once before building a board, or when mains is involved.** Where it is used, supply, parts at hand and soldering skill in one message; after the answer the work is finished in one go.
- **Draw to be read.** Every sheet is A4, the first is a block diagram, the next ones are circuits in textbook style.
- **Choose parts that can be bought and soldered.** Pin numbers and ratings come from data sheets, not from memory.
- **Check with tools.** ngspice including the bad cases, KiCad's ERC and DRC; what could not be checked is reported as not checked.
- **Hand over something that can be built.** One guide with the shopping list, assembly, first power-on and limits.

## What the drawings look like

Drawings an agent handed over while working with this skill. Above: "an LED blinker with a 555 timer"; below: "a door lock that opens with an RFID card". The requests were in Korean, so the sheets are in Korean.

| Sheet 1: block diagram | Sheet 2: circuit in textbook style |
|---|---|
| <img src="docs/blinker-1.png" alt="Block diagram of the LED blinker: supply, timing, 555 timer, LED"> | <img src="docs/blinker-2.png" alt="Schematic of the LED blinker, four stages from battery to LED"> |
| <img src="docs/doorlock-1.png" alt="Block diagram of the RFID door lock: adapter, card reader, Arduino, lock driver, buzzer, button"> | <img src="docs/doorlock-2.png" alt="Schematic of the RFID door lock, six stages"> |

## Install

Run this in your copy of this repository, with the folder of your project in place of `../my-project`.

Claude Code:

```bash
mkdir -p ../my-project/.claude/skills && cp -r .claude/skills/eda-engineer ../my-project/.claude/skills/
```

Codex and other tools that read Agent Skills:

```bash
mkdir -p ../my-project/.agents/skills && cp -r .agents/skills/eda-engineer ../my-project/.agents/skills/
```

If your project still has an earlier version, delete its `eda-engineer` folder first.

The machine the agent works on needs [KiCad 10](https://www.kicad.org/) and [ngspice](https://ngspice.sourceforge.io/). With web search the agent looks up parts and data sheets itself.
Then ask in plain words, for example "I want to see my room's temperature on my phone, with an ESP32".
To make sure the skill is used, put its name first: `/eda-engineer` in Claude Code, `$eda-engineer` in Codex.

## Trial

In December 2026 the same AI got the same requests once with this skill and once without it. Another AI had written the requests and the user's answers beforehand. Two judges (AI as well), who were not told which was which, opened and checked the files and scored them out of 10.

| Request | with | without |
|---|---|---|
| Ten white LEDs on a 12 V adapter | 9.0 | 8.4 |
| Ripple of a bridge rectifier, simulated | 9.0 | 8.0 |
| ESP32-S3 development board with order files | 8.1 | 8.5 |
| Room sensor that runs for months on a battery | 7.2 | 8.1 |
| **Mean of the four** | **8.3** | **8.2** |
| LED blinker with a 555 timer | 8.5 | 8.7 |
| Door lock with RFID cards | 9.0 | 8.5 |

- The overall scores are nearly the same. What clearly gets better is the schematic: two other judges, who saw only the drawings, found the one made with this skill easier to read in all eight comparisons of the first four requests (how easily the circuit can be read: 8.9 against 6.8 on average).
- The two larger jobs with a new board went to the side without the skill.
- Every request was served only once, so a difference within half a point can be chance. Nothing was built in hardware.
- A few rules were added after the first four requests. The last two were served with the skill as it is now.

## What it does not do

- The agent installs, buys, orders and uploads nothing without being told to.
- Mains voltage, and anything above 60 V DC or 30 V AC, is kept off boards the user builds.
- It replaces neither a test on real hardware nor a certification. Have a person look at the schematic and the order screen before building.

## Changing it

`.agents/skills/eda-engineer/` and `.claude/skills/eda-engineer/` must stay the same; copy a change to the other folder. CI checks only that the two are the same, that the front matter can be read and that the files in this repository the READMEs link to exist.

## Acknowledgements

- [KiCad](https://www.kicad.org/) - schematic, PCB, ERC, DRC, Gerber export (GPL-3.0-or-later)
- [ngspice](https://ngspice.sourceforge.io/) - circuit simulation (license: see the project)
- [AI EDA Engineer](https://github.com/Yuchan-00/AI_EDA_Engineer) - the `ai-eda` CLI that earlier versions of this skill drove (MIT + Commons Clause)
- [aklofas/kicad-happy](https://github.com/aklofas/kicad-happy) and [fxp/ee-skills](https://github.com/fxp/ee-skills) - studied as references for structure and method, no file copied (MIT; see [NOTICE](NOTICE))

## License

MIT License with the Commons Clause ([LICENSE](LICENSE)): free to use, copy, modify and share, including loading the skill into your own agent; not for sale, nor a product or service whose value comes substantially from it, without a separate agreement. Source-available, not OSI open source. This repository is an Agent Skill, not an MCP server; listings of it on third-party directories were not created by the author.

Copyright (c) 2026 Yuchan ([github.com/Yuchan-00](https://github.com/Yuchan-00)).
