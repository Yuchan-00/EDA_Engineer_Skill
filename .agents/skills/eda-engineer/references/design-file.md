<!-- Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE. -->
# Designing the circuit yourself: the design file (`ai-eda run --design FILE.json`)

Read this before you write a circuit. You design it - parts, values, nets, the simulation that judges it - as a JSON
file in format `ai-eda-design/1`; the tool checks it, shows it as the `confirm_design` table and builds it only after
the user confirms. The facts below were read from the tool's source (`design/design_file.py`, `compilers/spice.py`)
and the examples run with KiCad 10.0.9 and ngspice-42.

## The runs

```
ai-eda new hp --dir ./hp --request "1 kHz RC high-pass"
ai-eda run ./hp/ir.json --design ./hp_design.json --answer application="<the user's words>" --answer jurisdiction="<the user's words>" --answer highpass_cutoff="1 kHz" --no-pdf
ai-eda run ./hp/ir.json --design ./hp_design.json --answer confirm_design=yes --no-pdf
```

- `application` (what it is for) and `jurisdiction` (where it is sold or used) are the user's to state. Ask for them
  before the first run; never invent one or type a placeholder: a stored baseline answer cannot be replaced.
- Every requirement the circuit serves is typed as an answer with its unit (`--answer highpass_cutoff="1 kHz"`); any
  key works, and it becomes the requirement id `req.<key>`. Each one must be named in the `serves_requirements` of a
  part or a net, spelled exactly, or the review FAILs; a misspelled id is not refused.
- Give `--design` with the same file on the run that shows the table and on the run that confirms it. Without it the
  confirming run looks for a template instead and the file is not applied.
- The table carries the file's sha256: a file changed after it was shown is shown again. Once a design is applied,
  `--design` is ignored (`design content already present ... nothing proposed`): a changed circuit is a new project
  (`ai-eda new` in another folder), shown and confirmed again, never an edit of `ir.json`.

## What is checked before the table, and what only after it

- Before (exit 2, one stderr line starting `--design:` that names the field): JSON keys and types, symbol and
  footprint names, pin numbers, refs, standard R / C / L values. Fix the file and run again.
- Only after the user confirmed (a FAIL at the `spice` or `schematic` stage, and then a new project): `pin_order`,
  model cards, stimulus and analysis `params`, vectors, the rules of an expectation, multi-unit symbols. The table
  still says "can be built as written". A mistake here costs the user a second confirmation, so go through
  "Self-check before the first run" below every time.
- Never loosen a value, a tolerance or a check to get past a refusal or a FAIL.

## A complete file (measured)

The table, then SPICE, ERC and DRC PASS (0 errors, 0 warnings), gerbers and drill PASS, review 10 PASS /
4 NOT_VERIFIED. The four left are no derived calculation, offline regulatory and part provenance (no MPN), and no fab
capability file. Without `kicad-cli`: review 6 PASS / 8 NOT_VERIFIED.

```json
{
  "format": "ai-eda-design/1",
  "title": "RC high-pass, 1 kHz",
  "topology": {"name": "first-order RC high-pass", "domains": ["analog"],
               "rationale": "series C, shunt R to ground: |H| = 1/sqrt(2) at f_c = 1/(2 pi R C)"},
  "components": [
    {"ref": "C1", "value": "100n", "symbol": "Device:C", "footprint": "Capacitor_SMD:C_0603_1608Metric",
     "serves_requirements": ["req.highpass_cutoff"], "spice": {"device": "C", "value": {"value": 1e-7, "unit": "F"}}},
    {"ref": "R1", "value": "1.6k", "symbol": "Device:R", "footprint": "Resistor_SMD:R_0603_1608Metric",
     "serves_requirements": ["req.highpass_cutoff"], "spice": {"device": "R", "value": {"value": 1600, "unit": "ohm"}}},
    {"ref": "J1", "value": "Conn_01x03", "symbol": "Connector_Generic:Conn_01x03",
     "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical",
     "spice": {"exclude": true, "exclude_reason": "connector"}}
  ],
  "nets": [
    {"name": "IN", "pins": ["J1.1", "C1.1"]},
    {"name": "OUT", "pins": ["C1.2", "R1.1", "J1.2"]},
    {"name": "GND", "kind": "ground", "pins": ["R1.2", "J1.3"]}
  ],
  "simulation": {
    "stimuli": [{"id": "VIN", "source": "voltage", "net": "IN", "reference_net": "GND", "kind": "dc", "value": 0.0,
                 "params": {"ac": 1.0}}],
    "analyses": [{"id": "ac", "kind": "ac", "params": {"variation": "dec", "points": 500, "fstart": 10, "fstop": 100000}}],
    "expectations": [{"id": "h_1k", "analysis_id": "ac", "vector": "v(OUT)", "reduce": "at", "at": 1000,
                      "nominal": {"value": 0.709, "unit": "V"}, "tol_rel": 0.02}]
  }
}
```

