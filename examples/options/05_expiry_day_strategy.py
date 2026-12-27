"""options/05_expiry_day_strategy: Intraday expiry-day gamma/theta strategy.

Strategy: on expiry day gamma spikes near ATM while theta accelerates, so this
example simulates a delta-neutral gamma-scalping position — a long straddle at the open,
rebalanced intraday; it is long gamma and so pays theta (``theta_pnl`` is negative).
Legs are hand-rolled here — no `Strategy` subclass; the intraday path is a seeded GBM,
so runs are offline and deterministic.

Run::

    python examples/options/05_expiry_day_strategy.py --underlying BANKNIFTY --expiry 2024-12-25

Pitfalls::

    - Simulated, so it proves nothing about edge: one seeded GBM path (seed 42, re-seeded on each
      call, which also resets the global random state) whose volatility equals the iv used for
      pricing. Realised equals implied, so the result is noise around the theta-versus-gamma
      breakeven, and a single path says nothing about edge. Real expiry-day profit depends on
      realised versus implied vol, which needs real intraday option data.
    - Time: tau_open is 1/365 (one calendar day) and the session is cut into --steps equal slices.
      The real session is about 09:15 to 15:30 IST, and expiry-day implied vol is not flat through
      it. The last path point is treated as expiry, so the payoff is taken at a spot whose tau is
      still positive.
    - Hedging by call quantity: delta is neutralised by resizing the call leg, dividing by the
      call's delta. That is unbounded when the call is far OTM late in the day, and pin risk at the
      strike is exactly where gamma and this hedge are least stable. Fills are at Black-Scholes
      values; bid/ask, slippage, STT on exercised legs and freeze quantities on large orders are
      ignored.
    - theta_pnl is signed theta accrued by the position held at each step: a long straddle pays it.
      The expiry is only a label (it is not used in pricing), and lot_size is an argument, so
      confirm the real expiry calendar, holidays and the current lot size before trusting any scale.
"""

from __future__ import annotations

import datetime as dt
import sys
from decimal import Decimal as D
from typing import Any

from tantra.display import Column, render
from tantra.options import OptionKind, bs_greeks, bs_price

from tantra_examples.cli import add_out_arg, emit_json, make_parser
from tantra_examples.output import OutputFormat, add_output_args, format_inr, resolve_output

__all__ = ["main", "run"]


def _d(val: D | float | int) -> D:
    return val if isinstance(val, D) else D(str(val))


def _simulate_intraday_path(
    spot_open: float, drift: float, vol: float, steps: int, seed: int = 42
) -> list[float]:
    """Generate intraday spot path with GBM."""
    import random

    random.seed(seed)
    dt_step = 1.0 / (steps * 365)  # daily fraction per step
    path = [spot_open]
    for _ in range(steps - 1):
        z = random.gauss(0, 1)
        spot = path[-1] * (1 + drift * dt_step + vol * (dt_step**0.5) * z)
        path.append(spot)
    return path


