"""Unit tests for Example 10 and shared dynamic lot-SIP helpers."""

from __future__ import annotations

import datetime as dt
import importlib.util
import io
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tantra_examples.ewr import (
    SimResult,
    add_period,
    parse_period_spec,
    periodic_sessions,
    print_lot_plan,
    print_summary,
    simulate_lot_sip,
    subtract_period,
)
from tantra_examples.output import OutputFormat, OutputOptions

_PATH = (
    Path(__file__).resolve().parents[2]
    / "examples"
    / "universes"
    / "10_alpha30_lot_sip_backtest.py"
)


@pytest.fixture(scope="module")
def ex() -> Any:
    spec = importlib.util.spec_from_file_location("ex10_lot_sip", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _weekday_dates(start: dt.date, count: int) -> list[dt.date]:
    days: list[dt.date] = []
    cur = start
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur)
        cur += dt.timedelta(days=1)
    return days


def test_period_helpers_and_horizon_window(ex: Any) -> None:
    assert parse_period_spec("1w") == (1, "w")
    assert parse_period_spec("2m") == (2, "m")
    assert parse_period_spec("2y") == (2, "y")
    assert parse_period_spec("73d") == (73, "d")

    with pytest.raises(ValueError, match="Invalid period"):
        parse_period_spec("0m")
    with pytest.raises(ValueError, match="Invalid period"):
        parse_period_spec("invalid")

    assert add_period(dt.date(2024, 10, 14), "2y") == dt.date(2026, 10, 14)
    assert subtract_period(dt.date(2026, 10, 13), "2y") == dt.date(2024, 10, 13)

    cal = _weekday_dates(dt.date(2026, 1, 1), 75)
    monthly = periodic_sessions(cal, dt.date(2026, 1, 1), dt.date(2026, 3, 31), "1m")
    assert monthly[0] == dt.date(2026, 1, 1)
    assert len(monthly) == 3

    start, end = ex.resolve_horizon_window(cal, start=None, end=None, duration="1m")
    assert end == cal[-1]
    assert start == subtract_period(cal[-1], "1m")


def test_simulate_lot_sip_returns_simresult_and_caps_sips() -> None:
    # 3 stocks: AAA=100, BBB=200, CCC=4700 -> sum=5000
    # At lots=2 -> SIP #1 = 10000, per_stock = 3333.33 -> CCC initially skipped
    # With no_of_sip=2 over ~3 months, SIP stops after 2 installments while EWR continues
    cal = _weekday_dates(dt.date(2026, 1, 1), 70)
    closes_by_date: dict[dt.date, dict[str, Decimal]] = {}
    for idx, day in enumerate(cal):
        bump = Decimal(idx)
        closes_by_date[day] = {
            "AAA": Decimal("100") + bump,
            "BBB": Decimal("200") + bump,
            "CCC": Decimal("4700"),
        }

    sim = simulate_lot_sip(
        closes_by_date,
        ["AAA", "BBB", "CCC"],
        start=cal[0],
        end=cal[-1],
        lots=Decimal(2),
        sip_period="1m",
        no_of_sip=2,
        sweep_residual=False,
    )

    assert isinstance(sim, SimResult)
    assert sim.sips_executed == 2
    assert len(sim.rebalances) >= 3  # 2 SIPs + at least 1 cashless rebalance
    assert sim.rebalances[0]["sip_injected"] == pytest.approx(10_000.0)
    assert sim.rebalances[1]["sip_injected"] > 10_000.0  # dynamic SIP tracks rising prices
    assert sim.rebalances[2]["sip_injected"] == 0.0  # capped after 2 SIPs
    assert sim.final_holdings["CCC"] >= 1
    assert sim.metrics["total_fees"] > 0
    assert sim.metrics["xirr_pct"] is not None

    # Every trade quantity is an integer and rebalance_changes reconciles to final_holdings
    held: dict[str, int] = {}
    for chg in sim.rebalance_changes:
        for s, q in chg["adds"].items():
            assert isinstance(q, int) and q > 0
            held[s] = held.get(s, 0) + q
        for s, q in chg["sells"].items():
            assert isinstance(q, int) and q > 0
            held[s] = held.get(s, 0) - q
    assert {s: q for s, q in held.items() if q > 0} == sim.final_holdings


def test_lot_sip_cli_parses_2y_and_10_sips(ex: Any) -> None:
    app = ex.Alpha30LotSipExample()
    args = app.parse_args(
        [
            "--lots",
            "5",
            "--sip-period",
            "2m",
            "--duration",
            "2y",
            "--no-of-sip",
            "10",
            "--no-sweep",
            "--show-lot-plan",
            "--show-holdings",
        ]
    )
    assert args.lots == 5
    assert args.sip_period == "2m"
    assert args.duration == "2y"
    assert args.no_of_sip == 10
    assert args.sweep is False
    assert args.show_lot_plan is True
    assert args.show_holdings is True


def test_reporting_matches_ewr_presets_and_json_lot_plan() -> None:
    from tantra_strategies.sdk.sizing import equal_weight_lot_sip_plan

    cal = _weekday_dates(dt.date(2026, 1, 1), 30)
    closes = {
        d: {"AAA": Decimal("100"), "BBB": Decimal("250"), "CCC": Decimal("2000")} for d in cal
    }
    sim = simulate_lot_sip(
        closes, ["AAA", "BBB", "CCC"], start=cal[0], end=cal[-1], lots=2, sip_period="1m"
    )
    buf = io.StringIO()
    print_summary(sim, OutputOptions(fmt=OutputFormat.PLAIN, width=120, out=buf))
    text = buf.getvalue()
    for needle in ("Rebalance Schedule", "Day 0 Funding", "Metrics", "XIRR %", "Equity curve"):
        assert needle in text

    plan = equal_weight_lot_sip_plan(closes[cal[-1]], lots=Decimal(2), basket_size=3)
    json_buf = io.StringIO()
    print_lot_plan(
        closes[cal[-1]],
        cal[-1],
        plan,
        OutputOptions(fmt=OutputFormat.JSON, out=json_buf),
    )
    parsed = json.loads(json_buf.getvalue())
    assert [row["symbol"] for row in parsed] == ["CCC", "BBB", "AAA"]
