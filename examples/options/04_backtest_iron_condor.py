"""options/04_backtest_iron_condor: Backtest an iron condor (4-leg credit spread).

Strategy: sell an OTM put spread and an OTM call spread, i.e. four legs total.
Teaches a defined-risk, range-bound payoff: max profit is the net credit, max loss
is the wider spread width minus the credit, with profit between the short strikes.
Legs are hand-rolled here — no `Strategy` subclass; runs are offline and
deterministic.

Run::

    python examples/options/04_backtest_iron_condor.py --underlying NIFTY --expiry 2024-12-26

Pitfalls::

    - Payoff table, not a backtest: P&L is evaluated at fixed spots around entry with all four legs
      held to expiry and priced at one flat iv, so skew (richer OTM puts), IV changes and early
      management (stops, rolling at 50 percent of credit) are absent. A real iron condor's drawdown
      happens before expiry, on a mark-to-market basis.
    - Strikes are absolute levels (23500/23300/24500/24700) while --spot is separate. Moving --spot
      without moving the strikes silently changes the structure, and nothing checks that put_long <
      put_short < call_short < call_long, so a bad ordering gives a nonsense width, not an error.
    - max_loss is the wider wing minus the credit and holds only if all four legs fill at the model
      prices. Legging in or out, bid/ask on four legs and partial fills are not modelled; the credit
      is a theoretical mid and shrinks on four spreads. Brokerage, STT on exercised legs and margin
      are ignored (margin is far more than the credit and ties up capital).
    - Assignment and pin risk: the model is European and cash-settled, so there is no early
      assignment, but a short strike finishing close to spot at expiry is a binary outcome decided
      in the last minutes. A physically settled stock-option version carries delivery obligations
      that this does not.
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
    put_short_strike: Decimal | float = Decimal("23500"),
    put_long_strike: Decimal | float = Decimal("23300"),
    call_short_strike: Decimal | float = Decimal("24500"),
    call_long_strike: Decimal | float = Decimal("24700"),
    days_to_expiry: int = 7,
    iv: Decimal | float = Decimal("0.15"),
    lot_size: int = 50,
) -> dict[str, Any]:
    expiry = expiry or dt.date(2024, 12, 26)
    spot_d = _d(spot_at_entry)
    ps_d = _d(put_short_strike)
    pl_d = _d(put_long_strike)
    cs_d = _d(call_short_strike)
    cl_d = _d(call_long_strike)
    tau_d = (Decimal(days_to_expiry) / Decimal(365)).quantize(Decimal("1e-12"))
    iv_d = _d(iv)
    r_d = Decimal("0.07")

    # Premiums for each leg (all short positions; bs_price returns exact Decimal).
    put_short = bs_price(OptionKind.PUT, spot_d, ps_d, tau_d, iv_d, r_d)
    put_long = bs_price(OptionKind.PUT, spot_d, pl_d, tau_d, iv_d, r_d)
    call_short = bs_price(OptionKind.CALL, spot_d, cs_d, tau_d, iv_d, r_d)
    call_long = bs_price(OptionKind.CALL, spot_d, cl_d, tau_d, iv_d, r_d)

    # Net credit = premium received - premium paid
    net_credit = (put_short - put_long) + (call_short - call_long)

    # Spread widths
    put_width = ps_d - pl_d
    call_width = cl_d - cs_d
    lot_d = Decimal(lot_size)

    max_loss = (max(put_width, call_width) - net_credit) * lot_d
    max_profit = net_credit * lot_d

    # Breakevens
    lower_breakeven = ps_d - net_credit
    upper_breakeven = cs_d + net_credit

    # P&L at expiry
    pnl_zones = []
    for spot_exp in (
        spot_d - Decimal("800"),
        spot_d - Decimal("500"),
        spot_d - Decimal("300"),
        ps_d,
        spot_d,
        cs_d,
        spot_d + Decimal("300"),
        spot_d + Decimal("500"),
        spot_d + Decimal("800"),
    ):
        put_short_payoff = max(_ZERO, ps_d - spot_exp)
        put_long_payoff = max(_ZERO, pl_d - spot_exp)
        call_short_payoff = max(_ZERO, spot_exp - cs_d)
        call_long_payoff = max(_ZERO, spot_exp - cl_d)

        put_pnl = (put_short - put_long - put_short_payoff + put_long_payoff) * lot_d
        call_pnl = (call_short - call_long - call_short_payoff + call_long_payoff) * lot_d
        total_pnl = put_pnl + call_pnl

        pnl_zones.append(
            {
                "spot_at_expiry": spot_exp,
                "put_leg_pnl": put_pnl,
                "call_leg_pnl": call_pnl,
                "total_pnl": total_pnl,
            }
        )

    return {
        "config": {
            "underlying": underlying,
            "expiry": expiry.isoformat(),
            "spot_at_entry": spot_d,
            "put_short_strike": ps_d,
            "put_long_strike": pl_d,
            "call_short_strike": cs_d,
            "call_long_strike": cl_d,
            "days_to_expiry": days_to_expiry,
            "iv": iv_d,
            "lot_size": lot_size,
        },
        "legs": {
            "put_short": {"strike": ps_d, "premium": put_short},
            "put_long": {"strike": pl_d, "premium": put_long},
            "call_short": {"strike": cs_d, "premium": call_short},
            "call_long": {"strike": cl_d, "premium": call_long},
        },
        "iron_condor": {
            "net_credit": net_credit,
            "max_profit": max_profit,
            "max_loss": max_loss,
            "lower_breakeven": lower_breakeven,
            "upper_breakeven": upper_breakeven,
            "profit_zone": f"[{lower_breakeven:.1f}, {upper_breakeven:.1f}]",
        },
        "pnl_zones": pnl_zones,
    }


def main(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument("--underlying", type=str, default="NIFTY")
    parser.add_argument("--expiry", type=dt.date.fromisoformat, default=None)
    parser.add_argument("--spot", type=Decimal, default=Decimal("24000"))
    parser.add_argument("--put-short", type=Decimal, default=Decimal("23500"))
    parser.add_argument("--put-long", type=Decimal, default=Decimal("23300"))
    parser.add_argument("--call-short", type=Decimal, default=Decimal("24500"))
    parser.add_argument("--call-long", type=Decimal, default=Decimal("24700"))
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
        put_short_strike=args.put_short,
        put_long_strike=args.put_long,
        call_short_strike=args.call_short,
        call_long_strike=args.call_long,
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
            Column("put_leg_pnl", "Put Spread", align="right", style="cyan", fmt=format_inr),
            Column("call_leg_pnl", "Call Spread", align="right", style="magenta", fmt=format_inr),
            Column("total_pnl", "Total P&L", align="right", style="bold green", fmt=format_inr),
        ]
        ic = result["iron_condor"]
        render(
            result["pnl_zones"],
            cols,
            opts.fmt,
            title=f"Iron Condor ({args.underlying} | Profit Zone={ic['profit_zone']})",
            width=opts.width,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
