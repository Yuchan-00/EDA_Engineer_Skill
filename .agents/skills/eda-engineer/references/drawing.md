<!-- Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE. -->
# The schematic the user gets: a block diagram, then textbook sheets, all A4

Read this before the first pre-check, or with a template before the hand-over. `ai-eda` draws every circuit on one sheet of any size;
that file is the record its checks are about, and its drawing setting (`topology.schematic_layout`) is the user's. What the user reads
and opens is drawn again by `scripts/draw_schematic.py`: a KiCad project whose main sheet shows the blocks and what runs between them,
and behind it the circuits with the input at the left, the output at the right, supplies above and ground below. Your part is one file
that says what the blocks are.

## The runs

```
python <skill>/scripts/precheck.py ./hp_design.json --answer highpass_cutoff="1 kHz" --pictures ./hp_look --blocks ./hp_blocks.json
python <skill>/scripts/draw_schematic.py ./hp --blocks ./hp_blocks.json --png
python <skill>/scripts/deliver.py ./hp --lang ko --blocks ./hp_blocks.json
```

- The pre-check draws before the confirmation: `schematic.pdf` for the user, `sheet01_*.png`, `sheet02_*.png` ... for you to look at.
- `deliver.py` draws the built project into `<workdir>/deliverables/schematic/`, shows the sheets in the summary report and puts that
  KiCad project on top in the zip; the files `ai-eda` checked lie there in the folder `ai-eda/`.
- The middle command draws alone, after a change of the blocks file. Every drawing takes half a minute to several minutes (144 parts on
  nine sheets: up to ten on a slow computer): give it that time or run it in the background.
- A template has no pre-check: write the file after the build (`<workdir>/bom.csv` lists the parts), look at the sheets of the
  middle command, then run `deliver.py` with it.

Without `--blocks` each of them takes the `blocks.json` of its own folder (`./hp_look`, `<workdir>/deliverables/schematic`): the division
of the last drawing, with what was changed in it since. Where there is none, or parts have come or gone, the division is guessed from the
connections and written there: a start to edit, never what the user should get.

## The blocks file

```json
{
  "format": "eda-engineer-drawing/1",
  "title": "화분 물주기 펌프 스위치",
  "text": "아두이노 신호로 12 V 펌프를 켜고 끔",
  "facts": [["입력", "12 V 어댑터"], ["출력", "펌프 2 A"]],
  "blocks": [
    {"id": "supply", "title": "전원 입력", "text": "퓨즈와 벌크 커패시터", "in": ["12 V 어댑터 (J1)"], "parts": ["J1", "F1", "C1"]},
    {"id": "gate", "title": "게이트 구동", "text": "직렬 저항과 풀다운", "in": ["아두이노 D9 (J3)"], "parts": ["J3", "R1", "R2"]},
    {"id": "switch", "title": "펌프 스위치", "text": "MOSFET과 환류 다이오드", "out": ["펌프 (J2)"], "parts": ["Q1", "D1", "J2"]}
  ]
}
```

| Key | Meaning |
|---|---|
| `title`, `text` | what the device is and does, in the user's language, a few words each |
| `facts` | up to 8 lines `[name, value]` for the main sheet: supply, output, limits. Only what the design states or a check proved |
| `blocks[].id` | the sheet's file name: ASCII letters, digits, `-`, `_`, up to 24 |
| `blocks[].title`, `text` | the function (two to four words), and what does it |
| `blocks[].parts` | references, every part of the schematic in exactly one block (not the holes H1 ... the board adds), at most 26 |
| `blocks[].in`, `out` | what comes in from outside the board or leaves it, with the connector: `"Pump (J2)"`, `"Battery (J1, J4)"`. Name every connector: it then stands at that side of its sheet. The same entry in both is an arrow both ways: a battery that is charged, a serial port, a programming header |
| `blocks[].note` | a sentence under the circuit: a jumper to set, a value to choose |
| `blocks[].try` | `2`, `3` ...: another arrangement of this block's sheet, when you do not like the one you got |
| `blocks[].at` | `[column, row]` on the main sheet, from 0; leave it out, the places are chosen by the connections |
| `from` | `{"NET": "block id"}`, where a net comes from when the connections do not tell; `["mcu", "radio"]`: both send; of a supply the first feeds the second, which feeds the rest: `["charger", "battery"]`; `*` in a net's name stands for any text |
| `meaning` | `{"NET": "speed"}`, words printed beside a net's name on the main sheet, for names the user cannot know; `*` as in `from` |
| `captions` | `{"U4": "amplifies 20 times", "R5 R6": "trips at 2.45 V"}`, a few words printed beside a part, or a group of parts of one block, where the parts alone do not tell a learner what they do. Blocks that share a sheet get their titles there without it |
| `supplies` | all the nets drawn as supply symbols instead of wires, when the choice made is wrong: the list replaces it. Grounds always are |
| `pages` | `"one"` puts all blocks on one circuit sheet, `"each"` gives every block its own, `[["input", "supply"], ["left", "right"]]` says which share one; else up to 18 parts share one: a small circuit whole, small blocks with those that follow them in the file, but equal ones only all together or each alike |

