"""05_alpha30_custom_universe: register and resolve a hand-built universe.

Universe resolution, no strategy: build ``InstrumentId`` objects from an explicit
symbol tuple without the engine API, register them under an ad-hoc name, and verify
the round-trip through ``resolve_universe()``. Pass ``CUSTOM_UNIVERSE_NAME`` to
``UniverseEqualWeightRebalance`` (04) to trade the basket. Useful for watchlists and
research baskets that no named index tracks. Runs offline and deterministically.

Custom universe here: a hand-picked basket of Indian infrastructure names.

Run::

    python examples/universes/05_alpha30_custom_universe.py

Pitfalls::

    - A basket picked today with hindsight: ten large names that are all still listed (and
      "infrastructure" is loose: the list includes a telecom operator). Backtesting
      it over a past window is survivorship plus selection bias. Write down when and why you
      would have chosen it, or register a UniverseHistory.
    - Static registration only: the tuple goes into the process-wide UNIVERSES map, so
      resolve_universe(as_of=...) for this name raises (no history), and registering twice under a
      name that already holds other symbols silently keeps the old ones.
    - No existence check: InstrumentId objects are built from strings; a typo or a renamed ticker
      only shows up later as missing bars, and the exchange is a label, not a verified listing.
    - register_custom_universe returns CUSTOM_SYMBOLS, not what the registry holds, so the two
      can differ if the name was already registered.
"""

from __future__ import annotations

import argparse
import sys

from tantra.display import SYMBOL, Column, render, render_kv
from tantra.instrument import InstrumentId
from tantra.markets.india.universes import UNIVERSES, resolve_universe

from tantra_examples.output import OutputFormat, add_output_args, resolve_output

# ---------------------------------------------------------------------------
# Define your custom basket
# ---------------------------------------------------------------------------
CUSTOM_UNIVERSE_NAME = "custom_infra_basket"
EXCHANGE = "NSE"

CUSTOM_SYMBOLS: tuple[str, ...] = (
    "LT",  # Larsen & Toubro
    "ULTRACEMCO",  # UltraTech Cement
    "ADANIPORTS",  # Adani Ports
    "POWERGRID",  # Power Grid Corporation
    "NTPC",  # NTPC Limited
    "BHARTIARTL",  # Bharti Airtel (telecom infra)
    "SIEMENS",  # Siemens India
    "ABB",  # ABB India
    "VOLTAS",  # Voltas
    "CUMMINSIND",  # Cummins India
)


def register_custom_universe(
    exchange: str = EXCHANGE,
    universe_name: str = CUSTOM_UNIVERSE_NAME,
    symbols: tuple[str, ...] = CUSTOM_SYMBOLS,
) -> list[InstrumentId]:
    """Register ``symbols`` under ``universe_name`` and return the list."""
    norm = universe_name.lower().replace("-", "_").replace(" ", "_")
    if norm not in UNIVERSES:
        UNIVERSES[norm] = symbols
    return [InstrumentId(sym, exchange) for sym in symbols]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Register and resolve a custom universe basket.")
    parser.add_argument("--universe", default=CUSTOM_UNIVERSE_NAME, help="Custom universe name")
    parser.add_argument("--exchange", default=EXCHANGE, help="Exchange code")
    parser.add_argument(
        "--symbols",
        default=",".join(CUSTOM_SYMBOLS),
        help="Comma-separated symbol list to register",
    )
    add_output_args(parser)
    args = parser.parse_args([] if argv is None else argv)
    opts = resolve_output(args)

    syms = tuple(s.strip().upper() for s in args.symbols.split(",") if s.strip()) or CUSTOM_SYMBOLS
    register_custom_universe(exchange=args.exchange, universe_name=args.universe, symbols=syms)
    resolved = resolve_universe(args.universe, exchange=args.exchange)
    rows = [
        {"symbol": iid.symbol, "exchange": iid.exchange}
        for iid in sorted(resolved, key=lambda x: x.symbol)
    ]
    if opts.fmt is OutputFormat.PLAIN:
        print(" ".join(r["symbol"] for r in rows))
        return 0
    if opts.fmt is OutputFormat.TABLE:
        render_kv(
            [
                ("Custom universe", args.universe),
                ("Exchange", args.exchange),
                ("Members", len(resolved)),
            ]
        )
    render(
        rows,
        [
            Column("symbol", "Symbol", style=SYMBOL),
            Column("exchange", "Exchange", style="magenta"),
        ],
        fmt=opts.fmt,
        title=f"{args.universe.upper()} ({len(resolved)} symbols, {args.exchange})",
        width=opts.width,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
