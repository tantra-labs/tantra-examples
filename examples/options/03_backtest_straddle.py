"""options/03_backtest_straddle: Backtest a long ATM straddle.

Strategy: buy the ATM call and put at entry, hold to expiry, and compute P&L across
underlying moves. Teaches a long-volatility payoff: max loss is the premium paid,
breakeven at strike ± total premium, unlimited upside. Legs are hand-rolled here —
no `Strategy` subclass; runs are offline and deterministic.

Run::

    python examples/options/03_backtest_straddle.py --underlying NIFTY --expiry 2024-12-26

Pitfalls::

    - Not a historical backtest: it prints the expiry payoff at a fixed grid of spots around entry
      (entry -/+ 100, 300, 500). There is no price path, no dates and no sample of expiries, so it
      cannot show how often a straddle profits; use real chain history and many expiries for that.
    - Entry premium is the Black-Scholes value at one flat --iv and r=0.07, i.e. theoretical mid.
      Real fills cross the bid/ask spread, and the vol you pay (event premium, skew) is not the iv
      you assume; IV crush after an event is not modelled because iv never changes.
    - Costs and settlement are ignored: brokerage, exchange charges, slippage, and STT. STT on an
      exercised in-the-money option is charged on the settlement value, not the premium, so it can
      eat the profit near breakeven. Breakevens strike -/+ premium are therefore tighter than
      reality, and max_loss excludes costs.
    - lot_size is an argument (default 50), not the current contract specification; exchanges revise
      lot sizes and freeze quantities, which changes both P&L scale and how many orders a position
      needs.
"""

from __future__ import annotations

import datetime as dt
import sys
from decimal import Decimal
from typing import Any

from tantra.display import Column, render
from tantra.options import OptionKind, bs_price

from tantra_examples.cli import add_out_arg, emit_json, make_parser
from tantra_examples.output import OutputFormat, add_output_args, format_inr, resolve_output

__all__ = ["main", "run"]

_ZERO = Decimal("0")


def _d(val: Decimal | float | int | str) -> Decimal:
    return val if isinstance(val, Decimal) else Decimal(str(val))


def run(
    underlying: str = "NIFTY",
    expiry: dt.date | None = None,
    spot_at_entry: Decimal | float = Decimal("24000"),
    strike: Decimal | float | None = None,
    days_to_expiry: int = 7,
    iv: Decimal | float = Decimal("0.15"),
    lot_size: int = 50,
    premium_call: Decimal | float | None = None,
    premium_put: Decimal | float | None = None,
) -> dict[str, Any]:
    expiry = expiry or dt.date(2024, 12, 26)
    spot_d = _d(spot_at_entry)
    strike_d = _d(strike) if strike is not None else Decimal(round(spot_d / Decimal("50")) * 50)
    tau_d = (Decimal(days_to_expiry) / Decimal(365)).quantize(Decimal("1e-12"))
    iv_d = _d(iv)
    r_d = Decimal("0.07")

    # Premium via Black-Scholes or provided (bs_price returns exact Decimal).
    call_prem = (
        _d(premium_call)
        if premium_call is not None
        else bs_price(OptionKind.CALL, spot_d, strike_d, tau_d, iv_d, r_d)
    )
    put_prem = (
        _d(premium_put)
        if premium_put is not None
        else bs_price(OptionKind.PUT, spot_d, strike_d, tau_d, iv_d, r_d)
    )

    total_premium = call_prem + put_prem
    lower_breakeven = strike_d - total_premium
    upper_breakeven = strike_d + total_premium
    lot_d = Decimal(lot_size)

    # P&L at expiry for various underlying prices
    pnl_zones = []
    for offset in (-500, -300, -100):
        spot_exp = spot_d + Decimal(offset)
        call_payoff = max(_ZERO, spot_exp - strike_d)
        put_payoff = max(_ZERO, strike_d - spot_exp)
        pnl = (call_payoff + put_payoff - total_premium) * lot_d
        pnl_zones.append(
            {
                "spot_at_expiry": spot_exp,
                "call_payoff": call_payoff,
                "put_payoff": put_payoff,
                "total_payoff": call_payoff + put_payoff,
                "pnl": pnl,
            }
        )

    for spot_exp in (
        strike_d,
        spot_d + Decimal("100"),
        spot_d + Decimal("300"),
        spot_d + Decimal("500"),
    ):
        call_payoff = max(_ZERO, spot_exp - strike_d)
        put_payoff = max(_ZERO, strike_d - spot_exp)
        pnl = (call_payoff + put_payoff - total_premium) * lot_d
        pnl_zones.append(
            {
                "spot_at_expiry": spot_exp,
                "call_payoff": call_payoff,
                "put_payoff": put_payoff,
                "total_payoff": call_payoff + put_payoff,
                "pnl": pnl,
            }
        )

    return {
        "config": {
            "underlying": underlying,
            "expiry": expiry.isoformat(),
            "strike": strike_d,
            "spot_at_entry": spot_d,
            "days_to_expiry": days_to_expiry,
            "iv": iv_d,
            "lot_size": lot_size,
        },
        "straddle": {
            "premium_call": call_prem,
            "premium_put": put_prem,
            "total_premium": total_premium,
            "lower_breakeven": lower_breakeven,
            "upper_breakeven": upper_breakeven,
            "max_loss": -total_premium * lot_d,
            "max_profit": "unlimited",
        },
        "pnl_zones": pnl_zones,
    }


def main(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument("--underlying", type=str, default="NIFTY")
    parser.add_argument("--expiry", type=dt.date.fromisoformat, default=None)
    parser.add_argument("--spot", type=Decimal, default=Decimal("24000"))
    parser.add_argument("--strike", type=Decimal, default=None)
    parser.add_argument("--days-to-expiry", type=int, default=7)
    parser.add_argument("--iv", type=Decimal, default=Decimal("0.15"))
    parser.add_argument("--lot-size", type=int, default=50)
    add_out_arg(parser)
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    result = run(
        underlying=args.underlying,
        expiry=args.expiry,
        spot_at_entry=args.spot,
        strike=args.strike,
        days_to_expiry=args.days_to_expiry,
        iv=args.iv,
        lot_size=args.lot_size,
    )

    if opts.fmt is OutputFormat.JSON or args.out:
        emit_json(result, args.out)
    else:
        cols = [
            Column(
                "spot_at_expiry", "Expiry Spot", align="right", style="bold yellow", fmt=format_inr
            ),
            Column("call_payoff", "Call", align="right", style="cyan", fmt=format_inr),
            Column("put_payoff", "Put", align="right", style="magenta", fmt=format_inr),
            Column("total_payoff", "Payoff", align="right", style="white", fmt=format_inr),
            Column("pnl", "P&L", align="right", style="bold green", fmt=format_inr),
        ]
        st = result["straddle"]
        render(
            result["pnl_zones"],
            cols,
            opts.fmt,
            title=(
                f"Long Straddle ({args.underlying} | "
                f"BE=[{float(st['lower_breakeven']):,.0f}, {float(st['upper_breakeven']):,.0f}])"
            ),
            width=opts.width,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
