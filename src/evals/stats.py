"""Exact binomial (Clopper-Pearson) bounds, one-sided 95% by default (PRD Appendix B). Stdlib only."""
from __future__ import annotations

import math


def _binom_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k) for X ~ Binomial(n, p), summed in log space for stability."""
    if p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 1.0 if k >= n else 0.0
    lp, lq = math.log(p), math.log1p(-p)
    total = 0.0
    for i in range(0, k + 1):
        total += math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq)
    return min(1.0, total)


def _bisect(f, lo: float = 0.0, hi: float = 1.0, iters: int = 80) -> float:
    for _ in range(iters):
        mid = (lo + hi) / 2
        if f(mid):
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def upper(k: int, n: int, conf: float = 0.95) -> float:
    """One-sided upper bound on a failure rate after k failures in n trials."""
    if n <= 0:
        return 1.0
    if k >= n:
        return 1.0
    alpha = 1.0 - conf
    return _bisect(lambda p: _binom_cdf(k, n, p) <= alpha)


def lower(k: int, n: int, conf: float = 0.95) -> float:
    """One-sided lower bound on a success rate after k successes in n trials."""
    if n <= 0 or k <= 0:
        return 0.0
    return 1.0 - upper(n - k, n, conf)


def rate(k: int, n: int, *, kind: str) -> dict:
    """{k, n, point, bound, bound_kind}: kind 'failure' reports an upper bound, 'success' a lower bound."""
    point = (k / n) if n else None
    if kind == "failure":
        return {"k": k, "n": n, "point": point, "bound": upper(k, n), "bound_kind": "upper_95_one_sided"}
    return {"k": k, "n": n, "point": point, "bound": lower(k, n), "bound_kind": "lower_95_one_sided"}
