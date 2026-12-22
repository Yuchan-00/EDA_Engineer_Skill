<!-- Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE. -->
# Answers: templates, their inputs, control keys, scope questions

Read this when you must choose a template, type an `--answer key=value`, or answer a regulatory scope
question. Everything else: `ai-eda run --help`.

## How a template is chosen

With `--design FILE` no template is chosen: the file is the design (its fields are in the design-file reference).
Without it, only confirmed numeric requirements select a template (`user_requirement` or `authoritative`; model
extractions count after `confirm_requirements=yes`). Without `--llm` the request text is not parsed, so
state the inputs as answers, with units: `--answer cutoff_frequency="1 kHz"`. Two matching templates are
refused as `ambiguous` (for each template with leavable keys the message names `to build <id>: --answer
leave_out=<keys>`). A confirmed requirement the chosen template does not serve is refused (closed world)
with the exact remedy `--answer leave_out=<key>`; a later typed answer to that key brings it back. A
selected template whose need is absent asks the required question `<title> needs <key> in <unit>: answer
<key>=<value unit>` under that key; an input outside the validity range is refused before a missing one is
asked.

## The 13 templates (version 0.3)

| id | title | selected by (all keys present) | needs (unit) | validity bounds | the simulation verifies |
|---|---|---|---|---|---|
| divider | unloaded resistive voltage divider | input_voltage + output_voltage (and no max_voltage_drop) | input_voltage (V), output_voltage (V) | 0 < output < input; a stated output_current must be 0 A | v(VOUT) within 1 % (op) |
| led | LED indicator with series resistor | led_forward_voltage or led_forward_current | input_voltage (V), led_forward_voltage (V), led_forward_current (A) | calculator bounds only | current through an ideal constant-V_f source (the LED is not a diode model) |
| rc_lowpass | first-order RC low-pass | cutoff_frequency (and no system_impedance) | cutoff_frequency (Hz) | 2 Hz .. 100 kHz | magnitude at f_c by an ac sweep, 2 % |
| lc_lowpass | second-order LC low-pass, Butterworth, Z0-terminated | cutoff_frequency + system_impedance | cutoff_frequency (Hz), system_impedance (ohm) | 1 kHz .. 30 MHz; 10 .. 600 ohm | level at f_c relative to the passband = -3.01 dB +/- 0.2 dB |
| bjt_lowside_switch | NPN low-side switch with flyback diode | output_current + max_voltage_drop | input_voltage (V, the control level), output_voltage (V, the load supply), output_current (A), max_voltage_drop (V) | 0 < I <= 0.2 A; V_load + 1 V <= 40 V; control >= 1.2 V | ON-state collector level <= max_voltage_drop; OFF clamp <= V_load + v_f (load = constant-current sink) |
| i2c_pullup | I2C pull-up resistors | bus_capacitance + bus_rise_time | input_voltage (V), clock_frequency (Hz), bus_capacitance (F), bus_rise_time (s) | 2.5 .. 5.5 V; 1 kHz .. 5 MHz; 1 pF .. 10 nF; 10 ns .. 10 us; R_min <= R_max | held-low level and the 30 %-70 % rise of SDA (SCL and the real driver's V_OL are not verified) |
| astable | BJT astable multivibrator | oscillation_frequency | oscillation_frequency (Hz), input_voltage (V) | 3 .. 6 V; 100 Hz .. 20 kHz | measured frequency within 10 %, output swing |
| atmega128_devboard | ATmega128 development board | clock_frequency (and no bus keys) | clock_frequency (Hz), input_voltage (V) | 7 .. 15 V; 1 .. 16 MHz | LED current, reset RC delay, AVCC level; the MCU and regulator are excluded |
| kr447_audio_ptt | KR447 audio / PTT bench board | `radio_build=audio_ptt` | input_voltage (V), modulation (`fm`) | 6.6 .. 8.4 V | audio chain, PTT sequencing under confirmed model values; no IC simulated |
| kr447_rx_backend | KR447 receiver IF back-end | `radio_build=rx_backend` | modulation (`fm`), input_voltage (V) | 6.4 .. 8.4 V; 4 layers | fixture networks as "a network verdict under confirmed model values (not a measured part)" |
| kr447_rx_frontend | KR447 receiver front-end | `radio_build=rx_frontend` | carrier_frequency (Hz, a KR 447 channel), input_voltage (V) | 6.4 .. 8.4 V; 4 layers | same, plus bias points |
| kr447_tx_exciter | KR447 transmitter exciter (conducted, 50 ohm) | `radio_build=tx_exciter` | carrier_frequency (Hz), modulation (`fm`), input_voltage (V) | 6.6 .. 8.4 V; power 0.01 .. 1 W; 4 layers | same; antenna keys refused |
| kr447_transceiver | KR447 FM transceiver (antenna or conducted variant) | `radio_build=transceiver` or `transceiver_conducted` | carrier_frequency (Hz), modulation (`fm`), input_voltage (V) | 6.6 .. 8.4 V; 4 layers | same; RELEASE NOT_VERIFIED at best |

Every KR 447 MHz regulatory number in the radio templates is an UNVERIFIED placeholder; `rf.regulatory_profile`
never passes on it and KC conformity assessment is needed before any transmission. The bounds are
engineering limits the template states for its own ideal model, not measured limits of real parts.

## Input keys and units

Type the canonical key, the first name below, also with a design file: the templates read the aliases in brackets too, the
regulatory rules do not (measured: with `supply_voltage="5 V"` they still ask for `input_voltage`). input_voltage (V;
supply_voltage, v_in, vin, dc_input, vin_dc, battery_voltage; not vbat), output_voltage (V; v_out, vout), output_current
(A; load_current, i_out, iout), cutoff_frequency (Hz; corner_frequency, f_c, fc), system_impedance (ohm;
rf_port_impedance, rf_impedance), led_forward_voltage (V; forward_voltage, v_f, vf), led_forward_current (A; forward_current,
led_current, i_f, if), oscillation_frequency (Hz; output_frequency, f_osc, fosc), clock_frequency (Hz;
crystal_frequency, mcu_clock, f_clk, fclk), max_voltage_drop (V; on_voltage_drop, v_ce_sat, vce_sat,
switch_drop), bus_capacitance (F; line_capacitance, c_bus, c_b, cb), bus_rise_time (s; rise_time, t_rise,
t_r, tr), carrier_frequency (Hz; rf_frequency, f_carrier, tx_frequency), modulation (categorical: `fm` for
the radio boards; modulation_type, emission_mode), radio_build (categorical: exactly one build name),
pcb_layers (2 or 4; default 2; layer_count), pcb_material (fr4, rogers_ro4350b, polyimide_flex, aluminium_ims; both for
templates only, not with a design file). Radio-only keys the KR447 builds read when stated: tx_power,
erp, eirp (W), frequency_deviation, audio_bandwidth, channel_spacing, occupied_bandwidth (Hz),
frequency_tolerance (ppm), rx_sensitivity (dBm), antenna_impedance (ohm), antenna_gain (dBi), link_range (m),
tx_timeout (s).
A bare `frequency` is read by no template; the tool asks which frequency is meant.

## Control keys (steer an agent; never a requirement)

`confirm_requirements`, `accept_implicit=k1,k2`, `reject_implicit=k3` (the LLM extraction, only with
`--llm`); `leave_out=k1,k2` (drop requirements from the design; recorded as the user's decision);
`confirm_design=yes|no` (`no` leaves the design empty and does not re-show the table; any other word
re-asks); `confirm_parts=yes|no` (candidate-parts table; this, the facts table and the regulation proposals
exist only with `--llm`); `confirm_facts=yes|no`;
`datasheet_facts_file=<json>`; `extract_datasheet_facts=yes` (billed); `accept_regulations=id1,id2`,
`reject_regulations=id3`, `propose_regulations=yes` (billed); `pcb.placement=skip`, `pcb.routing=skip`,
`pcb.routing=partial`, `pcb.silkscreen=skip`, `pcb.placement_policy=functional` (with a design file only: small parts at
the IC they belong to instead of a grid in reference order; only before the board is built, see "The board" in the
design-file reference. Not with a template: none names what belongs where, and the ATmega128 board then stays
unrouted, measured), `pcb.corners=arc|miter45|orthogonal`.

Accepted confirmations (case-folded, trailing punctuation stripped): yes, y, yep, yeah, yes please, ok, okay,
confirm, confirmed, correct, 네, 예, 응, 확인, 확인합니다, 맞습니다, 맞아요, 맞음, 좋아요, 승인, also with filler words
around them (`ok thanks`, `네 감사합니다`); rejections: no, n, nope, cancel, 아니오, 아니요, 아니, 취소, 틀림, 틀렸어요,
틀렸습니다. "yes, but change X" is neither.

A `confirm_design=yes` is ignored, with the reason inside the `architecture` stage message (`confirm_design ignored:
...`), when
- any requirement answer (`application`, a scope answer, `output_current=0 A`) or `confirm_requirements` /
  `accept_implicit` / `reject_implicit` / `leave_out` came in the same run: the table is shown again (`confirm_parts`,
  `confirm_facts`, `datasheet_facts_file`, `*_regulations` and `pcb.*` may accompany it);
- the table changed since it was shown, or was never shown;
- no template matched (`no template to confirm`; `--design FILE` forgotten?), or the template `proposes nothing`;
- design content is already present: the design is built, and another one is a new project.
A template that would overwrite existing `ir.parameters` is `not proposed`, and the answer is dropped without that note.

## Baseline checklist and regulatory scope

The first run asks `application` and `jurisdiction` (required; the user's to state, never invented). `jurisdiction` takes
the codes `KR`, `EU`, `US` (several: `KR,EU`). For any other country type its name (`Japan`): it is stored and the run goes
on, but the tool has no regulation list for it, nor for another spelling of the three ("한국"): tell the user. A stored
`jurisdiction` cannot be replaced or left out. Typing `application` again replaces it (measured); type `intended_use` with
it, because the regulatory record keeps the first text until that key is answered. Any other stored key keeps its first
value, and the run still exits 0: to correct a circuit requirement, `--answer leave_out=<key>` in one run and the new value
in the next.

Optional: `operating_temperature`, `protection`; ask, but type one only when the circuit serves it: it becomes a design
requirement, and an unserved one FAILs the review until the user agrees to `--answer leave_out=<key>` (this answer works
after the build too).

Regulatory scope answers (optional, recorded under category regulatory): `mains_powered` (yes/no),
`highest_rated_voltage` (e.g. `'12 V DC'`; EU/KR), `evaluation_kit` (yes/no, EU), `radio` (yes/no), `finished_apparatus`
(yes/no, EU), `digital_device` (yes/no, US/KR), `kr_licence_free_class` (yes/no, KR: ask it only for a radio; it means the
licence-free 447 MHz walkie-talkie class, no other licence-free radio), `intended_use` (free text; falls back to
`application`). Offer the ones that fit the device once, before the first run, and leave the rest undecided: the tool
prints them all under `OPTIONAL QUESTIONS`. Settle them before you type them: a second answer to the same key changes the
regulatory decision, while the requirement row and the reports keep the first (measured), and `leave_out` is refused for
them; only a new project puts it right. These answers decide applicability only; compliance is never assessed.

## Other inputs the tool reads

`--fab-capability FILE` (fab limits with their page, grounded verbatim), `--catalog CSV` with
`--catalog-date ISO8601` (sourcing data, never an identity), `--regulatory-candidates PATH`,
`--sources-dir DIR`, `--no-pdf`, `--browser PATH`. Network flags and the model approval flags are listed in
`pipeline.md` under "External actions and the only approvals"; model selection flags (`--llm openrouter|claude|codex|openai_compat`, `--llm-model`,
`--llm-fallback`, `--llm-task-model`, ...) only in `ai-eda run --help`. A later run with another
`--llm-model` is refused (exit 2) unless `--llm-allow-model-change`.

A part number has no `--answer` key: with `--llm`, parts without an MPN get a candidate table (manufacturer,
MPN, symbol, footprint), and `confirm_parts=yes` in a later run accepts the rows that were shown (recorded
as the user's choice; `no` removes them). A part number the user picks themselves is the user's own edit of
their IR: `components[].mpn` / `manufacturer` in `ir.json` with `user_requirement` provenance (the tool has
no flag for it and the agent does not edit `ir.json`; say so and name these fields). Either way the BOM
prints the MPN with `DatasheetHash` NOT_VERIFIED unless a run with `--online --datasheet-url REF=URL` has
archived a datasheet PDF in which the MPN is found verbatim (an HTML page, or a PDF without it, proves nothing).
