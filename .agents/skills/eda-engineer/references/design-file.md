<!-- Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE. -->
# Designing the circuit yourself: the design file (`ai-eda run --design FILE.json`)

Read this before you write a circuit. You design it - parts, values, nets, the simulation that judges it - as a JSON
file in format `ai-eda-design/1`; the tool checks it, shows it as the `confirm_design` table and builds it only after
the user confirms. The facts below were read from the tool's source (`design/design_file.py`, `compilers/spice.py`)
and the examples run with KiCad 10.0.9 and ngspice-42.

## The runs

```
python <skill>/scripts/precheck.py ./hp_design.json --answer highpass_cutoff="1 kHz" --pictures ./hp_look --blocks ./hp_blocks.json
ai-eda new hp --dir ./hp --request "1 kHz RC high-pass"
ai-eda run ./hp/ir.json --design ./hp_design.json --answer application="<the user's words>" --answer jurisdiction=KR --answer highpass_cutoff="1 kHz" --no-pdf
ai-eda run ./hp/ir.json --design ./hp_design.json --answer confirm_design=yes --no-pdf
```

- `application` (what it is for) and `jurisdiction` (where it is sold or used) are the user's to state. Ask for them
  before the first run; never invent one or type a placeholder. `jurisdiction` is typed as the tool's code, not as the
  user said it: `KR`, `EU` or `US`, several as `KR,EU`. Measured: "한국", "Korea" and "한국 (KR)" are stored but match
  nothing (`no curated candidates for jurisdiction ...`), and a stored one cannot be replaced. For any other country type
  its name (`Japan`): it is stored and the run goes on, without a regulation list; tell the user.
- The project's name (`ai-eda new hp`) is in ASCII letters, digits, `-` and `_`: `마이크앰프` and `kim's amp` FAIL the
  simulation (measured). The user's own words belong in the file's `title` and `topology.name`.
- Every requirement the circuit serves is typed as an answer with its unit (`--answer highpass_cutoff="1 kHz"`), one that is no
  single quantity in the user's words (`--answer adapter_plug="5.5 x 2.1 mm"`, `--answer soldering="by hand"`); any key works,
  and it becomes the requirement id `req.<key>`. Each one must be named in the `serves_requirements` of a part or a net, spelled
  exactly, or the review FAILs; a misspelled id is not refused.
- A typed requirement keeps its first value: write one in words in the language of the reports. To correct one before the
  confirmation: `--answer leave_out=<key>` in one run, the new value in the next (both in one run do not work).
- Give `--design` with the same file on the run that shows the table and on the run that confirms it. Without it the
  confirming run looks for a template instead and the file is not applied. The confirming run also needs the `pcb.*`
  answers of the pre-check: without `pcb.placement_policy` it builds the default board, for good and without a word.
- The table carries the file's sha256: a file changed after it was shown is shown again. Once a design is applied,
  `--design` is ignored (`design content already present ... nothing proposed`): a changed circuit is a new project
  (`ai-eda new` in another folder), shown and confirmed again, never an edit of `ir.json`.

## The pre-check: before the user sees the table

`ai-eda run` simulates, draws and lays out a design only after the user confirmed it, and never replaces a confirmed one: a
wrong pin order, limit or time step then costs a new project and a second confirmation. `scripts/precheck.py` runs the
same stages on the file in a temporary folder, confirms nothing and stores nothing. The simulation is out within seconds, a
small board after about 20 s, one with an IC of 100 pins after many minutes: give the command 10 minutes or run it in the
background. `--answer pcb.routing=skip` leaves the tracks out for a first look (DRC then FAILs). It prints, in this order:

| line | meaning |
|---|---|
| `--design: ...`, exit 2 | the tool refuses the file: a key, a type, a symbol, footprint or pin that does not exist, a value no part is sold in |
| `WIRING` | every part but R, C and L, and what the simulation leaves out: pin number, the library's name, the net, what the model takes the pin for (`node 3`: the model card only numbers its nodes, its comment lines say what they are); also + and - of a polarised capacitor. A connector, a button or a pin `not simulated` is in no simulation: this line is the only look at its wiring |
| `VALUE` | the `value` text and the simulated `spice.value` differ (the tool never compares them: the wrong part would be ordered). Not counted: a text that is not read as a number, a trimmer, a thermistor, a ferrite bead: compare them yourself |
| `OPEN` | the simulation has a supply, a load, a button or a link that the board has not, and every check PASSes: no part left out of the simulation can be what that stimulus or element stands for. Mostly a connector is missing; also a 0 V stimulus that joins two nets, or a pin on another net that the model calls `gnd` |
| `OPEN?` | the same, not counted: the line says when it is right (`right if +5V gets its voltage through L1`). If that is not your circuit, a part is missing |
| `HEAT` | an IC that feeds a net, a regulator above all. Not counted, and no check computes how hot it gets: work it out ("Heat" below) |
| `REQUIREMENTS` | ids the file names and no `--answer` gave here: give the same answers as in the project's run |
| `PADS` | a part whose symbol's pins are not its footprint's pads: the tool builds no board with it, so the pre-check ends after the simulation |
| `SPICE` | every expectation with its measured value, and why `domain.analog.bias` is NOT_VERIFIED |
| `PLACEMENT` | to look at: parts not placed, nets not routed, layers added, a distance missed, a supply capacitor no pin association places, connector pins without a printed name, references the board does not print (`on the fab layer`), where each connector opens to that is plugged or wired from the side ("Openings" below). Only `not understood` is counted: a `pcb.*` answer that did nothing |
| `BOARD` | size, copper layers, track width with the current it is good for, vias: what the tool chose, to tell the user with the table |
| `ERC`, `DRC` | every violation with its place |
| `FAIL <check>` | any other check that fails, such as `review.spice_vs_requirements` |

- Exit 0: simulation, ERC and DRC PASS and nothing FAILs. Exit 1: one of them did not pass, or a `FAIL`, `VALUE` (differ),
  `OPEN`, `REQUIREMENTS`, `PADS` or `not understood` line is there. Correct the file and run it again; what you cannot bring to PASS
  and can explain is said to the user with the table. Never loosen a value, a tolerance or a check to get past a FAIL.
- A FAIL that goes away with a finer `tran` step was the solver's, not the circuit's.
- It is your preparation, not a result of the project: what you report comes from `ai-eda run`. The board it draws is the
  one the confirming run builds (measured: the same positions and tracks), given the same file and `pcb.*` answers.
- `--pictures DIR` writes the schematic as the user gets it, on A4 sheets (`schematic.pdf`, and for you `sheet01_*.png` ..., which
  need a Chromium-family browser), `board_top.png`, `board_bottom.png`, `board.json` (the placement, for "Openings" below) and
  `trial.kicad_pcb` (the board as a KiCad project, to try a change on in a copy, for the next run writes it anew; never a file to
  order). Look at the pictures.
  `--blocks FILE.json` divides the sheets into blocks (SKILL.md, step 3).
- Exit 3: it could not run here (it says why; `--python` names the Python that has `ai_eda`). Then go through every rule
  below by hand: the table says "can be built as written" even when the simulation will FAIL.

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
    "expectations": [{"id": "h_1k", "analysis_id": "ac", "vector": "v(OUT)", "reduce": "at",
                      "at": {"value": 1000, "unit": "Hz"}, "nominal": 0.7071, "tol_rel": 0.02,
                      "requirement_id": "req.highpass_cutoff"}]
  }
}
```

