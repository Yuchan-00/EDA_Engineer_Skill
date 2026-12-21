<!-- Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE. -->
# Designing the circuit yourself: the design file (`ai-eda run --design FILE.json`)

Read this before you write a circuit. You design it - parts, values, nets, the simulation that proves it - as a JSON
file in format `ai-eda-design/1`; the tool checks it, shows it as the `confirm_design` table and builds it only after
the user confirms. Facts below were read from `ai_eda/design/design_file.py` and measured on an RC high-pass with
ngspice-42 (KiCad 10.0.9 libraries, no `kicad-cli`).

## The runs

```
ai-eda new hp --dir ./hp --request "1 kHz RC high-pass"
ai-eda run ./hp/ir.json --design ./hp_design.json --answer application="audio line input" --answer jurisdiction=EU --answer highpass_cutoff="1 kHz" --no-pdf
ai-eda run ./hp/ir.json --design ./hp_design.json --answer confirm_design=yes --no-pdf
```

- Every requirement the circuit serves is typed as an answer with its unit (`--answer highpass_cutoff="1 kHz"`); any
  key works, and it becomes the requirement id `req.<key>` that the file names. Canonical keys (`input_voltage` ...)
  are read the same way; a template that would match them is not chosen while `--design` is given.
- Give `--design` with the same file on the run that shows the table and on the run that confirms it. Without it the
  confirming run selects a template instead (`template divider not proposed: ...`) and the file is not applied.
- The table carries the file's sha256: a file changed after it was shown is shown again. Once a design is applied,
  `--design` is ignored (`design content already present ... nothing proposed`): a changed circuit is a new project
  (`ai-eda new` in another folder), never an edit of `ir.json`.
- A file that cannot be built is refused before the pipeline starts: exit 2, one stderr line starting `--design:`
  that names the field. Fix the file and run again; never loosen a value, a tolerance or a check to get past it.

## A complete file (measured)

With KiCad 10.0.9 (`kicad-cli` and the library tables) and ngspice-42: the table, then SPICE, ERC and DRC PASS
(0 errors, 0 warnings), gerbers and drill PASS, review 10 PASS / 4 NOT_VERIFIED. The four left are no derived
calculation, offline regulatory and part provenance (no MPN), and no fab capability file. Without `kicad-cli`:
review 6 PASS / 8 NOT_VERIFIED.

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

## Rules the tool enforces (each refusal names the field)

- Top level: `format`, `title`, `topology` (`name`, `domains`, `rationale`; optional `blocks`, `pin_associations`),
  `components` (at least one), `nets` (at least one); optional `simulation`, `si`, `board`. Unknown keys are refused,
  `provenance` and `pins` among them: every value is stamped `user_requirement` with the file's hash, and pins come
  only from the symbol on disk.
- `symbol` and `footprint` are `Library:Name` of the installed KiCad library; a name not found is refused. A net pin
  is `REF.PIN` with a pin number the symbol has (`R1.9 ... symbol has ['1', '2']` is refused). Refs are annotated
  (`R1`, not `RX`) and unique.
- R, C and L values are values parts are sold in (IEC 60063: E24 / E96 for R, E6 / E12 / E24 for C and L); another
  value is refused with the nearest standard ones, unless `value_source` names the real part in one line.
- Every part the simulation sees names the requirement ids it serves (`serves_requirements`); a part with no
  electrical role (a connector) is `"exclude": true` with an `exclude_reason`.
- `spice.device` is R, C, L, V, I, D, Q, M, X (subcircuit), T or P. D, Q, M and X need `model_name` and a verbatim
  `model_card` (`.model` / `.subckt` text, no `.include`) and `model_source` naming where the card comes from (the
  manufacturer's model file, its URL or file name and hash). Datasheet first holds for cards: never a card written
  from memory. A card without `model_source` is still simulated, but everything it decides stays NOT_VERIFIED.
- A part without a model (an MCU, a regulator IC) is excluded with its reason; to verify what it serves, an ideal
  stimulus or a `simulation.elements` entry (R / C / L / D, or a switch `S` on an `SW` card, each with a one-line
  `reason`) stands in. Simulation-only elements never reach the BOM, the schematic or the board.

## Making the simulation judge the requirement

- `reduce`: `value` (op), `at` (the value at `at` on the sweep axis), `final`, `max`, `min`, `pp`, `mean` (tran
  window), `frequency` (tran, rising mid-level crossings), `db_at`, `rms`, `db_rms`, `harmonic_dbc`,
  `am_depth` (tran, in percent); `bound`
  (`at_most` / `at_least`) makes a one-sided limit.
- Put `at` on a sweep point or sweep finely: `at` between two samples is judged only when both lie within the
  tolerance, else UNRESOLVED (`the sweep grid is too coarse`). Measured: 50 points / decade at 1 kHz was UNRESOLVED,
  500 points PASS.
- Name `requirement_id` on an expectation only when its `nominal` is that requirement in the requirement's own unit
  (`v(OUT)` 5 V for `output_voltage = 5 V`). The reviewer compares the two: a different unit leaves
  `review.spice_vs_requirements` NOT_VERIFIED (`nominal unit 'V' is not the requirement's 'Hz'`), a different value
  is FAIL. Otherwise leave it out: the parts' `serves_requirements` trace the requirement, the expectation is judged on
  its own, and the review reports `0 traced to requirements` by design.
- Verify what the device must do, not only the nominal case ("Think about the device first" in SKILL.md): another
  stimulus or analysis for each expectation the user named (several keys at once, an empty and a full battery).

## What you do not change

- The schematic's drawing policy: never write `topology.schematic_layout` nor `--answer schematic.layout=...`, and
  never change the tool's schematic settings. The tool's default (or what the user chose) draws the sheet; a file
  without the key keeps it. Only the user decides it.
- The board: `board` (outline, fixed parts, pack regions, silk texts) and `si` are optional; without them the tool
  places and routes as for a template. State them only when the user gave the dimensions or the SI values.
- The values in the table: once the user saw it, a changed value is a changed file, shown again before it counts.