## Fields

- Top level: `format`, `title`, `topology` (`name`, `domains`, `rationale`; optional `blocks`, `pin_associations`),
  `components` (at least one), `nets` (at least one); optional `simulation`, `si`, `board`. Unknown keys are refused,
  `provenance` and `pins` among them: every value is stamped `user_requirement` with the file's hash, and pins come
  only from the symbol on disk.
- `domains`: `analog`, `digital`, `mixed_signal`, `power`, `rf`, `high_speed`, `sensor_interface`, `embedded`, `other`.
  Net `kind`: `signal` (default), `power`, `ground`, `analog`, `high_speed`, `rf`. Exactly one net is `ground`.
- `symbol` and `footprint` are `Library:Name` of the installed KiCad library; a name not found is refused. A net pin
  is `REF.PIN` with a pin number the symbol has. Refs are annotated (`R1`, not `RX`) and unique.
- One-unit symbols only. A dual or quad op-amp, a logic gate pack or any symbol with units A, B, ... fails at the
  schematic and the board after the confirmation (`multi-unit symbols are not supported yet`). Use one single part
  per channel (`Amplifier_Operational:MCP6001-OT`, twice, not `MCP6002`).
- R, C and L values are values parts are sold in (IEC 60063: E24 / E96 for R, E6 / E12 / E24 for C and L); another
  value is refused with the nearest standard ones, unless `value_source` names the real part in one line.
- `value` is the text on the schematic and the BOM, `spice.value` the number simulated. The tool never compares them:
  keep them equal yourself (`"100n"` and `1e-7`), or the board is built with a part nobody simulated.
- Every part the simulation sees names the requirement ids it serves (`serves_requirements`); a part with no
  electrical role (a connector) is `"exclude": true` with an `exclude_reason`.
