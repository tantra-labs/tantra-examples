"""alpha30_constituents: alias and compatibility shim for 03_alpha30_constituents.py.

Resolve Nifty200 Alpha 30, with a seed-list fallback.
"""

from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path

from tantra.display import SYMBOL, Column, render
from tantra.markets.india.universes import ALPHA30_VARIANTS, DEFAULT_ALPHA30_VARIANT

from tantra_examples.output import OutputFormat, add_output_args, resolve_output

_ORIGIN = Path(__file__).resolve().parent / "03_alpha30_constituents.py"
_spec = importlib.util.spec_from_file_location("ex03_alpha30", _ORIGIN)
assert _spec is not None and _spec.loader is not None
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

NIFTY200_ALPHA_30_SEED = _mod.NIFTY200_ALPHA_30_SEED
UNIVERSE_NAME = _mod.UNIVERSE_NAME
register_alpha30_if_missing = _mod.register_alpha30_if_missing
load_alpha30 = _mod.load_alpha30
print_members = _mod.print_members


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Resolve Nifty200 Alpha 30 through the Tantra universe API or seed list."
    )
    parser.add_argument(
        "--list",
        dest="variant",
        choices=ALPHA30_VARIANTS,
        default=DEFAULT_ALPHA30_VARIANT,
        help="engine = resolve_universe list (default); seed = older alternative snapshot",
    )
    parser.add_argument("--exchange", default="NSE", help="Exchange code (default: NSE)")
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    members = load_alpha30(exchange=args.exchange, variant=args.variant)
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
        title=f"Nifty200 Alpha 30 ({len(members)} instruments, {args.variant})",
        width=opts.width,
    )
    return 0


__all__ = [
    "NIFTY200_ALPHA_30_SEED",
    "UNIVERSE_NAME",
    "load_alpha30",
    "main",
    "print_members",
    "register_alpha30_if_missing",
]

if __name__ == "__main__":
    raise SystemExit(main())