How to divide:
- A block is a function the user would name: power input, regulator, sensor, amplifier, output stage. Three to nine of them (16 at
  most), in the order the signal takes; 5 to 18 parts each read best.
- A bypass capacitor goes with its IC, a pull-up with the pin it holds, a connector with the block it serves. Mounting holes and unused
  pins are no function: they go into the last block, not into one of their own, and a net called `NC`, `NC2`, `NC_A` ... gets no arrow.
- Equal channels are drawn alike when their parts are numbered in the same order (`R1 R2 C1`, `R3 R4 C2`): large ones, such as three
  half bridges or two amplifiers, as blocks of their own that follow each other, small ones, such as the filters of three sensors at
  one connector, together in one.
- The sheets print what the design file says. `"value": "PUMP"` beside a connector tells the reader what `J2` is; without such a value
  the text of its `in` or `out` is printed. A supply net has `"kind": "power"` there: that is what makes it a symbol at every pin. On
  the main sheet the supplies on the way from an input of the board to what leaves it are red arrows; one that only feeds the chips of
  several blocks is named in their boxes. A block that only measures a supply gets it as a signal, with the number of its sheet.
- A bypass capacitor is drawn beside the IC that `topology.pin_associations` names for it, else beside the only one of its block.

## Look at every sheet, then change the file

- Main sheet: does every arrow go from the source to the user? A line without a head means that the connections do not tell: name the
  block in `from`. Can someone who does not know the circuit say what each block does, and what is plugged in where?
- Circuit sheets: can the signal be followed from left to right, does a transistor or a LED stand the way it is usually drawn, does a
  wire go a long way round? Then `try` another arrangement; the others stay as they are. When the same one comes back, the search found
  none better: divide the block otherwise. A crowded sheet is divided into two blocks. On a sheet with several stages (protection,
  divider, filter, latch) every stage has its `captions`, with the number that was chosen for it.
- A `note:` line names what the script could not solve: a text that touches something, or `captions` that found no room beside their
  parts (`try`, or fewer words), nets without a source (`from`), connectors that no block names (`in`, `out`), a supply that cannot be a
  symbol, more blocks than the main sheet holds.
- A signal at more than twelve pins of a sheet (a keypad's common line) is shown by its name at each of them, not by wires. A part that is
  larger than an A4 sheet, such as a chip with 144 pins, stops the drawing, and the message names it: the tool's own sheet is then used.
- The connections need no look: the script compares KiCad's own netlist of the new sheets with that of the checked schematic, and ERC and
  DRC of both. `PROBLEM` (exit 1) means that they differ or that a check finds more: these files go into `schematic_rejected/` and are
  not handed over; the reports then show the tool's own sheet.

Say it as it is: the drawn sheets hold the same parts and connections as the checked schematic, compared by KiCad. The stage results stay
those of the checked files.

When the user edited the drawn project in KiCad, a new drawing does not overwrite it: the folder is kept as `schematic_edited1`, and
the edits are not in the new files; say so. Korean titles need a Korean font on the computer that draws: a `note:` tells when none is
found, `EDA_DRAWING_FONT` names one. Exit codes of `draw_schematic.py`: 0 drawn and checked, 1 `PROBLEM`, 2 a mistake in a file or option
(all mistakes of the blocks file are listed) or a file that another program holds open, 3 not possible here (`kicad-cli` fails or is
missing, KiCad's symbols are not found).
