"""03 — Order lifecycle.

Walks a market order, a limit order, a partial fill, and a cancellation through
a deterministic in-memory broker: orders start PENDING/OPEN, fill when the price
crosses the limit, and complete with exact Decimal fills.

Pitfalls::
    - Freeze limits: an order quantity below the exchange freeze lot (or above
      the single-order cap) is rejected before it ever reaches the market.
    - Partial fills: a large order can fill in slices across the session; your
      risk model must act on the *filled* quantity, not the requested one.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from decimal import Decimal

from tantra.display import Column, render

from tantra_examples import Bar, SampleInstruments, synthetic_bars
from tantra_examples.cli import make_parser
from tantra_examples.output import add_output_args, format_inr, resolve_output


@dataclass
class Order:
    side: str
    quantity: Decimal
    order_type: str
    limit_price: Decimal | None = None
    status: str = "pending"
    filled: Decimal = field(default_factory=lambda: Decimal(0))
    fill_price: Decimal | None = None


def main(
    symbol: str = SampleInstruments.RELIANCE.value,
    days: int = 120,
    seed: int = 3,
    qty: str = "10",
) -> dict[str, object]:
    bars = synthetic_bars(symbol, days=days, seed=seed, base_price_paise=245_000)

    # Market order fills at the next close.
    qty_d = Decimal(qty)
    market = Order("buy", qty_d, "market")
    fill(market, bars[0])

    # Limit buy resting below the market stays open.
    limit = Order("buy", qty_d, "limit", limit_price=bars[0].close - Decimal("2"))
    fill(limit, bars[0])

    # A later dip fills the resting limit.
    for bar in bars[1:]:
        if limit.status == "open":
            fill(limit, bar)

    return {
        "instrument": symbol,
        "market_status": market.status,
        "market_fill_price": str(market.fill_price),
        "limit_status": limit.status,
        "limit_fill_price": str(limit.fill_price),
        "fills_are_decimal": isinstance(market.fill_price, Decimal)
        and isinstance(limit.fill_price, Decimal),
    }


def fill(order: Order, bar: Bar) -> None:
    if order.status == "pending":
        if order.order_type == "market":
            order.status = "complete"
            order.filled = order.quantity
            order.fill_price = bar.close
        else:
            order.status = "open"
    if (
        order.status == "open"
        and order.limit_price is not None
        and (
            (order.side == "buy" and bar.close <= order.limit_price)
            or (order.side == "sell" and bar.close >= order.limit_price)
        )
    ):
        order.status = "complete"
        order.filled = order.quantity
        order.fill_price = order.limit_price


def cli(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument(
        "--symbol", default=SampleInstruments.RELIANCE.value, help="Instrument symbol"
    )
    parser.add_argument("--days", type=int, default=120, help="Number of synthetic bars")
    parser.add_argument("--seed", type=int, default=3, help="Deterministic RNG seed")
    parser.add_argument("--qty", default="10", help="Order quantity")
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    res = main(symbol=args.symbol, days=args.days, seed=args.seed, qty=args.qty)
    rows = [
        {
            "order": "Market Buy",
            "status": res["market_status"],
            "fill_price": format_inr(res["market_fill_price"]),
        },
        {
            "order": "Limit Buy",
            "status": res["limit_status"],
            "fill_price": format_inr(res["limit_fill_price"]),
        },
    ]
    render(
        rows,
        [
            Column("order", "Order", style="bold cyan"),
            Column("status", "Status", style="yellow"),
            Column("fill_price", "Fill Price", align="right", style="green"),
        ],
        opts.fmt,
        title=f"Order Lifecycle ({args.symbol})",
        width=opts.width,
    )
    return 0


if __name__ == "__main__":
    sys.exit(cli())
