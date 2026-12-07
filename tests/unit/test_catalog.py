from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from tantra_examples import catalog


def test_load_named_uses_loader(monkeypatch, tmp_path):
    calls = {}

    def fake_find_catalog(strategies_dir=None, *, search_from=None, environ=None):
        calls["find"] = (strategies_dir, search_from)
        return tmp_path / "catalog.json"

    def fake_load_catalog_strategy(name, catalog_path):
        calls["load"] = (name, catalog_path)
        return SimpleNamespace(name=name, path=catalog_path)

    from tantra_examples.harness import loader

    monkeypatch.setattr(loader, "find_catalog", fake_find_catalog)
    monkeypatch.setattr(loader, "load_catalog_strategy", fake_load_catalog_strategy)

    res = catalog.load_named("equal_weight", strategies_dir=tmp_path, search_from=tmp_path / "here")
    assert res.name == "equal_weight"
    assert calls["find"] == (tmp_path, tmp_path / "here")
    assert calls["load"][0] == "equal_weight"
    assert calls["load"][1] == tmp_path / "catalog.json"


def test_load_named_defaults(monkeypatch, tmp_path):
    calls = {}

    def fake_find_catalog(strategies_dir=None, *, search_from=None, environ=None):
        calls["find"] = (strategies_dir, search_from)
        return tmp_path / "catalog.json"

    def fake_load_catalog_strategy(name, catalog_path):
        calls["load"] = (name, catalog_path)
        return SimpleNamespace(ok=True)

    from tantra_examples.harness import loader

    monkeypatch.setattr(loader, "find_catalog", fake_find_catalog)
    monkeypatch.setattr(loader, "load_catalog_strategy", fake_load_catalog_strategy)

    res = catalog.load_named("sma")
    assert res.ok is True
    assert calls["find"] == (None, None)
    assert calls["load"][0] == "sma"


def test_no_stale_honba_identifiers_in_package_or_pyproject() -> None:
    """Plan 0006 R3: no residual `honba` references in tantra_examples/ or pyproject.toml."""
    root = Path(__file__).resolve().parents[2]
    offenders: list[str] = []
    targets = [root / "pyproject.toml", *sorted((root / "tantra_examples").rglob("*.py"))]
    for path in targets:
        text = path.read_text(encoding="utf-8")
        if "honba" in text.lower():
            offenders.append(str(path.relative_to(root)))
    assert offenders == [], f"stale honba references found: {offenders}"


def test_harness_and_sdk_manifests_coexist_with_distinct_roles() -> None:
    """Plan 0006 R2: clarify kernel serde manifest vs SDK catalog manifest."""
    from tantra_strategies.manifest import StrategyManifest as SdkManifest

    from tantra_examples.harness.manifest import StrategyManifest as KernelManifest

    assert "driving_timeframe" in KernelManifest.model_fields
    assert "promotion_status" in SdkManifest.model_fields
    assert "driving_timeframe" not in SdkManifest.model_fields
    assert KernelManifest.__doc__ is not None
    assert "tantra_strategies.manifest" in KernelManifest.__doc__
