"""stocksharp/05_risk_parity: Risk-parity portfolio rebalancer (port of StockSharp risk sample).

Strategy: dynamic allocation across 10 NIFTY scrips, weighted inversely to their
60-day historical volatility (risk parity: equal risk contribution). Built with
``PortfolioStrategy`` from swappable parts —
``StaticUniverse`` + ``InverseVolatility`` + ``EveryNDays`` — exactly the
composition pattern of ``strategies/06_equal_weight_rebalance.py``, then replayed
on synthetic bars with a ``LedgerContext`` (the same manual replay harness that
example 06 uses: each order fills at its instrument's last close).

Each symbol gets a distinct volatility regime (low to high), so inverse-vol
weights concentrate in the quiet scrips.  Rebalance cadence is every 20 sessions
with a 65-bar history buffer (60-day vol lookback + warm-up).

Runs offline and deterministic; no adapter, no Parquet store.  Sizes are whole
shares via the framework; lot size and freeze limits are not applied here
(see ``02_twap_vwap.py`` for the freeze-limit slicer).

Run::

    python examples/stocksharp/05_risk_parity.py \
        --symbols 10 --bars 260 --rebalance-days 20 --seed 42
    python examples/stocksharp/05_risk_parity.py \
        --symbols 10 --bars 260 --rebalance-days 10 --out risk_parity.json

Pitfalls::

    - Inverse-vol weights use the history available at each rebalance; the first
      rebalance happens only after the 65-bar history buffer fills, so early
      sessions carry equal weight until the vol lookback is populated.
    - Volatility is backward-looking (60-day sample stdev of simple returns) and
      regime changes catch the weights stale until the next rebalance.
    - Weights are long-only, sum to the allocation fraction (0.98); the residual
      stays in cash.  Shorts, leverage and concentration caps are not applied.
    - Fills are at each instrument's last close at rebalance time — a one-bar
      lag vs live execution, and a name not yet fed in that session fills stale.
    - Synthetic geometric random walks have stationary vol by construction; real
      scrip vols cluster and jump, so risk parity on real data needs vol
      forecasting, not just trailing stdev.
"""

from __future__ import annotations

import random
import sys
from datetime import date
from decimal import Decimal
from typing import Any

from tantra.bar import Bar
from tantra.context import LedgerContext
from tantra.display import SYMBOL, Column, render
from tantra.instrument import InstrumentId
from tantra.portfolio_strategy import (
    EveryNDays,
    InverseVolatility,
    PortfolioStrategy,
    StaticUniverse,
)
from tantra.trade import Trade

from tantra_examples.cli import add_out_arg, emit_json, make_parser
from tantra_examples.output import OutputFormat, add_output_args, format_inr, resolve_output
from tantra_examples.synthetic import session_ts, weekdays

__all__ = ["main", "run"]

DEFAULT_SYMBOLS = 10
DEFAULT_BARS = 260
DEFAULT_REBALANCE_DAYS = 20
DEFAULT_CAPITAL = Decimal("1000000")
VOL_LOOKBACK = 60
HISTORY_LEN = VOL_LOOKBACK + 5


def _d(val: Decimal | float | int) -> Decimal:
    return val if isinstance(val, Decimal) else Decimal(str(val))


def _symbol_bars(
    symbol: str,
    sessions: list[date],
    vol: float,
    seed: int,
    base: float = 1000.0,
    drift: float = 0.02,
) -> list[Bar]:
    """One synthetic scrip: geometric random walk with its own vol and seed."""
    rng = random.Random(seed)
    bars: list[Bar] = []
    price = base
    for day in sessions:
        price = max(price * (1.0 + drift + rng.gauss(0.0, vol)), 1.0)
        p_d = Decimal(str(price))
        bars.append(
            Bar(
                InstrumentId(symbol, "NSE"),
                session_ts(day),
                p_d,
                p_d,
                p_d,
                p_d,
                Decimal("1000000"),
            )
        )
    return bars


def _build_bars(
    symbols: int = DEFAULT_SYMBOLS,
    bars: int = DEFAULT_BARS,
    seed: int = 42,
) -> list[Bar]:
    """Deterministic multi-scrip bars: one session index shared by all symbols."""
    sessions = weekdays(date(2026, 1, 5), bars)
    out: list[Bar] = []
    for i in range(symbols):
        symbol = f"SCRIP{i + 1:02d}"
        vol = 0.005 + i * 0.004  # 0.5% to 4.1% daily vol across the universe
        out.extend(_symbol_bars(symbol, sessions, vol, seed + 100 + i))
    # Interleaved by session (like a real tape) so every symbol's history grows
    # in step; deterministic given the inputs.
    out.sort(key=lambda b: (b.ts, b.instrument_id.symbol))
    return out