## Fields

- Top level: `format`, `title`, `topology` (`name`, `domains`, `rationale`; optional `pin_associations`, see "The board"),
  `components` (at least one), `nets` (at least one); optional `simulation`, `si`, `board`. Unknown keys are refused,
  `provenance` and `pins` among them: every value is stamped `user_requirement` with the file's hash, and pins come
  only from the symbol on disk.
- `domains`: `analog`, `digital`, `mixed_signal`, `power`, `rf`, `high_speed`, `sensor_interface`, `embedded`, `other`.
  Net `kind`: `signal` (default), `power`, `ground`, `analog`, `high_speed`, `rf`. Exactly one net is `ground`; every supply is
  `power`, which the drawn sheets show as a symbol at its pins, or as a wire on the sheet it comes from.
- The `value` of a connector says what is wired to it, `PUMP` or `12V IN`: the drawn sheets and the parts list show it.
- An id (stimulus, analysis, expectation, element) is letters, digits and `_` only. Refs are annotated (`R1`, not `RX`)
  and unique.
- A net's name does not start with a digit and has no space, `/`, `~` or brace. Measured: `5V`, `3V3` and `12V_IN` FAIL the
  simulation, `/RESET` FAILs DRC; `+5V`, `-12V`, `V+` and `VIN_12V` are fine. It is printed beside the connector's pin on the
  board: short, ASCII, and what the user looks for there.
- `symbol` and `footprint` are `Library:Name` of the installed KiCad library; a name not found is refused. A net pin
  is `REF.PIN` with a pin number the symbol has.
- The footprint's pad numbers are exactly the symbol's pin numbers. `Device:Q_NPN` has pins B, C, E and no pad on a SOT-23
  (1, 2, 3): take a symbol with numbers, the part's own or `Transistor_BJT:Q_NPN_BEC`, `Transistor_FET:Q_NMOS_GSD`. A
  connector footprint with `MP` pads takes `Connector_Generic_MountingPin:Conn_01x02_MountingPin`, its `MP` on ground.
- A package whose own pads are less than 0.2 mm apart FAILs DRC on any board of this tool (measured: `HVSSOP-8`, 0.15 mm). In
  KiCad's library that is also `SOT-23-8`, `SOT-563`, nearly every SO and QFP with a pitch of 0.4 mm and a third of the QFN with
  0.5 mm: take the part in another package.
- One-unit symbols only. A dual or quad op-amp, a logic gate pack or any symbol with units A, B, ... fails at the
  schematic and the board (`multi-unit symbols are not supported yet`). Use one single part per channel
  (`Amplifier_Operational:MCP6001-OT`, twice, not `MCP6002`). `Device:R_Potentiometer_Dual` is refused too (`stub end of RV1.4
  coincides with ...`): for a stereo volume control take `Connector_Generic:Conn_02x03_Top_Bottom`, which has the same six pin
  numbers, on a footprint `Potentiometer_...` with `Dual` or `Double` in its name. The sheets for the user show such a part as the
  two potentiometers it is, `RV1A` (1-2-3, wiper 2) and `RV1B` (4-5-6, wiper 5).
