"""Trade diffing and summary printing for equal-weight simulations."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from tantra.display import Column, OutputFormat, render, render_kv
from tantra_strategies.sdk.sizing import EqualWeightLotPlan

from tantra_examples.ewr.model import SimResult
from tantra_examples.output import (
    OutputOptions,
    format_inr,
    print_data_notes,
    print_equity_summary,
    print_metrics,
    print_notes,
    print_rebalance_schedule,
)


def trade_changes(trades: list[dict[str, Any]]) -> tuple[dict[str, int], dict[str, int]]:
    """Net share change per symbol from fills: ``(adds, sells)``, each ``{symbol: qty}``."""
    net: dict[str, int] = {}
    for t in trades:
        signed = t["qty"] if t["side"] == "buy" else -t["qty"]
        net[t["symbol"]] = net.get(t["symbol"], 0) + signed
    adds = {s: q for s, q in sorted(net.items()) if q > 0}
    sells = {s: -q for s, q in sorted(net.items()) if q < 0}
    return adds, sells


def format_changes(adds: dict[str, int], sells: dict[str, int]) -> str:
    """``adds [AAA+3, ZED+10]  sells [MID-5]``: symbols sorted, ``[]`` when empty."""
    add_text = ", ".join(f"{s}+{q}" for s, q in sorted(adds.items()))
    sell_text = ", ".join(f"{s}-{q}" for s, q in sorted(sells.items()))
    return f"adds [{add_text}]  sells [{sell_text}]"


def rebalance_changes(rebalances: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per rebalance, from its fills. A settlement-delayed buy leg is folded
    into the rebalance whose sell leg funded it."""
    groups: list[dict[str, Any]] = []
    for r in rebalances:
        if r.get("leg") == "buy" and groups:
            groups[-1]["trades"].extend(r["trades"])
        else:
            groups.append({"date": r["date"], "trades": list(r["trades"])})
    out = []
    for g in groups:
        adds, sells = trade_changes(g["trades"])
        out.append({"date": g["date"], "adds": adds, "sells": sells})
    return out


def print_lot_plan(
    prices: Mapping[str, Decimal],
    as_of: dt.date,
    plan: EqualWeightLotPlan,
    opts: OutputOptions | None = None,
) -> None:
    """Print the whole-share dynamic lot allocation summary and per-stock breakdown."""
    opts = opts or OutputOptions()
    pairs = [
        ("As-of session", as_of.isoformat()),
        ("Priced stocks", f"{len(prices)}"),
        ("1-lot basket sum (1 share each)", format_inr(plan.basket_unit_cost)),
        (f"{plan.lot_multiplier}-lot SIP installment", format_inr(plan.sip_budget)),
        (f"Per-stock target (/{len(prices)})", format_inr(plan.per_stock_budget)),
        ("Deployed in whole shares", format_inr(plan.deployed_amount)),
        ("Residual cash (before sweep)", format_inr(plan.residual_cash)),
        (
            "Unaffordable (0 shares)",
            ", ".join(plan.unaffordable) if plan.unaffordable else "None",
        ),
    ]
    if opts.fmt in (OutputFormat.TABLE, OutputFormat.PLAIN):
        render_kv(
            pairs,
            title=f"Dynamic Lot Plan ({plan.lot_multiplier} lots)",
            out=opts.out,
            width=opts.width,
            plain=opts.fmt is OutputFormat.PLAIN,
        )

    rows = [
        {
            "symbol": sym,
            "price": format_inr(prices[sym]),
            "target": format_inr(plan.per_stock_budget),
            "qty": int(plan.quantities[sym]),
            "value": format_inr(plan.quantities[sym] * prices[sym]),
        }
        for sym in sorted(prices, key=lambda s: prices[s], reverse=True)
    ]
    render(
        rows,
        [
            Column("symbol", "Symbol"),
            Column("price", "Price", align="right"),
            Column("target", "Target/Stock", align="right"),
            Column("qty", "Whole Qty", align="right"),
            Column("value", "Buy Value", align="right"),
        ],
        fmt=opts.fmt,
        title=f"Per-Stock Lot Breakdown ({as_of.isoformat()}, {plan.lot_multiplier} lots)",
        out=opts.out,
        width=opts.width,
    )


def print_summary(result: SimResult, opts: OutputOptions | None = None) -> None:
    """Print the simulation summary through the shared example output presets."""
    opts = opts or OutputOptions()
    metrics = dict(result.metrics)
    metrics["traded_notional"] = sum(t["notional"] for r in result.rebalances for t in r["trades"])
    print_rebalance_schedule(result.rebalances, opts)
    print_metrics(metrics, opts)
    print_equity_summary(result.equity_curve, opts)
    print_data_notes(opts, missing_data=result.missing_data, never_held=result.never_held)
    print_notes(getattr(result, "notes", ()), opts)
