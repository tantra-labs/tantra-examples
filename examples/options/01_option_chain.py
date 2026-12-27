"""options/01_option_chain: Load and explore option chain data.

Constructs a synthetic option chain for an index, filters by expiry, strike and
moneyness, and prints a summary table. Teaches the `OptionChain`/`OptionContract`
model used by the option strategy examples. No `Strategy` subclass -- runs are
offline and deterministic on a synthetic chain.

Run::

    python examples/options/01_option_chain.py --underlying NIFTY --expiry 2024-12-26
    python examples/options/01_option_chain.py --format json

Pitfalls::

    - Synthetic, not a market: mid is intrinsic plus a made-up time value, bid/ask are mid -/+ 1
      point for every strike, and the iv column is a separate smile formula (0.15 + 0.005 per strike
      step), not implied from that mid, so price and iv disagree. open_interest and volume are
      invented too.
    - Quotes versus last: a live chain needs bid and ask (and their age), not a last traded price.
      Far strikes can be stale or one-sided for hours, and mid of a stale or crossed pair is not a
      price. Nothing here carries a quote timestamp, so staleness is invisible to this script.
    - All 21 strikes always exist (ATM +/- 10 steps of 50) and every strike has both kinds. Real
      listings add and drop strikes as spot moves; a backtest that only sees strikes listed today is
      survivorship.
    - Moneyness is a +/-2% band around spot per kind, relative to the one spot passed in. The same
      strike changes label when spot moves, and the table row labels the strike by its call side.
"""

from __future__ import annotations

import datetime as dt
import sys
from decimal import Decimal
from typing import Any

from tantra.instrument import InstrumentId
from tantra.options import OptionChain, OptionContract, OptionKind, OptionStyle

from tantra_examples.cli import add_out_arg, emit_json, make_parser

__all__ = ["main", "run"]

_ZERO = Decimal("0")


def _d(val: Decimal | float | int | str) -> Decimal:
    return val if isinstance(val, Decimal) else Decimal(str(val))


def _synthetic_chain(
    underlying: str,
    expiry: dt.date,
    spot: Decimal | float = Decimal("24000"),
    step: Decimal | float = Decimal("50"),
) -> OptionChain:
    """Create a synthetic option chain around ATM."""
    iid = InstrumentId(symbol=underlying, exchange="NSE")
    contracts = []
    spot_d = _d(spot)
    step_d = _d(step)

    # Generate strikes around spot
    atm_strike = Decimal(round(spot_d / step_d)) * step_d
    for offset in range(-10, 11):
        strike = atm_strike + Decimal(offset) * step_d
        for kind in (OptionKind.CALL, OptionKind.PUT):
            # Synthetic mid price: intrinsic + time value
            intrinsic = max(
                _ZERO, (spot_d - strike) if kind == OptionKind.CALL else (strike - spot_d)
            )
            time_val = max(Decimal("5"), Decimal("100") - Decimal(abs(offset) * 8))
            mid = intrinsic + time_val
            iv = Decimal("0.15") + Decimal(abs(offset)) * Decimal("0.005")  # smile

            contracts.append(
                OptionContract(
                    instrument_id=iid,
                    expiry=expiry,
                    strike=strike,
                    kind=kind,
                    style=OptionStyle.EUROPEAN,
                    bid=mid - Decimal("1"),
                    ask=mid + Decimal("1"),
                    mid=mid,
                    iv=iv,
                    open_interest=Decimal(1000 + abs(offset) * 500),
                    volume=Decimal(500 + abs(offset) * 200),
                )
            )

    return OptionChain(underlying=iid, expiry=expiry, spot=spot_d, contracts=contracts)


def _moneyness(kind: OptionKind, strike: Decimal, spot: Decimal | float) -> str:
    spot_d = _d(spot)
    lo = spot_d * Decimal("0.98")
    hi = spot_d * Decimal("1.02")
    if kind == OptionKind.CALL:
        if strike < lo:
            return "ITM"
        if strike > hi:
            return "OTM"
        return "ATM"
    if strike > hi:
        return "ITM"
    if strike < lo:
        return "OTM"
    return "ATM"