- Every pin of every part shares a net with at least one other pin, an `input` pin with one that is no input; the file has
  no way to leave a pin open. A pin in no net FAILs the schematic, a net with one pin FAILs ERC (`Label connected to only
  one pin`). Lead an unused pin where its datasheet says (supply, ground), or to a 1-pin header
  (`Connector_Generic:Conn_01x01`, measured PASS; `Connector:TestPoint` FAILs DRC). A pin of the library's type
  `bidirectional` or `output` (an address pin, an MCU's I/O) goes to ground or a supply through 10k: tied straight there, ERC
  FAILs with `power_pin_not_driven` at the IC's own supply pin (measured with a BME280).
- No symbol with an NC pin (a `(pin no_connect` entry): left open or connected, its pad FAILs DRC (`net_conflict`,
  measured with AP2112K and TL071). Many SOT-23-5 regulators and SOIC-8 op-amps have one; take a part without.
- R, C and L values are values parts are sold in (IEC 60063: E24 / E96 for R, E6 / E12 / E24 for C and L); another
  value is refused with the nearest standard ones, unless `value_source` names the real part in one line.
- Every number is in base units: V, A, ohm, F, H, Hz, s. `kohm` or `nF` in a `spice.value` is refused. In `nominal`,
  `tol_abs`, `at` and a stimulus `value` the unit is only a label and nothing is converted: 20 mA is `{"value": 0.02,
  "unit": "A"}`. Measured: `"tol_abs": {"value": 50, "unit": "mV"}` was read as 50 V and let a wrong circuit PASS.
- `value` is the text on the schematic and the BOM, `spice.value` the number simulated: keep them equal (`"100n"`, `1e-7`).
- `topology.name` and a part's optional `description` are printed as they are on the cover, in the reports and in the BOM,
  `title` only in the table: write all three in the user's language. A description says what to order (package, voltage,
  power, type).
- Every part the simulation sees names the requirement ids it serves (`serves_requirements`); a part with no
  electrical role (a connector) is `"exclude": true` with an `exclude_reason`.
- `spice.device` is R, C, L, V, I, D, Q, M, X (subcircuit), T or P. D, Q, M and X need `model_name` and a verbatim
  `model_card` (`.model` / `.subckt` text, no `.include`; plain ASCII without quote, apostrophe or backtick, its comments too,
  else SPICE FAILs, measured) and `model_source` naming where the card comes from (the manufacturer's model file, its URL or
  file name and hash). Reasons, rationales and `model_source` may be in the user's language. Datasheet first holds for cards:
  never present a card written from memory as the part's. Without `model_source` it is still simulated, but everything it
  decides stays NOT_VERIFIED.
