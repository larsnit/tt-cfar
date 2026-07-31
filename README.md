![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg)

# CFAR Radar Detector — Tiny Tapeout IHP 26b

A 1D **CFAR** (Constant False Alarm Rate) detector for pulse radar, implemented as a
digital ASIC block on the Tiny Tapeout IHP 26b shuttle (IHP SG13G2, 130 nm).

The block takes one unsigned 8-bit magnitude sample per clock, one per radar range
cell, and emits one detection decision per cell using a threshold estimated from the
neighbouring cells. Three published detector variants — cell-averaging, greatest-of
and smallest-of — plus two single-sided modes share one datapath and are selected at
runtime.

- [Datasheet page](docs/info.md)
- [Design specification](docs/spec.md)

## Why the threshold has to adapt

Radar noise is not uniform. Ground clutter, sea surface and rain can lift the local
noise floor 40 dB in one region and leave the next one clean, so a fixed threshold
gives a flood of false alarms in clutter and blindness elsewhere.

Noise through a square-law detector is exponentially distributed with mean μ, so
`P(cell > T) = exp(−T/μ)`. Setting `T = α·μ` makes μ cancel:

```
P(false alarm) = exp(−α)
```

The false-alarm rate then no longer depends on the noise level. That cancellation is
the whole idea, and the source of the name.

Since μ is unknown it is estimated from the cells around the one being tested, which
is what this block does in hardware.

## How it works

A 21-stage shift register forms the sliding window:

| Stages | Role |
|---|---|
| `r[0]`–`r[7]` | training cells, leading half |
| `r[8]`–`r[9]` | guard cells |
| `r[10]` | cell under test |
| `r[11]`–`r[12]` | guard cells |
| `r[13]`–`r[20]` | training cells, lagging half |

Guard cells are excluded from the estimate because a real target smears across two or
three range bins; without them a target would inflate its own threshold and mask
itself.

Three ideas keep it inside two tiles:

**Incremental half-sums.** Each half-sum is a register updated by adding the entering
cell and subtracting the leaving one, rather than re-summing eight cells every clock.
Cost is constant in window size.

**One normalised sum.** The greatest-of, smallest-of and single-sided modes *double*
the selected half-sum, so `V` is always a nominal 16-cell sum. One constant table, one
comparator, one datapath width for all five modes. The doubling is a wire shift.

**No multiplier, no divider.** With `K = 2α`, the comparison `CUT > α·V/16` becomes

```
detect  ⟺  (CUT << 5) > K · V
```

The `<< 5` absorbs both the ÷16 of the mean and the ×2 relating K to α. `K·V` is a
hardwired shift-add of at most four terms, selected by three pins. Nothing is
truncated and there is no division anywhere.

Latency is a fixed **12 clock cycles**.

## Pin map

| Signal | Pins | Function |
|---|---|---|
| `sample_in` | `ui_in[7:0]` | 8-bit unsigned magnitude, one per clock |
| `mode` | `uio_in[2:0]` | detector variant |
| `alpha_sel` | `uio_in[5:3]` | threshold multiplier |
| `sop` | `uio_in[6]` | start-of-profile strobe, one cycle, active high |
| — | `uio_in[7]` | reserved, drive 0 |
| `det` | `uo_out[0]` | detection |
| `valid` | `uo_out[1]` | output meaningful |
| `half_sel` | `uo_out[2]` | 1 = lagging half chosen (GO/SO) |
| `v_dbg` | `uo_out[7:3]` | `V[11:7]`, diagnostic |

Every clock is treated as a sample; there is no data-valid input. The host asserts
`sop` on the first sample of a profile and must supply 10 cells of margin either side
of the region of interest, so 512 cells of interest means clocking in 532 samples.
`valid` protects the leading edge only — it cannot detect the end of a profile.

## Results

**Hardening** (LibreLane, IHP SG13G2, 1×2 tiles):

| | |
|---|---|
| Utilisation | 37.6% (78.0% for the same design on 1×1) |
| Flip-flops | 209 |
| Total cells | 1548, excluding fill and tap |
| Inferred latches | none |
| Prechecks | 10/10, including DRC and LVS |
| Gate-level simulation | passing |

**Timing**, closed with zero setup and hold violations at all three corners:

| Corner | Setup slack | Path delay | Implied f_max |
|---|---|---|---|
| slow, 1.08 V, 125 °C | 10.87 ns | 9.14 ns | **109 MHz** |
| typical, 1.20 V, 25 °C | 13.42 ns | 6.58 ns | 152 MHz |
| fast, 1.32 V, −40 °C | 16.06 ns | 3.94 ns | 254 MHz |

109 MHz is a lower bound rather than a ceiling: the flow hardens at a fixed 20 ns
period, and with 10 ns of slack the tools stopped optimising and chose minimum drive
strength cells throughout.

The intended application is a 10 MSa/s radar with 10 MHz bandwidth, giving 15 m range
resolution. That is a property of the radar, not of the silicon.

