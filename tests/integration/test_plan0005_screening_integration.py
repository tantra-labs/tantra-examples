"""Plan 0005 Phase A: Integration tests over seeded DuckDB stores and PIT Parquet."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest
from tantra_data.domain.fundamentals import FinancialRatios
from tantra_data.domain.instrument_master import (
    ClassificationPath,
    IndexMembership,
    Instrument,
    InstrumentClassification,
)
from tantra_data.domain.qvm import QvmSnapshotInput, QvmSpec
from tantra_data.service.qvm import compute_qvm_scores
from tantra_data.service.screener_v2 import DuckDbScreenerEvaluator
from tantra_data.store.instrument_master import DuckDbInstrumentMasterStore
from tantra_data.store.qvm import DuckDbQvmStore

from tantra_examples.harness.loader import CatalogError
from tantra_examples.pipeline.chain import load_chain, run_chain, validate
from tests.unit.conftest import sessions, write_symbol

REPO_ROOT = Path(__file__).resolve().parents[2]
ASOF = dt.date(2025, 3, 1)


def _load(rel_path: str):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(f"plan0005_int_{path.stem}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def seeded_data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("TANTRA_DATA_DIR", str(tmp_path))

    cat_dir = tmp_path / "catalog" / "1D" / "NSE"
    cat_dir.mkdir(parents=True)
    days = sessions(ASOF, 90)
    # Rising series for INFY & COFORGE, flatter for TCS, falling/mid for WIPRO & PERSISTENT.
    series = {
        "INFY": [
            (d, 100.0 + i * 0.8, 101.0 + i * 0.8, 99.0 + i * 0.8, 100.5 + i * 0.8, 2e6)
            for i, d in enumerate(days)
        ],
        "TCS": [
            (d, 200.0 + i * 0.1, 201.0 + i * 0.1, 199.0 + i * 0.1, 200.2 + i * 0.1, 1.5e6)
            for i, d in enumerate(days)
        ],
        "WIPRO": [
            (d, 150.0 - i * 0.2, 151.0 - i * 0.2, 149.0 - i * 0.2, 149.8 - i * 0.2, 1.2e6)
            for i, d in enumerate(days)
        ],
        "HDFCBANK": [
            (d, 300.0 + i * 0.3, 301.0 + i * 0.3, 299.0 + i * 0.3, 300.5 + i * 0.3, 3e6)
            for i, d in enumerate(days)
        ],
        "COFORGE": [
            (d, 400.0 + i * 1.2, 402.0 + i * 1.2, 398.0 + i * 1.2, 401.0 + i * 1.2, 1e6)
            for i, d in enumerate(days)
        ],
        "PERSISTENT": [
            (d, 250.0 + i * 0.4, 251.0 + i * 0.4, 249.0 + i * 0.4, 250.3 + i * 0.4, 1e6)
            for i, d in enumerate(days)
        ],
        "OLDNAME": [
            (d, 120.0 + i * 2.0, 121.0 + i * 2.0, 119.0 + i * 2.0, 120.5 + i * 2.0, 1e6)
            for i, d in enumerate(days[:40])
        ],
    }
    for sym, bars in series.items():
        write_symbol(cat_dir, sym, bars)

    # Seed instrument_master.duckdb AND screener_v2.duckdb on matching schema.
    master_path = tmp_path / "instrument_master.duckdb"
    screener_path = tmp_path / "screener_v2.duckdb"
    for db_path in (master_path, screener_path):
        store = DuckDbInstrumentMasterStore(db_path)
        try:
            for sym, list_d, delist_d in (
                ("INFY", dt.date(2005, 1, 1), None),
                ("TCS", dt.date(2005, 1, 1), None),
                ("WIPRO", dt.date(2005, 1, 1), None),
                ("HDFCBANK", dt.date(2005, 1, 1), None),
                ("COFORGE", dt.date(2015, 1, 1), None),
                ("PERSISTENT", dt.date(2015, 1, 1), None),
                ("OLDNAME", dt.date(2015, 1, 1), dt.date(2024, 12, 1)),
            ):
                store.upsert_instrument(
                    Instrument(
                        instrument=sym,
                        isin=None,
                        exchange="NSE",
                        listing_date=list_d,
                        delisting_date=delist_d,
                        status="delisted" if delist_d else "active",
                    )
                )
            for sym, sector in (
                ("INFY", "Information Technology"),
                ("TCS", "Information Technology"),
                ("WIPRO", "Information Technology"),
                ("COFORGE", "Information Technology"),
                ("PERSISTENT", "Information Technology"),
                ("HDFCBANK", "Financial Services"),
            ):
                store.upsert_classification(
                    InstrumentClassification(
                        instrument=sym,
                        path=ClassificationPath(
                            macro_sector="Services",
                            sector=sector,
                            industry=sector,
                        ),
                        cap_bucket="large"
                        if sym in {"INFY", "TCS", "WIPRO", "HDFCBANK"}
                        else "mid",
                        indices=(),
                        themes=(),
                        as_of=dt.date(2024, 1, 1),
                    )
                )
            for sym, from_d, to_d in (
                ("COFORGE", dt.date(2020, 1, 1), None),
                ("PERSISTENT", dt.date(2022, 1, 1), None),
                ("OLDNAME", dt.date(2020, 1, 1), dt.date(2024, 12, 1)),
            ):
                store.upsert_index_membership(
                    IndexMembership(
                        index_id="NIFTY_MIDCAP_150",
                        instrument=sym,
                        from_date=from_d,
                        to_date=to_d,
                    )
                )
            for sym in ("INFY", "TCS", "WIPRO", "HDFCBANK"):
                store.upsert_index_membership(
                    IndexMembership(
                        index_id="NIFTY50",
                        instrument=sym,
                        from_date=dt.date(2010, 1, 1),
                        to_date=None,
                    )
                )
        finally:
            store.close()

    ev = DuckDbScreenerEvaluator(screener_path)
    try:
        # Sector IT PE median = 25 (INFY=18, TCS=25, WIPRO=30) -> INFY strictly below median.
        # Sector IT ROCE median = 28 (INFY=28, TCS=32, WIPRO=18) -> TCS strictly above median.
        ev.upsert_ratios(
            [
                FinancialRatios(
                    "INFY",
                    ASOF,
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
                    ASOF,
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
                    ASOF,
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
                    ASOF,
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
        prev_day = ASOF - dt.timedelta(days=1)
        ev.upsert_bar_metrics(
            [
                # Golden cross for INFY & COFORGE; death cross for TCS.
                {
                    "instrument": "INFY",
                    "trade_date": prev_day,
                    "timeframe": "1D",
                    "SMA50": Decimal("99"),
                    "SMA200": Decimal("100"),
                },
                {
                    "instrument": "INFY",
                    "trade_date": ASOF,
                    "timeframe": "1D",
                    "SMA50": Decimal("102"),
                    "SMA200": Decimal("100"),
                },
                {
                    "instrument": "COFORGE",
                    "trade_date": prev_day,
                    "timeframe": "1D",
                    "SMA50": Decimal("398"),
                    "SMA200": Decimal("400"),
                },
                {
                    "instrument": "COFORGE",
                    "trade_date": ASOF,
                    "timeframe": "1D",
                    "SMA50": Decimal("404"),
                    "SMA200": Decimal("400"),
                },
                {
                    "instrument": "TCS",
                    "trade_date": prev_day,
                    "timeframe": "1D",
                    "SMA50": Decimal("201"),
                    "SMA200": Decimal("200"),
                },
                {
                    "instrument": "TCS",
                    "trade_date": ASOF,
                    "timeframe": "1D",
                    "SMA50": Decimal("198"),
                    "SMA200": Decimal("200"),
                },
                {
                    "instrument": "WIPRO",
                    "trade_date": prev_day,
                    "timeframe": "1D",
                    "SMA50": Decimal("145"),
                    "SMA200": Decimal("150"),
                },
                {
                    "instrument": "WIPRO",
                    "trade_date": ASOF,
                    "timeframe": "1D",
                    "SMA50": Decimal("144"),
                    "SMA200": Decimal("150"),
                },
            ]
        )
    finally:
        ev.close()

    # Seed qvm.duckdb with raw snapshots (qvm_inputs) AND computed QvmScoreResult rows (qvm_scores).
    qvm_path = tmp_path / "qvm.duckdb"
    spec = QvmSpec.default_v1()
    prior_date = dt.date(2025, 2, 1)
    prior_inputs = [
        QvmSnapshotInput(
            "INFY",
            prior_date,
            Decimal("500000"),
            {
                "roce": Decimal("22"),
                "roe": Decimal("20"),
                "debt_to_equity": Decimal("0.2"),
                "pe": Decimal("24"),
                "pb": Decimal("6"),
                "ev_to_ebitda": Decimal("15"),
                "return_6m": Decimal("10"),
                "return_3m": Decimal("3"),
            },
        ),
        QvmSnapshotInput(
            "TCS",
            prior_date,
            Decimal("700000"),
            {
                "roce": Decimal("32"),
                "roe": Decimal("30"),
                "debt_to_equity": Decimal("0.1"),
                "pe": Decimal("26"),
                "pb": Decimal("8"),
                "ev_to_ebitda": Decimal("18"),
                "return_6m": Decimal("15"),
                "return_3m": Decimal("5"),
            },
        ),
        QvmSnapshotInput(
            "WIPRO",
            prior_date,
            Decimal("200000"),
            {
                "roce": Decimal("14"),
                "roe": Decimal("12"),
                "debt_to_equity": Decimal("0.3"),
                "pe": Decimal("28"),
                "pb": Decimal("4"),
                "ev_to_ebitda": Decimal("16"),
                "return_6m": Decimal("5"),
                "return_3m": Decimal("-2"),
            },
        ),
    ]
    prior_scores = {
        r.instrument: r for r in compute_qvm_scores(prior_inputs, spec=spec, as_of=prior_date)
    }
    curr_inputs = [
        QvmSnapshotInput(
            "INFY",
            ASOF,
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
            ASOF,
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
            ASOF,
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
    curr_scores = compute_qvm_scores(curr_inputs, spec=spec, as_of=ASOF, prior=prior_scores)
    qstore = DuckDbQvmStore(qvm_path)
    try:
        qstore.upsert_scores(list(prior_scores.values()) + curr_scores)
    finally:
        qstore.close()
    con = duckdb.connect(str(qvm_path))
    try:
        con.execute(
            "CREATE TABLE IF NOT EXISTS qvm_inputs ("
            "instrument VARCHAR NOT NULL, as_of DATE NOT NULL, mcap DECIMAL(18, 4) NOT NULL, "
            "metrics_json VARCHAR NOT NULL, PRIMARY KEY (instrument, as_of))"
        )
        for inp in [*prior_inputs, *curr_inputs]:
            con.execute(
                "INSERT OR REPLACE INTO qvm_inputs VALUES (?, ?, ?, ?)",
                [
                    inp.instrument,
                    inp.as_of,
                    inp.mcap,
                    json.dumps({k: str(v) for k, v in inp.metrics.items()}),
                ],
            )
    finally:
        con.close()

    return tmp_path


def test_09_sector_relative_value_end_to_end(
    seeded_data_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load("examples/screening/09_sector_relative_value.py")
    rc = mod.main(["--asof", ASOF.isoformat(), "--metric", "pe", "--format", "symbols"])
    assert rc == 0
    assert capsys.readouterr().out.strip().split() == ["INFY"]

    rc2 = mod.main(["--asof", ASOF.isoformat(), "--metric", "roce", "--format", "json"])
    assert rc2 == 0
    payload = json.loads(capsys.readouterr().out)
    assert [c["symbol"] for c in payload["candidates"]] == ["TCS"]


def test_10_ma_cross_by_index_end_to_end(
    seeded_data_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load("examples/screening/10_ma_cross_by_index.py")
    rc = mod.main(
        [
            "--index",
            "nifty50",
            "--direction",
            "golden",
            "--asof",
            ASOF.isoformat(),
            "--format",
            "symbols",
        ]
    )
    assert rc == 0
    assert capsys.readouterr().out.strip().split() == ["INFY"]

    rc2 = mod.main(
        [
            "--index",
            "nifty_midcap_150",
            "--direction",
            "golden",
            "--asof",
            ASOF.isoformat(),
            "--format",
            "symbols",
        ]
    )
    assert rc2 == 0
    assert capsys.readouterr().out.strip().split() == ["COFORGE"]

    rc3 = mod.main(
        [
            "--index",
            "nifty50",
            "--direction",
            "death",
            "--asof",
            ASOF.isoformat(),
            "--format",
            "symbols",
        ]
    )
    assert rc3 == 0
    assert capsys.readouterr().out.strip().split() == ["TCS"]


def test_11_qvm_buckets_end_to_end(
    seeded_data_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load("examples/screening/11_qvm_buckets.py")
    rc = mod.main(["--asof", ASOF.isoformat(), "--prior-asof", "2025-02-01", "--format", "json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    by_sym = {c["symbol"]: c for c in payload["candidates"]}
    assert by_sym["INFY"]["label"] == "High Quality Value Momentum"
    assert by_sym["INFY"]["contributions"]
    assert "high_durability_crossover" in by_sym["INFY"]["transition_flags"]
    assert by_sym["WIPRO"]["label"] == "Weak Fundamentals Laggard"


def test_12_catalog_browse_runs_preset(
    seeded_data_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load("examples/screening/12_catalog_browse.py")
    rc = mod.main(
        [
            "--preset",
            "relative_value_pe_below_sector_median",
            "--run",
            "--asof",
            ASOF.isoformat(),
            "--format",
            "symbols",
        ]
    )
    assert rc == 0
    assert capsys.readouterr().out.strip().split() == ["INFY"]


def test_11_midcap_momentum_rotation_honours_pit_membership(
    seeded_data_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load("examples/universes/11_midcap_momentum_rotation.py")
    rc = mod.main(
        [
            "--universe",
            "nifty_midcap_150",
            "--rebalance-dates",
            "2024-11-29,2025-02-28",
            "--lookback-bars",
            "10",
            "--top",
            "2",
            "--format",
            "json",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    rebs = payload["rebalances"]
    assert len(rebs) == 2
    assert "OLDNAME" in rebs[0]["universe"]
    assert "OLDNAME" not in rebs[1]["universe"]
    assert rebs[1]["selected"][0] == "COFORGE"


def test_catalog_preset_chain_runs_end_to_end(seeded_data_root: Path) -> None:
    chain_path = REPO_ROOT / "examples" / "screening" / "chains" / "catalog_preset_value.toml"
    chain = load_chain(chain_path)
    try:
        assert validate(chain) == []
    except CatalogError as exc:
        pytest.skip(f"tantra-strategies catalog not available: {exc}")
    result = run_chain(chain, catalog_dir=seeded_data_root / "catalog" / "1D" / "NSE")
    assert result.symbols == ["INFY"]
    assert result.weights == {"INFY": pytest.approx(1.0)}
