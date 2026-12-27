"""02_banknifty_constituents: the same resolution for a sector / thematic universe.

Universe resolution, no strategy: Bank Nifty goes through the identical
``resolve_universe()`` call — only the name changes, so the pattern works for any
named universe registered with Tantra. Bank Nifty is not registered in the core and no
member list ships in this workspace, so the script reports that and exits unless a
catalog history exists (see Pitfalls).

Run::

    python examples/universes/02_banknifty_constituents.py

Pitfalls::

    - As bundled this exits with an error message: the core registers only nifty50 and
      nifty200_alpha30 and the workspace has no Bank Nifty constituent file, so there is no
      reliable member list to print. The script checks for a catalog history at
      <data root>/constituents/banknifty.parquet and otherwise stops rather than guess members.
    - A registered sector list is still today's membership, survivorship-biased for any earlier
      date; for a past date it needs a registered history and as_of=, not the static tuple.
    - A sector index is a small, highly correlated set of names, so an equal-weight result over it
      is mostly one sector bet, not a diversified test of a strategy.
    - Membership is not data coverage: confirm the catalog has bars for every member before relying
      on a backtest of it.
"""

from __future__ import annotations

import argparse
import sys

from tantra.display import SYMBOL, Column, render
from tantra.instrument import InstrumentId
from tantra.markets.india.universes import UniverseUnavailable, banknifty_members

from tantra_examples.output import OutputFormat, add_output_args, resolve_output

UNIVERSE_NAME = "banknifty"
EXCHANGE = "NSE"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Resolve Bank Nifty constituents when available.")
    parser.add_argument("--exchange", default=EXCHANGE, help="Exchange code (default: NSE)")
    add_output_args(parser)
    args = parser.parse_args([] if argv is None else argv)
    opts = resolve_output(args)

    try:
        members: list[InstrumentId] = banknifty_members(args.exchange)
    except UniverseUnavailable as exc:
        raise SystemExit(f"error: {exc}") from None

    rows = [
        {"symbol": iid.symbol, "exchange": iid.exchange}
        for iid in sorted(members, key=lambda x: x.symbol)
    ]
    if opts.fmt is OutputFormat.PLAIN:
        print(" ".join(r["symbol"] for r in rows))
        return 0
    render(
        rows,
        [
            Column("symbol", "Symbol", style=SYMBOL),
            Column("exchange", "Exchange", style="magenta"),
        ],
        fmt=opts.fmt,
        title=f"{UNIVERSE_NAME.upper()} Constituents ({len(members)} symbols, {args.exchange})",
        width=opts.width,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
