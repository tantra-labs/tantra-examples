"""Catalog / DuckDB path discovery and latest market date lookup."""

from __future__ import annotations

import datetime as dt
import logging
import os
from collections.abc import Callable
from pathlib import Path

logger = logging.getLogger(__name__)

DATA_DIR_ENV = "TANTRA_DATA_DIR"
# Offline/test seam (kept after ex 0003 closure): the tantra_data loader
# surface has shipped and downloads are handled by sip_plan's providers, but the
# real NSE catalog is absent from CI, so callers point this env var at a synthetic
# data root whose layout mirrors <data_root>/catalog/1D/NSE and
# <data_root>/fundamentals.duckdb.


def _env_data_dir() -> Path | None:
    root = os.environ.get(DATA_DIR_ENV)
    return Path(root) if root else None


def _find_data_file(filename: str, explicit_dir: Path | None = None) -> Path | None:
    """Locate ``filename`` under ``explicit_dir``, ``$TANTRA_DATA_DIR``, or standard data roots."""
    candidates: list[Path] = []
    if explicit_dir is not None:
        if explicit_dir.is_file():
            return explicit_dir.resolve()
        candidates.append(explicit_dir / filename)
    env_root = _env_data_dir()
    if env_root is not None:
        candidates.append(env_root / filename)
    candidates += [
        Path.cwd() / "tantra-data" / "data" / filename,
        Path.cwd() / "data" / filename,
        Path(__file__).resolve().parents[4] / "tantra-data" / "data" / filename,
        Path(__file__).resolve().parents[4] / "data" / filename,
    ]
    for c in candidates:
        if c.is_file():
            return c.resolve()
    return None


def find_catalog_path(explicit_path: Path | None = None) -> Path:
    """Locate the 1D NSE Parquet catalog directory."""
    if explicit_path and explicit_path.is_dir():
        return explicit_path

    env_root = _env_data_dir()
    candidates = []
    if env_root is not None:
        candidates.append(env_root / "catalog" / "1D" / "NSE")
    candidates += [
        Path.cwd() / "tantra-data" / "data" / "catalog" / "1D" / "NSE",
        Path.cwd() / "data" / "catalog" / "1D" / "NSE",
        Path(__file__).resolve().parents[4] / "tantra-data" / "data" / "catalog" / "1D" / "NSE",
        Path(__file__).resolve().parents[4] / "data" / "catalog" / "1D" / "NSE",
    ]
    for c in candidates:
        if c.is_dir():
            return c.resolve()

    raise FileNotFoundError(
        "Could not find the 1D NSE catalog. Set TANTRA_DATA_DIR to a data root, "
        "pass --data-dir pointing at <data_root>/catalog/1D/NSE, or provision data "
        "with `python -m tantra_examples.provision.seam`."
    )


def find_mutual_funds_db_path() -> Path | None:
    """Optionally locate mutual_funds.duckdb for mutual fund screening."""
    return _find_data_file("mutual_funds.duckdb")


def find_duckdb_path() -> Path | None:
    """Optionally locate fundamentals.duckdb for fundamental ratio overlay."""
    return _find_data_file("fundamentals.duckdb")


def find_screener_db_path(data_dir: Path | None = None) -> Path | None:
    """Optionally locate ``screener_v2.duckdb`` for DSL / catalog preset evaluation."""
    return _find_data_file("screener_v2.duckdb", data_dir)


def find_qvm_db_path(data_dir: Path | None = None) -> Path | None:
    """Optionally locate ``qvm.duckdb`` for QVM bucket scoring."""
    return _find_data_file("qvm.duckdb", data_dir)


def get_latest_market_date(catalog_dir: Path) -> dt.date:
    """Determine the latest trading session date quickly without full catalog scans."""
    try:
        import duckdb

        sql = "SELECT max(epoch_ms(ts // 1000000)::DATE) FROM read_parquet(?)"
        # Check prominent liquid stock directories first for instant date resolution
        check_symbols = ["RELIANCE", "TCS", "INFY", "HDFCBANK", "SBIN"]
        for sym in check_symbols:
            sym_dir = catalog_dir / sym
            if sym_dir.is_dir():
                parquets = sorted(sym_dir.glob("*.parquet"))
                if parquets:
                    res = duckdb.execute(sql, [str(parquets[-1])]).fetchone()
                    if res and res[0]:
                        return res[0]

        # Fallback: inspect any single parquet file
        any_parquet = next(catalog_dir.glob("*/*.parquet"), None)
        if any_parquet:
            res = duckdb.execute(sql, [str(any_parquet)]).fetchone()
            if res and res[0]:
                return res[0]
    except Exception as exc:
        logger.debug("Falling back on system date: %s", exc)

    return dt.datetime.now(dt.UTC).date()


def resolve_eval_window(
    asof_str: str | None,
    start_date: dt.date,
    end_date_str: str | None,
    end_date: dt.date | None,
    latest_data_date: dt.date,
    notify: Callable[[str], None] | None = None,
) -> tuple[dt.date, dt.date]:
    """Resolve the in-sample ``asof`` date and the out-of-sample terminal date.

    ``asof`` falls back to ``start_date`` and is snapped to ``latest_data_date`` when it lies
    beyond the catalog (``notify`` receives a note). The terminal date prefers ``--end-date``,
    then ``end_date`` if the catalog covers it, else the latest catalog date.
    Raises ``ValueError`` with a user-facing message on a malformed date string.
    """
    if asof_str:
        try:
            asof = dt.date.fromisoformat(asof_str)
        except ValueError:
            raise ValueError(f"Invalid date format for --asof: {asof_str!r}") from None
    else:
        asof = start_date

    if asof > latest_data_date:
        if notify is not None:
            notify(
                f"Note: Specified --asof date ({asof}) is beyond latest catalog  "
                f"date  "
                f"({latest_data_date}). "
                f"Snapping evaluation date to {latest_data_date}."
            )
        asof = latest_data_date

    if end_date_str:
        try:
            end = dt.date.fromisoformat(end_date_str)
        except ValueError:
            raise ValueError(f"Invalid date format for --end-date: {end_date_str!r}") from None
    elif end_date and end_date <= latest_data_date:
        end = end_date
    else:
        end = latest_data_date
    return asof, end
