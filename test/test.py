# SPDX-FileCopyrightText: © 2026 Lars Nitschke
# SPDX-License-Identifier: Apache-2.0
"""
Phase 3 cocotb suite for tt_um_larsnit_cfar.

Test                        | ID | Property                        | Breaks if
----------------------------|----|---------------------------------|------------------
test_t1_reset_and_sop_cold  | T1 | no valid before 21 samples      | armed gate removed
test_t1_sop_overhang_warm   | T1 | valid high at sop cycles 0,1    | counter loads 0
test_t2_random_stream       | T2 | bit-exact vs golden, 8x8 combos | any datapath bug
test_t3_empirical_pfa       | T3 | measured P_fa in CI             | alpha table wrong
test_t4_clutter_edge        | T4 | GO half_sel flips at edge       | GO/SO swapped
test_t5_two_targets         | T5 | SO recovers masked target       | GO/SO swapped
test_t6_saturation          | T6 | no overflow at all-0xFF         | width one bit short
test_t7_equality_boundary   | T7 | equality is not a detection     | > becomes >=
test_t8_single_sided_alpha  | T8 | N=8 column rate for SIDE_A      | doubling missing
test_t9_extended_target     | T9 | CA self-masks; SO catches edges | (supplementary)

Deliberate-mutation checklist (trap #10) — run once, date when done:
  # YYYY-MM-DD — not yet run against each break
"""

import os
import random
import time

import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly

from model.cfar_model import CfarModel, MODE_CA, MODE_GO, MODE_SO, MODE_SIDE_A
from model.measure_pfa import MEASURED_PFA_CI95
from model.stimulus import exponential_noise, clutter_edge


PIN_KEYS = ("det", "valid", "half_sel", "v_dbg")
LATENCY = 12  # fixed pipeline; det for sample i appears on cycle i + LATENCY


# ---------------------------------------------------------------------------
# Pin packing — boilerplate, not the learning goal
# ---------------------------------------------------------------------------

def pack_uio(mode: int = 0, alpha_sel: int = 0, sop: int = 0) -> int:
    """uio_in: mode[2:0], alpha_sel[5:3], sop[6], bit7 = 0."""
    return (sop & 1) << 6 | (alpha_sel & 7) << 3 | (mode & 7)


def unpack_uo(uo_out) -> dict:
    """Pin dict with the same four keys CfarModel.step returns (pins only)."""
    v = int(uo_out)
    return {
        "det": v & 1,
        "valid": (v >> 1) & 1,
        "half_sel": (v >> 2) & 1,
        "v_dbg": (v >> 3) & 0x1F,
    }


def _pin_subset(d: dict) -> dict:
    return {k: int(d[k]) for k in PIN_KEYS}


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------

class CfarTB:
    """
    Per-cycle lockstep with the DUT (no forever coroutines).

    Order (matches implemented cycle())::

        drive inputs for this cycle
        await ReadOnly()            # read after combo settles
        sample DUT pins
        model.step(...)             # return value = pins *during* this cycle
        compare all four pin fields (if scoreboard_enabled)
        await RisingEdge(clk)       # edge captures the inputs just driven

    Scoreboard compares det/valid/half_sel/v_dbg *unconditionally*, including
    while valid=0 — masking on valid would hide exactly the warm-up and
    config-latch bugs T1/T2 exist to find.

    T3: scoreboard_enabled=False skips model.step (the expensive part) and the
    assert; cycle() still returns DUT pins for P_fa counting.

    ``cycle(..., sop=1)`` *is* the sop edge — no one-cycle schedule delay.
    Async reset: ``cycle(..., rst_n=0)`` drops rst before ReadOnly so the
    same-timestep clear is what gets compared.
    """

    def __init__(self, dut):
        self.dut = dut
        self.model = CfarModel()
        self.scoreboard_enabled = True
        self.n = 0

    def _apply(self, sample, rst_n, sop, mode, alpha_sel) -> None:
        self.dut.ui_in.value = int(sample) & 0xFF
        self.dut.uio_in.value = pack_uio(mode, alpha_sel, sop)
        self.dut.rst_n.value = int(rst_n) & 1

    async def cycle(
        self,
        sample: int = 0,
        *,
        rst_n: int = 1,
        sop: int = 0,
        mode: int = 0,
        alpha_sel: int = 0,
    ) -> dict:
        self._apply(sample, rst_n, sop, mode, alpha_sel)
        await ReadOnly()
        dut_pins = unpack_uo(self.dut.uo_out.value)

        if self.scoreboard_enabled:
            expected = _pin_subset(
                self.model.step(sample, rst_n, sop, mode, alpha_sel)
            )
            if dut_pins != expected:
                raise AssertionError(
                    f"cycle {self.n}: dut={dut_pins} model={expected} "
                    f"sample={sample} rst_n={rst_n} sop={sop} "
                    f"mode={mode} alpha={alpha_sel}"
                )

        await RisingEdge(self.dut.clk)
        self.n += 1
        return dut_pins

    async def cycles(self, n: int, sample: int = 0, **kw) -> list:
        """Run ``cycle`` n times; return the list of pin dicts."""
        return [await self.cycle(sample, **kw) for _ in range(n)]

    async def reset(self, hold_cycles: int = 10) -> None:
        """Assert reset for hold_cycles, release, and keep model in sync."""
        self.model.reset()
        self.dut.ena.value = 1
        self.n = 0

        for _ in range(hold_cycles):
            await self.cycle(0, rst_n=0)
        await self.cycle(0, rst_n=1)
        self.n = 0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _start_clock(dut):
    # 10 ns period — cosmetic; Icarus has no RTL timing. Near measured f_max.
    clock = Clock(dut.clk, 10, unit="ns")
    cocotb.start_soon(clock.start())