**Measured false-alarm rate**, from the golden model over 10⁷ samples at
`alpha_sel = 000` (α = 12.5), μ = 12, cell-averaging mode:

| | |
|---|---|
| Alarms | 1548 in 9,999,978 valid cells |
| Measured P_fa | 1.548 × 10⁻⁴ |
| 95% Poisson interval | [1.471, 1.625] × 10⁻⁴ |
| Unquantised table value | 9.7 × 10⁻⁵ |

The measurement runs about 1.6× above the analytic value, and that gap is expected
rather than a defect. Flooring to 8-bit integers pulls the estimated mean down by
about half a count, which lowers the threshold by `0.5α`; flooring the cell under test
pushes back by about half a count on average. The net effect is
`P_fa ≈ exp(−α)·exp((0.5α − 0.5)/μ)`, which predicts 1.566 × 10⁻⁴ — within 1.2% of the
measured value, from an independent derivation.

## Verification

A bit-exact Python golden model is written first and is the specification's executable
form: same latency, same warm-up, same tie-breaks, same mode semantics. The cocotb
testbench drives the model in lockstep with the DUT and compares all four outputs
every cycle, including during warm-up.

| Test | Purpose |
|---|---|
| T1 | reset and `sop` transient; no zero-contamination burst |
| T2 | random-stream equivalence against the golden model |
| T3 | empirical false-alarm rate on exponential noise |
| T4 | clutter edge: CA bursts, GO suppresses, `half_sel` flips |
| T5 | two targets 3 cells apart: CA masks the weaker, SO recovers it |
| T6 | saturation, no overflow in the 19-bit path |
| T7 | exact-equality boundary must not detect |
| T8 | single-sided modes against the N=8 α column |

T4 and T5 carry the most weight. Random noise exercises the arithmetic but never
distinguishes the three variants — in homogeneous noise they behave almost
identically. Only constructed clutter edges and interfering targets reveal whether
greatest-of and smallest-of are wired correctly.

Low false-alarm codes are verified bit-exactly against the model rather than measured.
This is a hard limit of 8-bit inputs, not a shortcut: the threshold must be a number
the cell under test can exceed, so `μ < 255/α`. At α = 60 that caps μ at 4.25, where
the noise occupies about five distinct integer values and the quantisation penalty is
three orders of magnitude. No amount of simulation fixes it.

## Scope

Deliberately out of scope:

- **No analog front end.** Local oscillator, mixers, filters and the ADCs are
  off-chip.
- **No magnitude computation.** Converting I/Q to a magnitude is upstream.
- **No 2D range-Doppler CFAR.** A 2D window needs several range lines buffered at
  once, which does not fit the tile budget. This is a 1D, range-only detector.
- **No ordered-statistic CFAR.** More robust than all three implemented variants, but
  it needs a rank-order network, which does not fit.

Two honest limitations:

**Extended targets.** The guard region protects targets up to 5 range bins, 75 m at
10 MHz bandwidth. A longer target contaminates its own training cells and is partly
self-masked; in cell-averaging mode a large vessel may not be detected at all, while
smallest-of typically detects its leading and trailing edges. Downstream plot
extraction is expected to cluster these.

**Clutter statistics.** The α table assumes exponentially distributed noise. Real sea
and ground clutter have heavier tails (Weibull, K-distributed), so a rate tuned
against a Gaussian model will not hold in the field.

## Repository layout

```
├── info.yaml                 # Tiny Tapeout metadata, 1x2 tiles
├── docs/
│   ├── info.md               # datasheet page
│   └── spec.md               # design specification
├── src/
│   ├── project.v             # top level: pin map, counter, config latch, output regs
│   ├── cfar_window.v         # shift register and incremental half-sums
│   ├── cfar_combine.v        # mode mux: CA / GO / SO / single-sided
│   └── cfar_threshold.v      # shift-add alpha, 19-bit comparison
├── model/
│   ├── cfar_model.py         # bit-exact golden model
│   ├── stimulus.py           # noise, clutter-edge and two-target generators
│   ├── measure_pfa.py        # Monte Carlo false-alarm measurement
│   └── test_model.py         # model tests, no simulator needed
└── test/
    ├── Makefile              # cocotb + Icarus Verilog
    ├── tb.v
    └── test.py               # T1–T8
```

## Running the tests

```bash
python3.11 -m venv .venv --prompt cfar
source .venv/bin/activate
pip install -r test/requirements.txt numpy

pytest model/                 # golden model, no simulator
make -C test                  # cocotb testbench, needs iverilog
python -m model.measure_pfa   # re-run the false-alarm measurement
```

Toolchain: Python 3.11, cocotb 2.0.1, pytest 8.4.2, Icarus Verilog 12/13.

## Status

Specification, golden model and RTL complete. Hardening passes with timing closed and
all prechecks green. The cocotb test suite is in progress. Shuttle deadline is
21 September 2026; silicon is expected in 2027.

## License

Apache-2.0. Built from the [Tiny Tapeout IHP Verilog
template](https://github.com/TinyTapeout/ttihp-verilog-template).