- A generic model (KiCad's `kicad_builtin_opamp`, a plain `.model D`) shows that the circuit's topology works, not
  that the chosen part does: its PASS says nothing about that part's offset, bandwidth, noise, saturation or ratings.
  Name it as generic in `model_source` and in the part's `description` (the reports and the BOM print that one), and say
  so to the user. `kicad_builtin_opamp` (in `symbols/Simulation_SPICE.sp`) has defaults of its own: 10 mV offset, gain
  20k, pole 20 Hz, 10 ohm output. Measured: at a gain of 10 the output sat 0.1 V off. Set them from the part's datasheet
  in `spice.params` (`{"VOFF": 0.0045}`), or choose the tolerance knowingly.
- Leave junction and gate-drain capacitances (`CJO`, `Cgd`) out of a generic card unless an expectation needs them: beside
  a switched coil they ring, and a coarse `tran` step reads the ringing wrong (measured, 10 mH and 100 pF: 3.5 mA at a
  50 us step, 31 nA at 10 us). If you need them, step at most 1/20 of 2 pi sqrt(L C).
- A part without a model (an MCU, a regulator IC, a push button) is excluded with its reason; to judge what it serves, an
  ideal stimulus or a simulation-only element stands in ("Stimuli" below). A resistor or capacitor on a net that otherwise only
  such parts touch (a boot, crystal or reference capacitor) is excluded with it: simulated, it has no DC path, and the whole
  analysis fails with `singular matrix: check node boot` (measured).
- An IC without a model whose switching has to be judged (a timer, a comparator) gets a small subcircuit of your own, named as
  generic like the others. Let it switch smoothly: `0.5 + 0.5*tanh(200*V(a,b))` with an RC of some 100 ns behind it, and 10 pF
  at its inputs. With `? :` or a gain of 1000 a 555 with a comparator stopped at `Timestep too small`; a gain of 200 alone or
  the 10 pF alone let it run to the end (measured).

## Pin order: `spice.pin_order`

SPICE reads the nodes of an element by position. `pin_order` lists the symbol's pin numbers in that order; when it is
absent the symbol's own order is used, **which is wrong for every KiCad diode and most transistors and ICs**. Always
write it for D, Q, M and X. The table prints a written `pin_order` as bare pin numbers and says nothing when it is
absent, so tell the user which pin you took for what (`Q1: 1 = base, 2 = emitter, 3 = collector`).

| device | order of the nodes |
|---|---|
| D | anode, cathode |
| Q | collector, base, emitter (a 4th: substrate) |
| M | drain, gate, source, bulk (all four) |
| X | the ports of the card's `.subckt` line, left to right. A port named `gnd` or `0` is ngspice's ground whatever net its pin is on (measured: an IC with its ground pin on 5 V PASSes); in a card you write call it `vss` |
| R, C, L, V, I | the two ends; V and I: +, then -; the symbol's order is right for R, C and L |
| T | port 1 +, port 1 -, port 2 +, port 2 - (`params` `td` in s, `z0` in ohm) |
| P | line 1 in, line 2 in, ground, line 1 out, line 2 out, ground (`params` `l11` `l12` `l22` in H/m, `c11` `c22` `cm` in F/m, `length` in m) |

Examples, with the pin numbers of the KiCad 10.0.9 symbols:

| symbol | pins | `pin_order` |
|---|---|---|
| `Device:D`, `Device:LED`, `Device:D_Zener`, `Device:D_Schottky` | 1 = K, 2 = A | `["2", "1"]` |
| `Transistor_BJT:MMBT3904`, `Transistor_BJT:BC817` | 1 = B, 2 = E, 3 = C | `["3", "1", "2"]` |
| `Transistor_BJT:2N3904` | 1 = E, 2 = B, 3 = C | `["3", "2", "1"]` |
| `Amplifier_Operational:MCP6001-OT` on `.subckt ... in+ in- vcc vee out` | 1 = out, 2 = V-, 3 = +, 4 = -, 5 = V+ | `["3", "4", "5", "2", "1"]` |

- For any other symbol read the pins, never recall them: in `symbols/<Library>.kicad_sym` of the folder that `ai-eda
  doctor` prints as `kicad libs`, find `(symbol "<Name>"` and its `(pin ...)` entries (`name`, `number`); with `(extends
  "<Parent>")` the pins are the parent's. Sub-symbols `<Name>_2_1` or higher mean several units: not usable. Compare the numbers with the datasheet.
- A three-pin MOSFET symbol has no bulk pin and M takes four nodes, each a different pin: wrap the `.model` in a
  `.subckt` with ports `d g s` that ties bulk to source, and use device X.
- Every pin that is in a net is in `pin_order` or in `ignored_pins` (`{"4": "shield, no electrical role"}`), else the
  netlist is refused.
- If a diode or transistor circuit FAILs in simulation, check `pin_order` before the wiring. Measured: a correctly
  wired diode without `pin_order` FAILs, and the same diode wired **backwards** then passes SPICE, ERC and DRC. Never
  turn a part round to make an expectation pass; the net at the symbol's pin A is the anode, whatever the netlist says.

## Stimuli, analyses, vectors

A stimulus: `id`, `source` (`voltage` / `current`), `net`, `reference_net`, `kind`, `value`, `params`. Params are plain
numbers in base units (V, A, s, Hz). `value` belongs to `dc` only: on a `sine` or `pulse` it makes an `op` FAIL (`dc
value used for op instead of transient time=0 value`). Without it an `op` uses the wave at time 0 (`vo`, `v1`). A
`current` stimulus draws its value out of `net` (measured: 1 mA on 1.6 kohm to ground reads -1.6 V).

| stimulus `kind` | needs |
|---|---|
| `dc` | `value`, no params |
| `pulse` | params `v1` `v2` `td` `tr` `tf` `pw` `per`, all seven; keep `tr` `tf` `pw` `per` above 0 (ngspice puts its own default for a zero) |
| `sine` (not `sin`) | params `vo` (offset) `va` (amplitude) `freq`; optional `td` `theta` `phase`: a later one needs those before it (0 will do) |
| `pwl` | params `points`: `[[0, 0], [1e-3, 5]]`, times increasing |
| `am` (ngspice 43+) | params `va` `vo` `mf` `fc` `td` |
| `sffm` | params `vo` `va` `fc` `mdi` `fs` |

Any stimulus may add the param `ac` (a magnitude, normally 1.0); an `ac` analysis needs at least one that has it. Give equal channels
equal levels, there and in `tran`: the report draws their curves into one chart, where unequal ones look like a fault. But let the
second one start later (`td`) and bound its output before that by an expectation: with everything equal, left and right exchanged
PASS every check (measured).

| analysis `kind` | params |
|---|---|
| `op` | none |
| `dc` | `source` (a stimulus id) `start` `stop` `step` |
| `tran` | `step` `stop`; optional `start`, `uic` (true / false) |
| `ac` | `variation` (`dec` / `oct` / `lin`) `points` (an integer) `fstart` `fstop` |

- An oscillator has no steady state to start a `tran` from (`gmin stepping failed`): let its supply rise from 0 V with a `pwl`
  (`[[0, 0], [1e-4, 5]]`), or set `"uic": true` (both measured with a 555).
- `gmin stepping` in the message of a circuit that does not oscillate: ngspice did not find the DC point at once, and the analysis
  FAILs even if it then did (measured). With a regulator the cause was a card that is a current source with a limit; a voltage
  behind 50 mohm that falls above the current limit PASSes, here for 3.3 V, a dropout of 1.2 V and 1 A (`vi vss vo`):
  `Bset nset vss V = max(0, min(3.3, V(vi,vss) - 1.2)) - 20 * max(0, i(Vsen) - 1.0)`, `Vsen nset nmid 0`, `Rout nmid vo 0.05`,
  `Fin vi vss Vsen 1`, `Rq vi vss 1000`. A load of 1 ohm gets 1.1 A from it; a short of 0.1 ohm it does not solve.
- Vectors: `v(NET)` for any net of the file but the ground net (not for a private node, below), and `i(ID)` of a voltage
  stimulus or of a part bound as device V. On `ac` they are magnitudes; `vp()` / `vr()` / `vi()` and `ip()` / `ir()` / `ii()`
  give phase in degrees, real and imaginary part. No expressions and no differences (`v(A)-v(B)` is refused).
- The current in a supply lead or through a simulation-only element: a voltage stimulus of 0 V in series as an ammeter,
  its far end on a private node listed in `simulation.nodes`, read as `i(ID)`. The current of a part on the board: `v()`
  behind a known resistor, or a real 0 ohm part in series, `"value": "0R"` with `"spice": {"device": "V", "value": 0}`, read
  as `i(R9)`. Never split a net of the board for an ammeter: the halves stay open on the board, and SPICE, ERC and DRC
  still PASS (measured). ngspice counts current into the + end (`net`) as positive, so a supply that delivers reads
  negative.
- `simulation.nodes` is a list of names (`["NA", "NB"]`) no net has. `simulation.elements` are simulation-only stand-ins (a
  load, a source resistance, a relay coil): `id`, `device` (R, C, L, D or S), `net`, `reference_net`, a one-line `reason`,
  and a `value` (R, C, L) or `model_name`, `model_card`, `model_source` (D, S), for example `{"id": "LCOIL", "device":
  "L", "net": "NB", "reference_net": "SW", "value": {"value": 0.5, "unit": "H"}, "reason": "relay coil"}`. They never
  reach the BOM, the schematic or the board. `i()` of an element is refused. A switch `S` also needs `control_net` and
  `control_reference_net` and a card such as `.model SWX SW(RON=0.1 ROFF=1e6 VT=2.5 VH=0.5)`, all four parameters. It stands
  for a push button (measured): `net` and `reference_net` are the button's two nets, `control_net` a private node that a
  `pwl` stimulus drives (5 V pressed, 0 V released, against the ground net), so that one `tran` presses and releases it.
- `Timestep too small` with an ammeter next to an inductor: put the ammeter on the resistor's side of the coil.

## Making the simulation judge the requirement

An expectation: `id`, `analysis_id`, `vector`, `reduce`, `nominal`, and `tol_abs` or `tol_rel` (0.02 = 2 %) or `bound`.

- `reduce`: `value` (op), `at` (the value at `at` on the sweep axis), `final`, `max`, `min`, `pp`, `mean` (tran
  window), `frequency` (tran, rising mid-level crossings), `db_at`, `rms`, `db_rms`, `harmonic_dbc`, `am_depth` (tran, in
  percent); `bound` (`at_most` / `at_least`) makes a one-sided limit.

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
| am_depth | tran | params `f_carrier` (at least 20 times `f_mod`) `f_mod` `t_start` `t_stop` |

- A reference is exactly one of `reference_vector` (`"v(IN)"`) or the param `ref` (above 0). A gain in dB is `db_at` of
  `v(OUT)` with `reference_vector` `v(IN)`. A level in dB takes `tol_abs`, never `tol_rel`; so does a `nominal` of 0.
  The nominal's unit, when given, is `dB` for `db_at` and `db_rms`, `dBc` for `harmonic_dbc`, `percent` for `am_depth`.
- `rms` includes the DC part of a biased output: read the swing with `pp`, or behind the output capacitor. `harmonic_dbc`
  needs a wave that repeats at `f0` within the window: start it after the settling.
- A harmonic below about -60 dBc is under the engine's resolution and never evidence: the whole SPICE stage is then
  NOT_VERIFIED. A linear generic op-amp has no distortion to measure: leave that expectation out and tell the user that
  distortion is not checked.
- Give an analog circuit an `op` analysis with an expectation on a bias voltage: `domain.analog.bias` PASSes only from one, and only
  when every net of the board is in the simulation. A net that touches only parts left out of it is named; an element with what
  really hangs there (the pull-down of a USB host on D+ and D-) puts it in.
- `component.fit` compares that `op` with the ratings a part has to be bought with (the 16 V in its description), in its
  `electrical`: `{"v_max": {"value": 16, "unit": "V"}, "power_rating": {"value": 0.1, "unit": "W"}}`. It FAILs an overloaded
  R, C, Q or M and never PASSes on a board with a capacitor, a connector or an IC: do not chase that PASS.
- Judge a stage with feedback in a `tran` with a `pulse` or `sine` input too. Measured with the + and - inputs of an op-amp
  swapped: `op`, `dc`, `ac` and a `tran` at a constant input all PASS, ERC and DRC too; only a moving input shows it.
- A `bound` takes no tolerance and no `requirement_id`. A window lies inside the analysis (0 to `stop`; with a `start`
  above 0, from one step after it). The tran step must resolve the wave: at most 1 / (20 `f_max`) for an RMS. No finer than
  that: 3 s in steps of 20 us made a hand-over zip of 78 MB (measured).
- Put `at` on a sweep point or sweep finely: `at` between two samples is judged only when both lie within the
  tolerance, else UNRESOLVED (`the sweep grid is too coarse`). Measured at 1 kHz, `dec` from 10 Hz: 10 and 50 points
  UNRESOLVED, 100, 200 and 500 points PASS; a sweep that starts at the point has it exactly. A
  `dc` sweep has the same rounding: 0.05 to 0.4 V in 0.01 V steps read at 0.2 V was UNRESOLVED; take a finer step.
- Read the end of a `dc` or `ac` sweep with `final` (and a step that divides the range), not with `at` = `stop` or `fstop`:
  rounding often ends the sweep just below it, and `at` then FAILs (`outside the simulated range [0.0, 4.99999999999999]`).
- `requirement_id` says that an expectation checks a requirement; the reviewer compares the two numbers. Name it when
  - the `nominal` is the requirement in the requirement's unit (`v(OUT)` 5 V for `output_voltage = 5 V`), or
  - the requirement is the point of the sweep (a cutoff in Hz): `at` with that unit and a `nominal` **without** a unit,
    as in the example (measured: `1 traced to requirements`). Only the `at` is compared, so the nominal must be the
    definition itself: 0.7071, or -3.01 dB with `db_at`, for a cutoff.
  Otherwise leave it out: the expectation is still judged, only not traced. A nominal in another unit leaves
  `review.spice_vs_requirements` NOT_VERIFIED; another value is FAIL, and so is a bare `nominal` beside a bare `at`
  (`nominal 0.7071 Hz is not requirement req.highpass_cutoff's 1000 Hz`).
- A switching threshold (an LED that comes on below 3.3 V) is no value of a vector: a supply that is at 3.3 V at some moment
  says nothing about it, so name no requirement there. Judge the output with a `bound` just above and one just below the
  threshold; or let the input stop where the output switches and read it with `final` (measured: a 1 F capacitor as the battery,
  discharged through a switch that the output controls).
- Type a gain in dB (`--answer gain="40 dB"`) and judge it with `db_at`: a ratio (`100`, `100x`) has no unit to compare by
  (measured: NOT_VERIFIED). A requirement without a number is stored as text: a part serves it, no expectation traces it.
- The nominals and tolerances are your own claim of what the requirement means; the tool only checks the circuit
  against them. Derive each from the requirement (not from the simulated result), and tell the user which numbers they
  gave and which you chose.
- Verify what the device must do, not only the nominal case ("Think about the device first" in SKILL.md): another
  stimulus or analysis for each core expectation of the device, whether or not the user spelled it out (several keys
  at once, an empty and a full battery, the coil switching off, a short at the output).
- Everything runs at nominal values and one temperature: no tolerance corners, no heating. A track has no resistance in it: one of
  0.4 mm has about 1.2 mohm per mm, so 0.5 A over 40 mm and back loses about 50 mV. Leave that margin at a limit.

## The board: where the parts go

By default the tool places the parts as a grid in reference order (when one part has 32 pads or more: in rings around it). ERC
and DRC PASS on it, even with a bypass capacitor 60 mm of copper away from its IC (measured). A built layout is never replaced
by another one, but an edit the user made in KiCad is: the next `ai-eda run` writes the board again, without a word. So look at
the board and settle it before the user confirms.

What no check sees (measured, every check PASSed each time). The file can neither widen a track nor bring the board's edge to a
socket's face: that is a change after the last run (below). Tell the user with the table which ones this board needs.

- **Voltage.** Any two nets are 0.25 mm apart (0.2 mm on a board with a pad pitch below 1 mm), whatever the voltage between
  them. Never put mains or anything above 60 V DC or 30 V AC on the board, not at a relay's contact either: tell the user, and
  propose a certified module outside it (a mains adapter, a relay module).
- **Current.** Every track is 0.4 mm wide (0.25 mm on a board with such a pitch), supply and load tracks too, and the file
  cannot change it: good for about 1.2 A (0.9 A) at 10 degC rise. 3 A takes 1.4 mm, 5 A 2.8 mm (IPC-2221, outer layer, 35 um
  copper). The short way out of a pad with a pitch of 0.4 mm can be narrower still. Above these currents, tell the user which nets
  to widen, and try the wide copper (below) on a copy of `trial.kicad_pcb` before the table is confirmed: the parts cannot move
  afterwards.
- **Heat.** A linear regulator turns (Vin - Vout) x I into heat: 5 V to 3.3 V at 0.5 A is 0.85 W. Multiply by the thermal
  resistance of its package: the datasheet's, or a typical one, said as an estimate (without copper area or heat sink: SOT-23 200
  to 300 K/W, SOT-223 about 110, upright TO-220 50 to 65). Those 0.85 W heat a SOT-223 by 94 K, in a room of 40 degC above the
  usual limit of 125 degC. Choose the package by it, or a switching regulator, and tell the user the watts and the estimate.
