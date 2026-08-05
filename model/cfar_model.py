# Constants — names match the RTL / spec (S_A, CUT, mode, alpha_sel, …).

WINDOW_LEN = 21
CUT_IDX = 10
TRAIN_A = slice(0, 8)
TRAIN_B = slice(13, 21)
MODE_CA = 0
MODE_GO = 1
MODE_SO = 2
MODE_SIDE_A = 3
MODE_SIDE_B = 4

K_TABLE = (25, 34, 44, 56, 70, 74, 96, 120)
ALPHA_TABLE = (12.5, 17.0, 22.0, 28.0, 35.0, 37.0, 48.0, 60.0)

# Contract: K = 2α for every code (<<5 absorbs ×2 and ÷16 in the threshold).
assert len(K_TABLE) == len(ALPHA_TABLE)
assert all(k == 2 * a for k, a in zip(K_TABLE, ALPHA_TABLE))


class CfarModel:
    def __init__(self, check_invariant: bool = True):
        # Off for long Monte Carlos (T3 / measure_pfa) — the asserts dominate runtime.
        self.check_invariant = check_invariant
        self.reset()

    def reset(self):
        self.r = [0] * WINDOW_LEN
        self.S_A = 0
        self.S_B = 0
        self.count = 0
        self.armed = False
        self.mode_latched = MODE_CA
        self.alpha_sel_latched = 0
        self.out = {
            "det": 0,
            "valid": 0,
            "half_sel": 0,
            "v_dbg": 0,
            "V_full": 0,
        }

    def step(self, sample, rst_n, sop, mode, alpha_sel):
        assert 0 <= sample <= 255
        assert 0 <= mode <= 7
        assert 0 <= alpha_sel <= 7
        assert sop in (0, 1)
        assert rst_n in (0, 1)

        # Numbered stages ARE the latency/register contract: combo from current
        # state then shift; returning the snapshot makes latency 12, not 11.

        # 1. Snapshot output registers (pins visible this cycle)
        snapshot = dict(self.out)

        # 2. Async reset — zeros this cycle, beats sop; skip combo + update
        if rst_n == 0:
            self.reset()
            return {
                "det": 0,
                "valid": 0,
                "half_sel": 0,
                "v_dbg": 0,
                "V_full": 0,
            }

        # 3. Combinational: combine → V, threshold → det (pre-update state)
        cut = self.r[CUT_IDX]
        V, half_sel = self._combine()

        det = (cut << 5) > K_TABLE[self.alpha_sel_latched] * V
        valid = self.count == 21
        v_dbg = (V >> 7) & 0x1F

        # 4. Load output registers (visible from the next cycle)
        self.out = {
            "det": int(det),
            "valid": int(valid),
            "half_sel": int(half_sel),
            "v_dbg": v_dbg,
            "V_full": V,
        }

        # 5. Update state: half-sums, shift chain, armed, count, config latch
        leaving_A = self.r[7]
        entering_B = self.r[12]
        leaving_B = self.r[20]

        self.S_A = self.S_A + sample - leaving_A
        self.S_B = self.S_B + entering_B - leaving_B

        # Newest → r[0]; shift toward higher indices (same as cfar_window).
        for i in range(WINDOW_LEN - 1, 0, -1):
            self.r[i] = self.r[i - 1]
        self.r[0] = sample

        if sop:
            self.count = 1  # not 0 — same edge that shifts sample 0 in
            self.armed = True
            self.mode_latched = mode
            self.alpha_sel_latched = alpha_sel
        elif self.armed and self.count != 21:
            self.count += 1
        # else: unarmed (stay 0) or saturate at 21 (must not wrap)

        # 6. Optional invariant check (early warning if taps/order are wrong)
        if self.check_invariant:
            assert self.S_A == sum(self.r[TRAIN_A])
            assert self.S_B == sum(self.r[TRAIN_B])
            assert self.S_A < 2048
            assert self.S_B < 2048
            assert V < 4096
            assert K_TABLE[self.alpha_sel_latched] * V < (1 << 19)

        # 7. Return snapshot — not this cycle's combo
        return snapshot

    def _combine(self):
        """Mode mux → (V, half_sel). half_sel = 1 iff lagging half B is chosen."""
        sa, sb = self.S_A, self.S_B
        match self.mode_latched:
            case 0:  # MODE_CA  (also default for reserved 5–7)
                return sa + sb, 0
            case 1:  # MODE_GO — double selected half; tie → half_sel 0
                return 2 * max(sa, sb), int(sb > sa)
            case 2:  # MODE_SO
                return 2 * min(sa, sb), int(sb < sa)
            case 3:  # MODE_SIDE_A
                return 2 * sa, 0
            case 4:  # MODE_SIDE_B
                return 2 * sb, 1
            case _:
                return sa + sb, 0
