"""AMFI mutual-fund NAV reader backed by ``tantra.store.ParquetBarStore``.

Replaces the removed ``tantra_data.loaders.amfi.AmfiNavLoader`` surface using the
wheel's local Parquet store and ``tantra_data.loaders.amfi.EXCHANGE``.

Category mapping (``load_category``) is not yet available in ``tantra-data``
(root gap 0012); calling it raises :class:`AmfiCategoryUnavailableError` instead
of returning a silent empty dict.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from tantra.coverage import DateInterval
from tantra.instrument import InstrumentId
from tantra.store import ParquetBarStore
from tantra_data.loaders.amfi import EXCHANGE

from tantra_examples.base import ts_to_date
from tantra_examples.provision.layout import resolve_data_root

__all__ = ["AmfiCategoryUnavailableError", "AmfiNavLoader", "NavPoint"]


class AmfiCategoryUnavailableError(RuntimeError):
    """Raised when AMFI category-to-scheme mapping is requested before upstream support exists."""


@dataclass(frozen=True, slots=True)
class NavPoint:
    """One scheme's published NAV as an exact ``Decimal`` on a calendar date."""

    date: dt.date
    nav: Decimal
    scheme_name: str = ""


class AmfiNavLoader:
    """Read-only AMFI NAV loader over :class:`tantra.store.ParquetBarStore`."""

    def __init__(self, data_dir: Path | str | None = None) -> None:
        self.data_dir = resolve_data_root(data_dir)
        self._store = ParquetBarStore(self.data_dir)

    def load(
        self,
        scheme_code: str,
        start: dt.date | None = None,
        end: dt.date | None = None,
    ) -> list[NavPoint]:
        """Load stored NAV points for ``scheme_code`` within ``[start, end]`` inclusive."""
        instrument = InstrumentId(scheme_code, EXCHANGE)
        if start is None or end is None:
            records = self._store.coverage(instrument, "1D")
            if not records:
                return []
            min_start = min(rec.interval.start for rec in records)
            max_end_excl = max(rec.interval.end for rec in records)
            lo = start if start is not None else min_start
            hi_excl = (end + dt.timedelta(days=1)) if end is not None else max_end_excl
        else:
            lo = start
            hi_excl = end + dt.timedelta(days=1)

        if lo >= hi_excl:
            return []

        bars = self._store.read(instrument, "1D", DateInterval(lo, hi_excl))
        return [NavPoint(date=ts_to_date(bar.ts), nav=bar.close) for bar in bars]

    def latest_nav(self, scheme_code: str) -> NavPoint | None:
        """Return the most recent stored NAV for ``scheme_code``, or ``None`` if absent."""
        points = self.load(scheme_code)
        return points[-1] if points else None

    def load_category(
        self,
        category: str,
        start: dt.date | None = None,
        end: dt.date | None = None,
    ) -> dict[str, list[NavPoint]]:
        """Explicitly refuse category queries until scheme-to-category metadata exists."""
        del start, end
        raise AmfiCategoryUnavailableError(
            f"AMFI category lookup for {category!r} is unavailable: scheme-to-category "
            "mapping is not yet provided by tantra-data (root gap 0012; plan 0006 R4). "
            "Query individual schemes by --scheme code instead."
        )
