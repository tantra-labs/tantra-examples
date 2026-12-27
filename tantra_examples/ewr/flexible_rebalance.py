"""Flexible rule-based Alpha-30 backtest simulator with FIFO STCG/LTCG tracking."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from tantra.order import OrderSide
from tantra_strategies.sdk.rebalance_rules import (
    FlexibleRebalanceConfig,
    TaxLot,
    consume_fifo_lots,
    evaluate_flexible_rebalance,
)

from tantra_examples.ewr.schedule import periodic_sessions
from tantra_examples.metrics import curve_metrics, exposure_metrics


def _nse_delivery_cost(side: str, qty: Decimal, price: Decimal) -> Decimal:
    from tantra_examples.backtest import nse_equity_delivery_fill_cost

    order_side = OrderSide.BUY if side == "buy" else OrderSide.SELL
    return nse_equity_delivery_fill_cost(order_side, qty, price)


@dataclass(frozen=True, slots=True)
class FlexibleBacktestSummary:
    """Structured outcome of one flexible Alpha-30 backtest run."""

    label: str
    start: dt.date
    end: dt.date
    n_stocks: int
    n_held: int
    never_held: tuple[str, ...]
    initial_corpus: float
    sip_amount: float
    sip_period: str
    no_of_sip: int | None
    sips_executed: int
    sell_overweight_pct: float
    buy_underweight_pct: float
    sell_target_mode: str
    min_holding_days_for_sell: int
    keep_cash_handy: bool
    total_invested: float
    final_value: float
    final_cash: float
    final_cash_pct: float
    avg_cash_pct: float
    net_profit: float
    xirr_pct: float
    cagr_pct: float
    max_drawdown_pct: float
    sharpe: float
    calmar: float
    total_fees: float
    turnover: float
    n_rebalances: int
    n_sells: int
    n_buys: int
    realized_stcg: float
    realized_ltcg: float
    est_stcg_tax: float
    est_ltcg_tax: float
    post_tax_profit: float
    sample_decisions: tuple[dict[str, Any], ...]


def simulate_flexible_alpha30(
    closes_by_date: Mapping[dt.date, Mapping[str, Decimal]],
    symbols: Sequence[str],
    *,
    label: str,
    start: dt.date,
    end: dt.date,
    initial_corpus: Decimal = Decimal("0"),
    sip_amount: Decimal = Decimal("0"),
    sip_period: str = "1m",
    no_of_sip: int | None = None,
    sell_overweight_pct: Decimal = Decimal("12"),
    buy_underweight_pct: Decimal = Decimal("3"),
    target_weight_pct: Decimal | None = None,
    sell_target_mode: Literal["to_target", "to_band", "to_half_excess"] = "to_target",
    min_holding_days_for_sell: int = 0,
    keep_cash_handy: bool = True,
    apply_costs: bool = True,
    rebalance_after_sip: bool = True,
    capture_sample_decisions: bool = False,
) -> FlexibleBacktestSummary:
    """Run an Alpha-30 backtest using flexible ``should_sell`` / ``should_buy`` rules.

    - ``initial_corpus`` is available on Day 0.
    - ``sip_amount`` is injected on each scheduled SIP session (after Day 0 when
      ``initial_corpus > 0``, or starting Day 0 when ``initial_corpus == 0``).
    - If ``no_of_sip`` is ``None``, SIPs continue until ``end``.
    - FIFO tax lots track exact realized STCG (< 365 days) and LTCG (>= 365 days).
    """
    if initial_corpus < 0:
        raise ValueError(f"initial_corpus must be non-negative, got {initial_corpus}")
    if sip_amount < 0:
        raise ValueError(f"sip_amount must be non-negative, got {sip_amount}")
    if initial_corpus == 0 and sip_amount == 0:
        raise ValueError("Either initial_corpus or sip_amount must be positive")
    if no_of_sip is not None and no_of_sip < 0:
        raise ValueError(f"no_of_sip must be non-negative, got {no_of_sip}")

    cal = sorted(d for d in closes_by_date if start <= d <= end)
    if not cal:
        raise ValueError(f"No trading sessions in [{start}, {end}]")

    available_syms = {sym for day in cal for sym, px in closes_by_date[day].items() if px > 0}
    active_symbols = [s for s in symbols if s in available_syms]
    if not active_symbols:
        raise ValueError("No active symbols with positive prices in window")

    cfg = FlexibleRebalanceConfig(
        sell_overweight_pct=sell_overweight_pct,
        buy_underweight_pct=buy_underweight_pct,
        target_weight_pct=target_weight_pct,
        sell_target_mode=sell_target_mode,
        min_holding_days_for_sell=min_holding_days_for_sell,
        keep_cash_handy=keep_cash_handy,
    )

    day0 = cal[0]
    sched_days = set(periodic_sessions(cal, start, end, sip_period))
    cost_fn = _nse_delivery_cost if apply_costs else None

    held: dict[str, Decimal] = {s: Decimal(0) for s in active_symbols}
    lots_by_sym: dict[str, list[TaxLot]] = {s: [] for s in active_symbols}
    last_close: dict[str, Decimal] = {}
    ever_held: set[str] = set()
    cash = initial_corpus
    total_invested = initial_corpus
    total_fees = Decimal(0)
    realized_stcg = Decimal(0)
    realized_ltcg = Decimal(0)
    sips_executed = 0
    n_rebalances = 0
    n_sells = 0
    n_buys = 0
    traded_notional = 0.0
    cash_inflows: dict[dt.date, float] = {}
    equity_curve: list[dict[str, Any]] = []
    sample_decisions: list[dict[str, Any]] = []

    for day in cal:
        today_prices = {s: px for s, px in closes_by_date[day].items() if s in held and px > 0}
        last_close.update(today_prices)
        is_day0 = day == day0

        if (is_day0 or day in sched_days) and today_prices:
            count_ok = (no_of_sip is None) or (sips_executed < no_of_sip)
            day_allows_sip = (not is_day0) if initial_corpus > 0 else True
            inject_sip = sip_amount > 0 and day_allows_sip and count_ok

            if inject_sip or (is_day0 and initial_corpus > 0) or rebalance_after_sip:
                active_sip = sip_amount if inject_sip else Decimal(0)
                plan = evaluate_flexible_rebalance(
                    prices=today_prices,
                    held_quantities=held,
                    pool_cash=cash,
                    as_of_date=day,
                    sip_amount=active_sip,
                    config=cfg,
                    lots_by_symbol=lots_by_sym,
                    fill_cost_fn=cost_fn,
                )

                for sym, q in plan.sells.items():
                    px = today_prices[sym]
                    rem_lots, stcg, ltcg, _ = consume_fifo_lots(
                        lots_by_sym[sym], sell_qty=q, sell_price=px, sell_date=day
                    )
                    lots_by_sym[sym] = rem_lots
                    realized_stcg += stcg
                    realized_ltcg += ltcg
                    n_sells += 1
                    traded_notional += float(q * px)

                for sym, q in plan.buys.items():
                    px = today_prices[sym]
                    lots_by_sym[sym].append(TaxLot(qty=q, cost_per_share=px, acquired_date=day))
                    n_buys += 1
                    traded_notional += float(q * px)

                for sym, q in plan.target_quantities.items():
                    held[sym] = q
                cash = plan.cash_after
                total_fees += plan.fees
                n_rebalances += 1

                if inject_sip and active_sip > 0:
                    total_invested += active_sip
                    sips_executed += 1
                    cash_inflows[day] = float(active_sip)

                if (
                    capture_sample_decisions
                    and (plan.sells or plan.buys)
                    and len(sample_decisions) < 120
                ):
                    for d in plan.decisions:
                        if d.trade_side != "hold":
                            sample_decisions.append(
                                {
                                    "date": day.isoformat(),
                                    "symbol": d.symbol,
                                    "side": d.trade_side,
                                    "qty": int(d.trade_qty),
                                    "price": float(d.price),
                                    "value": float(d.current_value),
                                    "target": float(d.target_value),
                                    "deviation_pct": float(d.deviation_pct),
                                    "reason": d.sell_reason
                                    if d.trade_side == "sell"
                                    else d.buy_reason,
                                }
                            )

        ever_held.update(s for s, q in held.items() if q > 0)
        holdings_val = sum((held[s] * last_close[s] for s in held if s in last_close), Decimal(0))
        equity = cash + holdings_val
        equity_curve.append({"date": day.isoformat(), "value": float(equity), "cash": float(cash)})

    final_val = Decimal(str(equity_curve[-1]["value"]))
    net_profit = final_val - total_invested
    final_cash_pct = float((cash / final_val) * Decimal(100)) if final_val > 0 else 0.0

    c_metrics = {
        k: float(v)
        for k, v in curve_metrics(
            equity_curve,
            float(initial_corpus),
            cash_inflows=cash_inflows,
            total_invested=float(total_invested),
        ).items()
    }
    exposure = {k: float(v) for k, v in exposure_metrics(equity_curve, traded_notional).items()}

    est_stcg_tax = max(Decimal(0), realized_stcg) * cfg.stcg_tax_rate
    est_ltcg_tax = max(Decimal(0), realized_ltcg) * cfg.ltcg_tax_rate
    post_tax_profit = net_profit - est_stcg_tax - est_ltcg_tax

    n_held = sum(1 for q in held.values() if q > 0)
    never_held = tuple(s for s in sorted(active_symbols) if s not in ever_held)

    return FlexibleBacktestSummary(
        label=label,
        start=start,
        end=end,
        n_stocks=len(active_symbols),
        n_held=n_held,
        never_held=never_held,
        initial_corpus=float(initial_corpus),
        sip_amount=float(sip_amount),
        sip_period=sip_period,
        no_of_sip=no_of_sip,
        sips_executed=sips_executed,
        sell_overweight_pct=float(sell_overweight_pct),
        buy_underweight_pct=float(buy_underweight_pct),
        sell_target_mode=sell_target_mode,
        min_holding_days_for_sell=min_holding_days_for_sell,
        keep_cash_handy=keep_cash_handy,
        total_invested=float(total_invested),
        final_value=float(final_val),
        final_cash=float(cash),
        final_cash_pct=round(final_cash_pct, 2),
        avg_cash_pct=round(exposure["avg_cash_pct"], 2),
        net_profit=float(net_profit),
        xirr_pct=round(c_metrics.get("xirr_pct", 0.0), 2),
        cagr_pct=round(c_metrics.get("cagr_pct", 0.0), 2),
        max_drawdown_pct=round(c_metrics.get("max_drawdown_pct", 0.0), 2),
        sharpe=round(c_metrics.get("sharpe", 0.0), 2),
        calmar=round(c_metrics.get("calmar", 0.0), 2),
        total_fees=round(float(total_fees), 2),
        turnover=round(exposure["turnover"], 2),
        n_rebalances=max(0, n_rebalances - 1),
        n_sells=n_sells,
        n_buys=n_buys,
        realized_stcg=round(float(realized_stcg), 2),
        realized_ltcg=round(float(realized_ltcg), 2),
        est_stcg_tax=round(float(est_stcg_tax), 2),
        est_ltcg_tax=round(float(est_ltcg_tax), 2),
        post_tax_profit=round(float(post_tax_profit), 2),
        sample_decisions=tuple(sample_decisions),
    )
