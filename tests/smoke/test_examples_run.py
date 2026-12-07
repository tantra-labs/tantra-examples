"""Plan 0006 R1 & R4: Smoke-run every runnable example script offline against a synthetic lakehouse.

Validates that every CLI script exits cleanly with a populated synthetic store.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import math
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest
from tantra.coverage import CoverageRecord, CoverageStatus, DateInterval
from tantra.store import ParquetBarStore
from tantra_data.domain.fundamentals import FinancialRatios
from tantra_data.domain.instrument_master import (
    ClassificationPath,
    IndexMembership,
    Instrument,
    InstrumentClassification,
)
from tantra_data.domain.qvm import QvmSnapshotInput, QvmSpec
from tantra_data.loaders.amfi import EXCHANGE as AMFI_EXCHANGE
from tantra_data.loaders.amfi import NavRow, nav_bars
from tantra_data.service.qvm import compute_qvm_scores
from tantra_data.service.screener_v2 import DuckDbScreenerEvaluator
from tantra_data.store.instrument_master import DuckDbInstrumentMasterStore
from tantra_data.store.qvm import DuckDbQvmStore

from tantra_examples.synthetic import bar, weekdays
from tests.unit.synthetic_lakehouse import build_lakehouse

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_DIR = REPO_ROOT / "examples"

# Helper modules without a CLI entrypoint.
_NON_CLI_HELPERS = {
    "examples/universes/alpha30_constituents.py",
}

# Scripts that intentionally refuse to fabricate missing reference data.
_EXPECTED_UNAVAILABLE: dict[str, str] = {
    "examples/universes/02_banknifty_constituents.py": "banknifty",
    "examples/mutual_funds/03_category_analysis.py": "AmfiCategoryUnavailableError",
}

# Scripts requiring explicit credentials/flags, temp output dirs, or fast smoke bounds.
_SCRIPT_ARGS: dict[str, list[str]] = {
    "examples/backtesting/01_first_backtest.py": ["--synthetic", "--bars", "60"],
    "examples/backtesting/04_walk_forward.py": [
        "--synthetic",
        "--train-months",
        "12",
        "--test-months",
        "3",
        "--n-folds",
        "2",
    ],
    "examples/backtesting/05_monte_carlo.py": ["--synthetic", "--offsets", "0", "5"],
    "examples/backtesting/07_run_via_client.py": ["--data-dir", "{workdir}/client_cat", "--inproc"],
    "examples/backtesting/08_sip_buy_and_hold.py": [
        "--symbol",
        "RELIANCE",
        "--start",
        "2024-06-01",
        "--end",
        "2025-12-31",
    ],
    "examples/mutual_funds/01_fetch_nav.py": ["--scheme", "120503"],
    "examples/optimizer/01_ga_trend_breakout.py": [
        "--bars",
        "80",
        "--generations",
        "2",
        "--population",
        "4",
    ],
    "examples/optimizer/02_bayesian_mean_reversion.py": [
        "--bars",
        "80",
        "--trials",
        "4",
        "--initial-points",
        "2",
    ],
    "examples/production/02_live_trading_dhan.py": [
        "--client-id",
        "TEST1234",
        "--access-token",
        "TOKEN_XYZ",
    ],
    "examples/production/04_monitoring.py": ["--port", "0", "--duration", "0"],
    "examples/screening/06_run_chain.py": [
        "--chain",
        "examples/screening/chains/quality_value.toml",
    ],
    "examples/storage/01_parquet_catalog.py": ["--data-dir", "{workdir}/store01"],
    "examples/storage/02_import_nse_bhavcopy.py": ["--data-dir", "{workdir}/store02"],
    "examples/storage/03_import_amfi_nav.py": ["--data-dir", "{workdir}/store03"],
    "examples/storage/04_export_tearsheet.py": ["--out-dir", "{workdir}/tearsheet04"],
    "examples/universes/07_alpha30_backtest.py": [
        "--test-start",
        "2025-06-01",
        "--test-end",
        "2025-12-31",
        "--out-dir",
        "{workdir}/alpha30_07",
    ],
    "examples/universes/10_alpha30_lot_sip_backtest.py": [
        "--start",
        "2025-01-01",
        "--end",
        "2025-12-31",
        "--out-dir",
        "{workdir}/alpha30_10",
    ],
}

# Scripts expected to emit the R4 synthetic banner on stderr when running with synthetic data.
_SYNTHETIC_BANNER_SCRIPTS = {
    "examples/01_loading_data.py",
    "examples/backtesting/01_first_backtest.py",
    "examples/backtesting/04_walk_forward.py",
    "examples/backtesting/05_monte_carlo.py",
    "examples/optimizer/01_ga_trend_breakout.py",
    "examples/optimizer/02_bayesian_mean_reversion.py",
}


def _discover_runnable_scripts() -> list[str]:
    scripts: list[str] = []
    for path in sorted(EXAMPLES_DIR.rglob("*.py")):
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel in _NON_CLI_HELPERS or path.name == "__init__.py":
            continue
        scripts.append(rel)
    return scripts


def _seed_plan0005_stores(root: Path, store: ParquetBarStore) -> None:
    """Seed instrument_master, screener_v2, qvm DuckDBs and midcap Parquet bars for Plan 0005."""
    midcap_days = weekdays(dt.date(2024, 9, 2), 150)
    for k, symbol in enumerate(("COFORGE", "PERSISTENT", "WIPRO")):
        base = 220.0 + 60.0 * k
        bars = [
            bar(
                symbol,
                day,
                round(base * (1.0 + 0.002 * i), 2),
                close=round(base * (1.0 + 0.002 * i) * 1.001, 2),
            )
            for i, day in enumerate(midcap_days)
        ]
        store.append(
            CoverageRecord(
                exchange="NSE",
                symbol=symbol,
                timeframe="1D",
                interval=DateInterval(midcap_days[0], midcap_days[-1] + dt.timedelta(days=1)),
                status=CoverageStatus.FINAL,
                source="synthetic",
                row_count=len(bars),
            ),
            bars,
        )

    asof = dt.date(2025, 3, 1)
    prev_day = asof - dt.timedelta(days=1)
    large_caps = {"INFY", "TCS", "WIPRO", "HDFCBANK"}
    for db_path in (root / "instrument_master.duckdb", root / "screener_v2.duckdb"):
        mstore = DuckDbInstrumentMasterStore(db_path)
        try:
            for sym in ("INFY", "TCS", "WIPRO", "HDFCBANK", "COFORGE", "PERSISTENT"):
                mstore.upsert_instrument(
                    Instrument(
                        instrument=sym,
                        isin=None,
                        exchange="NSE",
                        listing_date=dt.date(2010, 1, 1),
                        delisting_date=None,
                        status="active",
                    )
                )
                sector = "Financial Services" if sym == "HDFCBANK" else "Information Technology"
                mstore.upsert_classification(
                    InstrumentClassification(
                        instrument=sym,
                        path=ClassificationPath(
                            macro_sector="Services", sector=sector, industry=sector
                        ),
                        cap_bucket="large" if sym in large_caps else "mid",
                        indices=(),
                        themes=(),
                        as_of=dt.date(2024, 1, 1),
                    )
                )
            for sym in ("INFY", "TCS", "WIPRO", "HDFCBANK"):
                mstore.upsert_index_membership(
                    IndexMembership("NIFTY50", sym, dt.date(2015, 1, 1), None)
                )
            for sym in ("COFORGE", "PERSISTENT"):
                mstore.upsert_index_membership(
                    IndexMembership("NIFTY_MIDCAP_150", sym, dt.date(2020, 1, 1), None)
                )
        finally:
            mstore.close()

    ev = DuckDbScreenerEvaluator(root / "screener_v2.duckdb")
    try:
        ev.upsert_ratios(
            [
                FinancialRatios(
                    "INFY",
                    asof,
                    Decimal("18"),
                    Decimal("4"),
                    None,
                    Decimal("2.5"),
                    Decimal("28"),
                    Decimal("26"),
                    Decimal("0.1"),
                    None,
                    "seed",
                ),
                FinancialRatios(
                    "TCS",
                    asof,
                    Decimal("25"),
                    Decimal("8"),
                    None,
                    Decimal("1.8"),
                    Decimal("32"),
                    Decimal("30"),
                    Decimal("0.1"),
                    None,
                    "seed",
                ),
                FinancialRatios(
                    "WIPRO",
                    asof,
                    Decimal("30"),
                    Decimal("3"),
                    None,
                    Decimal("1.0"),
                    Decimal("18"),
                    Decimal("16"),
                    Decimal("0.2"),
                    None,
                    "seed",
                ),
                FinancialRatios(
                    "HDFCBANK",
                    asof,
                    Decimal("16"),
                    Decimal("2.5"),
                    None,
                    Decimal("1.1"),
                    Decimal("15"),
                    Decimal("16"),
                    Decimal("0.5"),
                    None,
                    "seed",
                ),
            ]
        )
        ev.upsert_bar_metrics(
            [
                {
                    "instrument": "INFY",
                    "trade_date": prev_day,
                    "timeframe": "1D",
                    "SMA50": Decimal("99"),
                    "SMA200": Decimal("100"),
                },
                {
                    "instrument": "INFY",
                    "trade_date": asof,
                    "timeframe": "1D",
                    "SMA50": Decimal("102"),
                    "SMA200": Decimal("100"),
                },
            ]
        )
    finally:
        ev.close()

    qvm_path = root / "qvm.duckdb"
    spec = QvmSpec.default_v1()
    inputs = [
        QvmSnapshotInput(
            "INFY",
            asof,
            Decimal("520000"),
            {
                "roce": Decimal("35"),
                "roe": Decimal("32"),
                "debt_to_equity": Decimal("0.05"),
                "pe": Decimal("16"),
                "pb": Decimal("3"),
                "ev_to_ebitda": Decimal("11"),
                "return_6m": Decimal("35"),
                "return_3m": Decimal("14"),
            },
        ),
        QvmSnapshotInput(
            "TCS",
            asof,
            Decimal("710000"),
            {
                "roce": Decimal("28"),
                "roe": Decimal("35"),
                "debt_to_equity": Decimal("0.1"),
                "pe": Decimal("25"),
                "pb": Decimal("7"),
                "ev_to_ebitda": Decimal("17"),
                "return_6m": Decimal("12"),
                "return_3m": Decimal("2"),
            },
        ),
        QvmSnapshotInput(
            "WIPRO",
            asof,
            Decimal("210000"),
            {
                "roce": Decimal("12"),
                "roe": Decimal("11"),
                "debt_to_equity": Decimal("0.5"),
                "pe": Decimal("32"),
                "pb": Decimal("5"),
                "ev_to_ebitda": Decimal("20"),
                "return_6m": Decimal("-5"),
                "return_3m": Decimal("-4"),
            },
        ),
    ]
    scores = compute_qvm_scores(inputs, spec=spec, as_of=asof)
    qstore = DuckDbQvmStore(qvm_path)
    try:
        qstore.upsert_scores(scores)
    finally:
        qstore.close()
    con = duckdb.connect(str(qvm_path))
    try:
        con.execute(
            "CREATE TABLE IF NOT EXISTS qvm_inputs ("
            "instrument VARCHAR NOT NULL, as_of DATE NOT NULL, mcap DECIMAL(18, 4) NOT NULL, "
            "metrics_json VARCHAR NOT NULL, PRIMARY KEY (instrument, as_of))"
        )
        for inp in inputs:
            payload_json = json.dumps({k: str(v) for k, v in inp.metrics.items()})
            con.execute(
                "INSERT OR REPLACE INTO qvm_inputs VALUES (?, ?, ?, ?)",
                [inp.instrument, inp.as_of, inp.mcap, payload_json],
            )
    finally:
        con.close()


@pytest.fixture(scope="session")
def smoke_lakehouse(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("smoke_lakehouse")
    build_lakehouse(root)
    store = ParquetBarStore(root)

    # Seed AMFI NAV bars so mutual_funds examples execute offline cleanly.
    amfi_days = weekdays(dt.date(2023, 1, 2), 260)
    nav_rows = [
        NavRow("120503", "Smoke Flexi Cap", Decimal(f"{100.0 + i * 0.25:.4f}"), day)
        for i, day in enumerate(amfi_days)
    ]
    store.append(
        CoverageRecord(
            exchange=AMFI_EXCHANGE,
            symbol="120503",
            timeframe="1D",
            interval=DateInterval(amfi_days[0], amfi_days[-1] + dt.timedelta(days=1)),
            status=CoverageStatus.FINAL,
            source="synthetic",
            row_count=len(nav_rows),
        ),
        nav_bars(nav_rows),
    )

    # Seed representative Alpha-30 members across 2025 so 07/10 universe backtests run offline.
    alpha_days = weekdays(dt.date(2025, 1, 1), 255)
    for k, symbol in enumerate(("ASHOKLEY", "HINDALCO", "VEDL")):
        base = 120.0 + 40.0 * k
        bars = [
            bar(
                symbol,
                day,
                round(base * (1.0 + 0.0015 * i + 0.01 * math.sin(i + k)), 2),
                close=round(base * (1.0 + 0.0015 * i + 0.01 * math.sin(i + k)) * 1.002, 2),
            )
            for i, day in enumerate(alpha_days)
        ]
        store.append(
            CoverageRecord(
                exchange="NSE",
                symbol=symbol,
                timeframe="1D",
                interval=DateInterval(alpha_days[0], alpha_days[-1] + dt.timedelta(days=1)),
                status=CoverageStatus.FINAL,
                source="synthetic",
                row_count=len(bars),
            ),
            bars,
        )

    _seed_plan0005_stores(root, store)
    return root


def _resolve_args(rel_path: str, workdir: Path, lakehouse: Path) -> list[str]:
    if rel_path == "examples/backtesting/07_run_via_client.py":
        (workdir / "client_cat").mkdir(parents=True, exist_ok=True)
    if rel_path == "examples/mutual_funds/04_portfolio_optimization.py" and (
        importlib.util.find_spec("scipy") is None
    ):
        return ["--help"]
    raw = _SCRIPT_ARGS.get(rel_path, [])
    return [arg.format(workdir=workdir, lakehouse=lakehouse) for arg in raw]


@pytest.mark.parametrize("rel_path", _discover_runnable_scripts())
def test_example_script_runs_offline(
    rel_path: str,
    smoke_lakehouse: Path,
    tmp_path: Path,
) -> None:
    script = REPO_ROOT / rel_path
    env = os.environ.copy()
    env["TANTRA_DATA_DIR"] = str(smoke_lakehouse)
    env["NO_COLOR"] = "1"
    env.pop("DHAN_CLIENT_ID", None)
    env.pop("DHAN_ACCESS_TOKEN", None)

    args = _resolve_args(rel_path, tmp_path, smoke_lakehouse)
    proc = subprocess.run(
        [sys.executable, str(script), *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    if rel_path in _EXPECTED_UNAVAILABLE:
        expected_msg = _EXPECTED_UNAVAILABLE[rel_path]
        assert proc.returncode != 0, f"{rel_path} should exit non-zero when data is unavailable"
        assert expected_msg in proc.stderr or expected_msg in proc.stdout
        return

    assert proc.returncode == 0, (
        f"{rel_path} exited {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )

    if rel_path in _SYNTHETIC_BANNER_SCRIPTS:
        assert "DATA SOURCE: synthetic" in proc.stderr, (
            f"{rel_path} did not emit R4 synthetic banner on stderr.\nSTDERR:\n{proc.stderr}"
        )
