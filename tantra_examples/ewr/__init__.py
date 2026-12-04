"""Equal-weight rebalancing simulation engine.

Provides simulation and order sizing utilities to maintain equal weights across a basket
against a single shared cash pool, with support for cash-settlement cycles (e.g. T+1, T+2).

Submodules: :mod:`model` (constants, ``SimResult``), :mod:`sizing` (order sizing),
:mod:`schedule` (durations, period helpers, rebalance sessions), :mod:`simulation`
(the fixed-SIP simulate loop), :mod:`lot_sip` (dynamic lot-sized whole-share SIP loop),
and :mod:`reporting` (trade diffing, summary printing). Public names are re-exported here.
"""

from __future__ import annotations

from tantra_examples.ewr.lot_sip import simulate_lot_sip
from tantra_examples.ewr.model import (
    DEFAULT_INITIAL_MARGIN,
    DEFAULT_LEVERAGE,
    DEFAULT_MAINTENANCE_MARGIN,
    FEE_RATE,
    REBALANCE_DAYS,
    STARTING_CAPITAL,
    TOLERANCE_PCT,
    SimResult,
)
from tantra_examples.ewr.reporting import (
    format_changes,
    print_lot_plan,
    print_summary,
    rebalance_changes,
    trade_changes,
)
from tantra_examples.ewr.schedule import (
    add_period,
    parse_duration_to_days,
    parse_period_spec,
    periodic_sessions,
    rebalance_sessions,
    subtract_period,
)
from tantra_examples.ewr.simulation import simulate
from tantra_examples.ewr.sizing import (
    _buy_shortfall,  # noqa: F401
    _compute_desired,  # noqa: F401
    _sell_excess,  # noqa: F401
    _sweep_residual_cash,  # noqa: F401
    _trade,  # noqa: F401
    buy_shortfall,
    rebalance_orders,
    sell_excess,
)

__all__ = [
    "DEFAULT_INITIAL_MARGIN",
    "DEFAULT_LEVERAGE",
    "DEFAULT_MAINTENANCE_MARGIN",
    "FEE_RATE",
    "REBALANCE_DAYS",
    "STARTING_CAPITAL",
    "TOLERANCE_PCT",
    "SimResult",
    "add_period",
    "buy_shortfall",
    "format_changes",
    "parse_duration_to_days",
    "parse_period_spec",
    "periodic_sessions",
    "print_lot_plan",
    "print_summary",
    "rebalance_changes",
    "rebalance_orders",
    "rebalance_sessions",
    "sell_excess",
    "simulate",
    "simulate_lot_sip",
    "subtract_period",
    "trade_changes",
]
