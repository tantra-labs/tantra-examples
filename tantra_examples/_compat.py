"""Compatibility helpers for the examples harness.

The ``tantra`` native wheel and the sibling SDK/data packages are optional at
runtime; pure-Python ``decimal.Decimal`` fallbacks keep every example
deterministic and offline-runnable.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

TantraDecimal: Any
try:  # pragma: no cover - exercised only when the native wheel is absent
    from tantra import Decimal as _WheelDecimal

    TantraDecimal = _WheelDecimal
    TANTRA_AVAILABLE = True
except ImportError:  # pragma: no cover
    TantraDecimal = Decimal
    TANTRA_AVAILABLE = False

VYAAPAAR_AVAILABLE = TANTRA_AVAILABLE
D = Decimal
