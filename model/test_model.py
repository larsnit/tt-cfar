import numpy as np

from model.cfar_model import (
    ALPHA_TABLE,
    K_TABLE,
    MODE_CA,
    MODE_GO,
    MODE_SO,
    MODE_SIDE_A,
    MODE_SIDE_B,
    CfarModel,
)


def test_k_table_is_twice_alpha():
    assert len(K_TABLE) == 8
    assert all(k == 2 * a for k, a in zip(K_TABLE, ALPHA_TABLE))


def _step(m, sample, *, rst_n=1, sop=0, mode=MODE_CA, alpha_sel=0):
    return m.step(sample, rst_n, sop, mode, alpha_sel)


def _warmup(m, sample=100, n=30):
    """Fill the window and saturate the warm-up counter."""
    for i in range(n):
        _step(m, sample, sop=(i == 0))


def test_valid_stays_low_without_sop():
    """After reset, no sop → valid never asserts (armed stays clear)."""
    m = CfarModel()
    for i in range(40):
        out = _step(m, 100, sop=0)
        assert out["valid"] == 0, f"valid rose at cycle {i} without sop"


def test_valid_trace_after_sop():
    """
    Warm-up / valid after sop. Ignores det — combining with the latency test
    looks self-contradictory (valid is low for most of a walking-impulse trace).
    """
    m = CfarModel()
    _warmup(m)

    valid = []
    for i in range(30):
        out = _step(m, 100, sop=(i == 0))
        valid.append(out["valid"])

    assert valid[0] == 1
    assert valid[1] == 1
    assert valid[2:22] == [0] * 20  # cycles 2..21 inclusive
    assert all(v == 1 for v in valid[22:])


def test_latency_impulse_at_k_plus_12():
    """
    Latency = 12. Ignores valid entirely — in this scenario valid is 0 through
    the interesting region, so gating on it would never fire.
    """
    m = CfarModel()
    k = 5
    dets = []
    for i in range(k + 20):
        sample = 255 if i == k else 0
        out = _step(m, sample, sop=(i == 0))
        dets.append(out["det"])

    assert dets[k + 12] == 1, f"expected det at cycle {k + 12}"
    assert dets[k + 11] == 0, f"no det at cycle {k + 11}"
    assert dets[k + 13] == 0, f"no det at cycle {k + 13}"


def test_constant_stream_v_is_1600_ca_go_so():
    """Homogeneous noise: CA / GO / SO all report V = 1600 (GO/SO must double)."""
    for mode in (MODE_CA, MODE_GO, MODE_SO):
        m = CfarModel()
        outs = []
        for i in range(40):
            outs.append(_step(m, 100, sop=(i == 0), mode=mode))

        assert outs[22]["valid"] == 1
        assert outs[22]["V_full"] == 1600, f"mode={mode}"
        assert outs[22]["half_sel"] == 0  # tie → A
        assert all(o["V_full"] == 1600 for o in outs[22:])


def test_saturation_all_ff():
    """All 0xFF → V = 4080; K·V at K=120 stays under 2^19."""
    m = CfarModel()
    outs = []
    for i in range(40):
        outs.append(_step(m, 0xFF, sop=(i == 0)))

    assert outs[22]["V_full"] == 4080  # 16 * 255
    assert K_TABLE[7] * outs[22]["V_full"] < (1 << 19)  # K=120


def test_t7_equality_boundary():
    """
    16 training cells = 2 → V = 32; K = 25 → K·V = 800.
    CUT=25 → (25<<5) == 800 → no detect; CUT=26 → detect.
    Guards = 255 (excluded from V).
    """
    def det_for_cut(cut):
        m = CfarModel()
        # Oldest → newest: B(8)×2, guard×2, CUT, guard×2, A(8)×2
        stream = [2] * 8 + [255] * 2 + [cut] + [255] * 2 + [2] * 8
        outs = []
        for i, s in enumerate(stream):
            outs.append(_step(m, s, sop=(i == 0)))
        outs.append(_step(m, 0))  # cycle 21: combo on full window
        outs.append(_step(m, 0))  # cycle 22: det visible on pins
        assert outs[-1]["V_full"] == 32
        return outs[-1]["det"]

    assert det_for_cut(25) == 0
    assert det_for_cut(26) == 1