async def _run_stream(dut, stream, *, mode=0, alpha_sel=0) -> list:
    """Fresh TB + reset, clock the whole stream with sop on sample 0."""
    tb = CfarTB(dut)
    await tb.reset()
    return [
        await tb.cycle(int(s), sop=(i == 0), mode=mode, alpha_sel=alpha_sel)
        for i, s in enumerate(stream)
    ]


async def _det_for_cut(tb, cut: int) -> dict:
    """
    Symmetric window: training cells = 2 → S_A = S_B = 16, V = 32 (CA).
    Guards = 255; CUT = cut. Returns pins on the cycle where that CUT's
    decision appears (cycle 22 after sop).
    """
    await tb.reset()
    stream = [2] * 8 + [255] * 2 + [cut] + [255] * 2 + [2] * 8
    for i, s in enumerate(stream):
        await tb.cycle(s, sop=(i == 0))
    await tb.cycle(0)  # cycle 21: combo on full window
    return await tb.cycle(0)  # cycle 22: det on pins


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@cocotb.test()
async def test_t1_reset_and_sop_cold(dut):
    """
    T1 cold case: armed without sop, warm-up after sop, mid-stream async reset.

    Gate check (manual, not committed): comment out the armed gate in
    project.v, confirm this fails, restore.
    """
    await _start_clock(dut)
    tb = CfarTB(dut)
    await tb.reset()

    # --- Cold start: no sop → armed stays 0 → valid stays 0 ---
    for pins in await tb.cycles(40, sample=100):
        assert pins["valid"] == 0, "valid rose without sop (armed broken?)"

    # --- Warm-up: sop is profile cycle 0; cold → no overhang at 0/1 ---
    pins = await tb.cycle(100, sop=1)
    assert pins["valid"] == 0, "cold: valid must be 0 at cycle 0"

    for cycle in range(1, 30):
        pins = await tb.cycle(100)
        if cycle <= 21:
            assert pins["valid"] == 0, f"valid should be 0 at cycle {cycle}"
        else:
            assert pins["valid"] == 1, f"valid should be 1 at cycle {cycle}"

    # --- Mid-stream async reset: pins clear in the same timestep ---
    # Pipeline is full of nonzero data; scoreboard also checks zeros vs model.
    pins = await tb.cycle(100, rst_n=0)
    assert pins == {"det": 0, "valid": 0, "half_sel": 0, "v_dbg": 0}

    # Release; without sop, armed is clear again
    await tb.cycle(100, rst_n=1)
    for pins in await tb.cycles(10, sample=100):
        assert pins["valid"] == 0


@cocotb.test()
async def test_t1_sop_overhang_warm(dut):
    """
    Warm overhang: after a saturated profile, a second sop leaves valid high
    at cycles 0 and 1 (output regs still hold the previous window's decisions),
    then low 2..21, high from 22.
    """
    await _start_clock(dut)
    tb = CfarTB(dut)
    await tb.reset()

    # First profile — saturate the counter (valid high)
    await tb.cycle(100, sop=1)
    for cycle in range(1, 30):
        pins = await tb.cycle(100)
        if cycle <= 21:
            assert pins["valid"] == 0, f"warmup cycle {cycle}"
        else:
            assert pins["valid"] == 1, f"warmup cycle {cycle}"

    # Second sop — overhang at 0 and 1
    pins = await tb.cycle(100, sop=1)
    assert pins["valid"] == 1, "overhang: valid should be 1 at cycle 0"

    for cycle in range(1, 30):
        pins = await tb.cycle(100)
        if cycle == 1:
            assert pins["valid"] == 1, "overhang: valid should be 1 at cycle 1"
        elif cycle <= 21:
            assert pins["valid"] == 0, f"valid should be 0 at cycle {cycle}"
        else:
            assert pins["valid"] == 1, f"valid should be 1 at cycle {cycle}"


