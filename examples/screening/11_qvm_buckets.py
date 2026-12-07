"""screening/11_qvm_buckets.py: Quality-Value-Momentum (QVM) bucket & transition scorer.

Evaluates transparent cross-sectional QVM percentile ranks, 8-cell combo labels,
per-factor contribution breakdowns, and regime transition flags using pure
:class:`decimal.Decimal` arithmetic from :mod:`tantra_data.service.qvm`.

Usage:
    python examples/screening/11_qvm_buckets.py --asof 2025-03-01 --prior-asof 2025-02-01
    python examples/screening/11_qvm_buckets.py --asof 2025-03-01 --format json

Pitfalls::

    - Cross-sectional ranks shift with the eligible universe: adding or
      excluding illiquid micro-caps via ``--min-mcap`` changes percentile ranks
      even when a company's standalone metrics stay constant.
    - Boundary sensitivity around band cutoffs: a one-percentile move across a
      Good/Mid threshold flips the discrete 8-cell combo label and fires a
      transition flag without a fundamental regime change.
    - Factor coverage asymmetry: missing metric keys in ``qvm_inputs`` score 0
      contribution for that factor, penalizing companies with incomplete filings.
    - Spec versioning matters: compare scores across dates only under the same
      :class:`~tantra_data.domain.qvm.QvmSpec` version (``v1``).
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
from tantra_data.domain.qvm import QvmScoreResult, QvmSnapshotInput, QvmSpec
from tantra_data.service.qvm import compute_qvm_scores
from tantra_data.store.qvm import DuckDbQvmStore

from tantra_examples.screening.paths import find_qvm_db_path

__all__ = ["main", "run"]

_FORMAT_CHOICES: tuple[str, ...] = ("table", "json", "symbols", "plain", "csv")


def _parse_date(raw: dt.date | str | None) -> dt.date | None:
    if raw is None:
        return None
    if isinstance(raw, dt.date):
        return raw
    return dt.date.fromisoformat(raw)


def _infer_asof(db_path: Path) -> dt.date:
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        for table in ("qvm_inputs", "qvm_scores"):
            exists = con.execute(
                "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = ?",
                [table],
            ).fetchone()
            if exists and int(exists[0]) > 0:
                row = con.execute(f"SELECT MAX(as_of) FROM {table}").fetchone()
                if row is not None and row[0] is not None:
                    return (
                        row[0]
                        if isinstance(row[0], dt.date)
                        else dt.date.fromisoformat(str(row[0]))
                    )
    finally:
        con.close()
    return dt.datetime.now(dt.UTC).date()


def _load_inputs(db_path: Path, as_of_date: dt.date) -> list[QvmSnapshotInput]:
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        exists = con.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = 'qvm_inputs'"
        ).fetchone()
        if not exists or int(exists[0]) == 0:
            return []
        rows = con.execute(
            """
            SELECT instrument, as_of, mcap, metrics_json
            FROM qvm_inputs
            WHERE as_of <= ?
            ORDER BY as_of ASC, instrument ASC
            """,
            [as_of_date],
        ).fetchall()
    finally:
        con.close()

    out: list[QvmSnapshotInput] = []
    for inst, row_date, mcap, metrics_raw in rows:
        parsed_date = (
            row_date if isinstance(row_date, dt.date) else dt.date.fromisoformat(str(row_date))
        )
        metrics_dict = {str(k): Decimal(str(v)) for k, v in json.loads(str(metrics_raw)).items()}
        out.append(
            QvmSnapshotInput(
                instrument=str(inst),
                as_of=parsed_date,
                mcap=Decimal(str(mcap)),
                metrics=metrics_dict,
            )
        )
    return out


def _serialize_result(res: QvmScoreResult) -> dict[str, Any]:
    return {
        "symbol": res.instrument,
        "as_of": res.as_of.isoformat(),
        "quality": str(res.quality),
        "value": str(res.value),
        "momentum": str(res.momentum),
        "quality_band": res.quality_band.value,
        "value_band": res.value_band.value,
        "momentum_band": res.momentum_band.value,
        "label": res.label,
        "spec_version": res.spec_version,
        "contributions": [
            {
                "pillar": c.pillar,
                "metric": c.metric,
                "raw_value": str(c.raw_value),
                "percentile_rank": str(c.percentile_rank),
                "weight": str(c.weight),
                "contribution": str(c.contribution),
            }
            for c in res.contributions
        ],
        "transition_flags": list(res.transition_flags),
    }


def run(
    *,
    asof: dt.date | str | None = None,
    prior_asof: dt.date | str | None = None,
    top: int = 20,
    min_mcap: Decimal | str | None = None,
    data_dir: Path | None = None,
    qvm_db: Path | None = None,
) -> dict[str, Any]:
    """Compute or query QVM pillar scores, combo labels, and transition flags."""
    db_path = qvm_db if qvm_db is not None else find_qvm_db_path(data_dir)
    if db_path is None or not db_path.is_file():
        raise FileNotFoundError(
            "qvm.duckdb not found; set TANTRA_DATA_DIR or pass --data-dir / --qvm-db"
        )

    as_of_date = _parse_date(asof) or _infer_asof(db_path)
    prior_date = _parse_date(prior_asof)
    mcap_floor = (
        min_mcap
        if isinstance(min_mcap, Decimal)
        else (Decimal(str(min_mcap)) if min_mcap is not None else None)
    )
    spec = QvmSpec.default_v1()

    inputs = _load_inputs(db_path, as_of_date)
    if inputs:
        prior_map: dict[str, QvmScoreResult] | None = None
        if prior_date is not None:
            prior_list = compute_qvm_scores(
                inputs,
                spec=spec,
                as_of=prior_date,
                min_mcap=mcap_floor,
            )
            prior_map = {r.instrument: r for r in prior_list}
        results = compute_qvm_scores(
            inputs,
            spec=spec,
            as_of=as_of_date,
            min_mcap=mcap_floor,
            prior=prior_map,
        )
    else:
        store = DuckDbQvmStore(db_path)
        try:
            raw_rows = store.query_scores(as_of=as_of_date, bands=spec.bands)
        finally:
            store.close()
        latest_by_inst: dict[str, QvmScoreResult] = {}
        for row in raw_rows:
            if row.instrument not in latest_by_inst:
                latest_by_inst[row.instrument] = row
        results = list(latest_by_inst.values())

    ranked = sorted(
        results,
        key=lambda r: (-(r.quality + r.value + r.momentum), r.instrument),
    )[:top]

    return {
        "asof_date": as_of_date.isoformat(),
        "prior_asof": prior_date.isoformat() if prior_date is not None else None,
        "spec_version": spec.version,
        "candidates": [_serialize_result(r) for r in ranked],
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
        fieldnames = ["symbol", "quality", "value", "momentum", "label", "transition_flags"]
        writer = csv.DictWriter(sys.stdout, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for c in candidates:
            writer.writerow(
                {
                    "symbol": c["symbol"],
                    "quality": c["quality"],
                    "value": c["value"],
                    "momentum": c["momentum"],
                    "label": c["label"],
                    "transition_flags": ",".join(c["transition_flags"]),
                }
            )
        return

    from rich.console import Console
    from rich.table import Table

    table = Table(title=f"QVM Buckets ({payload['asof_date']})", show_header=True)
    table.add_column("Symbol", style="cyan")
    table.add_column("Q", justify="right")
    table.add_column("V", justify="right")
    table.add_column("M", justify="right")
    table.add_column("Label")
    table.add_column("Transitions")
    for c in candidates:
        table.add_row(
            str(c["symbol"]),
            str(c["quality"]),
            str(c["value"]),
            str(c["momentum"]),
            str(c["label"]),
            ", ".join(c["transition_flags"]) or "-",
        )
    Console().print(table)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--asof", type=str, default=None, help="As-of date (YYYY-MM-DD)")
    parser.add_argument(
        "--prior-asof",
        dest="prior_asof",
        type=str,
        default=None,
        help="Optional prior snapshot date for transition detection (YYYY-MM-DD)",
    )
    parser.add_argument("--top", type=int, default=20, help="Maximum candidates to emit")
    parser.add_argument(
        "--min-mcap",
        dest="min_mcap",
        type=str,
        default=None,
        help="Optional minimum market cap floor (Decimal string)",
    )
    parser.add_argument("--data-dir", type=Path, default=None, help="Data root directory")
    parser.add_argument("--qvm-db", type=Path, default=None, help="Path to qvm.duckdb")
    parser.add_argument(
        "--format",
        dest="fmt",
        choices=_FORMAT_CHOICES,
        default="table",
        help="Output format (default: table)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for QVM bucket scoring."""
    args = _build_parser().parse_args(argv)
    try:
        payload = run(
            asof=args.asof,
            prior_asof=args.prior_asof,
            top=args.top,
            min_mcap=args.min_mcap,
            data_dir=args.data_dir,
            qvm_db=args.qvm_db,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    _emit(payload, args.fmt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
