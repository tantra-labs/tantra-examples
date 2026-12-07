"""universes/11_midcap_momentum_rotation.py: Point-in-time Midcap 150 momentum rotation.

Resolves index constituents strictly as of each rebalance date via
:func:`tantra_examples.universes.resolve_universe` (backed by
:class:`~tantra_data.store.instrument_master.DuckDbInstrumentMasterStore`), then ranks
active members by exact :class:`decimal.Decimal` trailing bar return.

Usage:
    python examples/universes/11_midcap_momentum_rotation.py \\
        --rebalance-dates 2024-11-29,2025-02-28 --top 2
    python examples/universes/11_midcap_momentum_rotation.py \\
        --universe nifty_midcap_150 --format json

Pitfalls::

    - Survivorship bias on index reconstitution: querying current Nifty Midcap 150
      constituents for historical rebalance dates hides delisted or demoted names
      and exaggerates backtested returns.
    - Missing Parquet bars for historical members: if an older constituent has no
      bars prior to the rebalance date, ranking skips it rather than inventing
      prices, reducing effective breadth.
    - Short lookbacks amplify turnover: small ``--lookback-bars`` windows react
      faster to short-term reversals and increase realized transaction costs.
    - Split-adjusted close alignment: ensure Parquet closes across rebalance
      windows are consistently adjusted for splits and bonuses before ranking.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from tantra_examples.screening.paths import find_catalog_path
from tantra_examples.universes import find_instrument_master_db_path, resolve_universe

__all__ = ["main", "run_rotation"]

_FORMAT_CHOICES: tuple[str, ...] = ("table", "json", "symbols", "plain", "csv")


def _trailing_return(
    catalog_dir: Path,
    symbol: str,
    as_of_date: dt.date,
    lookback_bars: int,
) -> Decimal | None:
    sym_dir = catalog_dir / symbol
    if not sym_dir.is_dir():
        return None
    files = [str(p) for p in sorted(sym_dir.glob("*.parquet"))]
    if not files:
        return None

    limit_n = max(2, lookback_bars + 1)
    con = duckdb.connect(":memory:")
    try:
        rows = con.execute(
            """
            SELECT close
            FROM read_parquet(?)
            WHERE epoch_ms(ts // 1000000)::DATE <= ?
            ORDER BY ts DESC
            LIMIT ?
            """,
            [files, as_of_date, limit_n],
        ).fetchall()
    finally:
        con.close()

    if len(rows) < 2:
        return None
    latest = Decimal(str(rows[0][0]))
    oldest = Decimal(str(rows[-1][0]))
    if oldest <= Decimal("0"):
        return None
    return (latest - oldest) / oldest


def _resolve_dates(
    rebalance_dates: list[dt.date] | None,
    asof: dt.date | None,
    master_db: Path | None,
) -> list[dt.date]:
    if rebalance_dates:
        return rebalance_dates
    if asof is not None:
        return [asof]
    if master_db is not None and master_db.is_file():
        con = duckdb.connect(str(master_db), read_only=True)
        try:
            row = con.execute(
                "SELECT MAX(from_date) FROM index_membership WHERE index_id = ?",
                ["NIFTY_MIDCAP_150"],
            ).fetchone()
            if row is not None and row[0] is not None:
                d = row[0] if isinstance(row[0], dt.date) else dt.date.fromisoformat(str(row[0]))
                return [max(d, dt.date(2025, 2, 28))]
        finally:
            con.close()
    return [dt.date(2025, 2, 28)]


def run_rotation(
    *,
    universe: str = "nifty_midcap_150",
    rebalance_dates: list[dt.date] | None = None,
    asof: dt.date | None = None,
    lookback_bars: int = 20,
    top: int = 5,
    data_dir: Path | None = None,
    master_db: Path | None = None,
) -> dict[str, Any]:
    """Run PIT universe resolution and trailing-momentum ranking per rebalance date."""
    if lookback_bars < 1:
        raise ValueError("lookback_bars must be >= 1")
    if top < 1:
        raise ValueError("top must be >= 1")

    catalog_dir = (
        data_dir / "catalog" / "1D" / "NSE"
        if data_dir is not None and (data_dir / "catalog" / "1D" / "NSE").is_dir()
        else find_catalog_path(data_dir)
    )
    resolved_master = (
        master_db if master_db is not None else find_instrument_master_db_path(data_dir)
    )
    dates = _resolve_dates(rebalance_dates, asof, resolved_master)

    rebalances: list[dict[str, Any]] = []
    for reb_date in dates:
        members = resolve_universe(
            universe,
            as_of=reb_date,
            data_dir=data_dir,
            master_db=resolved_master,
        )
        member_symbols = sorted(m.symbol for m in members)

        scored: list[tuple[str, Decimal]] = []
        for sym in member_symbols:
            ret = _trailing_return(catalog_dir, sym, reb_date, lookback_bars)
            if ret is not None:
                scored.append((sym, ret))

        scored.sort(key=lambda item: (-item[1], item[0]))
        selected = [sym for sym, _ in scored[:top]]
        rebalances.append(
            {
                "date": reb_date.isoformat(),
                "universe": member_symbols,
                "selected": selected,
                "scores": {sym: f"{ret:.6f}" for sym, ret in scored},
            }
        )

    return {
        "universe": universe,
        "lookback_bars": lookback_bars,
        "top": top,
        "rebalances": rebalances,
    }


def _emit(payload: dict[str, Any], fmt: str) -> None:
    rebalances: list[dict[str, Any]] = payload["rebalances"]
    last_selected: list[str] = rebalances[-1]["selected"] if rebalances else []
    if fmt == "json":
        print(json.dumps(payload, indent=2, default=str))
        return
    if fmt == "symbols":
        print(" ".join(last_selected))
        return
    if fmt == "plain":
        for sym in last_selected:
            print(sym)
        return
    if fmt == "csv":
        fieldnames = ["date", "universe_size", "selected"]
        writer = csv.DictWriter(sys.stdout, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for r in rebalances:
            writer.writerow(
                {
                    "date": r["date"],
                    "universe_size": len(r["universe"]),
                    "selected": " ".join(r["selected"]),
                }
            )
        return

    from rich.console import Console
    from rich.table import Table

    table = Table(title=f"PIT Momentum Rotation ({payload['universe']})", show_header=True)
    table.add_column("Rebalance Date", style="cyan")
    table.add_column("PIT Universe", justify="right")
    table.add_column("Selected")
    for r in rebalances:
        table.add_row(str(r["date"]), str(len(r["universe"])), ", ".join(r["selected"]) or "-")
    Console().print(table)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument(
        "--universe",
        type=str,
        default="nifty_midcap_150",
        help="PIT universe name (default: nifty_midcap_150)",
    )
    parser.add_argument("--asof", type=str, default=None, help="Single rebalance date (YYYY-MM-DD)")
    parser.add_argument(
        "--rebalance-dates",
        dest="rebalance_dates",
        type=str,
        default=None,
        help="Comma-separated rebalance dates (YYYY-MM-DD,YYYY-MM-DD)",
    )
    parser.add_argument("--lookback-bars", type=int, default=20, help="Lookback bar count")
    parser.add_argument("--top", type=int, default=5, help="Top N members to select")
    parser.add_argument("--data-dir", type=Path, default=None, help="Data root directory")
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
    """CLI entrypoint for point-in-time midcap momentum rotation."""
    args = _build_parser().parse_args(argv)
    try:
        dates = (
            [dt.date.fromisoformat(s.strip()) for s in args.rebalance_dates.split(",") if s.strip()]
            if args.rebalance_dates
            else None
        )
        asof_date = dt.date.fromisoformat(args.asof) if args.asof else None
        payload = run_rotation(
            universe=args.universe,
            rebalance_dates=dates,
            asof=asof_date,
            lookback_bars=args.lookback_bars,
            top=args.top,
            data_dir=args.data_dir,
            master_db=args.master_db,
        )
    except (FileNotFoundError, ValueError, LookupError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    _emit(payload, args.fmt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
