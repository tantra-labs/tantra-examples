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
from tantra.instrument import InstrumentId

from tantra_examples.base import TantraExample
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


def test_ignore_unaffordable_in_first_sip_drops_outlier_permanently() -> None:
    # Day 0: AAA=100, BBB=200, CCC=4700 -> sum=5000, lots=2 -> per_stock=3333.33 -> CCC fails
    # With ignore_unaffordable=True, CCC is dropped on SIP #1 and stays excluded later
    cal = _weekday_dates(dt.date(2026, 1, 1), 70)
    closes_by_date = {
        day: {"AAA": Decimal("100"), "BBB": Decimal("200"), "CCC": Decimal("4700")} for day in cal
    }
    sim = simulate_lot_sip(
        closes_by_date,
        ["AAA", "BBB", "CCC"],
        start=cal[0],
        end=cal[-1],
        lots=2,
        sip_period="1m",
        ignore_unaffordable=True,
        apply_costs=False,
    )
    assert "CCC" not in sim.final_holdings
    assert "CCC" in sim.never_held
    # Subsequent SIPs sum only AAA + BBB = 300 -> lots=2 -> ₹600 per SIP
    assert sim.rebalances[0]["sip_injected"] == pytest.approx(600.0)
    assert any("Ignored unaffordable" in note and "CCC" in note for note in sim.notes)


def test_initial_corpus_only_does_not_assume_sips() -> None:
    cal = _weekday_dates(dt.date(2026, 1, 1), 70)
    closes_by_date = {
        day: {"AAA": Decimal("100"), "BBB": Decimal("200"), "CCC": Decimal("300")} for day in cal
    }
    sim = simulate_lot_sip(
        closes_by_date,
        ["AAA", "BBB", "CCC"],
        start=cal[0],
        end=cal[-1],
        lots=0,
        sip_period="1m",
        initial_corpus=Decimal("1000000"),
        apply_costs=False,
    )
    assert sim.sips_executed == 0
    assert sim.sip_amount == 0.0
    assert sim.total_invested == pytest.approx(1_000_000.0)
    assert sim.rebalances[0]["sip_injected"] == 0.0
    assert "xirr_pct" not in sim.metrics
    assert sim.metrics["final_value"] == pytest.approx(1_000_000.0)
    assert any("₹10,00,000.00" in note for note in sim.notes)


def test_initial_corpus_with_lots_waits_until_after_day0_for_first_sip() -> None:
    cal = _weekday_dates(dt.date(2026, 1, 1), 70)  # 2026-01-01 -> 2026-04-08 (3 monthly SIPs)
    closes_by_date = {
        day: {"AAA": Decimal("100"), "BBB": Decimal("200"), "CCC": Decimal("700")} for day in cal
    }
    sim = simulate_lot_sip(
        closes_by_date,
        ["AAA", "BBB", "CCC"],
        start=cal[0],
        end=cal[-1],
        lots=2,
        sip_period="1m",
        initial_corpus=Decimal("30000"),
        apply_costs=False,
    )
    assert sim.rebalances[0]["sip_injected"] == 0.0
    assert sim.rebalances[0]["value_before"] == pytest.approx(30_000.0)
    assert sim.sips_executed == 3  # Feb 2, Mar 2, Apr 1 after Day-0 corpus
    assert sim.rebalances[1]["sip_injected"] == pytest.approx(2_000.0)
    assert sim.total_invested == pytest.approx(36_000.0)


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
            "--ignore-unaffordable",
            "--show-lot-plan",
            "--show-holdings",
        ]
    )
    assert args.lots == 5
    assert args.sip_period == "2m"
    assert args.duration == "2y"
    assert args.no_of_sip == 10
    assert args.sweep is False
    assert args.ignore_unaffordable is True
    assert args.show_lot_plan is True
    assert args.show_holdings is True
    assert app.resolve_effective_lots(Decimal(0)) == 5

    corpus_only = ex.Alpha30LotSipExample()
    corpus_only.parse_args(["--initial-corpus", "1000000"])
    assert corpus_only.resolve_effective_lots(Decimal(1_000_000)) == 0

    corpus_plus_sip = ex.Alpha30LotSipExample()
    corpus_plus_sip.parse_args(["--initial-corpus", "1000000", "--lots", "3"])
    assert corpus_plus_sip.resolve_effective_lots(Decimal(1_000_000)) == 3


def test_load_bars_falls_back_to_lakehouse_v3_views(tmp_path: Path) -> None:
    import polars as pl

    view_dir = (
        tmp_path
        / "views"
        / "market"
        / "bars"
        / "exchange=NSE"
        / "asset_class=equity"
        / "timeframe=1d"
        / "year=2026"
    )
    view_dir.mkdir(parents=True)
    ts = dt.datetime(2026, 1, 2, 3, 45, tzinfo=dt.UTC)
    pl.DataFrame(
        {
            "symbol": ["AAA"],
            "trade_date": [dt.date(2026, 1, 2)],
            "ts": [ts],
            "open": [Decimal("100.00")],
            "high": [Decimal("105.00")],
            "low": [Decimal("99.00")],
            "close": [Decimal("104.00")],
            "volume": [Decimal("1000")],
        }
    ).write_parquet(view_dir / "part-0.parquet")

    app = TantraExample(data_dir=tmp_path)
    bars = app.load_bars([InstrumentId("AAA", "NSE")], dt.date(2026, 1, 1), dt.date(2026, 1, 5))
    assert len(bars) == 1
    assert bars[0].instrument_id.symbol == "AAA"
    assert bars[0].close == Decimal("104.00")


def test_reporting_matches_ewr_presets_and_json_lot_plan() -> None:
    from tantra_strategies.sdk.sizing import equal_weight_lot_sip_plan

    cal = _weekday_dates(dt.date(2026, 1, 1), 30)
    closes = {
        d: {"AAA": Decimal("100"), "BBB": Decimal("250"), "CCC": Decimal("2000")} for d in cal
    }
    sim = simulate_lot_sip(
        closes,
        ["AAA", "BBB", "CCC"],
        start=cal[0],
        end=cal[-1],
        lots=2,
        sip_period="1m",
        initial_corpus=Decimal("100000"),
    )
    buf = io.StringIO()
    print_summary(sim, OutputOptions(fmt=OutputFormat.PLAIN, width=120, out=buf))
    text = buf.getvalue()
    for needle in (
        "Rebalance Schedule",
        "Day 0 Funding",
        "Metrics",
        "XIRR %",
        "Equity curve",
        "1,00,000.00",
    ):
        assert needle in text

    plan = equal_weight_lot_sip_plan(closes[cal[-1]], lots=Decimal(50), basket_size=3)
    plan_buf = io.StringIO()
    print_lot_plan(
        closes[cal[-1]],
        cal[-1],
        plan,
        OutputOptions(fmt=OutputFormat.PLAIN, width=120, out=plan_buf),
    )
    assert "₹1,17,500.00" in plan_buf.getvalue()

    json_buf = io.StringIO()
    print_lot_plan(
        closes[cal[-1]],
        cal[-1],
        plan,
        OutputOptions(fmt=OutputFormat.JSON, out=json_buf),
    )
    parsed = json.loads(json_buf.getvalue())
    assert [row["symbol"] for row in parsed] == ["CCC", "BBB", "AAA"]
