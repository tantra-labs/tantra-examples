"""Unit tests for flexible Alpha-30 backtest simulator and Excel writer."""

from __future__ import annotations

import datetime as dt
import zipfile
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

from tantra_examples.ewr.flexible_rebalance import simulate_flexible_alpha30
from tantra_examples.ewr.xlsx_writer import SheetSpec, write_xlsx


def test_simulate_flexible_alpha30_sip_till_end_and_stcg_reduction() -> None:
    # Build 400 days of synthetic prices for 3 stocks: AAA rallies, BBB dips, CCC flat
    start = dt.date(2024, 1, 1)
    closes: dict[dt.date, dict[str, Decimal]] = {}
    for i in range(400):
        d = start + dt.timedelta(days=i)
        if d.weekday() >= 5:
            continue
        closes[d] = {
            "AAA": Decimal("100") + Decimal(i) * Decimal("0.80"),
            "BBB": max(Decimal("50"), Decimal("100") - Decimal(i % 60) * Decimal("0.30")),
            "CCC": Decimal("100"),
        }
    end = max(closes)

    strict = simulate_flexible_alpha30(
        closes,
        ["AAA", "BBB", "CCC"],
        label="strict",
        start=start,
        end=end,
        initial_corpus=Decimal("30000"),
        sip_amount=Decimal("1000"),
        sip_period="1m",
        no_of_sip=None,
        sell_overweight_pct=Decimal("0"),
        buy_underweight_pct=Decimal("0"),
        keep_cash_handy=False,
        apply_costs=False,
    )
    flex = simulate_flexible_alpha30(
        closes,
        ["AAA", "BBB", "CCC"],
        label="flexible",
        start=start,
        end=end,
        initial_corpus=Decimal("30000"),
        sip_amount=Decimal("1000"),
        sip_period="1m",
        no_of_sip=None,
        sell_overweight_pct=Decimal("12"),
        buy_underweight_pct=Decimal("3"),
        keep_cash_handy=True,
        apply_costs=False,
        capture_sample_decisions=True,
    )
    assert strict.sips_executed > 10
    assert flex.sips_executed == strict.sips_executed
    assert flex.n_sells < strict.n_sells
    assert flex.realized_stcg <= strict.realized_stcg
    assert len(flex.sample_decisions) > 0
    if flex.max_drawdown_pct != 0:
        assert flex.calmar != 0.0


def test_write_xlsx_produces_valid_workbook(tmp_path: Path) -> None:
    out = tmp_path / "test_report.xlsx"
    write_xlsx(
        out,
        [
            SheetSpec("Summary", ["Name", "Value"], [["Alpha30", 12.34], ["Cash", 5000]]),
            SheetSpec("Details", ["Col1"], [["Hello & <World>"]]),
        ],
    )
    assert out.exists()
    with zipfile.ZipFile(out, "r") as zf:
        names = set(zf.namelist())
        assert "xl/workbook.xml" in names
        assert "xl/worksheets/sheet1.xml" in names
        assert "xl/worksheets/sheet2.xml" in names
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        assert (
            len(wb.findall(".//{http://schemas.openxmlformats.org/spreadsheetml/2006/main}sheet"))
            == 2
        )
