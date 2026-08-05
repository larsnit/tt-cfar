"""
Stimulus generators for CFAR Monte Carlo and constructed scenarios (T3–T5).

Noise is square-law POWER: Exponential(μ), then floor+clip to 8-bit.
Do NOT use Rayleigh amplitudes — that fails silently green (~e⁻¹²², zero alarms).
"""

import numpy as np


def _quantize(x: np.ndarray) -> np.ndarray:
    """Floor continuous power samples and clip to 8-bit unsigned."""
    return np.clip(np.floor(x), 0, 255).astype(np.uint8)


def _rng(rng):
    return np.random.default_rng() if rng is None else rng


def exponential_noise(n, mu=12.0, rng=None) -> np.ndarray:
    """
    Square-law (power) noise: Exponential(scale=mu), then floor, then clip to 255.

    μ=12 is the knee: below, quantisation penalty dominates; above, windows hit
    the 8-bit ceiling (T>255). E[floor(X)] ≈ μ−0.5 → sample mean near 11.5.
    Feeds T3 / measure_pfa and the noise floor under T4/T5 helpers.
    """
    x = _rng(rng).exponential(scale=mu, size=n)
    return _quantize(x)


def clutter_edge(n_low, n_high, mu_low, mu_high, rng=None) -> np.ndarray:
    """
    Step change in noise power: n_low samples at mu_low, then n_high at mu_high.
    Same floor+clip as exponential_noise. Feeds T4 (CA vs GO at the boundary).
    """
    rng = _rng(rng)
    left = exponential_noise(n_low, mu=mu_low, rng=rng)
    right = exponential_noise(n_high, mu=mu_high, rng=rng)
    return np.concatenate([left, right])


def two_targets(n, mu, pos1, amplitude1, amplitude2, gap=3, rng=None) -> np.ndarray:
    """
    Noise floor + target at pos1 with amplitude1,
    second target at pos1 + gap with amplitude2.

    Amplitudes add on top of the noise and clip to 255 (no uint8 wrap).
    Feeds T5-style masking scenarios (CA masks the weaker; SO recovers it).
    """
    pos2 = pos1 + gap
    if not (0 <= pos1 < n and 0 <= pos2 < n):
        raise IndexError(f"targets out of range: pos1={pos1}, pos2={pos2}, n={n}")

    stream = exponential_noise(n, mu=mu, rng=rng).astype(np.int16)
    stream[pos1] = min(255, int(stream[pos1]) + int(amplitude1))
    stream[pos2] = min(255, int(stream[pos2]) + int(amplitude2))
    return stream.astype(np.uint8)
