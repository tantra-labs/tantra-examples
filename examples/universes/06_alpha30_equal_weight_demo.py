"""06_alpha30_equal_weight_demo: runnable equal-weight rebalance of Alpha 30.

The strategy class is ``Alpha30EqualWeightRebalance``: an Alpha-30 specialization of
``UniverseEqualWeightRebalance`` (from 04_alpha30_generic_rebalancer.py), rebalanced
every 15 trading days. Membership is resolved through the Tantra universe API and
re-fetched on every rebalance (as of the bar date) so index joiners / leavers are applied
when a real history is registered:

    from tantra.markets.india.universes import resolve_universe
    ids = resolve_universe("nifty200_alpha_30", exchange="NSE", as_of=bar_date)

The ``__main__`` block resolves membership as a smoke test, so the example runs
offline and deterministically against the bundled universe map.

Run::

    python examples/universes/06_alpha30_equal_weight_demo.py

Pitfalls::

    - Point-in-time but not real history: 04 resolves membership with as_of=<bar day>, yet the
      shipped Alpha 30 history is today's 30 names stamped from 2005-04-01, so no one joins or
      leaves in a backtest. Today's members were also picked for past alpha (see 03).
    - Inherits 04's remaining traps: the initial rebalance can size off partial data, prices up to
      max_price_age_days old are used, and the day counter is driven by any instrument's bars.
    - Not a backtest: __main__ prints how many names resolve and nothing more, so run 07 for a
      Tantra-native result. Do not read a performance story into the class from this file.
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

from tantra.display import SYMBOL, Column, render
from tantra.instrument import InstrumentId
from tantra.markets.india.universes import resolve_universe

from tantra_examples.output import OutputFormat, add_output_args, format_inr, resolve_output

_path_04 = Path(__file__).resolve().parent / "04_alpha30_generic_rebalancer.py"
_spec = importlib.util.spec_from_file_location("ex04_generic", _path_04)
assert _spec is not None and _spec.loader is not None
_mod_04 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod_04)
UniverseEqualWeightRebalance = _mod_04.UniverseEqualWeightRebalance


class Alpha30EqualWeightRebalance(UniverseEqualWeightRebalance):
    """Equal-weight Nifty200 Alpha 30 portfolio strategy rebalanced every 15 trading days."""

    name = "alpha30_equal_weight_rebalance"
    UNIVERSE = "nifty200_alpha_30"

    def __init__(
        self,
        capital: float = 1_000_000.0,
        allocation: float = 0.98,
        rebalance_days: int = 15,
        exchange: str = "NSE",
        universe: str = UNIVERSE,
    ) -> None:
        super().__init__(
            capital=capital,
            allocation=allocation,
            rebalance_days=rebalance_days,
            exchange=exchange,
            universe=universe,
        )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Inspect Alpha30EqualWeightRebalance configuration and resolved constituents."
    )
    parser.add_argument("--universe", default="nifty200_alpha_30", help="Universe name")
    parser.add_argument("--exchange", default="NSE", help="Exchange code")
    parser.add_argument("--capital", type=float, default=1_000_000.0, help="Initial capital (INR)")
    parser.add_argument("--allocation", type=float, default=0.98, help="Portfolio allocation ratio")
    parser.add_argument("--rebalance-days", type=int, default=15, help="Rebalance interval (days)")
    add_output_args(parser)
    args = parser.parse_args([] if argv is None else argv)
    opts = resolve_output(args)

    strat = Alpha30EqualWeightRebalance(
        capital=args.capital,
        allocation=args.allocation,
        rebalance_days=args.rebalance_days,
        exchange=args.exchange,
        universe=args.universe,
    )
    try:
        members: list[InstrumentId] = resolve_universe(args.universe, exchange=args.exchange)
    except ValueError:
        members = sorted(strat._resolve(), key=lambda x: x.symbol)

    members = sorted(members, key=lambda x: x.symbol)
    weight_pct = round(100.0 / len(members), 2) if members else 0.0
    target_inr = (args.capital * args.allocation / len(members)) if members else 0.0
    rows = [
        {
            "symbol": iid.symbol,
            "exchange": iid.exchange,
            "weight_pct": weight_pct,
            "target_inr": target_inr,
        }
        for iid in members
    ]
    if opts.fmt is OutputFormat.PLAIN:
        print(" ".join(r["symbol"] for r in rows))
        return
    render(
        rows,
        [
            Column("symbol", "Symbol", style=SYMBOL),
            Column("exchange", "Exchange", style="magenta"),
            Column("weight_pct", "Weight %", align="right", fmt=lambda v: f"{v:.2f}%"),
            Column("target_inr", "Target", align="right", fmt=format_inr, style="bold green"),
        ],
        fmt=opts.fmt,
        title=(
            f"Alpha30EqualWeightRebalance ({args.universe}, "
            f"rebalance={args.rebalance_days}d, capital={format_inr(args.capital)})"
        ),
        width=opts.width,
    )
    if opts.fmt is OutputFormat.TABLE:
        print("Strategy uses resolve_universe() only — no hardcoded constituents.")


if __name__ == "__main__":
    main(sys.argv[1:])
