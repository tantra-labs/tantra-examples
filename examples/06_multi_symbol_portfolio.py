"""06 — Multi-symbol portfolio.

Tracks net positions, average cost, and unrealized PnL across a small universe
(NIFTY50, BANKNIFTY, RELIANCE) as each leg is traded, with exact Decimal
accounting.

Pitfalls::
    - FIFO tax lots: SEBI/ITR tax treatment follows FIFO lots; average-cost
      reporting here is for PnL monitoring only, not tax.
    - Currency/exchange quirks: NFO index products have different lot sizes and
      tick sizes than cash equities — sizes are not fungible.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from decimal import Decimal

from tantra.display import SYMBOL, Column, render

from tantra_examples import Bar, SampleInstruments, synthetic_bars
from tantra_examples.cli import make_parser
from tantra_examples.output import add_output_args, format_inr, resolve_output

INSTRUMENTS = [SampleInstruments.NIFTY50, SampleInstruments.BANKNIFTY, SampleInstruments.RELIANCE]


@dataclass
class LegPosition:
    instrument: str
    quantity: Decimal = field(default_factory=lambda: Decimal(0))
    average_price: Decimal = field(default_factory=lambda: Decimal(0))

    def apply_fill(self, side: str, quantity: Decimal, price: Decimal) -> None:
        signed = quantity if side == "buy" else -quantity
        new_quantity = self.quantity + signed
        if new_quantity == 0:
            self.average_price = Decimal(0)
        elif self.quantity == 0 or (self.quantity > 0) != (new_quantity > 0):
            self.average_price = price
        self.quantity = new_quantity


def main(days: int = 60, buy_qty: str = "10", sell_qty: str = "4") -> dict[str, object]:
    universes: dict[str, list[Bar]] = {}
    for index, instrument in enumerate(INSTRUMENTS):
        universes[instrument.value] = synthetic_bars(
            instrument.value,
            days=days,
            seed=index + 1,
            base_price_paise=24_000 * (index + 1),
        )

    positions = {instrument.value: LegPosition(instrument.value) for instrument in INSTRUMENTS}
    # Trade each leg once: buy 10 on day 5, sell 4 on day 25.
    for instrument in INSTRUMENTS:
        bars = universes[instrument.value]
        positions[instrument.value].apply_fill("buy", Decimal(buy_qty), bars[5].close)
        positions[instrument.value].apply_fill("sell", Decimal(sell_qty), bars[25].close)

    unrealized = {
        instrument.value: positions[instrument.value].quantity
        * (universes[instrument.value][-1].close - positions[instrument.value].average_price)
        for instrument in INSTRUMENTS
    }

    return {
        "legs": [
            {
                "instrument": position.instrument,
                "quantity": str(position.quantity),
                "average_price": str(position.average_price),
            }
            for position in positions.values()
        ],
        "unrealized_pnl": {key: str(value) for key, value in unrealized.items()},
        "all_exact": all(
            isinstance(position.quantity, Decimal) and isinstance(position.average_price, Decimal)
            for position in positions.values()
        ),
    }


def cli(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument("--days", type=int, default=60, help="Number of synthetic bars")
    parser.add_argument("--buy-qty", default="10", help="Initial buy quantity")
    parser.add_argument("--sell-qty", default="4", help="Partial sell quantity")
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    res = main(days=args.days, buy_qty=args.buy_qty, sell_qty=args.sell_qty)
    pnl_map = res["unrealized_pnl"]
    assert isinstance(pnl_map, dict)
    rows = [
        {**leg, "unrealized_pnl": pnl_map[leg["instrument"]]}
        for leg in res["legs"]  # type: ignore[union-attr]
    ]
    render(
        rows,
        [
            Column("instrument", "Instrument", style=SYMBOL),
            Column("quantity", "Qty", align="right", style="cyan"),
            Column("average_price", "Avg Price", align="right", style="yellow", fmt=format_inr),
            Column(
                "unrealized_pnl",
                "Unrealized P&L",
                align="right",
                style="bold green",
                fmt=format_inr,
            ),
        ],
        opts.fmt,
        title="Multi-Symbol Portfolio",
        width=opts.width,
    )
    return 0


if __name__ == "__main__":
    sys.exit(cli())