@cocotb.test()
@cocotb.parametrize(
    mode=list(range(8)),
    alpha_sel=list(range(8)),
)
async def test_t2_random_stream(dut, mode, alpha_sel):
    """T2: bit-exact vs golden for all mode×alpha, including reserved 101–111 as CA."""
    await _start_clock(dut)
    tb = CfarTB(dut)
    await tb.reset()

    # Distinct reproducible stream per (mode, alpha_sel) combo
    rng = random.Random(0xCFA0 ^ (mode << 4) ^ alpha_sel)
    N = 10_000

    await tb.cycle(rng.randint(0, 255), sop=1, mode=mode, alpha_sel=alpha_sel)
    for _ in range(N - 1):
        sop = 1 if rng.random() < 0.02 else 0
        await tb.cycle(
            rng.randint(0, 255),
            sop=sop,
            mode=mode,
            alpha_sel=alpha_sel,
        )


@cocotb.test()
async def test_t3_empirical_pfa(dut):
    """
    T3: measured P_fa on exponential noise (CA, alpha_sel=000, μ=12).

    Scoreboard off — comparing 1e5–1e7 cycles bit-exact is pointless for a
    rate check and dominates runtime. Always asserts a band sized for N:
    tight MEASURED_PFA_CI95 at 1e7; decade band at the default 1e5 probe.
    """
    await _start_clock(dut)
    tb = CfarTB(dut)
    await tb.reset()
    tb.scoreboard_enabled = False

    N = int(os.environ.get("CFAR_PFA_N", 100_000))

    rng = np.random.default_rng(0)
    samples = exponential_noise(N, mu=12.0, rng=rng)

    alarms = 0
    n_valid = 0
    t0 = time.perf_counter()

    for i, s in enumerate(samples):
        pins = await tb.cycle(int(s), sop=(1 if i == 0 else 0), mode=0, alpha_sel=0)
        if pins["valid"]:
            n_valid += 1
            alarms += pins["det"]

    elapsed = time.perf_counter() - t0
    assert n_valid > 0, "no valid cycles — warm-up or sop broken"
    rate = alarms / n_valid
    dut._log.info(
        f"N={N} alarms={alarms} valid={n_valid} rate={rate:.6e} "
        f"time={elapsed:.1f}s  → 1e7 ≈ {elapsed * (1e7 / N):.0f}s"
    )

    if N >= 10_000_000:
        lo, hi = MEASURED_PFA_CI95  # tight gate
    else:
        # Decade check: ~15 alarms at 1e5; Poisson 95% ≈ [8.5e-5, 2.5e-4]
        lo, hi = 5e-5, 4e-4
    assert lo <= rate <= hi, (
        f"P_fa={rate:.3e} outside [{lo:.1e}, {hi:.1e}] at N={N}"
    )


@cocotb.test()
async def test_t4_clutter_edge(dut):
    """T4: GO half_sel flips across a clutter step; CA half_sel stays 0."""
    await _start_clock(dut)

    n_low = 200
    samples = clutter_edge(
        n_low=n_low,
        n_high=200,
        mu_low=12.0,
        mu_high=200.0,
        rng=np.random.default_rng(0),
    )

    pins_ca = await _run_stream(dut, samples, mode=MODE_CA)
    pins_go = await _run_stream(dut, samples, mode=MODE_GO)

    # Crossing band around the edge as seen on the pins (sample edge + latency)
    edge = n_low + LATENCY
    band = range(edge, edge + 41)
    hs_ca = [pins_ca[i]["half_sel"] for i in band if pins_ca[i]["valid"]]
    hs_go = [pins_go[i]["half_sel"] for i in band if pins_go[i]["valid"]]

    assert hs_ca and all(h == 0 for h in hs_ca), "CA half_sel must stay 0"
    assert 0 in hs_go and 1 in hs_go, (
        f"GO half_sel must flip across the edge; got {set(hs_go)}"
    )


@cocotb.test()
async def test_t5_two_targets(dut):
    """T5: strong then weak 3 cells apart — CA masks weak; SO recovers both."""
    await _start_clock(dut)

    # Strong at 100, weak at 103. Latency 12 → dets at 112 and 115.
    stream = np.full(300, 5, dtype=np.uint8)
    stream[100] = 205
    stream[103] = 105

    async def det_cycles(mode):
        return [
            i
            for i, pins in enumerate(await _run_stream(dut, stream, mode=mode))
            if pins["valid"] and pins["det"]
        ]

    hits_ca = await det_cycles(MODE_CA)
    hits_so = await det_cycles(MODE_SO)

    assert 112 in hits_ca, f"CA must see strong target; got {hits_ca}"
    assert 115 not in hits_ca, f"CA must mask weak target; got {hits_ca}"
    assert 112 in hits_so, f"SO must see strong target; got {hits_so}"
    assert 115 in hits_so, f"SO must recover weak target; got {hits_so}"


