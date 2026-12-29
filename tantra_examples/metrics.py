"""Performance metrics: exact ``Decimal`` equity and trade statistics.

All metrics in this module use exact ``Decimal`` arithmetic and derive Sharpe and
drawdown from the wheel's ``tantra.algo_analytics.metrics.curve_sharpe_max_drawdown``.
``SESSIONS_PER_YEAR`` is read directly from the wheel function signature so there
is a single source of truth.
"""

from __future__ import annotations

import datetime as dt
import inspect
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from tantra.algo_analytics.metrics import curve_sharpe_max_drawdown

from tantra_examples._compat import D

ANNUALIZATION = Decimal(252)
SESSIONS_PER_YEAR: int = int(
    inspect.signature(curve_sharpe_max_drawdown).parameters["periods_per_year"].default
)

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
    max_dd = _max_drawdown(equity_curve)

    mean = sum(returns, D(0)) / D(len(returns))
    std = _stddev(returns)
    sharpe = (mean / std * ANNUALIZATION.sqrt()) if std > 0 else D(0)

    downside = [r for r in returns if r < 0]
    downside_std = _stddev(downside) if downside else D(0)
    sortino = (mean / downside_std * ANNUALIZATION.sqrt()) if downside_std > 0 else D(0)

    calmar = (annualized_return / abs(max_dd)) if max_dd != 0 else D(0)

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
        max_drawdown=max_dd,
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
    max_dd = D(0)
    for value in equity_curve[1:]:
        if value > peak:
            peak = value
        drawdown = (value - peak) / peak if peak != 0 else D(0)
        if drawdown < max_dd:
            max_dd = drawdown
    return max_dd


def _dec(x: Decimal | int | str | float) -> Decimal:
    """Exact Decimal from a scalar (floats go through ``str`` so 0.1 stays 0.1)."""
    return x if isinstance(x, Decimal) else Decimal(str(x))


def _curve_values(curve: Sequence[Mapping[str, Any]]) -> list[Decimal]:
    return [_dec(p["value"]) for p in curve]


