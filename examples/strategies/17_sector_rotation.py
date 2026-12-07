"""strategies/17_sector_rotation.py: Classification-driven deterministic sector rotation strategy.

Demonstrates ``tantra_strategies.sdk`` integration:
- Point-in-time ``universe`` snapshot delivery via ``on_rebalance``
- Sector grouping via ``self.classification(instrument).sector``
- Pure :class:`decimal.Decimal` momentum ranking and equal-weight allocation on
  :class:`~tantra_strategies.sdk.context.SimulatedContext`

Usage:
    python examples/strategies/17_sector_rotation.py --asof 2025-03-01 --top-sectors 1
    python examples/strategies/17_sector_rotation.py --asof 2025-03-01 --format json

Pitfalls::

    - Static classification assumptions: company sector assignments can drift
      over multi-year horizons; always bind classifications point-in-time in live
      or lakehouse backtests.
    - Sector concentration risk: picking ``--top-sectors 1`` concentrates capital
      into a single sector beta, magnifying sector-specific drawdowns.
    - Whole-share discretization: small capital bases distort equal-weight targets
      when high-priced constituents floor to zero or one share.
    - Synthetic bars only illustrate mechanics: the default deterministic fixture
      verifies SDK execution parity and must not be mistaken for alpha validation.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections import defaultdict
from collections.abc import Sequence
from decimal import ROUND_DOWN, Decimal
from typing import Any, override

from tantra_strategies.sdk.bar import Bar
from tantra_strategies.sdk.context import SimulatedContext
from tantra_strategies.sdk.parameter import Parameter
from tantra_strategies.sdk.strategy import Strategy
from tantra_strategies.sdk.universe import InstrumentClassification

__all__ = ["SectorRotationStrategy", "main", "run"]

_FORMAT_CHOICES: tuple[str, ...] = ("table", "json", "symbols", "plain")


class SectorRotationStrategy(Strategy):
    """Long top-momentum sectors using SDK universe and classification surfaces."""

    universe_name = Parameter(default="NIFTY50")
    top_sectors = Parameter(default=1)
    capital = Parameter(default=Decimal("100000"))

    def __init__(self, **overrides: object) -> None:
        super().__init__(**overrides)
        self._closes: dict[str, list[Decimal]] = defaultdict(list)
        self.selected_symbols: list[str] = []
        self.winning_sectors: list[str] = []

    @override
    def on_bar(self, bar: Bar) -> None:
        self._closes[bar.instrument].append(bar.close)

    @override
    def on_rebalance(self, universe_snapshot: Sequence[str]) -> None:
        sector_members: dict[str, list[str]] = defaultdict(list)
        sector_returns: dict[str, list[Decimal]] = defaultdict(list)

        for sym in universe_snapshot:
            sector = self.classification(sym).sector
            sector_members[sector].append(sym)
            hist = self._closes.get(sym, [])
            if len(hist) >= 2 and hist[0] > Decimal("0"):
                ret = (hist[-1] - hist[0]) / hist[0]
            else:
                ret = Decimal("0")
            sector_returns[sector].append(ret)

        ranked_sectors: list[tuple[str, Decimal]] = []
        for sector, rets in sector_returns.items():
            avg_ret = sum(rets, Decimal("0")) / Decimal(len(rets))
            ranked_sectors.append((sector, avg_ret))

        ranked_sectors.sort(key=lambda item: (-item[1], item[0]))
        n_sectors = max(1, int(self.top_sectors))
        chosen_sectors = [sec for sec, _ in ranked_sectors[:n_sectors]]
        self.winning_sectors = chosen_sectors

        selected: list[str] = []
        for sec in chosen_sectors:
            selected.extend(sorted(sector_members[sec]))
        self.selected_symbols = selected

        if not selected:
            return

        budget_per_stock = Decimal(str(self.capital)) / Decimal(len(selected))
        for sym in selected:
            price = self.current_price(sym)
            if price > Decimal("0"):
                qty = (budget_per_stock / price).to_integral_value(rounding=ROUND_DOWN)
                if qty > Decimal("0"):
                    self.buy(sym, qty)


def _seed_deterministic_bars(asof_date: dt.date) -> list[Bar]:
    day1 = dt.datetime.combine(asof_date - dt.timedelta(days=1), dt.time(10, 0), tzinfo=dt.UTC)
    day2 = dt.datetime.combine(asof_date, dt.time(10, 0), tzinfo=dt.UTC)

    quotes: list[tuple[str, Decimal, Decimal]] = [
        ("INFY", Decimal("1500"), Decimal("1620")),
        ("TCS", Decimal("3800"), Decimal("3990")),
        ("HDFCBANK", Decimal("1600"), Decimal("1616")),
        ("ICICIBANK", Decimal("1200"), Decimal("1212")),
        ("RELIANCE", Decimal("2500"), Decimal("2475")),
    ]
    bars: list[Bar] = []
    for sym, p1, _p2 in quotes:
        bars.append(Bar(sym, day1, p1, p1 + Decimal("10"), p1 - Decimal("10"), p1, 100_000))
    for sym, _, p2 in quotes:
        bars.append(Bar(sym, day2, p2, p2 + Decimal("10"), p2 - Decimal("10"), p2, 120_000))
    return bars


def run(
    *,
    asof: dt.date | str = dt.date(2025, 3, 1),
    top_sectors: int = 1,
    capital: Decimal = Decimal("100000"),
) -> dict[str, Any]:
    """Run deterministic SDK sector rotation against ``SimulatedContext``."""
    as_of_date = asof if isinstance(asof, dt.date) else dt.date.fromisoformat(asof)
    sim = SimulatedContext(strategy_id="sector_rotation")
    sim.seed_cash(capital)

    classifications = [
        InstrumentClassification(
            "INFY", "Information Technology", "IT Services", "large", ("NIFTY50",)
        ),
        InstrumentClassification(
            "TCS", "Information Technology", "IT Services", "large", ("NIFTY50",)
        ),
        InstrumentClassification("HDFCBANK", "Financial Services", "Banks", "large", ("NIFTY50",)),
        InstrumentClassification("ICICIBANK", "Financial Services", "Banks", "large", ("NIFTY50",)),
        InstrumentClassification("RELIANCE", "Energy", "Oil & Gas", "large", ("NIFTY50",)),
    ]
    for cls_item in classifications:
        sim.seed_classification(cls_item)

    sim.seed_universe(
        "NIFTY50",
        ["INFY", "TCS", "HDFCBANK", "ICICIBANK", "RELIANCE"],
        as_of=as_of_date,
    )

    strat = SectorRotationStrategy(top_sectors=top_sectors, capital=capital)
    strat.run(sim, _seed_deterministic_bars(as_of_date))

    positions = {k: str(v) for k, v in sorted(sim._positions.items()) if v != Decimal("0")}
    return {
        "asof_date": as_of_date.isoformat(),
        "winning_sectors": list(strat.winning_sectors),
        "selected_symbols": list(strat.selected_symbols),
        "orders_submitted": len(sim.orders),
        "positions": positions,
        "cash": str(sim.cash()),
    }


def _emit(payload: dict[str, Any], fmt: str) -> None:
    symbols: list[str] = payload["selected_symbols"]
    if fmt == "json":
        print(json.dumps(payload, indent=2, default=str))
        return
    if fmt == "symbols":
        print(" ".join(symbols))
        return
    if fmt == "plain":
        for sym in symbols:
            print(sym)
        return

    from rich.console import Console
    from rich.table import Table

    table = Table(title=f"Sector Rotation ({payload['asof_date']})", show_header=True)
    table.add_column("Symbol", style="cyan")
    table.add_column("Target Shares", justify="right")
    positions: dict[str, str] = payload["positions"]
    for sym in symbols:
        table.add_row(sym, positions.get(sym, "0"))
    Console().print(table)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument(
        "--asof",
        type=str,
        default="2025-03-01",
        help="Rebalance date (YYYY-MM-DD, default: 2025-03-01)",
    )
    parser.add_argument(
        "--top-sectors",
        dest="top_sectors",
        type=int,
        default=1,
        help="Number of top momentum sectors to hold (default: 1)",
    )
    parser.add_argument(
        "--format",
        dest="fmt",
        choices=_FORMAT_CHOICES,
        default="table",
        help="Output format (default: table)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for deterministic SDK sector rotation."""
    args = _build_parser().parse_args(argv)
    try:
        payload = run(asof=args.asof, top_sectors=args.top_sectors)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    _emit(payload, args.fmt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