def run(
    symbols: int = DEFAULT_SYMBOLS,
    bars: int = DEFAULT_BARS,
    rebalance_days: int = DEFAULT_REBALANCE_DAYS,
    seed: int = 42,
    capital: Decimal | float = DEFAULT_CAPITAL,
    allocation: Decimal | float = Decimal("0.98"),
) -> dict[str, Any]:
    """Risk parity over ``symbols`` scrips via PortfolioStrategy + manual replay."""
    capital_d = _d(capital)
    allocation_d = _d(allocation)
    bar_list = _build_bars(symbols=symbols, bars=bars, seed=seed)
    instruments = [InstrumentId(f"SCRIP{i + 1:02d}", "NSE") for i in range(symbols)]

    strat = PortfolioStrategy(
        universe=StaticUniverse(instruments),
        weighting=InverseVolatility(lookback=VOL_LOOKBACK),
        schedule=EveryNDays(rebalance_days),
        allocation=allocation_d,
        history_len=HISTORY_LEN,
        name="risk_parity",
    )
    strat.bind(LedgerContext(cash=capital_d))

    last_close: dict[InstrumentId, Decimal] = {}
    rebalance_sessions: set[int] = set()
    strat.on_start()
    for b in bar_list:
        last_close[b.instrument_id] = b.close
        strat.on_bar(b)
        intents = list(strat.drain_intents())
        if intents:
            rebalance_sessions.add(b.ts)
            for intent in intents:
                fill_price = last_close[intent.instrument_id]
                strat.handle_fill(
                    Trade(
                        intent.instrument_id,
                        intent.side,
                        intent.quantity,
                        fill_price,
                        b.ts,
                    )
                )
    strat.on_stop()

    positions = strat.ctx.positions()
    closes = {b.instrument_id: b.close for b in bar_list}  # final session wins
    equity = strat.ctx.cash().to_major() + sum(
        (q * closes[i] for i, q in positions.items()),
        Decimal("0"),
    )
    target_weight = float(allocation_d) / symbols
    weights: list[dict[str, Any]] = []
    for i in instruments:
        w = (
            float(positions.get(i, Decimal(0)) * closes.get(i, Decimal(0)) / equity)
            if equity > 0
            else 0.0
        )
        weights.append({"symbol": i.symbol, "quantity": positions.get(i, Decimal(0)), "weight": w})

    return {
        "strategy": {
            "name": strat.name,
            "warmup_bars": strat.warmup_bars,
            "params": {
                "symbols": symbols,
                "bars": bars,
                "rebalance_days": rebalance_days,
                "vol_lookback": VOL_LOOKBACK,
                "allocation": allocation_d,
            },
        },
        "config": {
            "symbols": symbols,
            "bars": bars,
            "rebalance_days": rebalance_days,
            "capital": capital_d,
            "allocation": allocation_d,
            "seed": seed,
        },
        "summary": {
            "universe_size": symbols,
            "rebalances": len(rebalance_sessions),
            "final_equity": equity,
            "final_cash": strat.ctx.cash().to_major(),
            "target_weight": target_weight,
            "max_weight_deviation": (
                max(abs(h["weight"] - target_weight) for h in weights) if weights else 0.0
            ),
            "positions_handled": sum(1 for h in weights if h["quantity"] != 0),
        },
        "holdings": sorted(weights, key=lambda h: h["symbol"]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument("--symbols", type=int, default=DEFAULT_SYMBOLS)
    parser.add_argument("--bars", type=int, default=DEFAULT_BARS)
    parser.add_argument("--rebalance-days", type=int, default=DEFAULT_REBALANCE_DAYS)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--capital", type=Decimal, default=DEFAULT_CAPITAL)
    parser.add_argument("--allocation", type=Decimal, default=Decimal("0.98"))
    add_out_arg(parser)
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    result = run(
        symbols=args.symbols,
        bars=args.bars,
        rebalance_days=args.rebalance_days,
        seed=args.seed,
        capital=args.capital,
        allocation=args.allocation,
    )

    if opts.fmt is OutputFormat.JSON or args.out:
        emit_json(result, args.out)
    else:
        cols = [
            Column("symbol", "Symbol", style=SYMBOL),
            Column("quantity", "Qty", align="right", style="cyan"),
            Column(
                "weight",
                "Weight %",
                align="right",
                style="bold green",
                fmt=lambda v: f"{float(v) * 100:.2f}%",
            ),
        ]
        s = result["summary"]
        render(
            result["holdings"],
            cols,
            opts.fmt,
            title=(
                f"Risk Parity ({s['universe_size']} symbols | "
                f"Equity={format_inr(s['final_equity'])})"
            ),
            width=opts.width,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
