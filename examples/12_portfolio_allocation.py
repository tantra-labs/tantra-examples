"""12 — Portfolio allocation: mean-variance and risk parity.

Mirrors ``tantra-ledger-allocation``'s Phase 1 engine: an exact-Decimal
Markowitz tangency portfolio and an equal-risk-contribution risk-parity
allocation over a synthetic three-name universe, with an optional per-name
weight bound projected by iterative clip-and-renormalize. Every number is a
``Decimal``; the Rust crate is the canonical engine and this script walks the
same math for learning.

Pitfalls::
    - Garbage-in-garbage-out: the optimizer is only as good as its return and
      covariance estimates. Markowitz magnifies estimation error into extreme
      corner weights — always sanity-check the input moments.
    - Long-only reality: unconstrained mean-variance can produce short
      positions; Indian retail accounts are effectively long-only, so weight
      bounds are not optional in production.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from tantra.display import SYMBOL, Column, render
from tantra.quant import covariance_matrix, mean, returns, solve_linear_system

from tantra_examples import Bar, SampleInstruments, synthetic_bars
from tantra_examples.cli import make_parser
from tantra_examples.output import add_output_args, resolve_output

EPS = Decimal("1e-9")
ANNUALIZATION = Decimal(252)
UNIVERSE = [SampleInstruments.NIFTY50, SampleInstruments.BANKNIFTY, SampleInstruments.RELIANCE]


@dataclass(frozen=True, slots=True)
class AllocationResult:
    """The auditable output of one allocation objective."""

    weights: list[Decimal]
    sums_to_one: bool
    respects_bounds: bool


def _annualized_moments(
    bars_by_instrument: list[list[Bar]],
) -> tuple[list[Decimal], list[list[Decimal]]]:
    """Daily price panels → annualized expected returns and covariance."""
    panels = [returns([bar.close for bar in bars]) for bars in bars_by_instrument]
    mean_daily = [mean(panel) for panel in panels]
    cov_daily = covariance_matrix([list(col) for col in zip(*panels, strict=True)])
    means_annual = [value * ANNUALIZATION for value in mean_daily]
    cov_annual = [[value * ANNUALIZATION for value in row] for row in cov_daily]
    return means_annual, cov_annual


def mean_variance(
    expected_returns: list[Decimal],
    covariance: list[list[Decimal]],
    risk_free_rate: Decimal,
) -> list[Decimal]:
    """Tangency portfolio ``w ∝ Σ⁻¹(μ - r_f)``, normalized to sum to 1."""
    rhs = [mu - risk_free_rate for mu in expected_returns]
    weights = solve_linear_system(covariance, rhs)
    total = sum(weights, Decimal(0))
    if total == 0:
        raise ValueError("singular covariance produced a zero-weight portfolio")
    return [w / total for w in weights]


def risk_parity(covariance: list[list[Decimal]]) -> list[Decimal]:
    """Equal risk contribution via damped fixed-point iteration.

    Mirrors the Rust engine's iteration on ``wᵢ(Σw)ᵢ = const`` with the
    undamped map known to 2-cycle, hence the ``alpha = 0.5`` damping.
    """
    n = len(covariance)
    weights = [Decimal(1) / Decimal(n)] * n
    for _ in range(512):
        sigma_w = [sum(c * w for c, w in zip(row, weights, strict=True)) for row in covariance]
        if any(value <= 0 for value in sigma_w):
            raise ValueError("covariance is not positive-definite")
        recip = [Decimal(1) / value for value in sigma_w]
        beta = sum(recip, Decimal(0))
        target = [value / beta for value in recip]
        next_weights = [w + (t - w) / Decimal(2) for w, t in zip(weights, target, strict=True)]
        if max(abs(t - w) for w, t in zip(weights, target, strict=True)) <= EPS:
            return next_weights
        weights = next_weights
    return weights


def apply_bounds(weights: list[Decimal], bounds: list[tuple[Decimal, Decimal]]) -> list[Decimal]:
    """Iterative clip-and-renormalize into per-name boxes, keeping ``Σw = 1``.

    Mirrors ``tantra-ledger-allocation``'s documented Phase-1 projection:
    clip each weight to its ``[min, max]`` box, then re-scale the weights that
    are still strictly inside their bounds so the portfolio re-sums to 1.
    """
    result = list(weights)
    n = len(result)
    for _ in range(n + 4):
        result = [min(max(w, lo), hi) for w, (lo, hi) in zip(result, bounds, strict=True)]
        if abs(sum(result, Decimal(0)) - Decimal(1)) <= EPS:
            return result
        free_sum = sum(
            w for w, (lo, hi) in zip(result, bounds, strict=True) if w > lo + EPS and w < hi - EPS
        )
        if free_sum <= EPS:
            raise ValueError("cannot re-normalize weights to sum to 1 within bounds")
        pinned = sum(result, Decimal(0)) - free_sum
        factor = (Decimal(1) - pinned) / free_sum
        result = [
            w * factor if w > lo + EPS and w < hi - EPS else w
            for w, (lo, hi) in zip(result, bounds, strict=True)
        ]
    raise ValueError("clip-and-renormalize did not converge")


def _check(
    weights: list[Decimal], bounds: list[tuple[Decimal, Decimal]] | None
) -> AllocationResult:
    sums_to_one = abs(sum(weights, Decimal(0)) - Decimal(1)) <= EPS
    respects = True
    if bounds is not None:
        respects = all(
            lo - EPS <= w <= hi + EPS for w, (lo, hi) in zip(weights, bounds, strict=True)
        )
    return AllocationResult(weights=weights, sums_to_one=sums_to_one, respects_bounds=respects)


def main(days: int = 120, risk_free_rate: str = "0.05") -> dict[str, object]:
    as_of = datetime(2024, 6, 28, tzinfo=UTC)
    bars_by_instrument = [
        synthetic_bars(instrument.value, days=days, seed=index + 1)
        for index, instrument in enumerate(UNIVERSE)
    ]
    expected_returns, covariance = _annualized_moments(bars_by_instrument)

    rfr_d = Decimal(risk_free_rate)
    mv = _check(mean_variance(expected_returns, covariance, rfr_d), None)
    rp = _check(risk_parity(covariance), None)

    # RELIANCE capped at 30% — a plausible single-name concentration limit.
    bounds = [
        (Decimal(0), Decimal(1)),
        (Decimal(0), Decimal(1)),
        (Decimal(0), Decimal("0.30")),
    ]
    rp_bounded = _check(apply_bounds(rp.weights, bounds), bounds)

    return {
        "as_of": as_of.isoformat(),
        "universe_size": len(UNIVERSE),
        "universe": [instrument.value for instrument in UNIVERSE],
        "expected_returns": [str(value) for value in expected_returns],
        "mean_variance_weights": [str(value) for value in mv.weights],
        "risk_parity_weights": [str(value) for value in rp.weights],
        "risk_parity_bounded_weights": [str(value) for value in rp_bounded.weights],
        "mv_sums_to_one": mv.sums_to_one,
        "rp_sums_to_one": rp.sums_to_one,
        "bounded_sums_to_one": rp_bounded.sums_to_one,
        "bounded_respects_cap": rp_bounded.respects_bounds,
        "bounded_weights_differ": rp_bounded.weights != rp.weights,
        "all_decimal": all(
            isinstance(value, Decimal) for value in mv.weights + rp.weights + rp_bounded.weights
        ),
    }


def cli(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument("--days", type=int, default=120, help="Number of synthetic bars")
    parser.add_argument("--risk-free-rate", default="0.05", help="Risk-free rate")
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    res = main(days=args.days, risk_free_rate=args.risk_free_rate)
    univ = res["universe"]
    mv_w = res["mean_variance_weights"]
    rp_w = res["risk_parity_weights"]
    rpb_w = res["risk_parity_bounded_weights"]
    assert (
        isinstance(univ, list)
        and isinstance(mv_w, list)
        and isinstance(rp_w, list)
        and isinstance(rpb_w, list)
    )
    rows = [
        {
            "symbol": sym,
            "mv_pct": float(m) * 100.0,
            "rp_pct": float(r) * 100.0,
            "rp_bounded_pct": float(rb) * 100.0,
        }
        for sym, m, r, rb in zip(univ, mv_w, rp_w, rpb_w, strict=True)
    ]
    render(
        rows,
        [
            Column("symbol", "Symbol", style=SYMBOL),
            Column("mv_pct", "Mean-Var %", align="right", style="cyan", fmt=lambda v: f"{v:.2f}%"),
            Column(
                "rp_pct", "Risk-Parity %", align="right", style="yellow", fmt=lambda v: f"{v:.2f}%"
            ),
            Column(
                "rp_bounded_pct",
                "RP Bounded %",
                align="right",
                style="bold green",
                fmt=lambda v: f"{v:.2f}%",
            ),
        ],
        opts.fmt,
        title="Portfolio Allocation",
        width=opts.width,
    )
    return 0


if __name__ == "__main__":
    sys.exit(cli())
