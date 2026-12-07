"""strategies/14_partial_fill_handling: partial fill and order event unit tests."""

from __future__ import annotations

import importlib.util
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Protocol, cast

import pytest
from tantra.bar import Bar
from tantra.instrument import InstrumentId
from tantra.order import OrderSide
from tantra.trade import Trade

_PATH = (
    Path(__file__).resolve().parents[2] / "examples" / "strategies" / "14_partial_fill_handling.py"
)


class PartialFillStrategyProtocol(Protocol):
    filled_quantity: Decimal
    remaining_quantity: Decimal
    active_order_id: str | None
    active_order_qty: Decimal
    active_order_price: Decimal | None
    events_log: list[dict[str, object]]

    def on_fill(self, fill: Trade) -> None: ...
    def modify_order(
        self, bar: Bar, new_price: Decimal | float, new_qty: Decimal | float
    ) -> None: ...


class PartialFillStrategyConstructor(Protocol):
    def __call__(
        self,
        target_quantity: Decimal | float = ...,
        modify_threshold: Decimal | float = ...,
    ) -> PartialFillStrategyProtocol: ...


class ExampleModule(Protocol):
    PartialFillStrategy: PartialFillStrategyConstructor

    def run(
        self,
        bars: int = ...,
        target_quantity: Decimal | float = ...,
        modify_threshold: Decimal | float = ...,
    ) -> dict[str, object]: ...

    def main(self, argv: list[str] | None = None) -> int: ...


@pytest.fixture(scope="module")
def example() -> ExampleModule:
    spec = importlib.util.spec_from_file_location("partial_fill_handling", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["partial_fill_handling"] = module
    spec.loader.exec_module(module)
    return cast(ExampleModule, cast(object, module))


def test_run_returns_expected_structure(example: ExampleModule) -> None:
    result = example.run(bars=20, target_quantity=Decimal("20"))
    assert set(result.keys()) == {"strategy", "config", "result"}
    strat = cast(dict[str, object], result["strategy"])
    cfg = cast(dict[str, object], result["config"])
    assert strat["name"] == "partial_fill_handling"
    assert cfg["target_quantity"] == Decimal("20")
    res = cast(dict[str, object], result["result"])
    assert "order_events" in res
    assert "filled_quantity" in res
    assert "remaining_quantity" in res


def test_order_events_captured_in_run(example: ExampleModule) -> None:
    result = example.run(bars=20, target_quantity=Decimal("15"))
    res = cast(dict[str, object], result["result"])
    events = cast(list[dict[str, object]], res["order_events"])
    assert len(events) >= 2
    event_types: list[str] = [str(e.get("event_type", "")) for e in events]
    assert "SUBMITTED" in event_types
    assert "ACCEPTED" in event_types


def test_partial_fill_and_cumulative_accounting(example: ExampleModule) -> None:
    strat: PartialFillStrategyProtocol = example.PartialFillStrategy(target_quantity=Decimal("100"))
    inst = InstrumentId("RELIANCE", "NSE")

    # First partial fill: 30 shares
    fill1 = Trade(inst, OrderSide.BUY, Decimal("30"), Decimal("2500"), 1000, "ord-1")
    strat.on_fill(fill1)
    assert strat.filled_quantity == Decimal("30")
    assert strat.remaining_quantity == Decimal("70")
    last_event = strat.events_log[-1]
    assert last_event["event_type"] == "PARTIAL_FILL"

    # Second partial fill: 40 shares
    fill2 = Trade(inst, OrderSide.BUY, Decimal("40"), Decimal("2505"), 2000, "ord-1")
    strat.on_fill(fill2)
    assert strat.filled_quantity == Decimal("70")
    assert strat.remaining_quantity == Decimal("30")
    last_event = strat.events_log[-1]
    assert last_event["event_type"] == "PARTIAL_FILL"

    # Final fill: 30 shares
    fill3 = Trade(inst, OrderSide.BUY, Decimal("30"), Decimal("2510"), 3000, "ord-1")
    strat.on_fill(fill3)
    assert strat.filled_quantity == Decimal("100")
    assert strat.remaining_quantity == Decimal("0")
    last_event = strat.events_log[-1]
    assert last_event["event_type"] == "FILLED"


def test_order_modification_flow(example: ExampleModule) -> None:
    strat: PartialFillStrategyProtocol = example.PartialFillStrategy(target_quantity=Decimal("50"))
    dummy_bar = Bar(
        InstrumentId("RELIANCE", "NSE"),
        1000,
        Decimal("2500"),
        Decimal("2505"),
        Decimal("2495"),
        Decimal("2500"),
        Decimal("1000"),
    )
    strat.active_order_id = "initial-1"
    strat.active_order_qty = Decimal("50")
    strat.active_order_price = Decimal("2490")

    strat.modify_order(dummy_bar, new_price=Decimal("2502"), new_qty=Decimal("50"))

    event_types: list[str] = [str(e.get("event_type", "")) for e in strat.events_log]
    assert "CANCELLED" in event_types
    assert "MODIFIED" in event_types
    assert strat.active_order_price == Decimal("2502")


def test_main_happy_path_returns_zero(
    example: ExampleModule, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out: Path = tmp_path / "partial_fill.json"
    assert example.main(["--out", str(out)]) == 0
    stdout: str = capsys.readouterr().out
    file_json = cast(dict[str, object], json.loads(out.read_text()))
    strat = cast(dict[str, object], file_json["strategy"])
    assert strat["name"] == "partial_fill_handling"
    assert "partial_fill_handling" in stdout
