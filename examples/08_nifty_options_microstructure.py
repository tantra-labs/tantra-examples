"""08 — NFO options microstructure.

Walks through NFO weekly-option mechanics: lot size, strike step, premium, and
the ATM straddle break-even — all in exact Decimal.

Pitfalls::
    - Options expire weekly; theta decays fast and most OTM options go to zero —
      a long premium is not "cheap" near expiry.
    - Strike steps and lot sizes differ per underlying; margin/freeze limits
      treat options contracts (not shares) as the trading unit.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from decimal import Decimal

from tantra.display import Column, render

from tantra_examples.cli import make_parser
from tantra_examples.output import add_output_args, format_inr, resolve_output

LOT_SIZE = Decimal("75")  # NIFTY weekly lot
STRIKE_STEP = Decimal("50")  # NIFTY strike step
PREMIUM = Decimal("185.00")
SPOT = Decimal("24650.00")


@dataclass(frozen=True, slots=True)
class OptionLeg:
    kind: str
    strike: Decimal
    premium: Decimal
    lots: int

    @property
    def contract_value(self) -> Decimal:
        return self.premium * LOT_SIZE * Decimal(self.lots)


def main(
    spot: Decimal = SPOT,
    premium: Decimal = PREMIUM,
    lot_size: Decimal = LOT_SIZE,
    strike_step: Decimal = STRIKE_STEP,
) -> dict[str, object]:
    # Two ATM strikes around the spot, one lot each.
    atm_strike = (spot // strike_step) * strike_step
    call = OptionLeg("CE", atm_strike, premium, 1)
    put = OptionLeg("PE", atm_strike, premium, 1)

    premium_outlay = (call.premium + put.premium) * lot_size
    # Straddle break-even = spot +/- total premium per share.
    total_premium_per_share = premium + premium
    upper_break_even = spot + total_premium_per_share
    lower_break_even = spot - total_premium_per_share

    return {
        "spot": str(spot),
        "atm_strike": str(atm_strike),
        "lot_size": str(lot_size),
        "strike_step": str(strike_step),
        "premium_outlay": str(premium_outlay),
        "upper_break_even": str(upper_break_even),
        "lower_break_even": str(lower_break_even),
        "contract_count": 2,
    }


def cli(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument("--spot", type=Decimal, default=SPOT, help="Underlying spot price")
    parser.add_argument("--premium", type=Decimal, default=PREMIUM, help="ATM option premium")
    parser.add_argument("--lot-size", type=Decimal, default=LOT_SIZE, help="NFO lot size")
    parser.add_argument("--strike-step", type=Decimal, default=STRIKE_STEP, help="Strike step")
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    res = main(
        spot=args.spot,
        premium=args.premium,
        lot_size=args.lot_size,
        strike_step=args.strike_step,
    )
    money_keys = {"spot", "atm_strike", "premium_outlay", "upper_break_even", "lower_break_even"}
    rows = [
        {"field": k, "value": format_inr(v) if k in money_keys else str(v)} for k, v in res.items()
    ]
    render(
        rows,
        [Column("field", "Field", style="bold cyan"), Column("value", "Value", style="green")],
        opts.fmt,
        title="NFO Options Microstructure",
        width=opts.width,
    )
    return 0


if __name__ == "__main__":
    sys.exit(cli())
