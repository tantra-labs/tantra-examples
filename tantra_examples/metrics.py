"""Performance metrics: exact ``Decimal`` equity and trade statistics.

``compute_metrics`` / ``fills_equity_curve`` are exact ``Decimal``. The public
``exposure_metrics`` / ``max_drawdown`` / ``sharpe_ratio`` / ``sortino_ratio``
helpers also return ``Decimal`` (Sharpe and drawdown come from the wheel's
``tantra.algo_analytics.metrics``). ``curve_metrics`` and ``_xirr`` below remain a
float session-statistics port (see the zero-float exception banner).
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from tantra.algo_analytics.metrics import curve_sharpe_max_drawdown

from tantra_examples._compat import D

ANNUALIZATION = Decimal(252)

__all__ = [
    "ANNUALIZATION",
    "SESSIONS_PER_YEAR",
    "PerformanceMetrics",
    "Trade",
    "compute_metrics",
    "curve_metrics",
    "exposure_metrics",
    "fills_equity_curve",
    "max_drawdown",
    "sharpe_ratio",
    "sortino_ratio",
]


@dataclass(frozen=True, slots=True)
class Trade:
    """A closed round-trip with exact PnL."""

    instrument: str
    entry_ts: datetime
    exit_ts: datetime
    quantity: Decimal
    entry_price: Decimal
    exit_price: Decimal
    pnl: Decimal


@dataclass(frozen=True, slots=True)
class PerformanceMetrics:
    """Summarized backtest statistics."""

    total_return: Decimal
    annualized_return: Decimal
    sharpe: Decimal
    sortino: Decimal
    calmar: Decimal
    max_drawdown: Decimal
    win_rate: Decimal
    expectancy: Decimal


def compute_metrics(
    equity_curve: list[Decimal],
    trades: list[Trade] | None = None,
) -> PerformanceMetrics:
    """Compute metrics from an equity curve (and optional closed trades)."""
    if len(equity_curve) < 2:
        raise ValueError("equity curve needs at least two points")

    returns = _returns(equity_curve)
    total_return = equity_curve[-1] / equity_curve[0] - D(1)
    years = D(len(equity_curve)) / ANNUALIZATION
    annualized_return = (
        (equity_curve[-1] / equity_curve[0]) ** (D(1) / years) - D(1) if years > 0 else D(0)
    )
    max_drawdown = _max_drawdown(equity_curve)

    mean = sum(returns, D(0)) / D(len(returns))
    std = _stddev(returns)
    sharpe = (mean / std * ANNUALIZATION.sqrt()) if std > 0 else D(0)

    downside = [r for r in returns if r < 0]
    downside_std = _stddev(downside) if downside else D(0)
    sortino = (mean / downside_std * ANNUALIZATION.sqrt()) if downside_std > 0 else D(0)

    calmar = (annualized_return / abs(max_drawdown)) if max_drawdown != 0 else D(0)

    if trades:
        pnls = [trade.pnl for trade in trades]
        wins = [pnl for pnl in pnls if pnl > 0]
        win_rate = D(len(wins)) / D(len(pnls)) if pnls else D(0)
        expectancy = sum(pnls, D(0)) / D(len(pnls)) if pnls else D(0)
    else:
        win_rate = D(0)
        expectancy = D(0)

    return PerformanceMetrics(
        total_return=total_return,
        annualized_return=annualized_return,
        sharpe=sharpe,
        sortino=sortino,
        calmar=calmar,
        max_drawdown=max_drawdown,
        win_rate=win_rate,
        expectancy=expectancy,
    )


def _returns(equity_curve: list[Decimal]) -> list[Decimal]:
    return [equity_curve[i] / equity_curve[i - 1] - D(1) for i in range(1, len(equity_curve))]


def _stddev(values: list[Decimal]) -> Decimal:
    mean = sum(values, D(0)) / D(len(values))
    variance = sum((value - mean) ** 2 for value in values) / D(len(values))
    return variance.sqrt()


def _max_drawdown(equity_curve: list[Decimal]) -> Decimal:
    peak = equity_curve[0]
    max_drawdown = D(0)
    for value in equity_curve[1:]:
        if value > peak:
            peak = value
        drawdown = (value - peak) / peak if peak != 0 else D(0)
        if drawdown < max_drawdown:
            max_drawdown = drawdown
    return max_drawdown


# ============================================================================
# Zero-float exception: session-level statistics below are intentionally floats
# (staged port of the harness statistics module; ledger math above stays Decimal).
# ============================================================================


SESSIONS_PER_YEAR = 252


def _xirr(
    cash_flows: Sequence[tuple[dt.date, float]], tol: float = 1e-6, max_iter: int = 100
) -> float | None:
    """Annualized money-weighted return (XIRR) via Newton-Raphson with a bisection fallback.

    ``cash_flows``: ``(date, amount)`` pairs, outflows negative and the terminal value
    positive. Returns the rate as a percentage, or ``None`` if it can't be solved. A separate
    copy of the same algorithm as :func:`tantra_examples.sip_plan.calculate_xirr`, kept local so
    this lightweight, dependency-free module doesn't import that heavier one.
    """
    if len(cash_flows) < 2:
        return None
    amounts = [a for _, a in cash_flows]
    if not (any(a < 0 for a in amounts) and any(a > 0 for a in amounts)):
        return None

    d0 = cash_flows[0][0]
    fractions = [(d - d0).days / 365.25 for d, _ in cash_flows]

    def xnpv(r: float) -> float:
        return sum(a / ((1.0 + r) ** t) for t, a in zip(fractions, amounts, strict=False))

    def dxnpv(r: float) -> float:
        return sum(
            -t * a / ((1.0 + r) ** (t + 1.0)) for t, a in zip(fractions, amounts, strict=False)
        )

    r = 0.1
    for _ in range(max_iter):
        f = xnpv(r)
        df = dxnpv(r)
        if abs(df) < 1e-12:
            break
        r_next = r - f / df
        if abs(r_next - r) < tol:
            return r_next * 100.0
        r = r_next
        if r <= -0.99:
            r = -0.9

    low, high = -0.99, 5.0
    f_low, f_high = xnpv(low), xnpv(high)
    if f_low * f_high > 0:
        return None
    mid = (low + high) / 2.0
    for _ in range(max_iter):
        mid = (low + high) / 2.0
        f_mid = xnpv(mid)
        if abs(f_mid) < tol or (high - low) / 2.0 < tol:
            return mid * 100.0
        if f_low * f_mid < 0:
            high = mid
            f_high = f_mid
        else:
            low = mid
            f_low = f_mid
    return mid * 100.0


def fills_equity_curve(
    capital: float | int | str | Decimal, fills: Sequence[Any], bars: Sequence[Any]
) -> list[Decimal]:
    """Equity at each bar close: ``capital`` first, then cash plus open position at that close.

    A fill is applied at its own price on the bar whose ``ts`` it carries, before that bar is
    marked, so a position held to the last bar shows its unrealised gain or loss.
    Single-instrument: every fill is taken to be in the instrument ``bars`` prices.

    Exact ``Decimal`` throughout (zero-floats policy): wheel fills carry ``Decimal``
    quantity/price and wheel bars ``Decimal`` closes, so cash, position and the marked
    equity curve are all kept in exact decimal arithmetic.
    """
    pending = sorted(fills, key=lambda f: f.ts)
    cash, position, i = D(str(capital)), D(0), 0
    curve: list[Decimal] = [D(str(capital))]
    for b in bars:
        while i < len(pending) and pending[i].ts <= b.ts:
            f = pending[i]
            sign = D(1) if f.side.value == "buy" else D(-1)
            cash -= sign * f.quantity * f.price
            position += sign * f.quantity
            i += 1
        curve.append(cash + position * b.close)
    return curve


def curve_metrics(
    curve: Sequence[dict[str, Any]],
    capital: float,
    *,
    cash_inflows: Mapping[Any, float] | None = None,
    total_invested: float | None = None,
) -> dict[str, float]:
    """Final value, total return %, CAGR %, max drawdown % (<= 0) and Sharpe.

    When ``cash_inflows`` (e.g. SIP deposits) is provided, session returns use Time-Weighted
    Return (TWR) formulation: ``(V_t - Inflow_t - V_{t-1}) / V_{t-1}`` to avoid false return spikes.
    ``total_return_pct`` and ``cagr_pct`` use ``total_invested`` when given, which makes
    ``cagr_pct`` a lump-sum-equivalent rate (as if ``total_invested`` sat at ``capital`` from day
    one) rather than a true annualized return: with staggered inflows it reads low. The result
    then also carries ``xirr_pct``, the money-weighted annualized return (Newton-Raphson XIRR
    over ``capital`` at day one, each inflow, and the final value) that actually reconciles with
    ``total_return_pct``.
    """
    if not curve:
        raise ValueError("curve_metrics needs at least one point")
    values = [p["value"] for p in curve]
    first = dt.date.fromisoformat(curve[0]["date"])
    last = dt.date.fromisoformat(curve[-1]["date"])
    years = max((last - first).days, 1) / 365.25
    invested = total_invested if total_invested is not None else capital

    inflows_by_str: dict[str, float] = {}
    if cash_inflows:
        for k, v in cash_inflows.items():
            date_str = k.isoformat() if isinstance(k, dt.date) else str(k)
            inflows_by_str[date_str] = float(v)

    rets = [
        (values[i] - inflows_by_str.get(curve[i]["date"], 0.0) - values[i - 1]) / values[i - 1]
        for i in range(1, len(values))
        if values[i - 1] != 0
    ]
    n = len(rets)
    if n > 1:
        mean = sum(rets) / n
        var = sum((r - mean) ** 2 for r in rets) / (n - 1)
        std = math.sqrt(var)
        sharpe = (mean / std) * math.sqrt(SESSIONS_PER_YEAR) if std > 0 else 0.0
    else:
        sharpe = 0.0

    peak = values[0]
    max_dd = 0.0
    for v in values:
        peak = max(peak, v)
        if peak:
            max_dd = min(max_dd, v / peak - 1.0)

    net_profit = values[-1] - invested
    total_return_pct = 100 * (net_profit / invested) if invested > 0 else 0.0
    cagr_pct = (
        100 * ((values[-1] / invested) ** (1 / years) - 1)
        if invested > 0 and values[-1] > 0
        else 0.0
    )

    out = {
        "final_value": values[-1],
        "total_return_pct": total_return_pct,
        "cagr_pct": cagr_pct,
        "max_drawdown_pct": 100 * max_dd,
        "sharpe": sharpe,
    }
    if cash_inflows:
        flows = [(first, -capital)]
        flows += [
            (k if isinstance(k, dt.date) else dt.date.fromisoformat(str(k)), -float(v))
            for k, v in cash_inflows.items()
        ]
        flows.append((last, values[-1]))
        flows.sort(key=lambda f: f[0])
        xirr_pct = _xirr(flows)
        if xirr_pct is not None:
            out["xirr_pct"] = xirr_pct
    return out


def _dec(x: Decimal | int | str | float) -> Decimal:
    """Exact Decimal from a curve value (floats go through ``str`` so 0.1 stays 0.1)."""
    return x if isinstance(x, Decimal) else Decimal(str(x))


def _curve_values(curve: Sequence[Mapping[str, Any]]) -> list[Decimal]:
    return [_dec(p["value"]) for p in curve]


def exposure_metrics(
    curve: Sequence[Mapping[str, Any]], traded_notional: Decimal | int | str | float
) -> dict[str, Decimal]:
    """Turnover (traded notional / mean equity) and mean cash share of equity, in %."""
    if not curve:
        raise ValueError("exposure_metrics needs at least one point")
    n = Decimal(len(curve))
    mean_value = sum(_curve_values(curve), Decimal(0)) / n
    cash_share = sum((_dec(p["cash"]) / _dec(p["value"]) for p in curve), Decimal(0))
    return {
        "turnover": _dec(traded_notional) / mean_value,
        "avg_cash_pct": 100 * cash_share / n,
    }


def max_drawdown(curve: Sequence[Mapping[str, Any]]) -> Decimal:
    """Maximum drawdown as a negative percentage (<= 0), via the wheel."""
    if len(curve) < 2:
        return Decimal(0)
    _, dd = curve_sharpe_max_drawdown(_curve_values(curve), SESSIONS_PER_YEAR)
    return -100 * dd


def sharpe_ratio(curve: Sequence[Mapping[str, Any]]) -> Decimal:
    """Sharpe ratio (annualized over 252 sessions, zero risk-free, sample std), via the wheel."""
    if len(curve) < 2:
        return Decimal(0)
    sharpe, _ = curve_sharpe_max_drawdown(_curve_values(curve), SESSIONS_PER_YEAR)
    return sharpe


def sortino_ratio(curve: Sequence[Mapping[str, Any]]) -> Decimal:
    """Sortino ratio (annualized over 252 sessions, zero risk-free target), pure Decimal.

    Like :func:`sharpe_ratio` but the denominator is the downside deviation (sample std of
    negative session returns only). A curve with no downside returns reports 0, mirroring
    :func:`sharpe_ratio` when there is no variance. (The wheel has no Sortino.)
    """
    values = _curve_values(curve)
    if len(values) < 2:
        return Decimal(0)
    rets = _returns(values)
    downside = [r for r in rets if r < 0]
    n = len(downside)
    if n < 2:
        return Decimal(0)
    mean = sum(rets, Decimal(0)) / len(rets)
    std = (sum((r * r for r in downside), Decimal(0)) / (n - 1)).sqrt()
    return mean / std * Decimal(SESSIONS_PER_YEAR).sqrt() if std > 0 else Decimal(0)
