"""10 — Walk-forward optimization.

Runs a walk-forward optimizer that picks the SMA-lookback with the best
Sharpe-like objective on each training window and evaluates it on the next
validation window, then reports per-window stability.

Pitfalls::
    - Overfitting: optimizing on the full sample (rather than rolling
      train/validate windows) selects parameters that fit noise.
    - WFO still needs realistic costs: parameter sets that look great on gross
      returns can be net losers after STT + brokerage.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from tantra.display import Column, render

from tantra_examples import (
    Backtest,
    SampleInstruments,
    synthetic_bars,
    walk_forward_optimize,
)
from tantra_examples.cli import make_parser
from tantra_examples.output import add_output_args, resolve_output


def _sharpe_objective(bars: Sequence[Any], params: dict[str, Any]) -> float:
    """Return the backtest Sharpe for a given SMA lookback (as a float score)."""
    lookback = int(params["lookback"])
    backtest = Backtest(list(bars), initial_cash="500000.00")
    result = backtest.run(_make_sma_signal(lookback))
    return float(result.metrics.sharpe)


def _make_sma_signal(lookback: int) -> Any:
    from tantra_examples import SMA

    sma = SMA(lookback)

    def signal(index: int, bar: Any, position: Decimal) -> Decimal:
        del index
        sma.update(bar.close)
        if not sma.ready:
            return position
        if position == 0 and bar.close < sma.value:
            return Decimal("10")
        if position > 0 and bar.close > sma.value:
            return Decimal(0)
        return position

    return signal


def main(
    symbol: str = SampleInstruments.BANKNIFTY.value,
    days: int = 240,
    seed: int = 17,
    train_size: int = 120,
    validate_size: int = 40,
) -> dict[str, object]:
    bars = synthetic_bars(symbol, days=days, seed=seed)

    param_grid = [{"lookback": lookback} for lookback in (5, 10, 20)]
    results = walk_forward_optimize(
        bars,
        param_grid=param_grid,
        objective_fn=_sharpe_objective,
        train_size=train_size,
        validate_size=validate_size,
    )

    return {
        "instrument": symbol,
        "windows": len(results),
        "chosen_params": [window.params for window in results],
        "train_objectives": [window.train_objective for window in results],
        "validate_objectives": [window.validate_objective for window in results],
        "stable": all(result.params == results[0].params for result in results),
    }


def cli(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument(
        "--symbol", default=SampleInstruments.BANKNIFTY.value, help="Instrument symbol"
    )
    parser.add_argument("--days", type=int, default=240, help="Number of synthetic bars")
    parser.add_argument("--seed", type=int, default=17, help="Deterministic RNG seed")
    parser.add_argument("--train-size", type=int, default=120, help="Training window size")
    parser.add_argument("--validate-size", type=int, default=40, help="Validation window size")
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    res = main(
        symbol=args.symbol,
        days=args.days,
        seed=args.seed,
        train_size=args.train_size,
        validate_size=args.validate_size,
    )
    chosen = res["chosen_params"]
    trains = res["train_objectives"]
    vals = res["validate_objectives"]
    assert isinstance(chosen, list) and isinstance(trains, list) and isinstance(vals, list)
    rows = [
        {
            "window": idx + 1,
            "lookback": p["lookback"],
            "train_sharpe": tr,
            "val_sharpe": va,
        }
        for idx, (p, tr, va) in enumerate(zip(chosen, trains, vals, strict=True))
    ]
    render(
        rows,
        [
            Column("window", "Window", align="right", style="cyan"),
            Column("lookback", "Lookback", align="right", style="yellow"),
            Column(
                "train_sharpe",
                "Train Sharpe",
                align="right",
                style="green",
                fmt=lambda v: f"{v:.3f}",
            ),
            Column(
                "val_sharpe", "Val Sharpe", align="right", style="magenta", fmt=lambda v: f"{v:.3f}"
            ),
        ],
        opts.fmt,
        title=f"Walk-Forward Optimization ({args.symbol} | stable={res['stable']})",
        width=opts.width,
    )
    return 0


if __name__ == "__main__":
    sys.exit(cli())