- **Layers.** The tool chooses them: 2, but 4 for some ICs (LMR33610, STM32F4), and up to 12 with blind, buried and micro vias
  while a net stays unrouted. They cost more, and not every maker does such vias: tell the user what the `BOARD` line says. For
  2 layers and no more give `--answer pcb_layers=2` and name `req.pcb_layers` in a part's `serves_requirements` (without
  that the review FAILs).
- **Ground area.** Every net is made of tracks only, ground too, and neither the file nor an answer gives the board a filled area
  (measured: `--answer pcb_layers=4` leaves it at 2 layers); only a board the tool itself takes to 4 layers has planes. Where the
  way back matters (audio, radio, a switching regulator), tell the user and offer it as a change after the last run.
- **Openings.** Give every connector a reference `J1`, `J2`, ...: the functional placement puts only J and P at a board edge. It
  does not know which way one opens: all 10 screw terminals and USB sockets measured faced into the board. Choose connectors
  that are plugged from above (`Vertical`) unless the user wants others. Of one that opens to the side the pre-check says where
  to: `PLACEMENT J1 opens to the lower edge, 26.2 mm of board in front of it; the board.json of --pictures DIR has it at an edge`.
  `board.json` is a `board` section: the outline and, in `fixed`, the place of every part, each such connector moved to the
  nearest free place at an edge, on a larger board if there is none (the line says its size). As the last change:
  1. Put it into the file as `board` and pre-check again without `pcb.placement_policy=functional`: the tool refuses the two
     together, and the run that confirms goes without it too. The line now says 2.0 mm, at a USB, audio, video, card or coaxial
     socket 0.1 mm (more where its pads or its printing are at the front). `silk_texts` come last, those the file had before too
     (`board.json` has none): the connectors have moved. If the parts change later, take `board` out and start again: a part
     without a line in `fixed` goes wherever there is room.
  2. Tell the user: this board has no mounting holes (the places of H1 to H4 stay free for a change after the last run; a hole as
     a part of the file is refused or FAILs DRC, measured). And every connector lies wholly on the board, but a plug is thicker
     than a low socket: before ordering, the board's edge has to move in to the socket's `PCB Edge` mark (the line says how far)
     or, without one, to its face, about 0.5 mm further in than the line says, which counts to the free space around the socket;
     where other parts stand in that strip, a notch at the socket does it.
  Where the line says `does not show which way it opens`, look at `board_top.png` and change the connector's line in `fixed`
  yourself: `x_mm`, `y_mm` are the footprint's origin (pin 1 of a header or terminal, the middle of most SMD connectors), about
  which `rotation_deg` turns it counter-clockwise in that picture. A part beyond the outline is named (`lie outside`).