def _observe_asymmetric(mode):
    """
    A-side = 10 each (S_A=80), B-side = 1 each (S_B=8), guards/CUT = 0.
    Returns the pin dict for the cycle where that window is under test.
    """
    m = CfarModel()
    # Oldest → newest: B×1, guard×2, CUT, guard×2, A×10
    stream = [1] * 8 + [0] * 2 + [0] + [0] * 2 + [10] * 8
    outs = []
    for i, s in enumerate(stream):
        outs.append(_step(m, s, sop=(i == 0), mode=mode))
    outs.append(_step(m, 0, mode=mode))  # combo on full window
    outs.append(_step(m, 0, mode=mode))  # pins show that result
    return outs[-1]


def test_asymmetric_window_modes():
    """GO picks larger half, SO smaller; SIDE_* force one side; reserved → CA."""
    # S_A=80, S_B=8
    go = _observe_asymmetric(MODE_GO)
    assert go["V_full"] == 160  # 2 * max(80, 8)
    assert go["half_sel"] == 0  # A larger

    so = _observe_asymmetric(MODE_SO)
    assert so["V_full"] == 16  # 2 * min(80, 8)
    assert so["half_sel"] == 1  # B smaller

    side_a = _observe_asymmetric(MODE_SIDE_A)
    assert side_a["V_full"] == 160  # 2 * 80
    assert side_a["half_sel"] == 0

    side_b = _observe_asymmetric(MODE_SIDE_B)
    assert side_b["V_full"] == 16  # 2 * 8
    assert side_b["half_sel"] == 1

    reserved = _observe_asymmetric(5)
    assert reserved["V_full"] == 88  # CA: 80 + 8
    assert reserved["half_sel"] == 0


def _det_at_cut(cut, alpha_sel):
    """
    CA window: 16 training cells = 2 → V = 32.
    detect ⟺ (CUT << 5) > K·V ⟺ CUT > K  (since V = 32).
    """
    m = CfarModel()
    stream = [2] * 8 + [255] * 2 + [cut] + [255] * 2 + [2] * 8
    outs = []
    for i, s in enumerate(stream):
        outs.append(_step(m, s, sop=(i == 0), alpha_sel=alpha_sel))
    outs.append(_step(m, 0, alpha_sel=alpha_sel))  # combo on full window
    outs.append(_step(m, 0, alpha_sel=alpha_sel))  # pins
    assert outs[-1]["V_full"] == 32
    return outs[-1]["det"]


def test_alpha_sel_threshold_monotonic():
    """Higher alpha_sel → higher K → detection requires a strictly larger CUT."""
    min_detecting_cuts = []
    for sel, k in enumerate(K_TABLE):
        assert _det_at_cut(k, sel) == 0  # equality is not a detection
        assert _det_at_cut(k + 1, sel) == 1
        min_detecting_cuts.append(k + 1)

    assert min_detecting_cuts == sorted(min_detecting_cuts)
    assert min_detecting_cuts == sorted(set(min_detecting_cuts))  # strictly ↑


def test_alpha_sel_latch_registered_on_sop():
    """
    On the sop cycle, combo still uses the *old* latched alpha_sel.
    CUT=26, V=32: detects at K=25, not at K=120.
    If live alpha_sel were used on the sop cycle, det would wrongly go to 0.
    """
    assert _det_at_cut(26, alpha_sel=0) == 1
    assert _det_at_cut(26, alpha_sel=7) == 0

    m = CfarModel()
    stream = [2] * 8 + [255] * 2 + [26] + [255] * 2 + [2] * 8
    outs = []
    for i, s in enumerate(stream):
        outs.append(_step(m, s, sop=(i == 0), alpha_sel=0))

    # Cycle 21: window under test; sop loads alpha_sel=7 at *end* of cycle.
    # Combo must still use latched 0 → det=1.
    outs.append(_step(m, 0, sop=1, alpha_sel=7))
    # Cycle 22: pins show that combo result
    outs.append(_step(m, 0, alpha_sel=7))

    assert outs[-1]["V_full"] == 32
    assert outs[-1]["det"] == 1


