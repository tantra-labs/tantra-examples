"""Plan 0005 Phase B: Verify DuckDB SQL in pipeline/ and screening/ uses bind parameters."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tantra_examples.pipeline import screeners as pipe_screeners
from tantra_examples.pipeline.reporting import add_report_columns
from tantra_examples.screening import (
    common as screen_common,
)
from tantra_examples.screening import (
    graham,
    momentum,
    swing,
    value,
)
from tantra_examples.screening import (
    paths as screen_paths,
)
from tests.unit.conftest import SCREEN_ASOF, sessions, write_symbol

REPO_ROOT = Path(__file__).resolve().parents[2]
_SQL_MODULES = [
    REPO_ROOT / "tantra_examples" / "pipeline" / "screeners.py",
    REPO_ROOT / "tantra_examples" / "pipeline" / "reporting.py",
    REPO_ROOT / "tantra_examples" / "screening" / "common.py",
    REPO_ROOT / "tantra_examples" / "screening" / "paths.py",
    REPO_ROOT / "tantra_examples" / "screening" / "value.py",
    REPO_ROOT / "tantra_examples" / "screening" / "momentum.py",
    REPO_ROOT / "tantra_examples" / "screening" / "graham.py",
    REPO_ROOT / "tantra_examples" / "screening" / "swing.py",
]

# Dynamic value/path interpolations that must use ? or $name bind parameters instead of f-strings.
_FORBIDDEN_SNIPPETS = (
    "_asof_clause",
    "stale_price_sql",
    "read_parquet('{",
    "read_parquet({",
    "ATTACH '{",
    "'{asof",
    "'{train_start",
    "'{cutoff",
    "'{lookback_start",
    "'{floor",
    "LIMIT {top}",
    "ROWS BETWEEN {window",
    "rn <= {window}",
    "rn <= {lookback_days}",
    'symbol IN ("',
    "<= {max_",
    ">= {min_",
    "<= {effective_",
    ">= {threshold_div}",
    ">= -{abs(",
)


def test_no_asof_clause_helper_and_no_value_interpolation_in_sql() -> None:
    assert not hasattr(pipe_screeners, "_asof_clause")
    assert not hasattr(screen_common, "stale_price_sql")

    for path in _SQL_MODULES:
        src = path.read_text(encoding="utf-8")
        for snippet in _FORBIDDEN_SNIPPETS:
            assert snippet not in src, f"{path.name} still contains SQL interpolation {snippet!r}"

        # Also assert no con.execute(...) / duckdb.execute(...) is passed an inline f-string.
        tree = ast.parse(src, filename=str(path))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "execute"
                and node.args
            ):
                assert not isinstance(node.args[0], ast.JoinedStr), (
                    f"{path.name}:{node.lineno} passes an f-string directly to .execute()"
                )


def test_parameterized_paths_and_symbols_tolerate_apostrophe(
    tmp_path: Path, fund, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A directory with an apostrophe in its name breaks non-parameterized read_parquet('{path}')
    # and ATTACH '{db}' queries, while bind parameters handle it cleanly.
    weird_root = tmp_path / "trader's_data"
    cat_dir = weird_root / "catalog" / "1D" / "NSE"
    cat_dir.mkdir(parents=True)
    days = sessions(SCREEN_ASOF, 300)
    rel_bars = [
        (d, 100.0 + i * 0.2, 101.0 + i * 0.2, 99.0 + i * 0.2, 100.0 + i * 0.2, 1e6)
        for i, d in enumerate(days)
    ]
    flat_bars = [(d, 100.0, 101.0, 99.0, 100.0, 1e6) for d in days]
    write_symbol(cat_dir, "RELIANCE", rel_bars)
    write_symbol(cat_dir, "FLAT", flat_bars)

    latest = screen_paths.get_latest_market_date(cat_dir)
    assert latest == SCREEN_ASOF

    sma_res = pipe_screeners.latest_close_and_sma(cat_dir, "RELIANCE", SCREEN_ASOF, window=50)
    assert sma_res is not None and sma_res[2] == 300

    adv = pipe_screeners.average_daily_turnover(
        cat_dir, ["RELIANCE"], SCREEN_ASOF, lookback_days=20
    )
    assert "RELIANCE" in adv

    vol = pipe_screeners.realized_volatility(cat_dir, ["RELIANCE"], SCREEN_ASOF, window=20)
    assert "RELIANCE" in vol

    weird_db = weird_root / "bob's_fundamentals.duckdb"
    fund.path.rename(weird_db)
    for mod in (value, momentum, graham):
        monkeypatch.setattr(mod, "find_duckdb_path", lambda: weird_db)

    # All screeners run cleanly against apostrophe-containing paths.
    value.screen_value_and_dividend(cat_dir, SCREEN_ASOF, train_years=2, top=5)
    momentum.screen_multibaggers(cat_dir, SCREEN_ASOF, train_years=2, min_return_1y=5.0, top=5)
    graham.screen_intelligent_investor(cat_dir, SCREEN_ASOF, train_years=2, top=5)
    graham.screen_net_net(cat_dir, SCREEN_ASOF, train_years=2, top=5)
    swing.screen_swing_setups(cat_dir, SCREEN_ASOF, universe="all", min_grade="C", top=5)

    reported = add_report_columns(
        [{"symbol": "RELIANCE", "close": 160.0, "asof_date": SCREEN_ASOF.isoformat()}],
        ["roce_pct"],
        db_path=weird_db,
    )
    assert len(reported) == 1