A change after the last run (the board's edge, a wider track, screw holes, a ground area) is made in the KiCad project the user
gets: unpack the zip into a folder of its own and work on the `.kicad_pcb` on top, for in the project folder the next `ai-eda run`
would undo it. The user makes it in KiCad, or you do when they want it (all measured, no DRC error, parity PASS):

- The edge is the rectangle on `Edge.Cuts` in that file. At a socket's face DRC then warns of `silk_edge_clearance`: the maker cuts
  the socket's printed outline off there, which harms nothing. Say so, and leave the footprint as it is.
- A screw hole is KiCad's footprint `MountingHole_3.2mm_M3` with `(attr board_only exclude_from_pos_files exclude_from_bom)`, clear
  of parts, tracks and the texts the tool printed: 3.5 mm around its middle for the screw's head. DRC names a text that the hole
  cuts, none that the head covers: move that text.
- A ground area is a zone of the net `GND` on `B.Cu`, 0.6 mm inside the edge, which the DRC command fills and saves with
  `--refill-zones --save-board`. Before the file's last `)`: `(zone (net "GND") (layer "B.Cu") (hatch edge 0.5) (connect_pads
  (clearance 0.3)) (min_thickness 0.4) (fill yes (thermal_gap 0.4) (thermal_bridge_width 1.2)) (polygon (pts (xy 0.6 0.6) ...)))`.
- Copper for a large current is such a zone per net on `F.Cu`, over the pads the current passes, with the net's name as those pads
  have it in that file (`/input-switch-output/FUSED`), `(priority 5)`, `(connect_pads yes (clearance 0.3))` and `(min_thickness
  2.5)`: KiCad fills nothing narrower. 2.5 mm are good for 4.6 A (on 70 um copper 7.7 A), and more does not pass between the pins
  of a TO-220. The current comes back through `GND`: ground areas on both layers.
  The tracks stay, so DRC does not say where such an area is broken: a thin track still joins its halves (measured). Run it on two
  copies, one without any `(segment ...)`, `(arc ...)` and `(via ...)` of these nets, one without those of `GND`, whose areas have
  the pads and the 2.5 mm of the others there; in one copy without both, a break by a track of `GND` does not show. It is named
  under `unconnected_items`, between two pads of that current or between a zone and itself (the pads of small parts may stand
  there). Mostly a track of another net cuts the zone: lead the polygon around it or, if it is one of `GND`, take it out.
- DRC says `starved_thermal` at a pad that hangs on a ground area by nothing but its spokes: where only this one pad of `GND`
  reaches that layer, or where the track that held it was taken out. A short track from it into that area holds it (measured).

Then run there `kicad-cli pcb drc --severity-all --schematic-parity`, `kicad-cli pcb export gerbers` with the layers of the folder
`gerber/` and `kicad-cli pcb export drill`. Give these files as an edit that ai-eda has not judged, and say that they are the ones
to order: the zip's `gerber/` holds the board before it.

For a board with an IC, or a transistor that switches a coil:

- Name in `topology.pin_associations` the IC pin each small part belongs to, one entry per pin of a bypass capacitor and
  per part at an amplifier's input: `{"terminal": "C2.1", "ic_pin": "U1.5", "role": "supply decoupling", "rationale":
  "bypass of U1"}`. The two pins share a net, else the file is refused; a transistor's pin may stand as `ic_pin` too. The
  role sets the distance aimed at: 3 mm with `decoupling` or `supply` in it, 5 mm with `crystal`, `oscillator` or `clock`,
  10 mm for any other. A `constraint not met` line names a distance that was missed, wherever the places come from.
- Give `--answer pcb.placement_policy=functional` to the pre-check and to the run that confirms the table: it uses these
  entries (measured: 4 to 5 mm instead of 60). The schematic stays the same, byte for byte (measured on two designs). A
  board of 4 cm2 or more gets four M3 mounting holes, also as H1 to H4 in the BOM: tell the user with the table. It can need
  more room than the default (measured: 31 x 26 mm against 27 x 15 mm): when the size matters, let the user choose.
- Where a `constraint not met` line stays by more than a few tenths of a mm (measured: a bypass capacitor 10 mm from its IC, 3 mm
  aimed at), move that part in the `board.json` of `--pictures`, which has the place of every part, and go on as under
  "Openings", steps 1 and 2 (the four holes are gone then), until the line is gone. Two parts that do not fit are named with
  their outlines in mm (`fixed parts overlap`).
- The functional placement places nothing beside `board.fixed` or `pack_regions` (the user gave a connector's place): leave its
  answer out then, and fix the IC and its bypass capacitors there as well.

And for every board:

- Look at `board_top.png` before you show the table: the parts near their IC, the connectors at an edge and open to the outside.
- `PLACEMENT no printed label` names connector pins the board does not name. At a supply or load terminal print them, so that
  nobody connects it the wrong way round: `board` with the outline that line gives and one text per pad it names (the tool
  prints the others), outside the part's body: `"board": {"outline": {"width_mm": 43.87, "height_mm": 26.62}, "silk_texts":
  [{"text": "+12V", "x_mm": 17.2, "y_mm": 13.4, "rotation_deg": 90, "justify": "left", "ref": "J2"}]}`. Measured: the same
  placement, DRC PASS. At any other connector tell the user which pad is which (pad 1 is normally the square one).
- `copper_edge_clearance` from DRC is the router's, not your circuit's (it keeps 0.3 mm, DRC asks 0.5 mm). The functional
  placement of the same file usually PASSes. When it prints `not routed`, the board has no track at all: state a larger
  `board.outline` (measured on two such boards: 50 x 50 mm PASSes) and tell the user.
- Leave `topology.blocks` out unless the user asks for it: it changes how the schematic is drawn (measured).

## Self-check: what no tool tells you

1. The `WIRING` lines against the datasheet and the circuit you mean: anode, collector, supply and output pins, the + and
   - inputs of op-amps and comparators, the + of a polarised capacitor on the higher DC voltage.
2. Each nominal and tolerance follows from the requirement, not from the simulated number.
3. Each core expectation of the device has an expectation of its own, and a wrong part would fail it: an LED's voltage stays in a
   window of 0.2 V with a resistor 20 times too large (measured), the current through it does not.
4. Every typed requirement is served by the parts that really decide it.
5. Every generic model is named as one, in the file and to the user, with what it cannot show.
6. No dangerous voltage on the board; the user knows which tracks carry more than they are good for, how hot a regulator gets,
   what the board does not have (a fuse, a protection against a reversed supply or a shorted output) and what happens then: the
   fuse blows, the transistor dies.

## What you do not change

- The schematic's drawing policy: never write `topology.schematic_layout` nor `--answer schematic.layout=...`, and
  never change the tool's schematic settings. The tool's default (or what the user chose) draws its own sheet; a file
  without the key keeps it. Only the user decides it. The A4 sheets the user gets are drawn from that one, whatever its style.
- The board's size and fixed positions: `board` (outline, fixed parts, pack regions, silk texts) and `si` are optional.
  State them only when the user gave the dimensions or the SI values, or for the four cases above (a missing label, a
  connector that opens the wrong way, a part too far from its IC, a board that cannot be routed in its own size). The board is
  FR-4: `pcb_material` belongs to templates; beside a design file it changes nothing and FAILs the review (measured). Tell a
  user who needs another one so.
- The values in the table: once the user saw it, a changed value is a changed file, shown again before it counts.
