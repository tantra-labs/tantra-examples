"""options/08_iron_condor_hedging: Iron condor with dynamic delta hedging.

Strategy: extend ``04_backtest_iron_condor.py`` — sell an OTM put spread and an
OTM call spread (4 legs, net credit), then delta-hedge the position intraday on
a simulated spot path: each bar, re-price the 4 legs with
``tantra.options.bs_greeks`` (the same math as
``02_greeks_calculation``), sum net delta/gamma/vega, and when ``|net delta|``
breaches the Greek risk bound (0.25 underlying units by default) trade the
underlying futures to flatten delta. Gamma/vega breaches are logged but not
hedged here (gamma scalping and vega hedging are separate desks). Greeks are
checked against ``tantra_examples.options.GreekRiskBounds``.

Premium-side STT on the sell side of all four opening legs is modelled via
``tantra_examples.options.option_sell_stt``; buying to close attracts none.
European, cash-settled index options via ICCL (T+1) — no exercise or delivery
leg. Runs are offline and deterministic on a seeded intraday path.

Run::

    python examples/options/08_iron_condor_hedging.py \\
        --spot 24000 --wings 200 --iv 0.15 --steps 72
    python examples/options/08_iron_condor_hedging.py \\
        --dte 7 --delta-bound 0.10 --gamma-bound 0.002 --out hedge.json

Pitfalls::

    - Delta hedging an iron condor is not risk-free: gamma jumps near the short
      strikes, vega (vol) risk is unhedged, and pin risk sits exactly where the
      hedge is least stable. This example hedges delta only.
    - Greeks come from flat-iv Black-Scholes: skew, smile and iv term structure
      are ignored, so the hedge ratio is only as good as the model.
    - The underlying futures hedge is assumed to fill at spot with zero cost, no
      freeze limits and no lot rounding; real futures have their own lot size,
      STT and margin.
    - The seeded GBM path has realised vol equal to implied vol, so it shows
      mechanics, not edge; real intraday option data is required for that.
    - STT is charged on the four sell legs at entry and sunk regardless of
      outcome; re-verify the rate against the latest SEBI/NSE circular.
    - Square-off at 15:20 IST is a hard model exit; broker MIS square-off is
      policy-dependent.
"""

from __future__ import annotations

import random
import sys
from decimal import Decimal as D
from typing import Any

from tantra.display import Column, render
from tantra.options import OptionKind, bs_greeks, bs_price

from tantra_examples.cli import add_out_arg, emit_json, make_parser
from tantra_examples.options import (
    GreekRiskBounds,
    check_greek_bounds,
    option_sell_stt,
)
from tantra_examples.output import OutputFormat, add_output_args, format_inr, resolve_output

__all__ = ["main", "run"]

SESSION_OPEN_MINUTE = 9 * 60 + 15  # 09:15 IST
ENTRY_MINUTE = 9 * 60 + 20  # 09:20 IST
SQUARE_OFF_MINUTE = 15 * 60 + 20  # 15:20 IST
SESSION_CLOSE_MINUTE = 15 * 60 + 30  # 15:30 IST
SESSION_MINUTES = SESSION_CLOSE_MINUTE - SESSION_OPEN_MINUTE


def _d(val: D | float | int) -> D:
    return val if isinstance(val, D) else D(str(val))


def _simulate_intraday_path(
    spot_open: float, vol: float, steps: int, seed: int = 42
) -> list[float]:
    """Seeded GBM intraday path; re-seeded per call for determinism."""
    rng = random.Random(seed)
    dt_step = 1.0 / (steps * 365.0)
    path = [spot_open]
    for _ in range(steps - 1):
        z = rng.gauss(0.0, 1.0)
        path.append(path[-1] * (1.0 + vol * (dt_step**0.5) * z))
    return path


