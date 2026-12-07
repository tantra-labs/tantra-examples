"""screening/12_catalog_browse.py: Browse and execute versioned TOML screen catalog presets.

Lists canonical presets from :func:`tantra_data.domain.screen_catalog.load_screen_catalog`
without requiring any DuckDB file, and optionally executes a chosen ``--preset``
with ``--run`` against :class:`~tantra_data.service.screener_v2.DuckDbScreenerEvaluator`.

Usage:
    python examples/screening/12_catalog_browse.py --category relative_value --format json
    python examples/screening/12_catalog_browse.py \\
        --preset relative_value_pe_below_sector_median --run --asof 2025-03-01

Pitfalls::

    - Preset universes vary by definition: some catalog presets scope to a fixed
      benchmark slice (for example ``INFY``, ``TCS``, ``WIPRO``) while others leave
      ``universe`` unset to scan the whole store.
    - Required bar metrics differ per preset: technical or QVM presets skip rows
      when ``screener_bar_metrics`` lacks the referenced indicator or timeframe.
    - Running without ``--asof`` uses the latest available store date: always pass
      an explicit ``--asof`` when reproducing historical screens or golden sets.
    - Version bumps alter preset rules: check ``version`` alongside ``id`` when
      comparing catalog scans across releases.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import duckdb
from tantra_data.domain.screen_catalog import ScreenCategory, ScreenPreset, load_screen_catalog
from tantra_data.service.screener_v2 import DuckDbScreenerEvaluator

from tantra_examples.screening.paths import find_screener_db_path

__all__ = ["browse", "main", "run"]

_FORMAT_CHOICES: tuple[str, ...] = ("table", "json", "symbols", "plain", "csv")


def _parse_asof(raw: dt.date | str | None, db_path: Path) -> dt.date:
    if isinstance(raw, dt.date):
        return raw
    if isinstance(raw, str):
        return dt.date.fromisoformat(raw)
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        for table, col in (
            ("fundamental_ratios", "as_of_date"),
            ("screener_bar_metrics", "trade_date"),
        ):
            exists = con.execute(
                "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = ?",
                [table],
            ).fetchone()
            if exists and int(exists[0]) > 0:
                row = con.execute(f"SELECT MAX({col}) FROM {table}").fetchone()
                if row is not None and row[0] is not None:
                    return (
                        row[0]
                        if isinstance(row[0], dt.date)
                        else dt.date.fromisoformat(str(row[0]))
                    )
    finally:
        con.close()
    return dt.datetime.now(dt.UTC).date()


def _serialize_preset(preset: ScreenPreset) -> dict[str, Any]:
    return {
        "id": preset.id,
        "version": preset.version,
        "category": preset.category.value,
        "title": preset.title,
        "description": preset.description,
        "supported_frequencies": list(preset.supported_frequencies),
    }


def browse(*, category: str | None = None) -> dict[str, Any]:
    """Return catalog presets optionally filtered by ``ScreenCategory`` slug."""
    presets = load_screen_catalog()
    if category is not None:
        cat = ScreenCategory(category)
        presets = tuple(p for p in presets if p.category == cat)
    return {
        "category": category,
        "count": len(presets),
        "presets": [_serialize_preset(p) for p in presets],
    }


def run(
    *,
    preset_id: str,
    asof: dt.date | str | None = None,
    top: int = 20,
    data_dir: Path | None = None,
    screener_db: Path | None = None,
) -> dict[str, Any]:
    """Execute catalog preset ``preset_id`` against ``screener_v2.duckdb``."""
    catalog = {p.id: p for p in load_screen_catalog()}
    preset = catalog.get(preset_id)
    if preset is None:
        raise ValueError(f"unknown catalog preset {preset_id!r}")

    db_path = screener_db if screener_db is not None else find_screener_db_path(data_dir)
    if db_path is None or not db_path.is_file():
        raise FileNotFoundError(
            "screener_v2.duckdb not found; set TANTRA_DATA_DIR or pass --data-dir / --screener-db"
        )

    as_of_date = _parse_asof(asof, db_path)
    query = replace(preset.query_with_as_of(as_of_date), limit=top)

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
        "preset_id": preset.id,
        "category": preset.category.value,
        "asof_date": as_of_date.isoformat(),
        "total_matched": resp.total_matched,
        "candidates": candidates,
    }


def _emit_browse(payload: dict[str, Any], fmt: str) -> None:
    presets: list[dict[str, Any]] = payload["presets"]
    ids = [str(p["id"]) for p in presets]
    if fmt == "json":
        print(json.dumps(payload, indent=2, default=str))
        return
    if fmt == "symbols":
        print(" ".join(ids))
        return
    if fmt == "plain":
        for pid in ids:
            print(pid)
        return
    if fmt == "csv":
        fieldnames = ["id", "version", "category", "title"]
        writer = csv.DictWriter(sys.stdout, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for p in presets:
            writer.writerow({k: p[k] for k in fieldnames})
        return

    from rich.console import Console
    from rich.table import Table

    table = Table(title=f"Screen Catalog ({payload['count']} presets)", show_header=True)
    table.add_column("ID", style="cyan")
    table.add_column("Category")
    table.add_column("Ver", justify="right")
    table.add_column("Title")
    for p in presets:
        table.add_row(str(p["id"]), str(p["category"]), str(p["version"]), str(p["title"]))
    Console().print(table)


def _emit_run(payload: dict[str, Any], fmt: str) -> None:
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
        fieldnames = ["symbol"]
        writer = csv.DictWriter(sys.stdout, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for sym in symbols:
            writer.writerow({"symbol": sym})
        return

    from rich.console import Console
    from rich.table import Table

    table = Table(
        title=f"Preset: {payload['preset_id']} ({payload['asof_date']})",
        show_header=True,
    )
    table.add_column("Symbol", style="cyan")
    table.add_column("Metrics")
    for c in candidates:
        metrics_str = ", ".join(f"{k}={v}" for k, v in c.items() if k != "symbol") or "-"
        table.add_row(str(c["symbol"]), metrics_str)
    Console().print(table)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument(
        "--category",
        type=str,
        default=None,
        help="Filter presets by ScreenCategory slug (e.g. relative_value)",
    )
    parser.add_argument("--preset", type=str, default=None, help="Catalog preset id to run")
    parser.add_argument(
        "--run",
        action="store_true",
        dest="execute",
        help="Execute the selected --preset against screener_v2.duckdb",
    )
    parser.add_argument("--asof", type=str, default=None, help="As-of date (YYYY-MM-DD)")
    parser.add_argument("--top", type=int, default=20, help="Maximum candidates to emit")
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
    """CLI entrypoint for browsing and executing catalog screen presets."""
    args = _build_parser().parse_args(argv)
    try:
        if args.execute:
            if not args.preset:
                raise ValueError("--run requires --preset <id>")
            payload = run(
                preset_id=args.preset,
                asof=args.asof,
                top=args.top,
                data_dir=args.data_dir,
                screener_db=args.screener_db,
            )
            _emit_run(payload, args.fmt)
        else:
            payload = browse(category=args.category)
            _emit_browse(payload, args.fmt)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
