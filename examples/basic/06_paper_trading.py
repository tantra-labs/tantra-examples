#!/usr/bin/env python3
"""basic/06_paper_trading: a seeded PaperSession round trip on the compiled engine.

Runs the native paper-exchange engine (``tantra-exec-paper`` through the
``tantra.paper`` wheel surface, ``tantra-ffi`` plan 0003) in fully deterministic
seeded mode: a limit buy rests, a market sell crosses it, and the fills, cash
and equity are printed. ``seed=`` selects the engine's seeded latency model, so
the same seed reproduces the same tape byte for byte. No broker credentials
required - the engine is offline and exact-decimal throughout.

Run::

    python examples/basic/06_paper_trading.py
    python examples/basic/06_paper_trading.py --out paper.json
    python examples/basic/06_paper_trading.py --seed 42

Pitfalls::

    - Determinism is per seed: a different seed changes the latency draws (and so
      the exact ready timestamps), but the fills still land on the next advance.
      Compare runs with the SAME seed (the tests do).
    - A market order with no contra liquidity is rejected by the engine
      (``NoMarketPrice``): place resting liquidity before the crossing order.
    - This is a paper engine, not a broker: fills are simulated, there is no
      settlement, and positions are derived from fills (nothing is seeded).
"""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

from tantra.display import SYMBOL, Column, render
from tantra.instrument import InstrumentId
from tantra.paper import PaperSession

from tantra_examples.output import OutputFormat, add_output_args, format_inr, resolve_output


def serialize_fill(fill: Any) -> dict[str, Any]:
    return {
        "fill_id": fill.fill_id,
        "order_id": fill.order_id,
        "instrument": fill.instrument.to_str(),
        "side": str(fill.side),
        "price": str(fill.price),
        "quantity": str(fill.quantity),
        "timestamp": fill.timestamp,
    }


def run(
    seed: int = 7,
    cash: str = "1000000",
    symbol: str = "RELIANCE",
    price: str = "100",
    qty: str = "10",
) -> dict[str, Any]:
    """A deterministic paper round trip: resting limit buy, crossing market sell."""
    session = PaperSession(cash=Decimal(cash), seed=seed)
    reliance = InstrumentId(symbol, "NSE")
    session.set_market_price(reliance, Decimal(price))
    buy_id = session.place_order(
        reliance, "BUY", Decimal(qty), order_type="LIMIT", limit_price=Decimal(price)
    )
    sell_id = session.place_order(reliance, "SELL", Decimal(qty), order_type="MARKET")
    session.advance_to("2023-11-14T22:14:00Z")

    return {
        "seed": seed,
        "orders": {"limit_buy": buy_id, "market_sell": sell_id},
        "fills": [serialize_fill(f) for f in session.fills()],
        "equity": str(session.equity()),
        "cash": str(session.cash()),
        "positions": {str(k): str(v) for k, v in session.positions().items()},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run a deterministic seeded paper-trading session and print fills + equity."
    )
    parser.add_argument("--seed", default=7, type=int, help="Latency RNG seed (default: 7).")
    parser.add_argument("--cash", default="1000000", help="Initial cash (default: 1000000).")
    parser.add_argument("--symbol", default="RELIANCE", help="Symbol to trade (default: RELIANCE).")
    parser.add_argument("--price", default="100", help="Market & limit price (default: 100).")
    parser.add_argument("--qty", default="10", help="Order quantity (default: 10).")
    parser.add_argument(
        "--out",
        default=None,
        help="Optional path to write the JSON result to.",
    )
    add_output_args(parser)

    args = parser.parse_args(argv)
    opts = resolve_output(args)
    result = run(
        seed=args.seed,
        cash=args.cash,
        symbol=args.symbol,
        price=args.price,
        qty=args.qty,
    )
    text = json.dumps(result, indent=2, default=str) + "\n"
    if args.out:
        Path(args.out).write_text(text)
    if opts.fmt is OutputFormat.JSON:
        sys.stdout.write(text)
    else:
        cols = [
            Column("fill_id", "Fill ID", style="dim"),
            Column("instrument", "Instrument", style=SYMBOL),
            Column("side", "Side", style="bold yellow"),
            Column("quantity", "Qty", align="right", style="white"),
            Column("price", "Price", align="right", style="cyan", fmt=lambda v: format_inr(v)),
            Column("timestamp", "Timestamp", style="dim"),
        ]
        render(
            result["fills"],
            cols,
            opts.fmt,
            title=f"Paper Fills (seed={result['seed']} | Equity={format_inr(result['equity'])})",
            width=opts.width,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
