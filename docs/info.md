<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

A constant false alarm rate (CFAR) detector for pulse radar. One unsigned 8-bit sample enters per clock, one per range cell. The input is **square-law power**, not linear amplitude: the α table descends from `P(x > T) = exp(−T/μ)`, the exponential density. Anyone driving this block from a linear-amplitude detector gets Rayleigh-distributed input and must recompute the table — the same α buys a completely different P_fa, and the error is silent in the reassuring direction (far too few alarms, which looks like the detector beating spec).

A 21-stage shift register forms the sliding window:

| Stages | Role |
|---|---|
| `r[0]`–`r[7]` | training cells, leading half |
| `r[8]`–`r[9]` | guard cells |
| `r[10]` | cell under test |
| `r[11]`–`r[12]` | guard cells |
| `r[13]`–`r[20]` | training cells, lagging half |

Guard cells are excluded from the estimate because a real target smears across two or three range bins; without them a target would inflate its own threshold and mask itself.

Three ideas keep it inside two tiles:

**Incremental half-sums.** Each half-sum is a register updated by adding the entering cell and subtracting the leaving one, rather than re-summing eight cells every clock. Cost is constant in window size.

**One normalised sum.** Greatest-of, smallest-of and both single-sided modes *double* the selected half-sum, so `V` is always a nominal 16-cell sum in every mode. Cell-averaging adds both halves and needs no doubling. One α table, one comparator and one datapath width serve all five modes. The doubling is a wire shift.

**No multiplier, no divider.** With `K = 2α`, the comparison `CUT > α·V/16` becomes `detect ⟺ (CUT << 5) > K·V`. The `<< 5` absorbs both the ÷16 of the mean and the ×2 relating K to α. `K·V` is a hardwired shift-add of at most four terms, selected by three pins. Nothing is truncated and there is no division anywhere. Latency is a fixed 12 clock cycles.

**Single-sided α selection.** The host must select the N=8 column of the α table when running a single-sided mode. There is no hardware signal carrying how many cells the sum came from; this is deliberate. Using the N=16 column on a single-sided estimate gives roughly 26× the intended false-alarm rate. Matched pair for ~1e-6: `alpha_sel=010` (two-sided) and `alpha_sel=101` (single-sided).

| `alpha_sel` | K | α | P_fa (N=16) | P_fa (N=8) |
|---|---|---|---|---|
| `000` | 25 | 12.5 | 9.7e-05 | 5.4e-04 |
| `001` | 34 | 17.0 | 9.3e-06 | 1.1e-04 |
| `010` | 44 | 22.0 | 9.8e-07 | 2.6e-05 |
| `011` | 56 | 28.0 | 9.3e-08 | 5.9e-06 |
| `100` | 70 | 35.0 | 8.8e-09 | 1.4e-06 |
| `101` | 74 | 37.0 | 4.8e-09 | 1.0e-06 |
| `110` | 96 | 48.0 | 2.3e-10 | 1.7e-07 |
| `111` | 120 | 60.0 | 1.5e-11 | 3.7e-08 |

The N=8 column is guidance for choosing a code in single-sided modes, not a second hardware table. This table is the block's user interface.

## How to test

Hold `rst_n` low, then release it. Assert `sop` high for one cycle concurrent with the first sample of a range profile, with `mode` and `alpha_sel` valid on the same cycle — `sop` must be asserted at least once after reset before any output is meaningful. The config latch resets to `mode=000` (CA), `alpha_sel=000`; that is what runs if `sop` is never strobed. Feed one 8-bit magnitude sample per clock on `ui_in`; every clock is treated as a sample and there is no data-valid input. The `valid` output rises 22 cycles after a cold `sop` and detections are meaningful from then on.

On a second `sop` after a warmed-up profile, `valid` stays high at cycles 0 and 1 (the output register still holds decisions computed from a complete previous-profile window — both are legitimately valid), goes low from cycle 2 through 21, and high again from cycle 22.

The host must supply 10 cells of margin either side of the region of interest, so for 512 cells of interest clock in 532 samples. Note `valid` protects the leading edge only and cannot detect the end of a profile.

## Verification

The false-alarm rate was measured at `alpha_sel = 000`, mode CA, on 10⁷ samples of exponential noise with mean 12: 1.55 × 10⁻⁴, 95% confidence interval [1.47, 1.63] × 10⁻⁴. This sits above the ideal 9.7 × 10⁻⁵ in the α table by a factor that 8-bit quantisation predicts.

The remaining seven α codes are not measurable on this device at any noise level. The threshold must be a number an 8-bit cell under test can exceed, which caps the usable noise mean at 255/α; at `alpha_sel = 111` the noise occupies about five distinct integer values and quantisation shifts the rate by three orders of magnitude. Those codes are instead verified bit-exact against a Python reference model, with the low rates measured in the model alone. This split is a limitation of 8-bit magnitudes, not of the implementation.

## Scope

Deliberately out of scope: 1D range-only (no 2D range-Doppler — the window would need multiple range lines buffered), no ordered-statistic CFAR (needs a rank-order network, does not fit the tile budget), no analog front end, and no magnitude computation (I/Q → magnitude is upstream).

The α table assumes exponentially distributed noise. Real sea and ground clutter have heavier tails (Weibull, K-distributed), so a rate tuned against this model will not hold in the field.

## External hardware

None. Magnitude samples are provided digitally from off-chip; there is no on-chip RF or ADC.
