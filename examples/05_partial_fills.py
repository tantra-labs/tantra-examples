"""05 — Partial fills.

Simulates a large limit order filling in slices across several bars: each bar
fills the portion of the order the crossed volume allows, demonstrating
PARTIALLY_FILLED state tracking.

Pitfalls::
    - STT and brokerage are charged on the *executed* quantity; a partially
      filled order still incurs costs immediately on the filled slice.
    - IOC orders cancel the unfilled remainder instantly — never assume a full
      fill for large marketable quantities.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from decimal import Decimal

from tantra.display import Column, render

from tantra_examples import SampleInstruments, synthetic_bars
from tantra_examples.cli import make_parser
from tantra_examples.output import add_output_args, resolve_output


@dataclass
class SlicedOrder:
    quantity: Decimal
    limit_price: Decimal
    filled: Decimal = field(default_factory=lambda: Decimal(0))
    status: str = "open"


def main(
    symbol: str = SampleInstruments.TCS.value,
    days: int = 120,
    seed: int = 21,
    qty: str = "100",
    slice_qty: str = "20",
) -> dict[str, object]:
    bars = synthetic_bars(symbol, days=days, seed=seed, base_price_paise=420_000)

    # A 100-share buy with a limit slightly below the market; 20 shares fill per
    # bar whenever the close crosses the limit.
    order = SlicedOrder(quantity=Decimal(qty), limit_price=bars[0].close - Decimal("5"))
    slice_size = Decimal(slice_qty)

    for bar in bars[1:]:
        if order.status != "open":
            break
        if bar.close <= order.limit_price:
            order.filled += slice_size
            if order.filled >= order.quantity:
                order.filled = order.quantity
                order.status = "complete"

    return {
        "instrument": symbol,
        "requested": str(order.quantity),
        "filled": str(order.filled),
        "status": order.status,
        "remaining": str(order.quantity - order.filled),
        "completed": order.status == "complete",
    }


def cli(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument("--symbol", default=SampleInstruments.TCS.value, help="Instrument symbol")
    parser.add_argument("--days", type=int, default=120, help="Number of synthetic bars")
    parser.add_argument("--seed", type=int, default=21, help="Deterministic RNG seed")
    parser.add_argument("--qty", default="100", help="Requested order quantity")
    parser.add_argument("--slice-qty", default="20", help="Fill slice per bar")
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    res = main(
        symbol=args.symbol,
        days=args.days,
        seed=args.seed,
        qty=args.qty,
        slice_qty=args.slice_qty,
    )
    rows = [{"field": k, "value": str(v)} for k, v in res.items()]
    render(
        rows,
        [Column("field", "Field", style="bold cyan"), Column("value", "Value", style="green")],
        opts.fmt,
        title=f"Partial Fills ({args.symbol})",
        width=opts.width,
    )
    return 0


if __name__ == "__main__":
    sys.exit(cli())
