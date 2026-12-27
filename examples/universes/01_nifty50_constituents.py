"""01_nifty50_constituents: resolve a static named universe and print its members.

Universe resolution, no strategy: ``resolve_universe()`` is the single entry-point
for any named universe and returns a ``list[InstrumentId]``. Runs offline and
deterministically against the universe map bundled with Tantra — no adapter, no
network.

Run::

    python examples/universes/01_nifty50_constituents.py

Pitfalls::

    - Today's list only: resolve_universe("nifty50") without as_of returns a static tuple of
      current members. Its own module docstring calls that survivorship-biased by construction,
      because every name that was dropped or delisted is already missing. Never use this call to
      stand in for a past date; use as_of= with a registered history, which raises when none exists.
    - No effective date: the tuple carries no stamp of when it was captured, and index membership
      changes at each reconstitution, so the printed table is only right on some unknown day.
    - Membership is not data: 50 printed symbols do not mean the catalog has bars for all of them.
      Check coverage before a backtest (07 reports members with no bars).
    - exchange is just a label stamped on each symbol; nothing checks the symbol trades there, and
      a ticker changed by a rename or merger has a different symbol in older bars.
"""

from __future__ import annotations

import argparse
import sys

from tantra.display import SYMBOL, Column, render, render_kv
from tantra.instrument import InstrumentId
from tantra.markets.india.universes import resolve_universe

from tantra_examples.output import OutputFormat, add_output_args, resolve_output

UNIVERSE_NAME = "nifty50"
EXCHANGE = "NSE"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Resolve a named universe and display its members."
    )
    parser.add_argument(
        "--universe", default=UNIVERSE_NAME, help="Universe name (default: nifty50)"
    )
    parser.add_argument("--exchange", default=EXCHANGE, help="Exchange code (default: NSE)")
    add_output_args(parser)
    args = parser.parse_args([] if argv is None else argv)
    opts = resolve_output(args)

    members: list[InstrumentId] = resolve_universe(args.universe, exchange=args.exchange)
    rows = [
        {"symbol": iid.symbol, "exchange": iid.exchange}
        for iid in sorted(members, key=lambda x: x.symbol)
    ]
    if opts.fmt is OutputFormat.PLAIN:
        print(" ".join(r["symbol"] for r in rows))
        return 0
    if opts.fmt is OutputFormat.TABLE:
        render_kv(
            [
                ("Universe", args.universe),
                ("Exchange", args.exchange),
                ("Members", len(members)),
            ]
        )
    render(
        rows,
        [
            Column("symbol", "Symbol", style=SYMBOL),
            Column("exchange", "Exchange", style="magenta"),
        ],
        fmt=opts.fmt,
        title=f"{args.universe.upper()} Constituents ({len(members)} symbols, {args.exchange})",
        width=opts.width,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
