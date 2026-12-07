"""Plan 0005 Phase A (Red->Green): Unit tests for new screening, universe, strategy & chain APIs."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
from pathlib import Path

import pytest

from tantra_examples.harness.loader import CatalogError
from tantra_examples.pipeline import CatalogPresetScreener
from tantra_examples.pipeline.chain import load_chain, validate
from tantra_examples.screening.paths import find_qvm_db_path, find_screener_db_path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load(rel_path: str):
    path = REPO_ROOT / rel_path
    assert path.is_file(), f"expected example script {rel_path} to exist"
    spec = importlib.util.spec_from_file_location(f"plan0005_{path.stem}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize(
    "rel_path",
    [
        "examples/screening/09_sector_relative_value.py",
        "examples/screening/10_ma_cross_by_index.py",
        "examples/screening/11_qvm_buckets.py",
        "examples/screening/12_catalog_browse.py",
        "examples/universes/11_midcap_momentum_rotation.py",
        "examples/strategies/17_sector_rotation.py",
    ],
)
def test_new_scripts_support_help_flag(rel_path: str, capsys: pytest.CaptureFixture[str]) -> None:
    mod = _load(rel_path)
    with pytest.raises(SystemExit) as exc:
        mod.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "--format" in out


def test_find_db_paths_respect_env_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TANTRA_DATA_DIR", str(tmp_path))
    assert find_screener_db_path() is None
    assert find_qvm_db_path() is None

    (tmp_path / "screener_v2.duckdb").write_bytes(b"")
    (tmp_path / "qvm.duckdb").write_bytes(b"")
    assert find_screener_db_path() == (tmp_path / "screener_v2.duckdb").resolve()
    assert find_qvm_db_path() == (tmp_path / "qvm.duckdb").resolve()


def test_catalog_browse_lists_presets_without_database(capsys: pytest.CaptureFixture[str]) -> None:
    mod = _load("examples/screening/12_catalog_browse.py")
    rc = mod.main(["--category", "relative_value", "--format", "json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    ids = [p["id"] for p in payload["presets"]]
    assert "relative_value_pe_below_sector_median" in ids
    assert "relative_value_roce_above_sector_median" in ids


def test_missing_db_exits_cleanly_on_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TANTRA_DATA_DIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    for rel_path, argv in (
        ("examples/screening/09_sector_relative_value.py", ["--data-dir", str(tmp_path)]),
        ("examples/screening/10_ma_cross_by_index.py", ["--data-dir", str(tmp_path)]),
        ("examples/screening/11_qvm_buckets.py", ["--data-dir", str(tmp_path)]),
    ):
        mod = _load(rel_path)
        rc = mod.main(argv)
        err = capsys.readouterr().err
        assert rc == 1
        assert "Error:" in err


def test_catalog_preset_screener_manifest_and_chain_validates() -> None:
    manifest = CatalogPresetScreener.describe()
    assert manifest["id"] == "screen.catalog_preset"
    assert manifest["kind"] == "screen"
    assert "preset_id" in manifest["params"]

    chain_path = REPO_ROOT / "examples" / "screening" / "chains" / "catalog_preset_value.toml"
    assert chain_path.is_file(), f"missing chain TOML {chain_path}"
    chain = load_chain(chain_path)
    try:
        errors = validate(chain)
    except CatalogError as exc:
        pytest.skip(f"tantra-strategies catalog not available: {exc}")
    assert errors == []


def test_sector_rotation_strategy_runs_deterministically(
    capsys: pytest.CaptureFixture[str],
) -> None:
    mod = _load("examples/strategies/17_sector_rotation.py")
    res = mod.run(asof=dt.date(2025, 3, 1), top_sectors=1)
    assert res["selected_symbols"]
    assert res["orders_submitted"] > 0

    rc = mod.main(["--asof", "2025-03-01", "--format", "symbols"])
    assert rc == 0
    out = capsys.readouterr().out.strip().split()
    assert out == res["selected_symbols"]
