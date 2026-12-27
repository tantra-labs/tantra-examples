"""backtesting/02_cost_modeling: India equity delivery costs in the backtest.

Demonstrates the per-leg cost breakdown (brokerage, STT, exchange, SEBI, IPFT,
stamp duty, GST) that Tantra's cost schedule applies to every fill. The same
cost function is used in live trading through the adapter layer.

Run::

    python examples/backtesting/02_cost_modeling.py

Pitfalls::

    - Schedule, not history: the cost functions take (side, quantity, price) and no date, so the
      numbers are the rates bundled with the installed Tantra, not those in force on a past trade
      date. Charges change; a multi-year backtest needs the rate that applied at each fill.
    - Delivery only: these are the equity delivery legs. Intraday, F&O and ETF trades have different
      STT and stamp rules, so reusing them for a faster strategy misstates cost.
    - Check the STT leg: in the default output STT is 0.0 on the buy and charged only on the sell.
      Compare that against the current NSE/SEBI circular before relying on it, because a missing leg
      under-counts every round trip.
    - Both legs, every round trip: the buy and sell totals are printed separately because a position
      pays both, and the small-order floor (brokerage, stamp) weighs more on small tickets. A
      strategy that trades often needs a larger gross edge, so run costs inside the backtest, not
      afterwards.
    - Statutory charges are only part of friction: spread, slippage, market impact and whether the
      quantity is even available at the price are not modelled here.
"""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from typing import Any

from tantra.display import Column, render
from tantra.markets.india.costs import (
    nse_equity_delivery_breakdown,
    nse_equity_delivery_fill_cost,
)
from tantra.order import OrderSide

from tantra_examples.cli import add_out_arg, emit_json, make_parser
from tantra_examples.jsonable import jsonable
from tantra_examples.output import OutputFormat, add_output_args, format_inr, resolve_output

__all__ = ["main", "run"]


def run(
    price: float = 2500.0,
    qty: float = 10.0,
) -> dict[str, Any]:
    qty_dec, price_dec = Decimal(str(qty)), Decimal(str(price))
    buy_legs = nse_equity_delivery_breakdown(OrderSide.BUY, qty_dec, price_dec)
    sell_legs = nse_equity_delivery_breakdown(OrderSide.SELL, qty_dec, price_dec)

    cost_buy = nse_equity_delivery_fill_cost(OrderSide.BUY, qty_dec, price_dec)
    cost_sell = nse_equity_delivery_fill_cost(OrderSide.SELL, qty_dec, price_dec)

    return {
        "price": price,
        "quantity": qty,
        "notional": qty * price,
        "buy": {
            "legs": jsonable(buy_legs),
            "total_rupees": cost_buy.to_major(),
            "total_minor": cost_buy.amount,
        },
        "sell": {
            "legs": jsonable(sell_legs),
            "total_rupees": cost_sell.to_major(),
            "total_minor": cost_sell.amount,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument("--price", type=float, default=2500.0)
    parser.add_argument("--qty", type=float, default=10.0)
    add_out_arg(parser)
    add_output_args(parser)
    parser.set_defaults(output_format=OutputFormat.JSON)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    result = run(price=args.price, qty=args.qty)

    if opts.fmt is OutputFormat.JSON:
        emit_json(result, args.out)
        return 0
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2, default=str) + "\n")

    if opts.fmt is OutputFormat.PLAIN:
        print(f"buy={result['buy']['total_rupees']} sell={result['sell']['total_rupees']}")
        return 0

    rows = [
        {
            "side": "BUY",
            "notional": result["notional"],
            "total_inr": float(result["buy"]["total_rupees"]),
            "total_paise": result["buy"]["total_minor"],
        },
        {
            "side": "SELL",
            "notional": result["notional"],
            "total_inr": float(result["sell"]["total_rupees"]),
            "total_paise": result["sell"]["total_minor"],
        },
    ]
    render(
        rows,
        [
            Column("side", "Side", style="bold cyan"),
            Column("notional", "Notional", align="right", fmt=format_inr),
            Column("total_inr", "Total Cost", align="right", fmt=format_inr, style="bold yellow"),
            Column("total_paise", "Minor (paise)", align="right", style="dim"),
        ],
        fmt=opts.fmt,
        title=f"NSE Equity Delivery Costs (qty={args.qty:g}, price={format_inr(args.price)})",
        width=opts.width,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
