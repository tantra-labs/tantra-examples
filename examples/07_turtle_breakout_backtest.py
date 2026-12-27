"""07 — Turtle breakout backtest.

Backtests a 20/10-day Donchian-channel turtle on synthetic NIFTY data with the
shared bar-by-bar backtester and reports Sharpe, Sortino, Calmar, max drawdown,
win rate, and expectancy.

Pitfalls::
    - Cost & latency: backtests that ignore brokerage/STT overstate returns on
      high-turnover strategies (turtles trade often).
    - Look-ahead bias: the breakout uses only the *previous* N bars — including
      the current bar's high would leak the fill signal into the entry.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from decimal import Decimal

from tantra.display import Column, render

from tantra_examples import Backtest, Bar, SampleInstruments, synthetic_bars
from tantra_examples.cli import make_parser
from tantra_examples.output import add_output_args, format_inr, resolve_output

ENTRY_PERIOD = 20
EXIT_PERIOD = 10
QUANTITY = Decimal("10")


def main(
    symbol: str = SampleInstruments.NIFTY50.value,
    days: int = 300,
    seed: int = 42,
    capital: str = "1000000.00",
) -> dict[str, object]:
    bars = synthetic_bars(symbol, days=days, seed=seed)

    backtest = Backtest(bars, initial_cash=capital, costs_per_share="0.05")
    result = backtest.run(_make_turtle_signal())

    metrics = result.metrics
    return {
        "instrument": symbol,
        "bars": len(bars),
        "trades": len(result.trades),
        "final_equity": str(result.final_equity),
        "total_return": str(metrics.total_return),
        "sharpe": str(metrics.sharpe),
        "sortino": str(metrics.sortino),
        "calmar": str(metrics.calmar),
        "max_drawdown": str(metrics.max_drawdown),
        "win_rate": str(metrics.win_rate),
        "expectancy": str(metrics.expectancy),
    }


def _make_turtle_signal() -> Callable[[int, Bar, Decimal], Decimal]:
    """Return a fresh Donchian-channel signal (per-run state)."""
    highs: list[Decimal] = []
    lows: list[Decimal] = []

    def signal(index: int, bar: Bar, position: Decimal) -> Decimal:
        del index
        highs.append(bar.high)
        lows.append(bar.low)
        if len(highs) <= ENTRY_PERIOD:
            return position
        channel_high = max(highs[-ENTRY_PERIOD - 1 : -1])
        channel_low = min(lows[-EXIT_PERIOD - 1 : -1])
        if position == 0 and bar.close > channel_high:
            return QUANTITY
        if position > 0 and bar.close < channel_low:
            return Decimal(0)
        return position

    return signal


def cli(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument(
        "--symbol", default=SampleInstruments.NIFTY50.value, help="Instrument symbol"
    )
    parser.add_argument("--days", type=int, default=300, help="Number of synthetic bars")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")
    parser.add_argument("--capital", default="1000000.00", help="Initial capital in INR")
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    res = main(symbol=args.symbol, days=args.days, seed=args.seed, capital=args.capital)
    rows = [
        {"metric": k, "value": format_inr(v) if k == "final_equity" else str(v)}
        for k, v in res.items()
    ]
    render(
        rows,
        [Column("metric", "Metric", style="bold cyan"), Column("value", "Value", style="green")],
        opts.fmt,
        title=f"Turtle Breakout Backtest ({args.symbol})",
        width=opts.width,
    )
    return 0


if __name__ == "__main__":
    sys.exit(cli())
