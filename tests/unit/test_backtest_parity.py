"""tests/unit/test_backtest_parity.py: Phase 8 backtest parity (golden vectors) and Gap 0012 checks.

Asserts:
- ``run_portfolio_backtest`` matches the pinned golden vector within ``1e-6``.
- ``FillRecord`` and ``OrderEvent`` expose ``Decimal`` quantity/price (zero floats).
- ``nse_equity_delivery_fill_cost`` delegates directly to the wheel's India cost schedule.
- ``run_portfolio_backtest`` and ``tantra.backtest.session.Tantra.backtest`` agree on fills
  and final equity on the same deterministic strategy.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import get_type_hints

import pytest
from tantra.backtest.session import Tantra
from tantra.base import Strategy
from tantra.indicators import Sma
from tantra.instrument import InstrumentId
from tantra.markets.india.costs import nse_equity_delivery_fill_cost as wheel_fill_cost
from tantra.order import OrderSide
from tantra.strategy import Strategy as CompiledStrategy

from tantra_examples.synthetic import trending_bars

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "tests" / "snapshots" / "backtest_parity_golden.json"
TOLERANCE = 1e-6


class _SmaCross(Strategy):
    """Inline SMA crossover mirroring the golden-vector run."""

    name = "sma_cross"
    warmup_bars = 30

    def __init__(self, fast: int = 10, slow: int = 30, symbol: str = "RELIANCE") -> None:
        super().__init__()
        self.fast = Sma(fast)
        self.slow = Sma(slow)
        self.symbol = symbol
        self.iid = InstrumentId(symbol, exchange="NSE")

    def on_bar(self, bar, ctx=None) -> None:
        if bar.instrument_id != self.iid:
            return
        fv = self.fast.update(bar.close)
        sv = self.slow.update(bar.close)
        if fv is None or sv is None:
            return
        position = self.position(self.iid)
        if fv > sv and position <= 0:
            self.buy(self.iid, 1)
        elif fv < sv and position > 0:
            self.sell(self.iid, position)


class _ParitySmaCross(Strategy):
    """Zero-warmup SMA crossover for ``run_portfolio_backtest``."""

    name = "parity_sma_cross"
    warmup_bars = 0

    def __init__(self, fast: int = 5, slow: int = 12, symbol: str = "RELIANCE") -> None:
        super().__init__()
        self.fast = Sma(fast)
        self.slow = Sma(slow)
        self.iid = InstrumentId(symbol, exchange="NSE")

    def on_bar(self, bar, ctx=None) -> None:
        if bar.instrument_id != self.iid:
            return
        fv = self.fast.update(bar.close)
        sv = self.slow.update(bar.close)
        if fv is None or sv is None:
            return
        pos = self.position(self.iid)
        if fv > sv and pos <= 0:
            self.buy(self.iid, 1)
        elif fv < sv and pos > 0:
            self.sell(self.iid, pos)


class _CompiledParitySmaCross(CompiledStrategy):
    """Compiled-strategy counterpart for ``tantra.backtest.session.Tantra.backtest``."""

    name = "parity_sma_cross"

    def __init__(self, fast: int = 5, slow: int = 12, symbol: str = "NSE:RELIANCE") -> None:
        super().__init__()
        self.fast = Sma(fast)
        self.slow = Sma(slow)
        self.symbol = symbol
        self.pos = 0

    def on_bar(self, bar) -> None:
        fv = self.fast.update(bar.close)
        sv = self.slow.update(bar.close)
        if fv is None or sv is None:
            return
        if fv > sv and self.pos <= 0:
            self.buy(self.symbol, 1)
            self.pos = 1
        elif fv < sv and self.pos > 0:
            self.sell(self.symbol, self.pos)
            self.pos = 0


def _load_backtest_module():
    spec = importlib.util.spec_from_file_location(
        "backtest_parity_probe",
        ROOT / "tantra_examples" / "backtest.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Register in sys.modules so dataclass field-annotation resolution in the loaded
    # module finds its own module (mirrors tests/unit/test_16_*.py).
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def backtest_module():
    return _load_backtest_module()


def test_python_backtest_matches_golden_within_tolerance(backtest_module):
    golden = json.loads(GOLDEN.read_text())
    expected = golden["expected"]

    start = dt.date.fromisoformat(golden["test_start"])
    end = dt.date.fromisoformat(golden["test_end"])
    bars = trending_bars(
        golden["symbol"],
        golden["bars"],
        start=start,
        base=2500.0,
        step=0.5,
        exchange=golden["exchange"],
    )

    strat = _SmaCross(fast=golden["fast"], slow=golden["slow"], symbol=golden["symbol"])
    run = backtest_module.run_portfolio_backtest(
        strat,
        bars,
        test_start=start,
        test_end=end,
        capital_minor=int(golden["capital_inr"] * 100),
    )
    m = run.metrics()
    mm = run.major_metrics()

    actual = {
        "final_equity": mm["final_equity"],
        "total_return": mm["final_equity"] - Decimal(str(golden["capital_inr"])),
        "max_drawdown_pct": m["max_drawdown_pct"],
        "sharpe": m["sharpe"],
        "n_fills": m["n_fills"],
    }

    for key in ("final_equity", "total_return", "max_drawdown_pct", "sharpe"):
        assert key in actual, key
        assert abs(Decimal(str(actual[key])) - Decimal(str(expected[key]))) <= TOLERANCE, (
            f"{key}: {actual[key]} != {expected[key]} (tol {TOLERANCE})"
        )
    assert actual["n_fills"] == expected["n_fills"]


def test_fill_and_order_records_have_zero_float_annotations(backtest_module):
    fill_hints = get_type_hints(backtest_module.FillRecord, localns=vars(backtest_module))
    order_hints = get_type_hints(backtest_module.OrderEvent, localns=vars(backtest_module))
    assert fill_hints["quantity"] is Decimal
    assert fill_hints["price"] is Decimal
    assert order_hints["quantity"] is Decimal
    for field_name, hint in {**fill_hints, **order_hints}.items():
        assert hint is not float, f"{field_name} must not be float"


def test_nse_equity_delivery_fill_cost_delegates_to_wheel(backtest_module):
    for side in (OrderSide.BUY, OrderSide.SELL):
        for qty, px in ((Decimal("10"), Decimal("2500.50")), (Decimal("0"), Decimal("100"))):
            got = backtest_module.nse_equity_delivery_fill_cost(side, qty, px)
            expected = wheel_fill_cost(side, qty, px).to_major()
            assert isinstance(got, Decimal)
            assert got == expected


def test_portfolio_backtest_matches_wheel_session_on_zero_warmup_strategy(backtest_module):
    start = dt.date(2025, 1, 1)
    bars = trending_bars("RELIANCE", 60, start=start, base=2500.0, step=1.5, exchange="NSE")
    end = dt.datetime.fromtimestamp(bars[-1].ts / 1e9, tz=dt.UTC).date()

    run = backtest_module.run_portfolio_backtest(
        _ParitySmaCross(),
        bars,
        test_start=start,
        test_end=end,
        capital_minor=10_000_000,
    )
    session_res = Tantra.backtest(
        _CompiledParitySmaCross(),
        symbol="RELIANCE",
        exchange="NSE",
        start=start,
        end=end,
        cash=100_000,
        bars=bars,
        as_of=start,
    ).run()

    mm = run.major_metrics()
    assert float(mm["final_equity"]) == pytest.approx(session_res.metrics["final_equity"], abs=1e-2)
    assert mm["n_fills"] == int(session_res.metrics["n_fills"])
