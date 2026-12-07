"""strategies/07_declarative_long_short: a Jesse-style long/short SMA crossover.

``tantra.declarative.DeclarativeStrategy`` replaces the ``on_bar`` body with small rule hooks:

* ``should_long(bar)`` / ``should_short(bar)``: open a position when flat and idle;
* ``go_long(bar)`` / ``go_short(bar)``: return ``Entry(quantity, stop_loss, take_profit)``;
* ``should_exit(bar)``: flatten an open position at market.

The framework sends the market entry, and after the *entry fill* it submits the protective
orders sized to the filled quantity: for a long a stop-market sell at ``stop_loss`` and a
limit sell at ``take_profit``; for a short a stop-market buy and a limit buy. This example
crosses SMA(5) over SMA(20) on a synthetic rise-then-fall series, so it takes one long and
one short, and the report lists each entry with the levels it declared.

Known limitations (core ``DeclarativeStrategy``)
------------------------------------------------
* While protective orders rest, ``busy()`` is true, so ``should_exit`` is not consulted;
  exits then come from the stop or the target themselves.
* There is no automatic OCO cancel yet: the stop and the target are independent orders.
  The tiny harness below plays the exchange (it triggers resting orders from the bar range
  and cancels the sibling); the strategy class itself does not.

``tantra_examples.harness.testing.replay`` is not used because it fills every intent, including
resting stops and limits, at once at the bar close. Here only market orders fill at the
close; stops and limits fill when a later bar's range touches their level.

Run::

    python examples/strategies/07_declarative_long_short.py
    python examples/strategies/07_declarative_long_short.py --stop-pct 0.02 --target-pct 0.05

Pitfalls::

    - Entries fill at the signal close: _simulate fills market orders at b.close, the bar whose
      close produced the cross, and the stop and target levels are derived from that same close.
      That is trading the close.
    - Perfect exits: a resting stop or limit fills exactly at its level once a later bar's range
      touches it (_triggered returns the level). A bar that gaps through a stop would fill at its
      open, worse. If both are touched in one bar the order is unknowable from daily data; the
      harness comment says stops are checked first.
    - Shorting is unrealistic for delivery equity: go_short sells without owning. Holding a short
      past the session needs F&O or SLB in India, and borrow and margin are not modelled.
    - Made to fit: _closes builds flat, then a rally, then a sell-off so exactly one golden and one
      death cross occur. Two trades on a hand-shaped path show the mechanics, not an edge.
    - Known limits stated above: no automatic OCO and busy() hides should_exit while protective
      orders rest. Live, an unlinked stop and target can both fill and leave an unintended opposite
      position.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from decimal import Decimal
from typing import Any, override

from tantra.bar import Bar
from tantra.context import LedgerContext
from tantra.declarative import DeclarativeStrategy, Entry
from tantra.indicators import Sma
from tantra.instrument import InstrumentId
from tantra.order import OrderIntent, OrderSide, OrderType
from tantra.trade import Trade

from tantra_examples.cli import run_example
from tantra_examples.harness.testing import ReplayResult
from tantra_examples.jsonable import jsonable
from tantra_examples.synthetic import bar
from tantra_examples.synthetic import weekdays as weekdays_func

__all__ = ["main", "run"]

SYMBOL = "RELIANCE"
IID = InstrumentId(SYMBOL, "NSE")


def _d(val: Decimal | float | int) -> Decimal:
    return val if isinstance(val, Decimal) else Decimal(str(val))


class LongShortCrossover(DeclarativeStrategy):
    """SMA(fast) crossing SMA(slow): long on a cross up, short on a cross down."""

    name = "declarative_long_short"

    def __init__(
        self,
        fast: int = 5,
        slow: int = 20,
        quantity: Decimal | float = Decimal("10"),
        stop_pct: Decimal | float = Decimal("0.03"),
        target_pct: Decimal | float = Decimal("0.06"),
    ) -> None:
        self.fast, self.slow = Sma(fast), Sma(slow)
        self.quantity = _d(quantity)
        self.stop_pct = _d(stop_pct)
        self.target_pct = _d(target_pct)
        self.entries: list[dict[str, Any]] = []
        self._prev_gap: Decimal | None = None
        self._cross = 0  # +1 fast crossed above slow on this bar, -1 below, 0 neither

    @override
    def on_bar(self, bar: Bar, ctx: Any = None) -> None:
        fast, slow = self.fast.update(bar.close), self.slow.update(bar.close)
        self._cross = 0
        if fast is not None and slow is not None:
            gap = fast - slow
            if self._prev_gap is not None and self._prev_gap <= 0 < gap:
                self._cross = 1
            elif self._prev_gap is not None and self._prev_gap >= 0 > gap:
                self._cross = -1
            self._prev_gap = gap
        super().on_bar(bar, ctx)  # the facade evaluates the rules below

    @override
    def should_long(self, bar: Bar) -> bool:
        return self._cross > 0

    @override
    def should_short(self, bar: Bar) -> bool:
        return self._cross < 0

    @override
    def go_long(self, bar: Bar) -> Entry:
        entry = Entry(
            self.quantity,
            stop_loss=bar.close * (Decimal("1") - self.stop_pct),
            take_profit=bar.close * (Decimal("1") + self.target_pct),
        )
        self._record("buy", bar, entry)
        return entry

    @override
    def go_short(self, bar: Bar) -> Entry:
        entry = Entry(
            self.quantity,
            stop_loss=bar.close * (Decimal("1") + self.stop_pct),
            take_profit=bar.close * (Decimal("1") - self.target_pct),
        )
        self._record("sell", bar, entry)
        return entry

    def _record(self, side: str, bar: Bar, entry: Entry) -> None:
        self.entries.append(
            {
                "side": side,
                "date": dt.datetime.fromtimestamp(bar.ts / 1e9, dt.UTC).date(),
                "price": bar.close,
                "quantity": entry.quantity,
                "stop_loss": entry.stop_loss,
                "take_profit": entry.take_profit,
            }
        )


def _closes(bars: int) -> list[float]:
    """Flat, then a rally, then a sell-off: one golden cross and one death cross."""
    flat, up = bars // 4, bars // 4
    out = [100.0] * flat
    out += [100.0 + 1.5 * (i + 1) for i in range(up)]
    peak = out[-1]
    out += [peak - 2.0 * (i + 1) for i in range(bars - flat - up)]
    return out


def _triggered(intent: OrderIntent, b: Bar) -> Decimal | None:
    """Fill price if the bar's range reaches a resting stop / limit, else ``None``."""
    sell = intent.side is OrderSide.SELL
    if intent.order_type is OrderType.STOP_MARKET:
        level = intent.trigger_price
        if level is None:
            return None
        hit = b.low <= level if sell else b.high >= level
    else:  # LIMIT
        level = intent.price
        if level is None:
            return None
        hit = b.high >= level if sell else b.low <= level
    return level if hit else None


