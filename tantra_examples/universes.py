"""Point-in-time universe resolution delegating to ``tantra-data`` when present.

Replaces ad-hoc hardcoded list lookups in the examples layer with a single seam:
1. If an ``instrument_master.duckdb`` store is available (via explicit ``master_db``,
   ``data_dir``, or ``$TANTRA_DATA_DIR`` / standard repo paths) AND the requested
   index is registered in ``index_membership``, resolve via
   :class:`tantra_data.store.instrument_master.DuckDbInstrumentMasterStore` with
   strict point-in-time (PIT) semantics (zero survivorship fallback).
2. Otherwise delegate to :func:`tantra.markets.india.universes.resolve_universe`,
   preserving :class:`UniverseUnavailable` (``LookupError``) semantics.
"""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

import duckdb
from tantra.instrument import InstrumentId
from tantra.markets.india.universes import UniverseUnavailable
from tantra.markets.india.universes import resolve_universe as _wheel_resolve_universe
from tantra_data.ports.instrument_master import UniverseUnavailable as DataUniverseUnavailable
from tantra_data.store.instrument_master import DuckDbInstrumentMasterStore

__all__ = [
    "UniverseUnavailable",
    "find_instrument_master_db_path",
    "resolve_universe",
]

_DATA_DIR_ENV = "TANTRA_DATA_DIR"
_MASTER_FILENAME = "instrument_master.duckdb"


def find_instrument_master_db_path(data_dir: Path | None = None) -> Path | None:
    """Locate ``instrument_master.duckdb`` when provisioned locally."""
    candidates: list[Path] = []
    if data_dir is not None:
        candidates.append(data_dir / _MASTER_FILENAME)
    env_root = os.environ.get(_DATA_DIR_ENV)
    if env_root:
        candidates.append(Path(env_root) / _MASTER_FILENAME)
    repo_parent = Path(__file__).resolve().parents[2]
    candidates.extend(
        [
            Path.cwd() / "tantra-data" / "data" / _MASTER_FILENAME,
            Path.cwd() / "data" / _MASTER_FILENAME,
            repo_parent / "tantra-data" / "data" / _MASTER_FILENAME,
            repo_parent / "data" / _MASTER_FILENAME,
        ]
    )
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return None


def _master_has_index(db_path: Path, index_id: str) -> bool:
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        tbl = con.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = 'index_membership'"
        ).fetchone()
        if not tbl or int(tbl[0]) == 0:
            return False
        row = con.execute(
            "SELECT COUNT(*) FROM index_membership WHERE index_id = ?",
            [index_id],
        ).fetchone()
        return bool(row and int(row[0]) > 0)
    finally:
        con.close()


def resolve_universe(
    name: str,
    exchange: str = "NSE",
    *,
    as_of: dt.date | None = None,
    data_dir: Path | None = None,
    master_db: Path | None = None,
) -> list[InstrumentId]:
    """Resolve ``name`` to ``InstrumentId`` objects with PIT instrument-master delegation."""
    idx = name.strip().upper()
    if not idx:
        raise UniverseUnavailable("universe name must be non-empty")

    db_path = master_db if master_db is not None else find_instrument_master_db_path(data_dir)
    if db_path is not None and db_path.is_file() and _master_has_index(db_path, idx):
        target_date = as_of if as_of is not None else dt.date.max
        store = DuckDbInstrumentMasterStore(db_path)
        try:
            symbols = store.resolve(idx, target_date)
        except DataUniverseUnavailable as exc:
            raise UniverseUnavailable(str(exc)) from exc
        finally:
            store.close()
        return [InstrumentId(sym, exchange) for sym in symbols]

    return _wheel_resolve_universe(name, exchange=exchange, as_of=as_of, data_dir=data_dir)
