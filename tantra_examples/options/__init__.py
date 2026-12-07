"""Options microstructure helpers used by the Phase 3 examples.

Core cost model: ``tantra.markets.india.costs`` covers equity cash (delivery /
intraday); its F&O branch is intentionally a stub (returns 0) pending the NSE
F&O circular, so this module collects the option-specific pieces used by
``examples/options/06_*.py``, ``07_*.py`` and ``08_*.py``:

* option-premium STT on the *sell* side (statutory rate from the cost model /
  SEBI-NSE circular in force),
* ICCL-style settlement assumptions for index options (European, cash settled,
  premium/MTM T+1),
* Greek risk bounds for hedging checks.

SEBI single-order freeze-limit slicing moved to the wheel surface
``tantra.sizing`` (``freeze_limit_qty`` / ``slice_order`` / ``verify_slices``) —
ex 0005 closed. This module keeps only the option-specific cost/settlement and
Greek helpers; all functions are pure — no I/O, no wall clock — so the examples
stay offline and deterministic.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

# ---------------------------------------------------------------------------
# Statutory rates (NSE F&O / SEBI circulars in force for FY 2025-26)
# ---------------------------------------------------------------------------
#
# STT on the *sale* of index options: 0.0625 % of the option premium, payable by
# the seller. Revised from 0.017 % by the Finance Bill 2024 (effective
# 1 October 2024) under the relevant SEBI / NSE circulars. Rates change by
# circular; re-verify this constant against the latest SEBI/NSE circular before
# any paper or live run. Buyers pay no premium-side STT.
OPTION_SELL_STT_RATE = Decimal("0.000625")  # 0.0625 % of premium, sell side only

# ICCL (Indian Clearing Corporation Ltd) clears NSE F&O. Index options are
# European and cash-settled: premium and mark-to-market amounts settle T+1
# through ICCL; there is no physical delivery and no exercise STT on index
# options (unlike equity options, where exercise STT applies to intrinsic value).
ICCL_CLEARING_CORPORATION = "ICCL"
SETTLEMENT_CYCLE_DAYS = 1  # T+1


def option_sell_stt(premium_per_lot: float | Decimal, lots: int = 1) -> Decimal:
    """STT payable by the *seller* of one option leg.

        Charged on premium x qty once per sell fill; buyers pay no premium-side STT.
    Rounded to the paise once, like a contract note line.
    """
    return (Decimal(str(premium_per_lot)) * OPTION_SELL_STT_RATE * Decimal(lots)).quantize(
        Decimal("0.01")
    )


def fno_turnover(price: float | Decimal, quantity: float | Decimal) -> Decimal:
    """Notional turnover of one F&O fill (basis for exchange / IPFT / SEBI slabs)."""
    return Decimal(str(price)) * Decimal(str(quantity))


# ---------------------------------------------------------------------------
# Greek risk bounds
# ---------------------------------------------------------------------------


def _to_dec(val: Decimal | float | int) -> Decimal:
    return val if isinstance(val, Decimal) else Decimal(str(val))


@dataclass(frozen=True, slots=True)
class GreekRiskBounds:
    """Per-step risk limits for an options position (Greek space)."""

    max_net_delta: Decimal | float = Decimal("0.25")
    max_gamma: Decimal | float = Decimal("0.005")
    max_vega: Decimal | float = Decimal("0.50")


def check_greek_bounds(
    net_delta: Decimal | float,
    net_gamma: Decimal | float,
    net_vega: Decimal | float,
    bounds: GreekRiskBounds | None = None,
) -> list[str]:
    """Return human-readable breach messages for the given Greeks (empty = OK)."""
    bounds = bounds or GreekRiskBounds()
    breaches: list[str] = []
    d_delta = _to_dec(net_delta)
    d_gamma = _to_dec(net_gamma)
    d_vega = _to_dec(net_vega)
    max_delta = _to_dec(bounds.max_net_delta)
    max_gamma = _to_dec(bounds.max_gamma)
    max_vega = _to_dec(bounds.max_vega)
    if abs(d_delta) > max_delta:
        breaches.append(f"net_delta {d_delta:+.4f} beyond bound {max_delta:+.4f}")
    if abs(d_gamma) > max_gamma:
        breaches.append(f"net_gamma {d_gamma:+.4f} beyond bound {max_gamma:+.4f}")
    if abs(d_vega) > max_vega:
        breaches.append(f"net_vega {d_vega:+.4f} beyond bound {max_vega:+.4f}")
    return breaches


__all__ = [
    "ICCL_CLEARING_CORPORATION",
    "OPTION_SELL_STT_RATE",
    "SETTLEMENT_CYCLE_DAYS",
    "GreekRiskBounds",
    "check_greek_bounds",
    "fno_turnover",
    "option_sell_stt",
]
