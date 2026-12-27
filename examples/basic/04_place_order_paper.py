#!/usr/bin/env python3
"""basic/04_place_order_paper: intent -> report, fills, a cancel, a reject, the books.

Walks one paper order lifecycle end to end on the ``fake`` adapter: a market buy fills at
the ask, resubmitting it with the same ``client_order_id`` is idempotent, a non-marketable
limit buy rests and is then cancelled, and an oversized buy comes back as a *report*, not an
exception. It closes on the order and trade books and the funds snapshot, so the whole
account view is visible in one run. Adapter mechanics only - no trading strategy; the
default adapter is deterministic and offline, so it runs anywhere. Any other adapter would
send real orders, so the adapter-side gate refuses order placement unless ``allow_live=True``
(``--allow-live``) or ``TANTRA_ALLOW_LIVE_PYTHON_ORDERS=1`` is set.

Run::

    python examples/basic/04_place_order_paper.py
    python examples/basic/04_place_order_paper.py --out orders.json
    python examples/basic/04_place_order_paper.py --adapter dhan

Pitfalls::

    - Real orders: nothing about the order sequence is paper except the fake adapter. With
      ``allow_live=True`` (or ``TANTRA_ALLOW_LIVE_PYTHON_ORDERS=1``) and a real broker it places
      a market buy, a limit buy and an oversized buy for real money; without the opt-in the
      adapter gate fails closed.
    - Idempotency defence: the repeat with the same client_order_id returns the same report and adds
      no order or trade. Real brokers dedupe only within their own window or day, and a fixed id
      such as "reliance-buy" collides on the next run. Make ids unique per intent, and after a
      timeout look the order up before resending, since a timeout is neither a fill nor a reject.
    - Lifecycle races: the market order fills in full at the ask and the limit rests and cancels
      cleanly. Live, an order can fill while the cancel is in flight, fill partially, or sit
      unacknowledged. The example re-reads order_status after the cancel for that reason; keep that
      habit.
    - Rejects are data: the oversized buy comes back as a report with a reason, not an exception, so
      check status on every report. The product is delivery throughout; an intraday or margin
      product has different rules and fees.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

from tantra.adapters import (
    OrderReport,
    Product,
    available_adapters,
    register_adapter,
    resolve_execution_adapter,
)
from tantra.adapters.errors import AdapterError
from tantra.adapters.testing import FakeAdapter
from tantra.display import SYMBOL, Column, render
from tantra.instrument import InstrumentId
from tantra.order import OrderIntent, OrderSide
from tantra.trade import Trade

from tantra_examples.output import OutputFormat, add_output_args, format_inr, resolve_output

# Ensure reference fake is registered for testing and offline development
if "fake" not in available_adapters():
    with contextlib.suppress(Exception):
        register_adapter("fake", FakeAdapter)


def serialize_intent(intent: OrderIntent) -> dict[str, Any]:
    return {
        "instrument_id": {
            "symbol": intent.instrument_id.symbol,
            "exchange": intent.instrument_id.exchange,
        },
        "side": intent.side.value,
        "quantity": intent.quantity,
        "order_type": intent.order_type.value,
        "price": intent.price,
    }


def serialize_report(report: OrderReport) -> dict[str, Any]:
    return {
        "order_id": report.order_id,
        "status": report.status.value,
        "product": report.product.value if report.product else None,
        "quantity": report.quantity,
        "filled_quantity": report.filled_quantity,
        "average_price": report.average_price,
        "price": report.price,
        "reject_reason": report.reject_reason,
        "ts_event": report.ts_event,
    }


def serialize_trade(trade: Trade) -> dict[str, Any]:
    return {
        "order_id": trade.order_id,
        "instrument_id": {
            "symbol": trade.instrument_id.symbol,
            "exchange": trade.instrument_id.exchange,
        },
        "side": (
            trade.side.value if isinstance(trade.side, OrderSide) else trade.side.code.lower()
        ),
        "quantity": trade.quantity,
        "price": trade.price,
    }


async def _run_async(
    adapter: str = "fake",
    *,
    symbol: str = "RELIANCE",
    qty: float = 10.0,
    limit_price: float = 2400.0,
    **config: Any,
) -> dict[str, Any]:
    inst = resolve_execution_adapter(adapter, **config)
    await inst.connect()

    try:
        reliance = InstrumentId(symbol, "NSE")
        tcs = InstrumentId("TCS", "NSE")

        # 1. Market buy that fills at the ask
        market_intent = OrderIntent.market_buy(reliance, Decimal(str(qty)))
        fill = await inst.place_order(
            market_intent, product=Product.DELIVERY, client_order_id="reliance-buy"
        )

        # 2. Idempotent repeat with same client_order_id
        repeat_fill = await inst.place_order(
            market_intent, product=Product.DELIVERY, client_order_id="reliance-buy"
        )
        orders_snapshot = await inst.orders()
        trades_snapshot = await inst.trades()
        idempotent_repeat = {
            "client_order_id": "reliance-buy",
            "same_report": repeat_fill == fill,
            "order_count": len(orders_snapshot),
            "trade_count": len(trades_snapshot),
        }

        # 3. Non-marketable limit rests then cancels
        limit_intent = OrderIntent.limit_buy(reliance, Decimal("1"), Decimal(str(limit_price)))
        accepted = await inst.place_order(
            limit_intent, product=Product.DELIVERY, client_order_id="reliance-limit"
        )
        await inst.cancel_order(accepted.order_id)
        cancelled = await inst.order_status(accepted.order_id)

        # 4. Oversized buy rejected as data, not an exception
        rejected_intent = OrderIntent.market_buy(tcs, Decimal("1000"))
        rejected = await inst.place_order(
            rejected_intent, product=Product.DELIVERY, client_order_id="tcs-oversized"
        )

        # 5. Orders, trades, funds
        orders = await inst.orders()
        trades = await inst.trades()
        funds = await inst.funds()

        return {
            "adapter": adapter,
            "product": "delivery",
            "market_buy": {
                "intent": serialize_intent(market_intent),
                "report": serialize_report(fill),
            },
            "idempotent_repeat": idempotent_repeat,
            "resting_limit": {
                "intent": serialize_intent(limit_intent),
                "accepted": serialize_report(accepted),
                "cancelled": serialize_report(cancelled),
            },
            "rejected_buy": {
                "intent": serialize_intent(rejected_intent),
                "report": serialize_report(rejected),
            },
            "orders": [serialize_report(o) for o in orders],
            "trades": [serialize_trade(t) for t in trades],
            "funds": {
                "available_cash": funds.available_cash,
                "opening_balance": funds.opening_balance,
                "currency": funds.currency,
                "margin_used": funds.margin_used,
            },
        }
    finally:
        await inst.disconnect()


def run(
    adapter: str = "fake",
    *,
    allow_live: bool | None = None,
    symbol: str = "RELIANCE",
    qty: float = 10.0,
    limit_price: float = 2400.0,
    **config: Any,
) -> dict[str, Any]:
    """Execute a paper order sequence and return the intents, reports, and books."""
    cfg = dict(config)
    if adapter != "fake":
        cfg.setdefault("allow_live", allow_live)
    return asyncio.run(_run_async(adapter, symbol=symbol, qty=qty, limit_price=limit_price, **cfg))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Place a sequence of paper orders and record the lifecycle results."
    )
    parser.add_argument(
        "--adapter",
        default="fake",
        help="Adapter name (default: fake)",
    )
    parser.add_argument("--symbol", default="RELIANCE", help="Primary symbol (default: RELIANCE)")
    parser.add_argument("--qty", type=float, default=10.0, help="Market buy quantity (default: 10)")
    parser.add_argument(
        "--limit-price",
        type=float,
        default=2400.0,
        help="Resting limit buy price (default: 2400.0)",
    )
    parser.add_argument(
        "--allow-live",
        action="store_true",
        default=None,
        help="Explicitly allow live order placement on a non-fake adapter",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Optional path to write the JSON result to.",
    )
    add_output_args(parser)

    args = parser.parse_args(argv)
    opts = resolve_output(args)
    try:
        result = run(
            adapter=args.adapter,
            allow_live=args.allow_live,
            symbol=args.symbol,
            qty=args.qty,
            limit_price=args.limit_price,
        )
    except (AdapterError, ValueError) as err:
        sys.exit(str(err))

    text = json.dumps(result, indent=2, default=str) + "\n"
    if args.out:
        Path(args.out).write_text(text)
    if opts.fmt is OutputFormat.JSON:
        sys.stdout.write(text)
    else:
        rows = [
            {
                "order_id": o["order_id"],
                "status": o["status"],
                "product": o["product"] or "-",
                "qty": o["quantity"],
                "filled": o["filled_quantity"],
                "avg_price": o["average_price"] or o["price"] or 0.0,
                "reason": o["reject_reason"] or "-",
            }
            for o in result["orders"]
        ]
        cols = [
            Column("order_id", "Order ID", style=SYMBOL),
            Column("status", "Status", style="bold yellow"),
            Column("product", "Product", style="magenta"),
            Column("qty", "Qty", align="right"),
            Column("filled", "Filled", align="right", style="green"),
            Column("avg_price", "Price", align="right", style="cyan", fmt=lambda v: format_inr(v)),
            Column("reason", "Note", style="dim", max_width=36),
        ]
        render(
            rows,
            cols,
            opts.fmt,
            title=(
                f"Order Book ({result['adapter']} | "
                f"Cash: {format_inr(result['funds']['available_cash'])})"
            ),
            width=opts.width,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
