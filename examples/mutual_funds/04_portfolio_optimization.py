"""mutual_funds/04_portfolio_optimization: Mean-variance optimization on fund NAVs.

Loads NAV history for several schemes, aligns the series, estimates annualized
expected returns and covariance, then maximises w·mu - (lambda/2)·w'·cov·w with
per-fund weight bounds via SLSQP. Teaches constraint-aware allocation from NAV
data. No `Strategy` subclass — runs are offline and deterministic on recorded NAV
fixtures.

Run::

    python examples/mutual_funds/04_portfolio_optimization.py \\
        --schemes 120503,120504,120505 --start 2022-01-01

Pitfalls::

    - Estimation error and overfitting: expected return is the mean daily NAV return over the one
      window times 252, and mean-variance piles into whatever had the highest past mean. Weights
      change a lot with the start date, hit the bounds, and everything reported (return, volatility,
      sharpe) is in-sample. Sharpe here is return over volatility with a zero risk-free rate. Test
      on a later period.
    - Alignment: series are put on the union of dates and forward-filled, so a day with no new NAV
      counts as a 0 percent return, which lowers volatility and flatters diversification. A scheme
      that stopped publishing (merger, closure) is flat-filled, and all series are cut to the
      shortest history.
    - Infeasible bounds: if min_weight times the scheme count exceeds 1, or max_weight times it is
      below 1, SLSQP fails and the output falls back to equal weights. Those weights break the
      bounds and the portfolio stats are still printed, so check optimization_success.
    - Dependencies and inputs: needs numpy and scipy (declared in the mutual-funds extra), imported
      lazily inside `run()` so `--help` and a plain import of this module still work without them.
      The scheme codes are yours: choose Direct or Regular consistently and do not pick them after
      seeing their returns. Exit loads, taxes and switching costs are ignored.
"""

from __future__ import annotations

import datetime as dt
import sys
from decimal import Decimal
from typing import Any

from tantra.display import SYMBOL, Column, render

from tantra_examples.amfi import AmfiNavLoader
from tantra_examples.cli import add_out_arg, emit_json, make_parser
from tantra_examples.output import OutputFormat, add_output_args, resolve_output

__all__ = ["main", "run"]


def _align_navs(
    nav_dict: dict[str, list], start: dt.date, end: dt.date
) -> dict[str, list[Decimal]]:
    """Align all NAV series to common dates, forward-fill missing."""
    all_dates: set[dt.date] = set()
    for points in nav_dict.values():
        all_dates.update(p.date for p in points)
    common = sorted(d for d in all_dates if start <= d <= end)

    aligned: dict[str, list[Decimal]] = {}
    for scheme, points in nav_dict.items():
        nav_by_date = {p.date: p.nav for p in points}
        series: list[Decimal] = []
        last_nav: Decimal | None = None
        for d in common:
            if d in nav_by_date:
                last_nav = nav_by_date[d]
            if last_nav is not None:
                series.append(last_nav)
        aligned[scheme] = series
    return aligned


def _returns(series: list[Decimal]) -> list[Decimal]:
    return [(series[i] / series[i - 1]) - Decimal(1) for i in range(1, len(series))]


