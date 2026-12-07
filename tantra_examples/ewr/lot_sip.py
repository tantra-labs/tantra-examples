"""Dynamic lot-sized equal-weight SIP simulation (whole shares, exact Decimal)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from tantra.order import OrderSide
from tantra_strategies.sdk.sizing import rebalance_equal_weight_lot_pool

from tantra_examples.ewr.model import SimResult
from tantra_examples.ewr.reporting import rebalance_changes
from tantra_examples.ewr.schedule import periodic_sessions
from tantra_examples.output import format_inr


def _nse_delivery_cost(side: str, qty: Decimal, price: Decimal) -> Decimal:
    from tantra_examples.backtest import nse_equity_delivery_fill_cost

    order_side = OrderSide.BUY if side == "buy" else OrderSide.SELL
    return nse_equity_delivery_fill_cost(order_side, qty, price)


def simulate_lot_sip(
    closes_by_date: Mapping[dt.date, Mapping[str, Decimal]],
    symbols: Sequence[str],
    *,
    start: dt.date,
    end: dt.date,
    lots: Decimal | int | str = Decimal(0),
    sip_period: str = "1m",
    no_of_sip: int | None = None,
    sip_duration_days: int | None = None,
    initial_corpus: Decimal = Decimal(0),
    sweep_residual: bool = True,
    apply_costs: bool = True,
    rebalance_after_sip: bool = True,
    ignore_unaffordable: bool = False,
) -> SimResult:
    """Simulate whole-share equal-weight portfolio with optional dynamic lot SIPs.

    When ``initial_corpus > 0``, Day 0 deploys the initial corpus without adding
    a separate SIP installment on Day 0; periodic SIPs (when ``lots > 0`` and
    ``no_of_sip != 0``) execute on subsequent scheduled sessions. When ``lots == 0``
    or ``no_of_sip == 0``, no SIP cash is assumed after Day 0. When
    ``ignore_unaffordable=True``, stocks that cannot buy even 1 share at equal
    weight in the first allocation are dropped permanently from the basket.
    """
    lots_dec = lots if isinstance(lots, Decimal) else Decimal(str(lots))
    if lots_dec < 0:
        raise ValueError(f"lots must be non-negative, got {lots}")
    if no_of_sip is not None and no_of_sip < 0:
        raise ValueError(f"no_of_sip must be non-negative, got {no_of_sip}")
    if sip_duration_days is not None and sip_duration_days < 0:
        raise ValueError(f"sip_duration_days must be non-negative, got {sip_duration_days}")
    if initial_corpus < 0:
        raise ValueError(f"initial_corpus must be non-negative, got {initial_corpus}")
    if initial_corpus == 0 and lots_dec == 0:
        raise ValueError("initial_corpus must be positive when lots == 0")
    if initial_corpus == 0 and no_of_sip == 0:
        raise ValueError("initial_corpus must be positive when no_of_sip == 0")

    cal = sorted(d for d in closes_by_date if start <= d <= end)
    if not cal:
        raise ValueError(f"No trading sessions in [{start}, {end}]")

    available_syms = {sym for day in cal for sym, px in closes_by_date[day].items() if px > 0}
    missing = [s for s in symbols if s not in available_syms]
    active_symbols = [s for s in symbols if s in available_syms]

    result = SimResult(initial_corpus=float(initial_corpus))
    result.missing_data = missing
    if not active_symbols:
        return result

    day0 = cal[0]
    sched_days = set(periodic_sessions(cal, start, end, sip_period))
    cost_fn = _nse_delivery_cost if apply_costs else None
    sip_cutoff = (
        start + dt.timedelta(days=sip_duration_days) if sip_duration_days is not None else None
    )

    held: dict[str, Decimal] = {s: Decimal(0) for s in active_symbols}
    last_close: dict[str, Decimal] = {}
    ever_held: set[str] = set()
    cash = initial_corpus
    total_invested = initial_corpus
    total_fees = Decimal(0)
    sips_executed = 0
    sip_amounts: list[Decimal] = []
    cash_inflows: dict[dt.date, float] = {}
    ignored_symbols: list[str] = []
    first_alloc_done = False

    for day in cal:
        today_prices = {s: px for s, px in closes_by_date[day].items() if s in held and px > 0}
        last_close.update(today_prices)
        is_day0 = day == day0

        if (is_day0 or day in sched_days) and today_prices:
            count_ok = (no_of_sip is None) or (sips_executed < no_of_sip)
            duration_ok = (sip_cutoff is None) or (day <= sip_cutoff)
            day_allows_sip = (not is_day0) if initial_corpus > 0 else True
            inject_sip = lots_dec > 0 and day_allows_sip and count_ok and duration_ok

            if inject_sip or (is_day0 and initial_corpus > 0) or rebalance_after_sip:
                active_lots = lots_dec if inject_sip else Decimal(0)
                if not first_alloc_done:
                    first_alloc_done = True
                    if ignore_unaffordable:
                        trial_sip = sum(today_prices.values(), Decimal(0)) * active_lots
                        trial_target = (cash + trial_sip) / Decimal(len(today_prices))
                        to_drop = [
                            sym for sym in sorted(today_prices) if today_prices[sym] > trial_target
                        ]
                        if 0 < len(to_drop) < len(today_prices):
                            ignored_symbols = to_drop
                            for sym in to_drop:
                                held.pop(sym, None)
                                today_prices.pop(sym, None)

                plan = rebalance_equal_weight_lot_pool(
                    prices=today_prices,
                    held_quantities=held,
                    pool_cash=cash,
                    lots=active_lots,
                    basket_size=len(today_prices),
                    sweep_residual=sweep_residual,
                    fill_cost_fn=cost_fn,
                )
                value_before = float(plan.total_equity_before_trades - plan.sip_budget)
                for sym, q in plan.target_quantities.items():
                    held[sym] = q
                cash = plan.cash_after
                total_fees += plan.fees

                if inject_sip and plan.sip_budget > 0:
                    total_invested += plan.sip_budget
                    sips_executed += 1
                    sip_amounts.append(plan.sip_budget)
                    cash_inflows[day] = float(plan.sip_budget)

                trades: list[dict[str, Any]] = []
                for sym, q in sorted(plan.sells.items()):
                    px = today_prices[sym]
                    cost = cost_fn("sell", q, px) if cost_fn else Decimal(0)
                    trades.append(
                        {
                            "symbol": sym,
                            "side": "sell",
                            "qty": int(q),
                            "price": float(px),
                            "notional": float(q * px),
                            "fee": float(cost),
                        }
                    )
                for sym, q in sorted(plan.buys.items()):
                    px = today_prices[sym]
                    cost = cost_fn("buy", q, px) if cost_fn else Decimal(0)
                    trades.append(
                        {
                            "symbol": sym,
                            "side": "buy",
                            "qty": int(q),
                            "price": float(px),
                            "notional": float(q * px),
                            "fee": float(cost),
                        }
                    )

                result.rebalances.append(
                    {
                        "date": day.isoformat(),
                        "value_before": value_before,
                        "sip_injected": float(plan.sip_budget),
                        "trades": trades,
                        "cash_after": float(cash),
                        "leg": "both",
                    }
                )

        ever_held.update(s for s, q in held.items() if q > 0)
        holdings_val = sum((held[s] * last_close[s] for s in held if s in last_close), Decimal(0))
        equity = cash + holdings_val
        result.equity_curve.append(
            {
                "date": day.isoformat(),
                "value": float(equity),
                "cash": float(cash),
            }
        )

    avg_sip = (
        sum(sip_amounts, Decimal(0)) / Decimal(len(sip_amounts)) if sip_amounts else Decimal(0)
    )
    result.rebalance_changes = rebalance_changes(result.rebalances)
    result.final_holdings = {s: int(q) for s, q in sorted(held.items()) if q > 0}
    result.never_held = [s for s in sorted(active_symbols) if s not in ever_held]
    result.initial_corpus = float(initial_corpus)
    result.sip_amount = float(avg_sip)
    result.total_invested = float(total_invested)
    result.sips_executed = sips_executed

    traded_notional = sum(t["notional"] for r in result.rebalances for t in r["trades"])
    final_val = Decimal(str(result.equity_curve[-1]["value"]))
    net_profit = final_val - total_invested

    from tantra_examples.metrics import curve_metrics, exposure_metrics

    c_metrics = {
        k: float(v)
        for k, v in curve_metrics(
            result.equity_curve,
            float(initial_corpus),
            cash_inflows=cash_inflows,
            total_invested=float(total_invested),
        ).items()
    }
    exposure = {
        k: float(v) for k, v in exposure_metrics(result.equity_curve, traded_notional).items()
    }
    result.metrics = {
        **c_metrics,
        "n_rebalances": float(max(0, len(result.rebalances) - 1)),
        "total_fees": float(total_fees),
        "turnover": exposure["turnover"],
        "avg_cash_pct": exposure["avg_cash_pct"],
        "n_fills": float(sum(len(r["trades"]) for r in result.rebalances)),
        "initial_corpus": float(initial_corpus),
        "total_invested": float(total_invested),
        "sips_executed": float(sips_executed),
        "avg_sip_amount": float(avg_sip),
        "net_profit": float(net_profit),
    }

    fee_desc = "NSE delivery" if apply_costs else "zero"
    if lots_dec == 0 or no_of_sip == 0:
        result.notes.append(
            f"Initial corpus {format_inr(initial_corpus)} (no subsequent SIPs), rebalanced every "
            f"{sip_period}; closes filled same session with {fee_desc} fees."
        )
    else:
        cap_note = f", capped at {no_of_sip} SIPs" if no_of_sip is not None else ""
        prefix = f"Initial corpus {format_inr(initial_corpus)} + " if initial_corpus > 0 else ""
        result.notes.append(
            f"{prefix}Dynamic lot SIP ({lots_dec}x basket price sum every {sip_period}{cap_note}); "
            f"closes filled same session with {fee_desc} fees."
        )
    if ignored_symbols:
        result.notes.append(
            f"Ignored unaffordable on first SIP ({len(ignored_symbols)}): "
            f"{', '.join(ignored_symbols)}"
        )
    return result
