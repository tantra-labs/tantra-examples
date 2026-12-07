"""screening/09_sector_relative_value.py: Sector-relative PE, PB, and ROCE screener.

Evaluates each instrument's fundamental ratio strictly against its own sector's
point-in-time peer median using :class:`tantra_data.service.screener_v2.DuckDbScreenerEvaluator`
and exact :class:`decimal.Decimal` arithmetic (zero floats).

Usage:
    python examples/screening/09_sector_relative_value.py --metric pe --asof 2025-03-01
    python examples/screening/09_sector_relative_value.py \\
        --metric roce --asof 2025-03-01 --format json

Pitfalls::

    - Single-stock sectors have no peer dispersion: a sector with only one
      instrument has a peer median equal to that stock's own ratio, so strict
      comparisons (``<`` or ``>`` against sector median) always fail for lone peers.
    - Peer median depends on the scanned universe: restricting ``--universe``
      changes which peers enter the sector median calculation and can flip border
      names even when fundamentals are unchanged.
    - Reporting lag and missing ratios: ``fundamental_ratios`` carries ``as_of_date``
      rather than exchange filing timestamps, and names without a ratio row on or
      before ``--asof`` are excluded from both matches and peer medians.
    - Multiple valuation lenses disagree: a stock trading below sector median P/E
      can simultaneously earn below-median ROCE (a value trap); combine relative
      valuation with quality gates before sizing positions.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

import duckdb
from tantra_data.domain.screen_dsl import (
    ComparisonOp,
    MetricPeriod,
    ScreenCondition,
    ScreenGroup,
    ScreenQuery,
    ScreenValue,
    SortSpec,
    sector_median,
)
from tantra_data.service.screener_v2 import DuckDbScreenerEvaluator

from tantra_examples.screening.paths import find_screener_db_path
from tantra_examples.universes import resolve_universe

__all__ = ["METRICS", "main", "run"]

METRICS: tuple[str, ...] = ("pe", "pb", "roce")
_FORMAT_CHOICES: tuple[str, ...] = ("table", "json", "symbols", "plain", "csv")


def _parse_asof(raw: dt.date | str | None, db_path: Path) -> dt.date:
    if isinstance(raw, dt.date):
        return raw
    if isinstance(raw, str):
        return dt.date.fromisoformat(raw)
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        row = con.execute("SELECT MAX(as_of_date) FROM fundamental_ratios").fetchone()
        if row is not None and row[0] is not None:
            return row[0] if isinstance(row[0], dt.date) else dt.date.fromisoformat(str(row[0]))
    finally:
        con.close()
    return dt.datetime.now(dt.UTC).date()


def run(
    *,
    asof: dt.date | str | None = None,
    metric: str = "pe",
    top: int = 20,
    universe: str | None = None,
    data_dir: Path | None = None,
    screener_db: Path | None = None,
) -> dict[str, Any]:
    """Run the sector-relative value/quality screen as of ``asof``."""
    if metric not in METRICS:
        raise ValueError(f"unsupported metric {metric!r}; choose from {METRICS}")

    db_path = screener_db if screener_db is not None else find_screener_db_path(data_dir)
    if db_path is None or not db_path.is_file():
        raise FileNotFoundError(
            "screener_v2.duckdb not found; set TANTRA_DATA_DIR or pass --data-dir / --screener-db"
        )

    as_of_date = _parse_asof(asof, db_path)
    symbols_filter: list[str] | None = None
    if universe:
        members = resolve_universe(
            universe,
            as_of=as_of_date,
            data_dir=data_dir,
            master_db=db_path,
        )
        symbols_filter = [m.symbol for m in members]

    op = ComparisonOp.GT if metric == "roce" else ComparisonOp.LT
    period = MetricPeriod.FY if metric == "roce" else MetricPeriod.TTM
    cond = ScreenCondition(
        field=metric,
        operator=op,
        value=ScreenValue.metric(metric),
        period=period,
        relative=sector_median(),
    )
    query = ScreenQuery(
        universe=symbols_filter,
        root=ScreenGroup.and_(cond),
        sort=SortSpec.by(metric, descending=(metric == "roce")),
        limit=top,
        as_of=as_of_date,
    )

    ev = DuckDbScreenerEvaluator(db_path)
    try:
        resp = ev.scan(query)
    finally:
        ev.close()

    candidates: list[dict[str, Any]] = [
        {
            "symbol": row.instrument,
            **{k: str(v) for k, v in row.metrics.items()},
        }
        for row in resp.rows
    ]
    return {
        "asof_date": as_of_date.isoformat(),
        "metric": metric,
        "relative_to": "sector_median",
        "total_matched": resp.total_matched,
        "candidates": candidates,
    }


def _emit(payload: dict[str, Any], fmt: str, metric: str) -> None:
    candidates: list[dict[str, Any]] = payload["candidates"]
    symbols = [str(c["symbol"]) for c in candidates]
    if fmt == "json":
        print(json.dumps(payload, indent=2, default=str))
        return
    if fmt == "symbols":
        print(" ".join(symbols))
        return
    if fmt == "plain":
        for sym in symbols:
            print(sym)
        return
    if fmt == "csv":
        fieldnames = ["symbol", metric]
        writer = csv.DictWriter(sys.stdout, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for c in candidates:
            writer.writerow({"symbol": c["symbol"], metric: c.get(metric, "")})
        return

    from rich.console import Console
    from rich.table import Table

    table = Table(
        title=f"Sector Relative {metric.upper()} ({payload['asof_date']})",
        show_header=True,
    )
    table.add_column("Symbol", style="cyan")
    table.add_column(metric.upper(), justify="right")
    for c in candidates:
        table.add_row(str(c["symbol"]), str(c.get(metric, "-")))
    Console().print(table)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument(
        "--metric",
        choices=METRICS,
        default="pe",
        help="Fundamental ratio to compare against sector median (default: pe)",
    )
    parser.add_argument("--asof", type=str, default=None, help="As-of date (YYYY-MM-DD)")
    parser.add_argument("--top", type=int, default=20, help="Maximum candidates to emit")
    parser.add_argument("--universe", type=str, default=None, help="Optional index universe")
    parser.add_argument("--data-dir", type=Path, default=None, help="Data root directory")
    parser.add_argument("--screener-db", type=Path, default=None, help="Path to screener_v2.duckdb")
    parser.add_argument(
        "--format",
        dest="fmt",
        choices=_FORMAT_CHOICES,
        default="table",
        help="Output format (default: table)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for sector-relative value screening."""
    args = _build_parser().parse_args(argv)
    try:
        payload = run(
            asof=args.asof,
            metric=args.metric,
            top=args.top,
            universe=args.universe,
            data_dir=args.data_dir,
            screener_db=args.screener_db,
        )
    except (FileNotFoundError, ValueError, LookupError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    _emit(payload, args.fmt, args.metric)
    return 0


if __name__ == "__main__":
    sys.exit(main())