def run(
    schemes: list[str] | None = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    max_weight: float = 0.5,
    min_weight: float = 0.05,
    risk_aversion: float = 1.0,
) -> dict[str, Any]:
    import numpy as np
    from scipy.optimize import minimize  # pyright: ignore[reportMissingImports]

    schemes = schemes or ["120503", "120504", "120505"]
    start = start or dt.date(2022, 1, 1)
    end = end or dt.date(2024, 12, 31)

    loader = AmfiNavLoader()
    nav_dict = {}
    for s in schemes:
        points = loader.load(s, start=start, end=end)
        nav_dict[s] = points

    aligned = _align_navs(nav_dict, start, end)
    if len(aligned) < 2:
        raise ValueError("Need at least 2 schemes with overlapping data")

    # Compute returns
    returns_dict = {s: _returns(series) for s, series in aligned.items()}
    min_len = min(len(v) for v in returns_dict.values())
    for s in returns_dict:
        returns_dict[s] = returns_dict[s][-min_len:]

    n = len(schemes)
    # The store returns exact Decimals; numpy needs float64 arrays, so the daily
    # returns are converted here at the statistical boundary (the allocation
    # weights and portfolio stats that come out are dimensionless).
    returns_matrix = np.array([[float(v) for v in returns_dict[s]] for s in schemes])  # n x T

    # Expected returns and covariance
    mu = np.mean(returns_matrix, axis=1) * 252  # annualize
    cov = np.cov(returns_matrix) * 252

    # Mean-variance optimization: maximize w^T mu - (risk_aversion/2) w^T cov w
    # subject to sum(w) = 1, min_weight <= w_i <= max_weight

    def objective(w: Any) -> Any:
        return -(w @ mu) + (risk_aversion / 2) * (w @ cov @ w)

    constraints = [{"type": "eq", "fun": lambda w: np.sum(w) - 1.0}]
    bounds = [(min_weight, max_weight) for _ in range(n)]

    x0 = np.ones(n) / n
    result = minimize(objective, x0, bounds=bounds, constraints=constraints, method="SLSQP")

    weights = result.x if result.success else x0
    port_return = weights @ mu
    port_vol = np.sqrt(weights @ cov @ weights)
    port_sharpe = port_return / port_vol if port_vol > 0 else 0.0

    allocation = {s: float(w) for s, w in zip(schemes, weights, strict=True)}

    return {
        "config": {
            "schemes": schemes,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "max_weight": max_weight,
            "min_weight": min_weight,
            "risk_aversion": risk_aversion,
        },
        "expected_annual_returns": {s: float(m) for s, m in zip(schemes, mu, strict=True)},
        "covariance": cov.tolist(),
        "optimal_weights": allocation,
        "portfolio": {
            "expected_return_annual": float(port_return),
            "volatility_annual": float(port_vol),
            "sharpe": float(port_sharpe),
        },
        "optimization_success": bool(result.success),
    }


def main(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument(
        "--schemes", type=lambda s: s.split(","), default=["120503", "120504", "120505"]
    )
    parser.add_argument("--start", type=lambda s: dt.date.fromisoformat(s), default=None)
    parser.add_argument("--end", type=lambda s: dt.date.fromisoformat(s), default=None)
    parser.add_argument("--max-weight", type=float, default=0.5)
    parser.add_argument("--min-weight", type=float, default=0.05)
    parser.add_argument("--risk-aversion", type=float, default=1.0)
    add_out_arg(parser)
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    result = run(
        schemes=args.schemes,
        start=args.start,
        end=args.end,
        max_weight=args.max_weight,
        min_weight=args.min_weight,
        risk_aversion=args.risk_aversion,
    )

    if opts.fmt is OutputFormat.JSON or args.out:
        emit_json(result, args.out)
    else:
        rows = [
            {
                "scheme": s,
                "weight_pct": w * 100.0,
                "expected_return_pct": result["expected_annual_returns"][s] * 100.0,
            }
            for s, w in result["optimal_weights"].items()
        ]
        cols = [
            Column("scheme", "Scheme", style=SYMBOL),
            Column(
                "weight_pct",
                "Weight %",
                align="right",
                style="bold green",
                fmt=lambda v: f"{v:.2f}%",
            ),
            Column(
                "expected_return_pct",
                "Exp Return %",
                align="right",
                style="cyan",
                fmt=lambda v: f"{v:+.2f}%",
            ),
        ]
        p = result["portfolio"]
        render(
            rows,
            cols,
            opts.fmt,
            title=(
                f"Portfolio Optimization (Ret={p['expected_return_annual'] * 100:.2f}%, "
                f"Vol={p['volatility_annual'] * 100:.2f}%, Sharpe={p['sharpe']:.2f})"
            ),
            width=opts.width,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
