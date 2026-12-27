"""04 — Bracket orders.

Places a parent order with an attached stop-loss and a take-profit target, then
walks the market: the first of the two legs to trigger closes the position.

Pitfalls::
    - Order types: SEBI requires bracket orders to be placed with an exchange
      algorithm; a stop-loss is not guaranteed to fill at your exact trigger —
      gap risk means slippage beyond the stop price.
    - Freeze limits cap the quantity of a single bracket order.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from decimal import Decimal

from tantra.display import Column, render

from tantra_examples import SampleInstruments, trending_bars
from tantra_examples.cli import make_parser
from tantra_examples.output import add_output_args, format_inr, resolve_output

STOP_OFFSET = Decimal("0.05")  # 5% stop distance
TARGET_OFFSET = Decimal("0.10")  # 10% target


@dataclass
class BracketOrder:
    entry_price: Decimal
    quantity: Decimal
    stop: Decimal
    target: Decimal
    status: str = "open"
    exit_price: Decimal | None = None


def main(
    symbol: str = SampleInstruments.INFY.value,
    days: int = 30,
    qty: str = "10",
) -> dict[str, object]:
    # A 1.1%/day trending series guarantees the target (or stop) leg triggers.
    bars = trending_bars(symbol, days=days, base="1800.00", step="20.00")

    entry = bars[0].close
    bracket = BracketOrder(
        entry_price=entry,
        quantity=Decimal(qty),
        stop=entry * (Decimal(1) - STOP_OFFSET),
        target=entry * (Decimal(1) + TARGET_OFFSET),
    )

    for bar in bars[1:]:
        if bracket.status != "open":
            break
        if bar.low <= bracket.stop:
            bracket.status = "stop_hit"
            bracket.exit_price = bracket.stop
        elif bar.high >= bracket.target:
            bracket.status = "target_hit"
            bracket.exit_price = bracket.target

    return {
        "instrument": symbol,
        "entry": str(bracket.entry_price),
        "stop": str(bracket.stop),
        "target": str(bracket.target),
        "status": bracket.status,
        "exit_price": str(bracket.exit_price),
    }


def cli(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument("--symbol", default=SampleInstruments.INFY.value, help="Instrument symbol")
    parser.add_argument("--days", type=int, default=30, help="Number of synthetic bars")
    parser.add_argument("--qty", default="10", help="Order quantity")
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    res = main(symbol=args.symbol, days=args.days, qty=args.qty)
    rows = [
        {"field": "Instrument", "value": str(res["instrument"])},
        {"field": "Entry", "value": format_inr(res["entry"])},
        {"field": "Stop", "value": format_inr(res["stop"])},
        {"field": "Target", "value": format_inr(res["target"])},
        {"field": "Status", "value": str(res["status"])},
        {"field": "Exit Price", "value": format_inr(res["exit_price"])},
    ]
    render(
        rows,
        [Column("field", "Field", style="bold cyan"), Column("value", "Value", style="green")],
        opts.fmt,
        title=f"Bracket Order ({args.symbol})",
        width=opts.width,
    )
    return 0


if __name__ == "__main__":
    sys.exit(cli())