def run(
    underlying: str = "BANKNIFTY",
    expiry: dt.date | None = None,
    spot_at_open: D | float = D("50000"),
    strike: D | float | None = None,
    iv: D | float = D("0.15"),
    lot_size: int = 15,
    intraday_steps: int = 100,
    rebalance_threshold: D | float = D("0.1"),  # rebalance when delta exceeds this
) -> dict[str, Any]:
    expiry = expiry or dt.date(2024, 12, 25)
    spot_open_d = _d(spot_at_open)
    strike_d = _d(strike) if strike is not None else D(round(float(spot_open_d) / 100) * 100)
    iv_d = _d(iv)
    tau_open_d = (D(1) / D(365)).quantize(D("1e-12"))  # expiry day: ~1 day to expiry
    r_d = D("0.07")

    # Initial straddle at open
    call_price_open = bs_price(OptionKind.CALL, spot_open_d, strike_d, tau_open_d, iv_d, r_d)
    put_price_open = bs_price(OptionKind.PUT, spot_open_d, strike_d, tau_open_d, iv_d, r_d)

    call_greeks_open = bs_greeks(OptionKind.CALL, spot_open_d, strike_d, tau_open_d, iv_d, r_d)
    put_greeks_open = bs_greeks(OptionKind.PUT, spot_open_d, strike_d, tau_open_d, iv_d, r_d)

    # Delta-neutral: long 1 call + long 1 put (net delta ≈ 0 near ATM)
    # Rebalance by adjusting position to stay delta-neutral
    path = _simulate_intraday_path(float(spot_open_d), 0.0, float(iv_d), intraday_steps)

    rebalance_log: list[dict[str, Any]] = []
    position = {"call": D(1), "put": D(1)}  # quantities (Decimal, delta is Decimal)
    cash_flow = D(0)  # cash from rebalancing
    theta_pnl = D(0)  # time decay accrued by the position held at each step (negative when long)
    threshold_d = _d(rebalance_threshold)

    for i, spot in enumerate(path):
        spot_d = D(str(spot))
        tau_d = max(D("1e-6"), D(intraday_steps - i) / D(intraday_steps) * tau_open_d)

        call_greeks = bs_greeks(OptionKind.CALL, spot_d, strike_d, tau_d, iv_d, r_d)
        put_greeks = bs_greeks(OptionKind.PUT, spot_d, strike_d, tau_d, iv_d, r_d)

        net_delta = position["call"] * call_greeks.delta + position["put"] * put_greeks.delta

        # Rebalance if |delta| > threshold
        if abs(net_delta) > threshold_d:
            # Adjust position to neutralize delta (simplified: flip one leg)
            adjustment = -net_delta / call_greeks.delta
            position["call"] += adjustment
            # Cash cost of adjustment
            call_price = bs_price(OptionKind.CALL, spot_d, strike_d, tau_d, iv_d, r_d)
            cash_flow -= adjustment * call_price * lot_size
            rebalance_log.append(
                {
                    "step": i,
                    "time_fraction": i / intraday_steps,
                    "spot": spot_d,
                    "net_delta_before": net_delta,
                    "adjustment": adjustment,
                    "cash_flow": -adjustment * call_price * lot_size,
                }
            )

        # theta is quoted per day and each step spans 1/steps of the one-day session
        theta_pnl += (
            (position["call"] * call_greeks.theta + position["put"] * put_greeks.theta)
            * lot_size
            / intraday_steps
        )

    # Final P&L at expiry (assume spot ends at last path value)
    spot_expiry = D(str(path[-1]))
    call_payoff = max(D(0), spot_expiry - strike_d)
    put_payoff = max(D(0), strike_d - spot_expiry)

    total_payoff = (position["call"] * call_payoff + position["put"] * put_payoff) * lot_size
    initial_cost = (call_price_open + put_price_open) * lot_size
    final_pnl = total_payoff - initial_cost + cash_flow

    return {
        "config": {
            "underlying": underlying,
            "expiry": expiry.isoformat(),
            "strike": strike_d,
            "spot_at_open": spot_open_d,
            "iv": iv_d,
            "lot_size": lot_size,
            "intraday_steps": intraday_steps,
            "rebalance_threshold": threshold_d,
        },
        "initial": {
            "call_price": call_price_open,
            "put_price": put_price_open,
            "total_premium": call_price_open + put_price_open,
            "call_delta": call_greeks_open.delta,
            "put_delta": put_greeks_open.delta,
        },
        "rebalances": rebalance_log,
        "summary": {
            "rebalance_count": len(rebalance_log),
            "total_rebalance_cash": cash_flow,
            "spot_at_expiry": spot_expiry,
            "final_pnl": final_pnl,
            "theta_pnl": theta_pnl,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument("--underlying", type=str, default="BANKNIFTY")
    parser.add_argument("--expiry", type=lambda s: dt.date.fromisoformat(s), default=None)
    parser.add_argument("--spot", type=D, default=D("50000"))
    parser.add_argument("--strike", type=D, default=None)
    parser.add_argument("--iv", type=D, default=D("0.15"))
    parser.add_argument("--lot-size", type=int, default=15)
    parser.add_argument("--steps", type=int, default=100)
    parser.add_argument("--threshold", type=D, default=D("0.1"))
    add_out_arg(parser)
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    result = run(
        underlying=args.underlying,
        expiry=args.expiry,
        spot_at_open=args.spot,
        strike=args.strike,
        iv=args.iv,
        lot_size=args.lot_size,
        intraday_steps=args.steps,
        rebalance_threshold=args.threshold,
    )

    if opts.fmt is OutputFormat.JSON or args.out:
        emit_json(result, args.out)
    else:
        s = result["summary"]
        rows = [
            {"metric": "Rebalances", "value": str(s["rebalance_count"])},
            {"metric": "Rebalance Cash", "value": format_inr(s["total_rebalance_cash"])},
            {"metric": "Expiry Spot", "value": format_inr(s["spot_at_expiry"])},
            {"metric": "Theta P&L", "value": format_inr(s["theta_pnl"])},
            {"metric": "Final P&L", "value": format_inr(s["final_pnl"])},
        ]
        render(
            rows,
            [
                Column("metric", "Metric", style="bold cyan"),
                Column("value", "Value", align="right", style="bold green"),
            ],
            opts.fmt,
            title=(
                f"Expiry-Day Delta-Neutral ({args.underlying} | "
                f"Strike={result['config']['strike']})"
            ),
            width=opts.width,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
