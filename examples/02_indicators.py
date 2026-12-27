"""02 — Indicators.

Computes a 20-day SMA and a 14-day RSI over a synthetic NIFTY series using
exact Decimal arithmetic, and reports the latest values plus the final SMA cross.

Pitfalls::
    - Indicator warm-up: SMA/RSI are undefined until the window fills; trading
      before ``ready`` uses meaningless values.
    - Float decay: RSI/EMA smoothing must stay in exact Decimal; a float in the
      smoothing path silently corrupts precision over long histories.
"""

from __future__ import annotations

import sys
from decimal import Decimal

from tantra.display import Column, render

from tantra_examples import RSI, SMA, SampleInstruments, synthetic_bars
from tantra_examples.cli import make_parser
from tantra_examples.output import add_output_args, resolve_output


def main(
    symbol: str = SampleInstruments.NIFTY50.value,
    days: int = 120,
    seed: int = 7,
    fast_period: int = 10,
    slow_period: int = 20,
    rsi_period: int = 14,
) -> dict[str, object]:
    bars = synthetic_bars(symbol, days=days, seed=seed, base_price_paise=24_000)

    fast = SMA(fast_period)
    slow = SMA(slow_period)
    rsi = RSI(rsi_period)
    crosses = 0
    for bar in bars:
        fast.update(bar.close)
        slow.update(bar.close)
        rsi.update(bar.close)
        if _crossed_above(fast, slow):
            crosses += 1

    return {
        "instrument": symbol,
        "bars": len(bars),
        "sma20": str(slow.value),
        "rsi14": str(rsi.value),
        "fast_crosses": crosses,
        "all_decimal": isinstance(slow.value, Decimal) and isinstance(rsi.value, Decimal),
    }


def _crossed_above(fast: SMA, slow: SMA) -> bool:
    fast_prev = fast.previous_value
    slow_prev = slow.previous_value
    return bool(
        fast_prev is not None
        and slow_prev is not None
        and fast_prev <= slow_prev
        and fast.value > slow.value
    )


def cli(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument(
        "--symbol", default=SampleInstruments.NIFTY50.value, help="Instrument symbol"
    )
    parser.add_argument("--days", type=int, default=120, help="Number of synthetic bars")
    parser.add_argument("--seed", type=int, default=7, help="Deterministic RNG seed")
    parser.add_argument("--fast", type=int, default=10, help="Fast SMA period")
    parser.add_argument("--slow", type=int, default=20, help="Slow SMA period")
    parser.add_argument("--rsi-period", type=int, default=14, help="RSI period")
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    res = main(
        symbol=args.symbol,
        days=args.days,
        seed=args.seed,
        fast_period=args.fast,
        slow_period=args.slow,
        rsi_period=args.rsi_period,
    )
    rows = [{"metric": k, "value": str(v)} for k, v in res.items()]
    render(
        rows,
        [Column("metric", "Metric", style="bold cyan"), Column("value", "Value", style="green")],
        opts.fmt,
        title=f"Decimal Indicators ({args.symbol})",
        width=opts.width,
    )
    return 0


if __name__ == "__main__":
    sys.exit(cli())
