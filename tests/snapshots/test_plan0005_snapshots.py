"""Plan 0005 Phase A: Deterministic snapshot assertions for new screening/ anduniverse/ examples."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
from pathlib import Path

from tests.integration.test_plan0005_screening_integration import (  # noqa: F401
    ASOF,
    seeded_data_root,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load(rel_path: str):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(f"plan0005_snap_{path.stem}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_plan0005_golden_outputs_are_deterministic(seeded_data_root: Path) -> None:  # noqa: F811
    s09 = _load("examples/screening/09_sector_relative_value.py").run(asof=ASOF, metric="pe")
    assert [c["symbol"] for c in s09["candidates"]] == ["INFY"]

    s10 = _load("examples/screening/10_ma_cross_by_index.py").run(
        index="nifty50", direction="golden", asof=ASOF
    )
    assert [c["symbol"] for c in s10["candidates"]] == ["INFY"]

    s11 = _load("examples/screening/11_qvm_buckets.py").run(
        asof=ASOF, prior_asof=dt.date(2025, 2, 1)
    )
    assert [(c["symbol"], c["label"]) for c in s11["candidates"]] == [
        ("INFY", "High Quality Value Momentum"),
        ("TCS", "Expensive Quality Turnaround"),
        ("WIPRO", "Weak Fundamentals Laggard"),
    ]

    s12 = _load("examples/screening/12_catalog_browse.py").run(
        preset_id="relative_value_roce_above_sector_median", asof=ASOF
    )
    assert [c["symbol"] for c in s12["candidates"]] == ["TCS"]

    u11 = _load("examples/universes/11_midcap_momentum_rotation.py").run_rotation(
        universe="nifty_midcap_150",
        rebalance_dates=[dt.date(2024, 11, 29), dt.date(2025, 2, 28)],
        lookback_bars=10,
        top=1,
        data_dir=seeded_data_root,
    )
    assert u11["rebalances"][0]["universe"] == ["COFORGE", "OLDNAME", "PERSISTENT"]
    assert u11["rebalances"][1]["universe"] == ["COFORGE", "PERSISTENT"]
    assert u11["rebalances"][1]["selected"] == ["COFORGE"]

    st17 = _load("examples/strategies/17_sector_rotation.py").run(asof=ASOF, top_sectors=1)
    # Deterministic golden replay
    st17_repeat = _load("examples/strategies/17_sector_rotation.py").run(asof=ASOF, top_sectors=1)
    assert json.dumps(st17, sort_keys=True, default=str) == json.dumps(
        st17_repeat, sort_keys=True, default=str
    )