def test_exponential_noise_flooring_bias():
    """At μ=12, floor bias → sample mean near 11.5, not 12."""
    from model.stimulus import exponential_noise

    samples = exponential_noise(100_000, mu=12.0, rng=np.random.default_rng(0))
    assert samples.dtype == np.uint8
    assert samples.max() <= 255
    assert abs(samples.mean() - 11.5) < 0.05


def test_clutter_edge_step():
    """Left/right segments have the right length and distinct means."""
    from model.stimulus import clutter_edge

    n_low, n_high = 5_000, 5_000
    stream = clutter_edge(
        n_low, n_high, mu_low=8.0, mu_high=40.0, rng=np.random.default_rng(1)
    )
    assert stream.dtype == np.uint8
    assert len(stream) == n_low + n_high
    assert stream[:n_low].mean() < stream[n_low:].mean()
    assert abs(stream[:n_low].mean() - 7.5) < 0.3
    assert abs(stream[n_low:].mean() - 39.5) < 0.5


def test_two_targets_gap_and_amplitudes():
    """two_targets places strong/weak cells gap apart without uint8 wrap."""
    from model.stimulus import two_targets

    n, pos1, gap = 64, 20, 3
    stream = two_targets(
        n, mu=12.0, pos1=pos1, amplitude1=200, amplitude2=100,
        gap=gap, rng=np.random.default_rng(2),
    )
    assert stream.dtype == np.uint8
    assert len(stream) == n
    assert stream[pos1] >= 200
    assert stream[pos1 + gap] >= 100
    assert stream[pos1] <= 255

    assert stream[pos1 + gap] <= 255


def test_async_reset_clears_pins_same_cycle():
    """
    RTL uses async reset: pins go to zero on the rst_n=0 cycle itself,
    not one cycle later (sync-reset / snapshot behaviour).
    """
    m = CfarModel()
    # Fill with constant 100 until output register holds nonzero v_dbg
    outs = []
    for i in range(40):
        outs.append(_step(m, 100, sop=(i == 0)))
    assert outs[-1]["valid"] == 1
    assert outs[-1]["v_dbg"] != 0  # (1600 >> 7) & 0x1F == 12
    assert outs[-1]["V_full"] == 1600

    # Assert reset for one cycle — pins must be zero *this* return
    cleared = _step(m, 100, rst_n=0)
    assert cleared["det"] == 0
    assert cleared["valid"] == 0
    assert cleared["half_sel"] == 0
    assert cleared["v_dbg"] == 0
    assert cleared["V_full"] == 0

    # Following cycle (rst released) still shows zeros from cleared regs
    after = _step(m, 0, rst_n=1)
    assert after["det"] == 0
    assert after["valid"] == 0
    assert after["v_dbg"] == 0


def test_empirical_pfa_alpha000_mu12():
    """
    1.7 gate: measured P_fa near 1.5e-4 (quantised), not the table 9.7e-5.
    ~1e7 samples; rate must sit in the quantised neighbourhood.
    """
    from model.measure_pfa import EXPECTED_PFA_NEIGHBOURHOOD, measure_pfa

    result = measure_pfa(n_samples=10_000_000, seed=0)
    rate = result["rate"]
    lo, hi = result["ci95_low"], result["ci95_high"]

    # Decade check vs unquantised table value 9.7e-5
    assert rate > 1.2e-4, f"rate {rate:.3e} too close to table 9.7e-5"
    assert rate < 2.0e-4, f"rate {rate:.3e} far above quantised expectation"
    assert abs(rate - EXPECTED_PFA_NEIGHBOURHOOD) < 0.4e-4

    print(
        f"\nP_fa measurement: {rate:.6e} "
        f"95% CI [{lo:.6e}, {hi:.6e}] "
        f"(alarms={result['alarms']}, valid={result['n_valid']})"
    )

