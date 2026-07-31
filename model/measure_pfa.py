"""
Phase 1.7 — empirical P_fa of the golden model.

Run:
    python -m model.measure_pfa

Records the quantised rate at alpha_sel=000, μ=12, CA. That measured value
(not the α-table 9.7e-5) is T3's pass centre in Phase 3.
"""

from __future__ import annotations

import math

import numpy as np

from model.cfar_model import MODE_CA, CfarModel
from model.stimulus import exponential_noise

# Neighbourhood expected from quantisation analysis (~1.6× the table 9.7e-5)
EXPECTED_PFA_NEIGHBOURHOOD = 1.5e-4

# Frozen Phase 1.7 result (seed=0, 1e7 samples) — T3 pass centre
MEASURED_PFA = 1.548003e-4
MEASURED_PFA_CI95 = (1.470888e-4, 1.625119e-4)


def measure_pfa(
    n_samples: int = 10_000_000,
    mu: float = 12.0,
    alpha_sel: int = 0,
    mode: int = MODE_CA,
    seed: int = 0,
) -> dict:
    """
    Stream exponential noise through the model; count det among valid cells.

    Returns rate, alarm count, valid count, and a normal-approx 95% CI
    (Poisson: ±1.96·√k / n_valid).
    """
    rng = np.random.default_rng(seed)
    samples = exponential_noise(n_samples, mu=mu, rng=rng)
    m = CfarModel(check_invariant=False)

    alarms = 0
    n_valid = 0
    for i, s in enumerate(samples):
        out = m.step(int(s), 1, 1 if i == 0 else 0, mode, alpha_sel)
        if out["valid"]:
            n_valid += 1
            alarms += out["det"]

    rate = alarms / n_valid if n_valid else float("nan")
    # Poisson counting uncertainty on the alarm count
    half = 1.96 * math.sqrt(alarms) / n_valid if n_valid and alarms else float("nan")
    return {
        "n_samples": n_samples,
        "n_valid": n_valid,
        "alarms": alarms,
        "rate": rate,
        "ci95_low": rate - half,
        "ci95_high": rate + half,
        "mu": mu,
        "alpha_sel": alpha_sel,
        "mode": mode,
        "seed": seed,
    }


def main():
    result = measure_pfa()
    print("Golden-model empirical P_fa (CA, alpha_sel=000, μ=12)")
    print(f"  samples:     {result['n_samples']}")
    print(f"  valid cells: {result['n_valid']}")
    print(f"  alarms:      {result['alarms']}")
    print(f"  rate:        {result['rate']:.6e}")
    print(f"  95% CI:      [{result['ci95_low']:.6e}, {result['ci95_high']:.6e}]")
    print(f"  table ideal: 9.7e-05  (unquantised)")
    print(f"  expected ~:  {EXPECTED_PFA_NEIGHBOURHOOD:.1e} (quantised)")
    return result


if __name__ == "__main__":
    main()
                                                