def _simulate(
    strategy: DeclarativeStrategy, bars: list[Bar], cash: Decimal | float
) -> ReplayResult:
    """Market orders fill at the bar close; resting stops/limits when a later bar touches them."""
    ledger = LedgerContext(cash=_d(cash))
    strategy.bind(ledger)
    result = ReplayResult()
    resting: list[OrderIntent] = []

    def fill(intent: OrderIntent, price: Decimal, ts: int) -> None:
        trade = Trade(intent.instrument_id, intent.side, intent.quantity, price, ts)
        result.fills.append(trade)
        strategy.handle_fill(trade)

    strategy.on_start()
    for b in bars:
        ledger.set_now(b.ts)
        for intent in list(resting):  # stops are checked first (pessimistic ordering)
            if intent not in resting:
                continue
            price = _triggered(intent, b)
            if price is not None:
                resting.remove(intent)
                for sibling in resting:  # harness-level OCO: the strategy does not cancel
                    ledger.release(sibling)
                resting.clear()
                fill(intent, price, b.ts)
        strategy.on_bar(b)
        for intent in strategy.drain_intents():
            result.intents.append(intent)
            if intent.order_type is OrderType.MARKET:
                fill(intent, b.close, b.ts)
            else:
                resting.append(intent)
    strategy.on_stop()
    return result


def run(
    bars: int = 120,
    fast: int = 5,
    slow: int = 20,
    quantity: Decimal | float = Decimal("10"),
    stop_pct: Decimal | float = Decimal("0.03"),
    target_pct: Decimal | float = Decimal("0.06"),
) -> dict[str, Any]:
    """Run the strategy on synthetic bars and return a JSON-serializable report."""
    days = weekdays_func(dt.date(2026, 1, 1), bars)
    closes = _closes(bars)
    series = [
        bar(SYMBOL, d, closes[i - 1] if i else closes[0], close=closes[i])
        for i, d in enumerate(days)
    ]
    quantity_d = _d(quantity)
    stop_pct_d = _d(stop_pct)
    target_pct_d = _d(target_pct)
    strat = LongShortCrossover(fast, slow, quantity_d, stop_pct_d, target_pct_d)
    result = _simulate(strat, series, cash=Decimal("1000000"))

    return {
        "strategy": {
            "name": strat.name,
            "warmup_bars": strat.warmup_bars,
            "params": {
                "fast": fast,
                "slow": slow,
                "quantity": str(quantity_d),
                "stop_pct": str(stop_pct_d),
                "target_pct": str(target_pct_d),
            },
        },
        "config": {
            "bars": bars,
            "fast": fast,
            "slow": slow,
            "quantity": str(quantity_d),
            "stop_pct": str(stop_pct_d),
            "target_pct": str(target_pct_d),
            "symbol": SYMBOL,
        },
        "entries": jsonable(strat.entries),
        "result": jsonable(result),
    }


def _add_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--bars", type=int, default=120, help="number of synthetic bars")
    parser.add_argument("--fast", type=int, default=5, help="fast SMA period")
    parser.add_argument("--slow", type=int, default=20, help="slow SMA period")
    parser.add_argument("--quantity", type=Decimal, default=Decimal("10"), help="shares per entry")
    parser.add_argument(
        "--stop-pct", type=Decimal, default=Decimal("0.03"), help="stop distance (fraction)"
    )
    parser.add_argument(
        "--target-pct", type=Decimal, default=Decimal("0.06"), help="target distance (fraction)"
    )


def main(argv: list[str] | None = None) -> int:
    return run_example(run, __doc__, _add_args, argv=argv)


if __name__ == "__main__":
    sys.exit(main())
