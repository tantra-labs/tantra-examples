"""options/02_greeks_calculation: Black-Scholes Greeks per contract.

Computes delta, gamma, theta, vega and rho for European options with
`tantra.options.bs_greeks`, and builds the Greeks surface across strikes.
Teaches how each Greek varies with moneyness around an ATM reference. No `Strategy`
subclass -- runs are offline and deterministic.

Run::

    python examples/options/02_greeks_calculation.py --spot 24000 --strike 24000 \
        --days-to-expiry 7 --iv 0.15

Pitfalls::

    - Model assumptions: Black-Scholes prices European options on a non-dividend-paying underlying
      with a flat constant volatility and rate (r defaults to 0.07). Index options carry
      dividends/forward basis that this ignores, and early exercise (American style) is not modelled
      at all.
    - Flat vol: the same --iv prices every strike in the "surface", so it is a Greeks profile across
      strikes, not a volatility surface. A real smile gives each strike its own iv; plugging one iv
      into all of them mis-states OTM delta, gamma and vega.
    - Time and units: tau is days_to_expiry/365 in whole calendar days, so there is no time-of-day
      (the contract expires at the 15:30 IST close) and 0 days returns intrinsic value with zero
      gamma, vega and theta. Theta is per calendar day, vega per 1 vol point, rho per 1 percent
      rate; mixing these conventions with a broker's Greeks is a common source of off-by-100 errors.
    - Sensitivities, not forecasts: Greeks are local derivatives at one spot and iv. The labelled
      "atm_greeks" are for the --strike you pass, which is ATM only at the defaults, and delta or
      gamma will drift as spot, iv and time move.
"""

from __future__ import annotations

import sys
from decimal import Decimal
from typing import Any

from tantra.display import Column, render
from tantra.options import OptionKind, bs_greeks

from tantra_examples.cli import add_out_arg, emit_json, make_parser
from tantra_examples.output import OutputFormat, add_output_args, resolve_output

__all__ = ["main", "run"]


def _d(val: Decimal | float | int | str) -> Decimal:
    return val if isinstance(val, Decimal) else Decimal(str(val))


def run(
    spot: Decimal | float = Decimal("24000"),
    strike: Decimal | float = Decimal("24000"),
    days_to_expiry: int = 7,
    iv: Decimal | float = Decimal("0.15"),
    r: Decimal | float = Decimal("0.07"),
    kind: str = "CALL",
) -> dict[str, Any]:
    kind_enum = OptionKind.CALL if kind.upper() == "CALL" else OptionKind.PUT
    spot_d = _d(spot)
    strike_d = _d(strike)
    tau_d = (Decimal(days_to_expiry) / Decimal(365)).quantize(Decimal("1e-12"))
    iv_d = _d(iv)
    r_d = _d(r)

    greeks = bs_greeks(kind_enum, spot_d, strike_d, tau_d, iv_d, r_d)

    # Surface across strikes
    strikes = [strike_d + Decimal(i * 50) for i in range(-5, 6)]
    surface = []
    for s in strikes:
        g = bs_greeks(kind_enum, spot_d, s, tau_d, iv_d, r_d)
        surface.append(
            {
                "strike": s,
                "delta": g.delta,
                "gamma": g.gamma,
                "theta": g.theta,
                "vega": g.vega,
                "rho": g.rho,
            }
        )

    return {
        "config": {
            "spot": spot_d,
            "strike": strike_d,
            "days_to_expiry": days_to_expiry,
            "iv": iv_d,
            "rate": r_d,
            "kind": kind,
        },
        "atm_greeks": {
            "delta": greeks.delta,
            "gamma": greeks.gamma,
            "theta": greeks.theta,
            "vega": greeks.vega,
            "rho": greeks.rho,
        },
        "surface": surface,
    }


def main(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument("--spot", type=Decimal, default=Decimal("24000"))
    parser.add_argument("--strike", type=Decimal, default=Decimal("24000"))
    parser.add_argument("--days-to-expiry", type=int, default=7)
    parser.add_argument("--iv", type=Decimal, default=Decimal("0.15"))
    parser.add_argument("--rate", type=Decimal, default=Decimal("0.07"))
    parser.add_argument("--kind", type=str, choices=["CALL", "PUT"], default="CALL")
    add_out_arg(parser)
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    result = run(
        spot=args.spot,
        strike=args.strike,
        days_to_expiry=args.days_to_expiry,
        iv=args.iv,
        r=args.rate,
        kind=args.kind,
    )

    if opts.fmt is OutputFormat.JSON or args.out:
        emit_json(result, args.out)
    else:
        cols = [
            Column(
                "strike",
                "Strike",
                align="right",
                style="bold yellow",
                fmt=lambda v: f"{float(v):,.0f}",
            ),
            Column("delta", "Delta", align="right", style="cyan", fmt=lambda v: f"{float(v):+.4f}"),
            Column(
                "gamma", "Gamma", align="right", style="magenta", fmt=lambda v: f"{float(v):.6f}"
            ),
            Column("theta", "Theta", align="right", style="red", fmt=lambda v: f"{float(v):+.4f}"),
            Column("vega", "Vega", align="right", style="green", fmt=lambda v: f"{float(v):.4f}"),
            Column("rho", "Rho", align="right", style="dim", fmt=lambda v: f"{float(v):+.4f}"),
        ]
        render(
            result["surface"],
            cols,
            opts.fmt,
            title=(
                f"Black-Scholes Greeks ({args.kind} | "
                f"Spot={args.spot}, DTE={args.days_to_expiry})"
            ),
            width=opts.width,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