@cocotb.test()
async def test_t6_saturation(dut):
    """T6: all-0xFF stream — v_dbg saturates at 31; no wrap in the 19-bit path."""
    await _start_clock(dut)
    tb = CfarTB(dut)
    await tb.reset()

    await tb.cycle(0xFF, sop=1)
    for cycle in range(1, 30):
        pins = await tb.cycle(0xFF)
        if cycle >= 22:
            assert pins["valid"] == 1
            assert pins["v_dbg"] == 31, f"v_dbg={pins['v_dbg']} at cycle {cycle}"


@cocotb.test()
async def test_t7_equality_boundary(dut):
    """
    T7: strict > — exact equality is not a detection.

    Training = 2 → S_A = S_B = 16, V = 32 (CA). Default K = 25 → K·V = 800.
    cut = 25 gives (CUT << 5) = 800, exact equality → det must be 0;
    cut = 26 → 832 > 800 → det must be 1.
    """
    await _start_clock(dut)
    tb = CfarTB(dut)

    pins = await _det_for_cut(tb, 25)
    assert pins["valid"] == 1, "equality sample must be past warm-up"
    assert pins["det"] == 0, "det should be 0 for cut 25 (exact equality)"

    pins = await _det_for_cut(tb, 26)
    assert pins["valid"] == 1, "above-threshold sample must be past warm-up"
    assert pins["det"] == 1, "det should be 1 for cut 26"


@cocotb.test()
async def test_t8_single_sided_alpha(dut):
    """
    T8: single-sided mode uses only 8 training cells. Host should pick the N=8 α
    column: alpha_sel=101 (K=74) → P_fa ~1e-6, not the N=16 value (~5e-9)
    and not alpha_sel=010 on an N=8 estimator (~5e-5).
    """
    await _start_clock(dut)
    tb = CfarTB(dut)
    await tb.reset()
    tb.scoreboard_enabled = False

    N = 2_000_000  # enough for a handful of alarms at ~1e-6; ~1–2 min in cocotb
    samples = exponential_noise(N, mu=12.0, rng=np.random.default_rng(0))

    alarms = 0
    n_valid = 0
    t0 = time.perf_counter()
    for i, s in enumerate(samples):
        pins = await tb.cycle(
            int(s),
            sop=(1 if i == 0 else 0),
            mode=MODE_SIDE_A,
            alpha_sel=0b101,
        )
        if pins["valid"]:
            n_valid += 1
            alarms += pins["det"]

    elapsed = time.perf_counter() - t0
    assert n_valid > 0, "no valid cycles — warm-up or sop broken"
    rate = alarms / n_valid
    dut._log.info(
        f"T8 SIDE_A alpha=101: alarms={alarms} valid={n_valid} "
        f"rate={rate:.3e} time={elapsed:.1f}s"
    )

    # N=8 column ~1e-6; reject N=16 column (~5e-9) and wrong code 010 (~5e-5)
    assert 3e-7 <= rate <= 1e-5, (
        f"rate {rate:.3e} not in N=8 ballpark for alpha_sel=101 "
        f"(expected ~1e-6, not ~5e-9 or ~5e-5)"
    )


@cocotb.test()
async def test_t9_extended_target(dut):
    """
    T9 (supplementary): one target 20 cells wide — CA self-masks the whole
    block; SO recovers leading and trailing edges.
    Samples [100, 120); latency 12 → edges near cycles 112 and 131.
    """
    await _start_clock(dut)

    stream = np.full(400, 5, dtype=np.uint8)
    stream[100:120] = 200

    async def det_cycles(mode):
        return [
            i
            for i, pins in enumerate(await _run_stream(dut, stream, mode=mode))
            if pins["valid"] and pins["det"]
        ]

    hits_ca = await det_cycles(MODE_CA)
    hits_so = await det_cycles(MODE_SO)

    # Constant background + constant plateau → deterministic; not a noise test.
    assert hits_ca == [], f"CA should self-mask the whole block; got {hits_ca}"

    centre = range(118, 126)
    leading = any(112 <= i <= 114 for i in hits_so)
    trailing = any(129 <= i <= 131 for i in hits_so)
    assert leading, f"SO must catch leading edge; got {hits_so}"
    assert trailing, f"SO must catch trailing edge; got {hits_so}"
    assert not any(i in centre for i in hits_so), (
        f"SO should not fill the self-masked centre; got {hits_so}"
    )