- `spice.device` is R, C, L, V, I, D, Q, M, X (subcircuit), T or P. D, Q, M and X need `model_name` and a verbatim
  `model_card` (`.model` / `.subckt` text, no `.include`) and `model_source` naming where the card comes from (the
  manufacturer's model file, its URL or file name and hash). Datasheet first holds for cards: never present a card
  written from memory as the part's. A card without `model_source` is still simulated, but everything it decides
  stays NOT_VERIFIED.
- A generic model (KiCad's `kicad_builtin_opamp`, a plain `.model D`) shows that the circuit's topology works, not
  that the chosen part does: its PASS says nothing about that part's offset, bandwidth, noise, saturation or ratings.
  Name it as generic in `model_source` and say so to the user. `kicad_builtin_opamp` (in `symbols/Simulation_SPICE.sp`)
  has defaults of its own: 10 mV offset, gain 20k, pole 20 Hz, 10 ohm output. Measured: at a gain of 10 the output sat
  0.1 V off. Set them from the part's datasheet in `spice.params` (`{"VOFF": 0.0045}`), or choose the tolerance knowingly.
- A part without a model (an MCU, a regulator IC) is excluded with its reason; to judge what it serves, an ideal
  stimulus or a simulation-only element stands in.

## Pin order: `spice.pin_order`

SPICE reads the nodes of an element by position. `pin_order` lists the symbol's pin numbers in that order; when it is
absent the symbol's own order is used, **which is wrong for every KiCad diode and most transistors and ICs**. Always
write it for D, Q, M and X. The table does not show it, so say the order you used when you show the table.

| device | order of the nodes |
|---|---|
| D | anode, cathode |
| Q | collector, base, emitter (a 4th: substrate) |
| M | drain, gate, source, bulk (all four) |
| X | the ports of the card's `.subckt` line, left to right |
| R, C, L, V, I | the two ends; V and I: +, then -; the symbol's order is right for R, C and L |
| T | port 1 +, port 1 -, port 2 +, port 2 - (`params` `td` in s, `z0` in ohm) |

Examples, with the pin numbers of the KiCad 10.0.9 symbols:

| symbol | pins | `pin_order` |
|---|---|---|
| `Device:D`, `Device:LED`, `Device:D_Zener`, `Device:D_Schottky` | 1 = K, 2 = A | `["2", "1"]` |
| `Transistor_BJT:MMBT3904`, `Transistor_BJT:BC817` | 1 = B, 2 = E, 3 = C | `["3", "1", "2"]` |
| `Transistor_BJT:2N3904` | 1 = E, 2 = B, 3 = C | `["3", "2", "1"]` |
| `Amplifier_Operational:MCP6001-OT` on `.subckt ... in+ in- vcc vee out` | 1 = out, 2 = V-, 3 = +, 4 = -, 5 = V+ | `["3", "4", "5", "2", "1"]` |

- For any other symbol read the pins, never recall them: in `symbols/<Library>.kicad_sym` of the KiCad installation
  find `(symbol "<Name>"` and its `(pin ...)` entries (`name`, `number`); with `(extends "<Parent>")` the pins are the
  parent's. Sub-symbols `<Name>_2_1` or higher mean several units: not usable. Compare the numbers with the datasheet.
- A three-pin MOSFET symbol has no bulk pin and M takes four nodes, each a different pin: wrap the `.model` in a
  `.subckt` with ports `d g s` that ties bulk to source, and use device X.
- Every pin that is in a net is in `pin_order` or in `ignored_pins` (`{"4": "shield, no electrical role"}`), else the
  netlist is refused.
- If a diode or transistor circuit FAILs in simulation, check `pin_order` before the wiring. Measured: a correctly
  wired diode without `pin_order` FAILs, and the same diode wired **backwards** then passes SPICE, ERC and DRC. Never
  turn a part round to make an expectation pass; the net at the symbol's pin A is the anode, whatever the netlist says.

## Stimuli, analyses, vectors

A stimulus: `id`, `source` (`voltage` / `current`), `net`, `reference_net`, `kind`, `value`, `params`. Params are plain
numbers in base units (V, A, s, Hz).

| stimulus `kind` | needs |
|---|---|
| `dc` | `value`, no params |
| `pulse` | params `v1` `v2` `td` `tr` `tf` `pw` `per`, all seven; keep `tr` `tf` `pw` `per` above 0 (ngspice puts its own default for a zero) |
| `sine` (not `sin`) | params `vo` (offset) `va` (amplitude) `freq`; optional, in this order: `td` `theta` `phase` |
| `pwl` | params `points`: `[[0, 0], [1e-3, 5]]`, times increasing |
| `am` (ngspice 43+) | params `va` `vo` `mf` `fc` `td` |
| `sffm` | params `vo` `va` `fc` `mdi` `fs` |

Any stimulus may add the param `ac` (a magnitude, normally 1.0); an `ac` analysis needs at least one that has it.

| analysis `kind` | params |
|---|---|
| `op` | none |
| `dc` | `source` (a stimulus id) `start` `stop` `step` |
| `tran` | `step` `stop`; optional `start`, `uic` (true / false) |
| `ac` | `variation` (`dec` / `oct` / `lin`) `points` (an integer) `fstart` `fstop` |

- Vectors: `v(NET)` for any net but the ground net, and `i(ID)` for a **voltage** stimulus only. On `ac` they are
  magnitudes; `vp()` / `vr()` / `vi()` and `ip()` / `ir()` / `ii()` give phase in degrees, real and imaginary part.
  No expressions and no differences (`v(A)-v(B)` is refused).
- The current through anything else: put a voltage stimulus of 0 V in series as an ammeter, on a private node listed
  in `simulation.nodes`, and read `i(ID)`. ngspice counts current into the + end (`net`) as positive, so a supply that
  delivers current reads negative.
- `simulation.elements` are simulation-only stand-ins (a load, a source resistance, a relay coil): `id`, `device`
  (R, C, L, D or S), `net`, `reference_net`, `value` or a model, and a one-line `reason`. They never reach the BOM, the
  schematic or the board. `i()` of an element is refused. A switch `S` also needs `control_net` and
  `control_reference_net` and a card such as `.model SWX SW(RON=0.1 ROFF=1e6 VT=2.5 VH=0.5)`, all four parameters.
- `Timestep too small` with an ammeter next to an inductor: put the ammeter on the resistor's side of the coil.

## Making the simulation judge the requirement

An expectation: `id`, `analysis_id`, `vector`, `reduce`, `nominal`, and `tol_abs` or `tol_rel` (0.02 = 2 %) or `bound`.

- `reduce`: `value` (op), `at` (the value at `at` on the sweep axis), `final`, `max`, `min`, `pp`, `mean` (tran
  window), `frequency` (tran, rising mid-level crossings), `db_at`, `rms`, `db_rms`, `harmonic_dbc`,
  `am_depth` (tran, in percent); `bound`
  (`at_most` / `at_least`) makes a one-sided limit.

| reduction | on | needs besides `nominal` |
|---|---|---|
| value | op, and op takes only this | - |
| at | dc, tran, ac | `at` |
| final, max, min, pp | dc, tran, ac | - |
| mean | tran | params `t_start` `t_stop` |
| frequency | tran | optional params `t_start` `t_stop`, both or neither |
| rms | tran | params `t_start` `t_stop` `f_max` |
| db_rms | tran | params `t_start` `t_stop` `f_max` and a reference |
| db_at | ac | `at` and a reference |
| harmonic_dbc | tran | params `f0` `k` (2 or more) `t_start` `t_stop`: at least two whole periods of f0 |
| am_depth | tran | params `f_carrier` `f_mod` `t_start` `t_stop` |

- A reference is exactly one of `reference_vector` (`"v(IN)"`) or the param `ref` (above 0). A gain in dB is `db_at` of
  `v(OUT)` with `reference_vector` `v(IN)`. A level in dB takes `tol_abs`, never `tol_rel`; so does a `nominal` of 0.
- A `bound` takes no tolerance and no `requirement_id`. A window lies inside the analysis (0 to `stop`). The tran step
  must resolve the wave: at most 1 / (20 `f_max`) for an RMS.
- Put `at` on a sweep point or sweep finely: `at` between two samples is judged only when both lie within the
  tolerance, else UNRESOLVED (`the sweep grid is too coarse`). Measured at 1 kHz, `dec` from 10 Hz: 10 and 50 points
  UNRESOLVED, 100, 200 and 500 points PASS; a sweep that starts at the point has it exactly. A
  `dc` sweep has the same rounding: 0.05 to 0.4 V in 0.01 V steps read at 0.2 V was UNRESOLVED; take a finer step.
- Name `requirement_id` on an expectation only when its `nominal` is that requirement in the requirement's own unit
  (`v(OUT)` 5 V for `output_voltage = 5 V`). The reviewer compares the two: a different unit leaves
  `review.spice_vs_requirements` NOT_VERIFIED (`nominal unit 'V' is not the requirement's 'Hz'`), a different value
  is FAIL. Otherwise leave it out: the expectation is judged on its own, and the review reports `0 traced to
  requirements` by design.
- The nominals and tolerances are your own claim of what the requirement means; the tool only checks the circuit
  against them. Derive each from the requirement (not from the simulated result), and tell the user which numbers they
  gave and which you chose.
- Verify what the device must do, not only the nominal case ("Think about the device first" in SKILL.md): another
  stimulus or analysis for each core expectation of the device, whether or not the user spelled it out (several keys
  at once, an empty and a full battery, the coil switching off).
- Everything runs at nominal values and one temperature: no tolerance corners, no heating.

## Self-check before the first run

Read the finished file once against this list; the tool finds these only after the user has confirmed.

1. Each D, Q, M, X: `pin_order` written, read from the symbol, as many pins as nodes or `.subckt` ports; every other
   connected pin in `ignored_pins`; `model_name` is the name inside the card.
2. Each symbol has one unit.
3. Each R, C, L: `value` and `spice.value` are the same quantity.
4. Each stimulus and analysis: a `kind` and `params` from the tables above, spelled so, none missing and none extra.
5. Each vector: `v()` of a net that exists and is not ground, or `i()` of a voltage stimulus.
6. Each expectation: a reduction its analysis allows, its params, a tolerance or a `bound` but not both.
7. Every typed requirement is served by a part or a net, spelled `req.<key>`.
8. The wiring read once more from the datasheet's side: anode, collector, supply and output pins on the intended nets.

## What you do not change

- The schematic's drawing policy: never write `topology.schematic_layout` nor `--answer schematic.layout=...`, and
  never change the tool's schematic settings. The tool's default (or what the user chose) draws the sheet; a file
  without the key keeps it. Only the user decides it.
- The board: `board` (outline, fixed parts, pack regions, silk texts) and `si` are optional; without them the tool
  places and routes as for a template. State them only when the user gave the dimensions or the SI values.
- The values in the table: once the user saw it, a changed value is a changed file, shown again before it counts.