def run(
    underlying: str = "NIFTY",
    expiry: dt.date | None = None,
    spot: Decimal | float = Decimal("24000"),
    filter_moneyness: str | None = None,
) -> dict[str, Any]:
    expiry = expiry or dt.date(2024, 12, 26)
    spot_d = _d(spot)
    chain = _synthetic_chain(underlying, expiry, spot_d)

    contracts = chain.contracts
    if filter_moneyness:
        contracts = [
            c for c in contracts if _moneyness(c.kind, c.strike, spot_d) == filter_moneyness
        ]

    # Summary by strike
    strikes = sorted({c.strike for c in contracts})
    summary = []
    for strike in strikes:
        call = next(
            (c for c in contracts if c.kind == OptionKind.CALL and c.strike == strike), None
        )
        put = next((c for c in contracts if c.kind == OptionKind.PUT and c.strike == strike), None)
        summary.append(
            {
                "strike": strike,
                "moneyness": _moneyness(OptionKind.CALL, strike, spot_d)
                if call
                else _moneyness(OptionKind.PUT, strike, spot_d),
                "call": {"mid": call.mid, "iv": call.iv, "oi": call.open_interest}
                if call
                else None,
                "put": {"mid": put.mid, "iv": put.iv, "oi": put.open_interest} if put else None,
            }
        )

    return {
        "config": {"underlying": underlying, "expiry": expiry.isoformat(), "spot": spot_d},
        "chain": {
            "underlying": chain.underlying.symbol,
            "expiry": chain.expiry.isoformat(),
            "spot": chain.spot,
            "contract_count": len(chain.contracts),
        },
        "filtered_count": len(contracts),
        "strikes": summary,
    }


def main(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument("--underlying", type=str, default="NIFTY")
    parser.add_argument("--expiry", type=lambda s: dt.date.fromisoformat(s), default=None)
    parser.add_argument("--spot", type=Decimal, default=Decimal("24000"))
    parser.add_argument("--filter-moneyness", type=str, choices=["ITM", "ATM", "OTM"], default=None)
    add_out_arg(parser)
    parser.add_argument(
        "--format",
        choices=["auto", "table", "json"],
        default="auto",
        help=(
            "output format (default auto: rich table in interactive terminal, json for "
            "pipes/exchange)"
        ),
    )
    parser.add_argument("--width", type=int, default=None, help="Fixed output width")
    args = parser.parse_args(argv)

    result = run(
        underlying=args.underlying,
        expiry=args.expiry,
        spot=args.spot,
        filter_moneyness=args.filter_moneyness,
    )

    is_table = (args.format == "table") or (
        args.format == "auto" and sys.stdout.isatty() and not args.out
    )

    if is_table:
        from tantra.display import Column, render_kv, render_table

        chain_info = result.get("chain", {})
        render_kv(
            [
                ("Underlying", chain_info.get("underlying")),
                ("Expiry", chain_info.get("expiry")),
                ("Spot Price", f"₹{chain_info.get('spot', 0):,.2f}"),
                (
                    "Contracts",
                    f"{result.get('filtered_count')} / {chain_info.get('contract_count')}",
                ),
            ],
            title="Option Chain Overview",
        )

        rows = []
        for s in result.get("strikes", []):
            call = s.get("call") or {}
            put = s.get("put") or {}
            rows.append(
                {
                    "call_oi": f"{call.get('oi', 0):,}" if call else "-",
                    "call_iv": f"{call.get('iv', 0) * 100:.1f}%"
                    if call and call.get("iv")
                    else "-",
                    "call_mid": f"₹{call.get('mid', 0):.2f}"
                    if call and call.get("mid") is not None
                    else "-",
                    "strike": f"{s['strike']:,.0f}",
                    "moneyness": s.get("moneyness", "-"),
                    "put_mid": f"₹{put.get('mid', 0):.2f}"
                    if put and put.get("mid") is not None
                    else "-",
                    "put_iv": f"{put.get('iv', 0) * 100:.1f}%" if put and put.get("iv") else "-",
                    "put_oi": f"{put.get('oi', 0):,}" if put else "-",
                }
            )

        cols = [
            Column("call_oi", "Call OI", align="right", style="cyan"),
            Column("call_iv", "Call IV", align="right", style="cyan"),
            Column("call_mid", "Call Mid", align="right", style="green"),
            Column("strike", "Strike", align="center", style="bold yellow"),
            Column("moneyness", "Type", align="center", style="white"),
            Column("put_mid", "Put Mid", align="right", style="red"),
            Column("put_iv", "Put IV", align="right", style="magenta"),
            Column("put_oi", "Put OI", align="right", style="magenta"),
        ]
        render_table(
            rows,
            cols,
            title=f"Option Chain: {chain_info.get('underlying')} ({chain_info.get('expiry')})",
            width=args.width,
        )
    else:
        emit_json(result, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
