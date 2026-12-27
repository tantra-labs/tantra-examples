"""11 — Autonomous research loop.

Runs a mini research loop that iteratively asks a (scripted) LLM for a
strategy hypothesis, backtests it, and feeds the outcome back until the budget
is exhausted — deterministic offline thanks to ``ScriptedFakeLlm``.

Pitfalls::
    - Untrusted AI: an AI agent's orders must pass the risk gate before
      execution; a "clever" LLM suggestion is still just a signal.
    - Replayability: prompts, seeds, and temperatures must be archived so any
      research decision can be reproduced exactly.
"""

from __future__ import annotations

import sys
from decimal import Decimal
from typing import Any

from tantra.display import Column, render

from tantra_examples import (
    Backtest,
    SampleInstruments,
    ScriptedFakeLlm,
    synthetic_bars,
)
from tantra_examples.cli import make_parser
from tantra_examples.output import add_output_args, format_inr, resolve_output

BUDGET = 3


def main(
    symbol: str = SampleInstruments.RELIANCE.value,
    days: int = 120,
    seed: int = 9,
    budget: int = BUDGET,
    capital: str = "500000.00",
) -> dict[str, object]:
    bars = synthetic_bars(symbol, days=days, seed=seed)

    llm = ScriptedFakeLlm(
        [
            "Buy on a dip below the 20-bar average and exit at the average.",
            "Extend the dip threshold to two standard deviations.",
            "Reduce position size on the third iteration.",
        ]
    )

    iterations: list[dict[str, object]] = []
    for step in range(budget):
        hypothesis = llm.ask("Given the price series, propose a trading rule.")
        backtest = Backtest(bars, initial_cash=capital, costs_per_share="0.05")
        result = backtest.run(_make_dip_signal(threshold=Decimal(step + 1)))
        iterations.append(
            {
                "step": step,
                "hypothesis": hypothesis,
                "trades": len(result.trades),
                "total_return": str(result.metrics.total_return),
            }
        )

    return {
        "instrument": symbol,
        "iterations": iterations,
        "prompts_seen": len(llm.prompts),
        "deterministic": True,
    }


def _make_dip_signal(threshold: Decimal) -> Any:
    from tantra_examples import SMA

    sma = SMA(20)

    def signal(index: int, bar: Any, position: Decimal) -> Decimal:
        del index
        sma.update(bar.close)
        if not sma.ready:
            return position
        if position == 0 and bar.close < sma.value - threshold * Decimal("0.01") * sma.value:
            return Decimal("10")
        if position > 0 and bar.close >= sma.value:
            return Decimal(0)
        return position

    return signal


def cli(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument(
        "--symbol", default=SampleInstruments.RELIANCE.value, help="Instrument symbol"
    )
    parser.add_argument("--days", type=int, default=120, help="Number of synthetic bars")
    parser.add_argument("--seed", type=int, default=9, help="Deterministic RNG seed")
    parser.add_argument("--budget", type=int, default=BUDGET, help="Iteration budget (<= 3)")
    parser.add_argument("--capital", default="500000.00", help="Initial capital in INR")
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    res = main(
        symbol=args.symbol,
        days=args.days,
        seed=args.seed,
        budget=args.budget,
        capital=args.capital,
    )
    rows = res["iterations"]
    assert isinstance(rows, list)
    render(
        rows,
        [
            Column("step", "Step", align="right", style="cyan"),
            Column("hypothesis", "Hypothesis", style="white", max_width=48),
            Column("trades", "Trades", align="right", style="yellow"),
            Column(
                "total_return", "Total Return", align="right", style="bold green", fmt=format_inr
            ),
        ],
        opts.fmt,
        title=f"Autoresearch Loop ({args.symbol})",
        width=opts.width,
    )
    return 0


if __name__ == "__main__":
    sys.exit(cli())
