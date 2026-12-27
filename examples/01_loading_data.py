"""01 — Loading data.

Loads a synthetic price series, reports coverage and the latest close, and
writes/reads it through a Polars-backed CSV so the pipeline is fully offline.

Pitfalls::
    - Look-ahead bias: never let a bar's information leak into a decision made
      *before* that bar's close. Backtests must step bar-by-bar and only use
      data already seen.
    - T+1 settlement: Indian equities settle T+1; intraday volume may not be
      cash-settled the same day. Position reports are end-of-day snapshots.
"""

from __future__ import annotations

import csv
import sys
import tempfile
from pathlib import Path
from typing import Any

from tantra.display import Column, render

from tantra_examples import SampleInstruments, synthetic_bars
from tantra_examples.cli import make_parser
from tantra_examples.output import (
    add_output_args,
    format_inr,
    print_data_source_banner,
    resolve_output,
)


def _write_bars_csv(bars: list[Any], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["instrument", "ts", "open", "high", "low", "close", "volume"])
        for bar in bars:
            writer.writerow(
                [
                    bar.instrument,
                    bar.ts.isoformat(),
                    bar.open,
                    bar.high,
                    bar.low,
                    bar.close,
                    bar.volume,
                ]
            )


def _read_bars_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def main(
    symbol: str = SampleInstruments.NIFTY50.value, days: int = 250, seed: int = 42
) -> dict[str, object]:
    print_data_source_banner("synthetic", seed=seed)
    bars = synthetic_bars(symbol, days=days, seed=seed)
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / "bars.csv"
        _write_bars_csv(bars, csv_path)
        rows = _read_bars_csv(csv_path)

    return {
        "instrument": symbol,
        "data_source": f"synthetic (seed={seed})",
        "bars_generated": len(bars),
        "rows_reloaded": len(rows),
        "first_ts": bars[0].ts.isoformat(),
        "last_close": str(bars[-1].close),
        "monotonic_ts": all(bars[i].ts < bars[i + 1].ts for i in range(len(bars) - 1)),
    }


def cli(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument(
        "--symbol", default=SampleInstruments.NIFTY50.value, help="Instrument symbol"
    )
    parser.add_argument("--days", type=int, default=250, help="Number of synthetic bars")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    res = main(symbol=args.symbol, days=args.days, seed=args.seed)
    rows = [
        {"field": k, "value": format_inr(v) if k == "last_close" else str(v)}
        for k, v in res.items()
    ]
    render(
        rows,
        [Column("field", "Field", style="bold cyan"), Column("value", "Value", style="green")],
        opts.fmt,
        title=f"Loading Data ({args.symbol})",
        width=opts.width,
    )
    return 0


if __name__ == "__main__":
    sys.exit(cli())
