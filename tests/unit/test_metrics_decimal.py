"""Decimal metric helpers: parity with the wheel, goldens, no-float guarantee."""

from __future__ import annotations

import datetime as dt
import inspect
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st
from tantra.algo_analytics.metrics import curve_sharpe_max_drawdown

from tantra_examples.metrics import (
    SESSIONS_PER_YEAR,
    curve_metrics,
    exposure_metrics,
    max_drawdown,
    sharpe_ratio,
    sortino_ratio,
)

_values = st.lists(
    st.decimals(min_value=Decimal("1"), max_value=Decimal("100000"), places=2),
    min_size=2,
    max_size=40,
)


def _curve(values: list[Decimal], cash: Decimal = Decimal(0)) -> list[dict[str, object]]:
    start = dt.date(2026, 1, 1)
    return [
        {
            "date": (start + dt.timedelta(days=i * 30)).isoformat(),
            "value": v,
            "cash": cash,
        }
        for i, v in enumerate(values)
    ]


def test_sessions_per_year_matches_wheel_default() -> None:
    default = inspect.signature(curve_sharpe_max_drawdown).parameters["periods_per_year"].default
    assert default == SESSIONS_PER_YEAR


@given(_values)
def test_sharpe_and_drawdown_match_wheel(values: list[Decimal]) -> None:
    sharpe, dd = curve_sharpe_max_drawdown(values, SESSIONS_PER_YEAR)
    curve = _curve(values)
    assert sharpe_ratio(curve) == sharpe
    assert max_drawdown(curve) == -100 * dd
    assert max_drawdown(curve) <= 0
    assert isinstance(sharpe_ratio(curve), Decimal)
    assert isinstance(max_drawdown(curve), Decimal)


@given(_values)
def test_curve_metrics_returns_exact_decimals_matching_wheel(values: list[Decimal]) -> None:
    curve = _curve(values)
    m = curve_metrics(curve, capital=values[0])
    assert all(isinstance(v, Decimal) for v in m.values())
    assert m["sharpe"] == sharpe_ratio(curve)
    assert m["max_drawdown_pct"] == max_drawdown(curve)
    assert m["final_value"] == values[-1]


def test_exposure_metrics_golden() -> None:
    curve = [
        {"value": Decimal(100), "cash": Decimal(10)},
        {"value": Decimal(110), "cash": Decimal(10)},
        {"value": Decimal(100), "cash": Decimal(20)},
        {"value": Decimal(90), "cash": Decimal(0)},
    ]
    m = exposure_metrics(curve, Decimal(200))
    assert m["turnover"] == Decimal(2)  # mean equity = 100
    expected = 100 * (Decimal(1) / 10 + Decimal(10) / 110 + Decimal(1) / 5 + 0) / 4
    assert m["avg_cash_pct"] == expected
    assert all(isinstance(v, Decimal) for v in m.values())


def test_exposure_accepts_float_curve_without_float_artifacts() -> None:
    m = exposure_metrics([{"value": 0.1, "cash": 0.05}], "1")
    assert m["turnover"] == Decimal(10)
    assert m["avg_cash_pct"] == Decimal(50)


def test_sortino_hand_computed() -> None:
    # 100 -> 110 (+0.1) -> 99 (-0.1) -> 108.9 (+0.1) -> 98.01 (-0.1)
    curve = _curve([Decimal(x) for x in ("100", "110", "99", "108.9", "98.01")])
    # mean 0 -> sortino 0 regardless of downside deviation
    assert sortino_ratio(curve) == 0
    # single downside observation -> no sample std -> 0 by convention
    curve2 = _curve([Decimal(x) for x in ("100", "120", "108", "118.8")])
    assert sortino_ratio(curve2) == 0
    curve3 = _curve([Decimal(x) for x in ("100", "120", "108", "97.2", "116.64")])
    r3 = [Decimal("0.2"), Decimal("-0.1"), Decimal("-0.1"), Decimal("0.2")]
    expected = (sum(r3, Decimal("0")) / 4) / (Decimal("0.02") / 1).sqrt() * Decimal(252).sqrt()
    # downside = [-0.1, -0.1]; sample var = (0.01+0.01)/1 = 0.02
    got = sortino_ratio(curve3)
    assert isinstance(got, Decimal)
    assert abs(got - expected) < Decimal("1e-20")


def test_degenerate_curves_are_decimal_zero() -> None:
    for fn in (sharpe_ratio, max_drawdown, sortino_ratio):
        out = fn([])
        assert out == 0 and isinstance(out, Decimal)