def _xirr(
    cash_flows: Sequence[tuple[dt.date, Decimal | float | int | str]],
    tol: Decimal = Decimal("1e-6"),
    max_iter: int = 100,
) -> Decimal | None:
    """Annualized money-weighted return (XIRR) via pure-Decimal Newton-Raphson + bisection."""
    if len(cash_flows) < 2:
        return None
    amounts = [_dec(a) for _, a in cash_flows]
    if not (any(a < 0 for a in amounts) and any(a > 0 for a in amounts)):
        return None

    d0 = cash_flows[0][0]
    days_per_year = Decimal("365.25")
    fractions = [Decimal((d - d0).days) / days_per_year for d, _ in cash_flows]
    one = Decimal(1)
    hundred = Decimal(100)

    def xnpv(r: Decimal) -> Decimal:
        base = one + r
        return sum((a / (base**t) for t, a in zip(fractions, amounts, strict=False)), Decimal(0))

    def dxnpv(r: Decimal) -> Decimal:
        base = one + r
        return sum(
            (-t * a / (base ** (t + one)) for t, a in zip(fractions, amounts, strict=False)),
            Decimal(0),
        )

    r = Decimal("0.1")
    for _ in range(max_iter):
        try:
            f = xnpv(r)
            df = dxnpv(r)
        except (InvalidOperation, ZeroDivisionError, OverflowError):
            break
        if abs(df) < Decimal("1e-12"):
            break
        r_next = r - f / df
        if abs(r_next - r) < tol:
            return r_next * hundred
        r = r_next
        if r <= Decimal("-0.99"):
            r = Decimal("-0.9")

    low, high = Decimal("-0.99"), Decimal("5.0")
    try:
        f_low, f_high = xnpv(low), xnpv(high)
    except (InvalidOperation, ZeroDivisionError, OverflowError):
        return None
    if f_low * f_high > 0:
        return None
    two = Decimal(2)
    mid = (low + high) / two
    for _ in range(max_iter):
        mid = (low + high) / two
        f_mid = xnpv(mid)
        if abs(f_mid) < tol or (high - low) / two < tol:
            return mid * hundred
        if f_low * f_mid < 0:
            high = mid
            f_high = f_mid
        else:
            low = mid
            f_low = f_mid
    return mid * hundred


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
    curve: Sequence[Mapping[str, Any]],
    capital: Decimal | float | int | str,
    *,
    cash_inflows: Mapping[Any, Decimal | float | int | str] | None = None,
    total_invested: Decimal | float | int | str | None = None,
) -> dict[str, Decimal]:
    """Final value, total return %, CAGR %, max drawdown % (<= 0) and Sharpe as ``Decimal``.

    Sharpe and drawdown delegate to the wheel's :func:`curve_sharpe_max_drawdown`.
    When ``cash_inflows`` (e.g. SIP deposits) is provided, Sharpe runs over the
    Time-Weighted Return (TWR) compounded equity curve and the result also carries
    ``xirr_pct`` in pure ``Decimal``.
    """
    if not curve:
        raise ValueError("curve_metrics needs at least one point")
    values = _curve_values(curve)
    first = dt.date.fromisoformat(str(curve[0]["date"]))
    last = dt.date.fromisoformat(str(curve[-1]["date"]))
    years = Decimal(max((last - first).days, 1)) / Decimal("365.25")
    cap = _dec(capital)
    invested = _dec(total_invested) if total_invested is not None else cap

    inflows_by_str: dict[str, Decimal] = {}
    if cash_inflows:
        for k, v in cash_inflows.items():
            date_str = k.isoformat() if isinstance(k, dt.date) else str(k)
            inflows_by_str[date_str] = _dec(v)

    if inflows_by_str:
        twr_values: list[Decimal] = [Decimal(1)]
        for i in range(1, len(values)):
            prev = values[i - 1]
            if prev != 0:
                inflow = inflows_by_str.get(str(curve[i]["date"]), Decimal(0))
                ret = (values[i] - inflow - prev) / prev
                twr_values.append(twr_values[-1] * (Decimal(1) + ret))
        sharpe, _ = (
            curve_sharpe_max_drawdown(twr_values, SESSIONS_PER_YEAR)
            if len(twr_values) >= 2
            else (Decimal(0), Decimal(0))
        )
        _, dd = (
            curve_sharpe_max_drawdown(values, SESSIONS_PER_YEAR)
            if len(values) >= 2
            else (Decimal(0), Decimal(0))
        )
    else:
        sharpe, dd = (
            curve_sharpe_max_drawdown(values, SESSIONS_PER_YEAR)
            if len(values) >= 2
            else (Decimal(0), Decimal(0))
        )

    hundred = Decimal(100)
    one = Decimal(1)
    net_profit = values[-1] - invested
    total_return_pct = hundred * (net_profit / invested) if invested > 0 else Decimal(0)
    cagr_pct = (
        hundred * ((values[-1] / invested) ** (one / years) - one)
        if invested > 0 and values[-1] > 0
        else Decimal(0)
    )

    max_dd_pct = -hundred * dd
    out: dict[str, Decimal] = {
        "final_value": values[-1],
        "total_return_pct": total_return_pct,
        "cagr_pct": cagr_pct,
        "max_drawdown_pct": max_dd_pct,
        "sharpe": sharpe,
        "calmar": (cagr_pct / abs(max_dd_pct)) if max_dd_pct != 0 else Decimal(0),
    }
    if cash_inflows:
        flows: list[tuple[dt.date, Decimal]] = [(first, -cap)]
        flows += [
            (k if isinstance(k, dt.date) else dt.date.fromisoformat(str(k)), -_dec(v))
            for k, v in cash_inflows.items()
        ]
        flows.append((last, values[-1]))
        flows.sort(key=lambda f: f[0])
        xirr_pct = _xirr(flows)
        if xirr_pct is not None:
            out["xirr_pct"] = xirr_pct
            if max_dd_pct != 0:
                out["calmar"] = xirr_pct / abs(max_dd_pct)
    return out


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
