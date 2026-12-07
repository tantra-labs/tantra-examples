"""screening/10_ma_cross_by_index.py: Index-scoped moving-average crossover scanner.

Combines point-in-time index membership resolution via
:func:`tantra_examples.universes.resolve_universe` with ``crosses_above`` /
``crosses_below`` DSL evaluation in
:class:`~tantra_data.service.screener_v2.DuckDbScreenerEvaluator`.

Usage:
    python examples/screening/10_ma_cross_by_index.py \\
        --index nifty50 --direction golden --asof 2025-03-01
    python examples/screening/10_ma_cross_by_index.py \\
        --index nifty_midcap_150 --direction death --format json

Pitfalls::

    - Survivorship leakage without PIT membership: scanning a static constituent
      list instead of ``resolve_universe(..., as_of=asof)`` leaks future index
      additions into historical backtests and hides delisted constituents.
    - Two consecutive observations required: ``crosses_above`` and ``crosses_below``
      compare the latest two stored sessions at or before ``--asof``; missing the
      prior bar metric silently drops the crossover event.
    - Moving averages whip-saw in ranges: 50/200 SMA golden crosses lag sharp
      reversals and suffer repeated false entries during sideways consolidation.
    - Indicator timeframe alignment: ensure ``screener_bar_metrics`` carries the
      matching ``1D`` series for both ``SMA50`` and ``SMA200`` before scanning.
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
    ScreenCondition,
    ScreenGroup,
    ScreenQuery,
    ScreenValue,
    Timeframe,
)
from tantra_data.service.screener_v2 import DuckDbScreenerEvaluator

from tantra_examples.screening.paths import find_screener_db_path
from tantra_examples.universes import find_instrument_master_db_path, resolve_universe

__all__ = ["DIRECTIONS", "main", "run"]

DIRECTIONS: tuple[str, ...] = ("golden", "death")
_FORMAT_CHOICES: tuple[str, ...] = ("table", "json", "symbols", "plain", "csv")


def _parse_asof(raw: dt.date | str | None, db_path: Path) -> dt.date:
    if isinstance(raw, dt.date):
        return raw
    if isinstance(raw, str):
        return dt.date.fromisoformat(raw)
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        row = con.execute("SELECT MAX(trade_date) FROM screener_bar_metrics").fetchone()
        if row is not None and row[0] is not None:
            return row[0] if isinstance(row[0], dt.date) else dt.date.fromisoformat(str(row[0]))
    finally:
        con.close()
    return dt.datetime.now(dt.UTC).date()


def run(
    *,
    index: str = "nifty50",
    direction: str = "golden",
    asof: dt.date | str | None = None,
    top: int = 20,
    data_dir: Path | None = None,
    screener_db: Path | None = None,
    master_db: Path | None = None,
) -> dict[str, Any]:
    """Scan ``index`` constituents as of ``asof`` for SMA50/SMA200 crossovers."""
    if direction not in DIRECTIONS:
        raise ValueError(f"unsupported direction {direction!r}; choose from {DIRECTIONS}")

    db_path = screener_db if screener_db is not None else find_screener_db_path(data_dir)
    if db_path is None or not db_path.is_file():
        raise FileNotFoundError(
            "screener_v2.duckdb not found; set TANTRA_DATA_DIR or pass --data-dir / --screener-db"
        )

    as_of_date = _parse_asof(asof, db_path)
    resolved_master = (
        master_db if master_db is not None else find_instrument_master_db_path(data_dir) or db_path
    )
    members = resolve_universe(
        index,
        as_of=as_of_date,
        data_dir=data_dir,
        master_db=resolved_master,
    )
    symbols_in_index = [m.symbol for m in members]

    op = ComparisonOp.CROSSES_ABOVE if direction == "golden" else ComparisonOp.CROSSES_BELOW
    cond = ScreenCondition(
        field="SMA50",
        operator=op,
        value=ScreenValue.metric("SMA200", timeframe=Timeframe.D1),
        timeframe=Timeframe.D1,
    )
    query = ScreenQuery(
        universe=symbols_in_index,
        root=ScreenGroup.and_(cond),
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
        "index": index,
        "direction": direction,
        "universe_size": len(symbols_in_index),
        "total_matched": resp.total_matched,
        "candidates": candidates,
    }


def _emit(payload: dict[str, Any], fmt: str) -> None:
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
        fieldnames = ["symbol", "SMA50", "SMA200"]
        writer = csv.DictWriter(sys.stdout, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for c in candidates:
            writer.writerow(
                {
                    "symbol": c["symbol"],
                    "SMA50": c.get("SMA50", ""),
                    "SMA200": c.get("SMA200", ""),
                }
            )
        return

    from rich.console import Console
    from rich.table import Table

    title = (
        f"{payload['index'].upper()} {payload['direction'].title()} Cross ({payload['asof_date']})"
    )
    table = Table(title=title, show_header=True)
    table.add_column("Symbol", style="cyan")
    table.add_column("SMA50", justify="right")
    table.add_column("SMA200", justify="right")
    for c in candidates:
        table.add_row(str(c["symbol"]), str(c.get("SMA50", "-")), str(c.get("SMA200", "-")))
    Console().print(table)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument(
        "--index",
        type=str,
        default="nifty50",
        help="Index name (default: nifty50)",
    )
    parser.add_argument(
        "--direction",
        choices=DIRECTIONS,
        default="golden",
        help="Crossover direction: golden or death (default: golden)",
    )
    parser.add_argument("--asof", type=str, default=None, help="As-of date (YYYY-MM-DD)")
    parser.add_argument("--top", type=int, default=20, help="Maximum candidates to emit")
    parser.add_argument("--data-dir", type=Path, default=None, help="Data root directory")
    parser.add_argument("--screener-db", type=Path, default=None, help="Path to screener_v2.duckdb")
    parser.add_argument(
        "--master-db",
        type=Path,
        default=None,
        help="Path to instrument_master.duckdb",
    )
    parser.add_argument(
        "--format",
        dest="fmt",
        choices=_FORMAT_CHOICES,
        default="table",
        help="Output format (default: table)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for index-scoped MA crossover scanning."""
    args = _build_parser().parse_args(argv)
    try:
        payload = run(
            index=args.index,
            direction=args.direction,
            asof=args.asof,
            top=args.top,
            data_dir=args.data_dir,
            screener_db=args.screener_db,
            master_db=args.master_db,
        )
    except (FileNotFoundError, ValueError, LookupError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    _emit(payload, args.fmt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
