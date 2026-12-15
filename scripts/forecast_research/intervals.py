"""Distribution scores for symmetric prediction ranges around archived lines."""
import numpy as np

from cfb.win_probability import win_probability
from . import panel, verify

LEVELS = (50, 80, 90, 95)
ALPHA = np.array([.5, .2, .1, .05])


def quantiles(sport):
    """Positive central half-widths at unit SD for the variance-matched t(14)."""
    sd = panel.SD[sport]
    result = []
    for target in 1 - ALPHA/2:
        lo, hi = 0., 5.
        for _ in range(55):
            mid = (lo + hi) / 2
            if win_probability(mid * sd, sport=panel.SPORT[sport]) < target:
                lo = mid
            else:
                hi = mid
        result.append((lo + hi) / 2)
    q = np.asarray(result)
    if not np.allclose(verify.integrate_t(q * sd, sd), 1 - ALPHA/2, atol=4e-15, rtol=0):
        raise ValueError("t(14) interval mismatch")
    return q


def wis(residual, half):
    """Weighted interval score. Each interval contributes alpha*h plus excess error."""
    if (residual.ndim != 1 or half.shape != (len(residual), len(LEVELS)) or not len(residual)
            or not np.isfinite(residual).all() or not np.isfinite(half).all()
            or (half <= 0).any() or (np.diff(half, axis=1) <= 0).any()):
        raise ValueError("Expected finite aligned and nested intervals")
    error = abs(residual)
    excess = np.maximum(error[:, None] - half, 0)
    return (.5 * error + (ALPHA * half + excess).sum(axis=1)) / (len(LEVELS) + .5)


def advances(fixed, nested, coverage, baseline):
    return bool(fixed["mean"] <= -.010 and fixed["simultaneous"][1] < 0
                and nested["simultaneous"][1] < 0 and 3*fixed["wins"] >= 2*fixed["years"]
                and all(abs(coverage[k] - k/100) <= abs(baseline[k] - k/100) for k in (80, 90)))