def run(
    underlying: str = "NIFTY",
    spot_at_entry: D | float = D("24000"),
    put_short_strike: D | float = D("23500"),
    put_long_strike: D | float = D("23300"),
    call_short_strike: D | float = D("24500"),
    call_long_strike: D | float = D("24700"),
    iv: D | float = D("0.15"),
    lot_size: int = 50,
    steps: int = 72,  # 5-min bars 09:20 -> 15:20
    dte: int = 7,  # days to expiry at entry
    delta_bound: D | float = D("0.25"),  # underlying units; hedge when |net delta| exceeds
    gamma_bound: D | float = D("0.005"),
    vega_bound: D | float = D("0.50"),
    seed: int = 42,
) -> dict[str, Any]:
    """Short iron condor opened at entry; delta-hedged intraday; square off at 15:20."""
    spot_entry_d = _d(spot_at_entry)
    strikes = {
        "put_short": _d(put_short_strike),
        "put_long": _d(put_long_strike),
        "call_short": _d(call_short_strike),
        "call_long": _d(call_long_strike),
    }
    iv_d = _d(iv)
    r_d = D("0.07")
    delta_bound_d = _d(delta_bound)
    gamma_bound_d = _d(gamma_bound)
    vega_bound_d = _d(vega_bound)

    def tau_at(minute_of_session: float) -> D:
        """Years to expiry: whole days left plus the session fraction of today."""
        tau_val = dte / 365.0 + (SESSION_MINUTES - minute_of_session) / (SESSION_MINUTES * 365.0)
        return max(D("1e-6"), D(str(tau_val)))

    tau_entry = tau_at(ENTRY_MINUTE - SESSION_OPEN_MINUTE)

    # Opening premiums (mid) and net credit received.
    prem = {
        leg: bs_price(
            OptionKind.PUT if leg.startswith("put") else OptionKind.CALL,
            spot_entry_d,
            strike,
            tau_entry,
            iv_d,
            r_d,
        )
        for leg, strike in strikes.items()
    }
    net_credit = (prem["put_short"] - prem["put_long"]) + (prem["call_short"] - prem["call_long"])

    # Sell-side premium STT on all four opening legs, sunk at entry.
    stt_total = (
        option_sell_stt(prem["put_short"], lot_size)
        + option_sell_stt(prem["put_long"], lot_size)
        + option_sell_stt(prem["call_short"], lot_size)
        + option_sell_stt(prem["call_long"], lot_size)
    )

    path = _simulate_intraday_path(float(spot_entry_d), float(iv_d), steps, seed)
    bounds = GreekRiskBounds(
        max_net_delta=delta_bound_d,
        max_gamma=gamma_bound_d,
        max_vega=vega_bound_d,
    )

    hedge_trades: list[dict[str, Any]] = []
    greek_snapshots: list[dict[str, Any]] = []
    breach_count = 0
    hedge_cash = D(0)  # cash from underlying hedges (buy -> negative, sell -> positive)

    last_spot_d = D(str(path[-1]))
    last_step = len(path) - 1
    last_tau = tau_entry
    for i, spot in enumerate(path):
        spot_d = D(str(spot))
        step_abs_minute = ENTRY_MINUTE + i * ((SQUARE_OFF_MINUTE - ENTRY_MINUTE) / (last_step))
        step_minute = step_abs_minute - SESSION_OPEN_MINUTE
        tau = tau_at(step_minute)
        last_tau = tau

        # Position Greeks: short legs contribute negative of their Greeks.
        legs = {
            leg: bs_greeks(
                OptionKind.PUT if leg.startswith("put") else OptionKind.CALL,
                spot_d,
                strike,
                tau,
                iv_d,
                r_d,
            )
            for leg, strike in strikes.items()
        }
        net_delta = sum(
            ((-D(1) if leg.endswith("_short") else D(1)) * g.delta for leg, g in legs.items()),
            D(0),
        )
        net_gamma = sum(
            ((-D(1) if leg.endswith("_short") else D(1)) * g.gamma for leg, g in legs.items()),
            D(0),
        )
        net_vega = sum(
            ((-D(1) if leg.endswith("_short") else D(1)) * g.vega for leg, g in legs.items()),
            D(0),
        )

        greek_snapshots.append(
            {
                "step": i,
                "time": f"{int(step_abs_minute) // 60:02d}:{int(step_abs_minute) % 60:02d}",
                "spot": spot_d,
                "tau_days": tau * D(365),
                "net_delta": net_delta,
                "net_gamma": net_gamma,
                "net_vega": net_vega,
            }
        )

        breaches = check_greek_bounds(net_delta, net_gamma, net_vega, bounds)
        breach_count += len(breaches)

        # Delta hedge: flatten net delta with the underlying futures (delta = 1 per unit).
        if abs(net_delta) > delta_bound_d:
            hedge_qty = round(-net_delta)  # opposite sign to flatten
            if hedge_qty != 0:
                hedge_cash -= hedge_qty * spot_d  # buy -> cash out, sell -> cash in
                hedge_trades.append(
                    {
                        "step": i,
                        "time": greek_snapshots[-1]["time"],
                        "spot": spot_d,
                        "net_delta_before": net_delta,
                        "hedge_qty": hedge_qty,
                        "cash_flow": -hedge_qty * spot_d,
                    }
                )

        # Hard square-off at 15:20 IST: close the loop at this step.
        if step_abs_minute >= SQUARE_OFF_MINUTE:
            last_spot_d = spot_d
            last_step = i
            break

    # Mark-to-model close at square-off: buy back the legs at current premiums.
    tau_exit = last_tau
    close_prem = {
        leg: bs_price(
            OptionKind.PUT if leg.startswith("put") else OptionKind.CALL,
            last_spot_d,
            strike,
            tau_exit,
            iv_d,
            r_d,
        )
        for leg, strike in strikes.items()
    }
    # Short legs: keep (open - close) premium per lot.
    leg_pnl = {leg: (prem[leg] - close_prem[leg]) * lot_size for leg in strikes}
    gross_pnl = sum(leg_pnl.values(), D(0))
    net_pnl = gross_pnl - stt_total + hedge_cash

    return {
        "config": {
            "underlying": underlying,
            "spot_at_entry": spot_entry_d,
            "strikes": strikes,
            "iv": iv_d,
            "lot_size": lot_size,
            "steps": steps,
            "dte": dte,
            "delta_bound": delta_bound_d,
            "gamma_bound": gamma_bound_d,
            "vega_bound": vega_bound_d,
            "seed": seed,
        },
        "entry": {
            "time": "09:20",
            "premiums": prem,
            "net_credit": net_credit,
            "stt_total": stt_total,
            "breakeven_lower": strikes["put_short"] - net_credit,
            "breakeven_upper": strikes["call_short"] + net_credit,
        },
        "greeks": greek_snapshots,
        "risk": {
            "breach_count": breach_count,
            "final_net_delta": greek_snapshots[-1]["net_delta"] if greek_snapshots else D(0),
            "final_net_gamma": greek_snapshots[-1]["net_gamma"] if greek_snapshots else D(0),
            "final_net_vega": greek_snapshots[-1]["net_vega"] if greek_snapshots else D(0),
        },
        "exit": {
            "time": "15:20",
            "spot": last_spot_d,
            "premiums": close_prem,
            "leg_pnl": leg_pnl,
        },
        "hedge": {
            "trades": hedge_trades,
            "trade_count": len(hedge_trades),
            "hedge_cash": hedge_cash,
        },
        "summary": {
            "net_credit": net_credit,
            "close_pnl": gross_pnl,
            "stt_total": stt_total,
            "hedge_cash": hedge_cash,
            "net_pnl": net_pnl,
            "return_on_credit_pct": (net_pnl / (net_credit * lot_size) * 100)
            if net_credit > 0
            else D(0),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument("--underlying", type=str, default="NIFTY")
    parser.add_argument("--spot", type=D, default=D("24000"))
    parser.add_argument("--put-short", type=D, default=D("23500"))
    parser.add_argument("--put-long", type=D, default=D("23300"))
    parser.add_argument("--call-short", type=D, default=D("24500"))
    parser.add_argument("--call-long", type=D, default=D("24700"))
    parser.add_argument("--wings", type=D, default=None)
    parser.add_argument("--iv", type=D, default=D("0.15"))
    parser.add_argument("--lot-size", type=int, default=50)
    parser.add_argument("--steps", type=int, default=72)
    parser.add_argument("--dte", type=int, default=7)
    parser.add_argument("--delta-bound", type=D, default=D("0.25"))
    parser.add_argument("--gamma-bound", type=D, default=D("0.005"))
    parser.add_argument("--vega-bound", type=D, default=D("0.50"))
    parser.add_argument("--seed", type=int, default=42)
    add_out_arg(parser)
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    if args.wings is not None:
        args.put_short = args.spot - args.wings
        args.put_long = args.spot - D(2) * args.wings
        args.call_short = args.spot + args.wings
        args.call_long = args.spot + D(2) * args.wings

    result = run(
        underlying=args.underlying,
        spot_at_entry=args.spot,
        put_short_strike=args.put_short,
        put_long_strike=args.put_long,
        call_short_strike=args.call_short,
        call_long_strike=args.call_long,
        iv=args.iv,
        lot_size=args.lot_size,
        steps=args.steps,
        dte=args.dte,
        delta_bound=args.delta_bound,
        gamma_bound=args.gamma_bound,
        vega_bound=args.vega_bound,
        seed=args.seed,
    )

    if opts.fmt is OutputFormat.JSON or args.out:
        emit_json(result, args.out)
    else:
        s = result["summary"]
        r = result["risk"]
        rows = [
            {"metric": "Net Credit", "value": format_inr(s["net_credit"])},
            {"metric": "Risk Breaches", "value": str(r["breach_count"])},
            {"metric": "Hedge Trades", "value": str(result["hedge"]["trade_count"])},
            {"metric": "Close P&L", "value": format_inr(s["close_pnl"])},
            {"metric": "Hedge Cash", "value": format_inr(s["hedge_cash"])},
            {"metric": "Net P&L (after STT)", "value": format_inr(s["net_pnl"])},
            {"metric": "Return on Credit", "value": f"{float(s['return_on_credit_pct']):+.2f}%"},
        ]
        render(
            rows,
            [
                Column("metric", "Metric", style="bold cyan"),
                Column("value", "Value", align="right", style="bold green"),
            ],
            opts.fmt,
            title=f"Iron Condor Hedging ({args.underlying} | DTE={args.dte})",
            width=opts.width,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
