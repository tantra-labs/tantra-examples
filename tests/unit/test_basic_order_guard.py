"""tests/unit/test_basic_order_guard.py: basics defer live gating to tantra-adapters."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from tantra.adapters.errors import AdapterError, AdapterNotFound
from tantra.instrument import InstrumentId
from tantra_adapters.common.live_gate import ALLOW_LIVE_ENV, LiveOrdersDisabled

ROOT = Path(__file__).resolve().parents[2] / "examples"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "basic" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_fake_always_runs_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ALLOW_LIVE_ENV, raising=False)
    for name in ("04_place_order_paper", "05_check_positions"):
        out = _load(name).run("fake")
        assert out["adapter"] == "fake"


@pytest.mark.parametrize("name", ["04_place_order_paper", "05_check_positions"])
def test_real_broker_fails_closed_at_adapter_gate(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ALLOW_LIVE_ENV, raising=False)
    mod = _load(name)
    with pytest.raises(AdapterError, match=ALLOW_LIVE_ENV) as exc_info:
        mod.run("dhan")
    assert isinstance(exc_info.value.__cause__, LiveOrdersDisabled)


@pytest.mark.parametrize("name", ["04_place_order_paper", "05_check_positions"])
def test_explicit_allow_live_false_overrides_env_opt_in(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ALLOW_LIVE_ENV, "1")
    mod = _load(name)
    with pytest.raises(AdapterError, match=ALLOW_LIVE_ENV) as exc_info:
        mod.run("dhan", allow_live=False)
    assert isinstance(exc_info.value.__cause__, LiveOrdersDisabled)


@pytest.mark.parametrize("name", ["04_place_order_paper", "05_check_positions"])
def test_unknown_adapter_resolves_through_registry(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ALLOW_LIVE_ENV, raising=False)
    mod = _load(name)
    with pytest.raises(AdapterNotFound):
        mod.run("not-a-registered-broker")


def test_position_after_buy_is_the_bought_instrument_not_the_first_row() -> None:
    mod = _load("05_check_positions")

    class Held:
        def __init__(self, instrument_id: InstrumentId) -> None:
            self.instrument_id = instrument_id

    positions = [Held(InstrumentId("INFY", "NSE")), Held(mod._RELIANCE)]
    assert mod._position_of(positions, mod._RELIANCE) is positions[1]
    assert mod._position_of(positions[:1], mod._RELIANCE) is None
