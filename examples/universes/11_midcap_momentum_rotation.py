"""universes/11_midcap_momentum_rotation.py: Point-in-time Midcap 150 momentum rotation.

Resolves index constituents strictly as of each rebalance date via
:func:`tantra_examples.universes.resolve_universe` (backed by
:class:`~tantra_data.store.instrument_master.DuckDbInstrumentMasterStore`), then ranks
active members by exact :class:`decimal.Decimal` trailing bar return.

Supports both PIT ranking schedules and full PIT equal-weight rotation backtests
(``--backtest``) with ``--start`` / ``--end`` / ``--duration``, ``--rebalance-period``,
``--skip-recent-bars``, ``--min-return-pct``, ``--initial-capital``, ``--sip-amount``,
``--no-of-sip``, ``--no-costs``, ``--show-scores``, and ``--write-json``.

Usage:
    python examples/universes/11_midcap_momentum_rotation.py \\
        --rebalance-dates 2024-11-29,2025-02-28 --top 2
    python examples/universes/11_midcap_momentum_rotation.py \\
        --universe nifty_midcap_150 --duration 2y --rebalance-period 1m --top 10 --show-scores
    python examples/universes/11_midcap_momentum_rotation.py \\
        --universe nifty_midcap_150 --duration 2y --rebalance-period 1m --top 10 \\
        --backtest --initial-capital 1000000 --sip-amount 100000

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
from decimal import ROUND_DOWN, Decimal
from pathlib import Path
from typing import Any

import duckdb
from tantra.display import Column, render
from tantra.order import OrderSide
from tantra.store import find_data_root
from tantra_strategies.sdk.rebalance_rules import TaxLot, consume_fifo_lots

from tantra_examples.bars import load_daily_closes
from tantra_examples.base import REPO_ROOT
from tantra_examples.ewr.schedule import periodic_sessions, subtract_period
from tantra_examples.metrics import curve_metrics, exposure_metrics
from tantra_examples.output import OutputFormat, format_inr
from tantra_examples.screening.paths import find_catalog_path
from tantra_examples.universes import find_instrument_master_db_path, resolve_universe

__all__ = ["main", "run_rotation"]

_FORMAT_CHOICES: tuple[str, ...] = ("table", "json", "symbols", "plain", "csv")


def _resolve_reference_members(
    data_root: Path,
    universe: str,
    as_of_date: dt.date,
    exchange: str,
    *,
    allow_current: bool = False,
) -> list[str]:
    """Fallback: read latest ``reference/index_membership`` Parquet snapshot."""
    ref_dir = data_root / "reference" / "index_membership"
    if not ref_dir.is_dir():
        return []
    snapshots = sorted(p for p in ref_dir.iterdir() if p.is_dir() and p.name.startswith("date="))
    if not snapshots:
        return []
    target_norm = universe.lower().replace("_", "")
    con = duckdb.connect(":memory:")
    try:
        if allow_current:
            rows = con.execute(
                """
                SELECT DISTINCT symbol
                FROM read_parquet(?)
                WHERE lower(replace(index_id, '_', '')) = ?
                  AND upper(exchange) = upper(?)
                ORDER BY symbol
                """,
                [str(snapshots[-1] / "*.parquet"), target_norm, exchange],
            ).fetchall()
        else:
            rows = con.execute(
                """
                SELECT DISTINCT symbol
                FROM read_parquet(?)
                WHERE lower(replace(index_id, '_', '')) = ?
                  AND upper(exchange) = upper(?)
                  AND from_date <= ?
                  AND (to_date IS NULL OR to_date >= ?)
                ORDER BY symbol
                """,
                [str(snapshots[-1] / "*.parquet"), target_norm, exchange, as_of_date, as_of_date],
            ).fetchall()
    finally:
        con.close()
    return [str(r[0]) for r in rows]


def _trailing_return_from_closes(
    closes_by_date: dict[dt.date, dict[str, Decimal]],
    sorted_dates: list[dt.date],
    symbol: str,
    as_of_date: dt.date,
    lookback_bars: int,
    skip_recent_bars: int = 0,
) -> Decimal | None:
    prices: list[Decimal] = []
    for d in reversed(sorted_dates):
        if d > as_of_date:
            continue
        px = closes_by_date[d].get(symbol)
        if px is not None and px > Decimal("0"):
            prices.append(px)
            if len(prices) >= lookback_bars + skip_recent_bars + 1:
                break
    if len(prices) < skip_recent_bars + 2:
        return None
    latest = prices[skip_recent_bars]
    oldest = prices[-1]
    if oldest <= Decimal("0"):
        return None
    return (latest - oldest) / oldest


def _trailing_return(
    catalog_dir: Path,
    symbol: str,
    as_of_date: dt.date,
    lookback_bars: int,
    skip_recent_bars: int = 0,
) -> Decimal | None:
    sym_dir = catalog_dir / symbol
    if not sym_dir.is_dir():
        return None
    files = [str(p) for p in sorted(sym_dir.glob("*.parquet"))]
    if not files:
        return None

    limit_n = max(2, lookback_bars + skip_recent_bars + 1)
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

    if len(rows) < skip_recent_bars + 2:
        return None
    latest = Decimal(str(rows[skip_recent_bars][0]))
    oldest = Decimal(str(rows[-1][0]))
    if oldest <= Decimal("0"):
        return None
    return (latest - oldest) / oldest


def _resolve_dates(
    rebalance_dates: list[dt.date] | None,
    asof: dt.date | None,
    master_db: Path | None,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
    duration: str | None = None,
    rebalance_period: str = "1m",
) -> list[dt.date]:
    if rebalance_dates:
        return rebalance_dates
    if asof is not None:
        return [asof]

    if start is not None or end is not None or duration is not None:
        resolved_end = end or dt.date.today()
        resolved_start = start or subtract_period(resolved_end, duration or "1y")
        if resolved_start > resolved_end:
            raise ValueError(f"start date {resolved_start} is after end date {resolved_end}")
        cal: list[dt.date] = []
        cur = resolved_start
        while cur <= resolved_end:
            if cur.weekday() < 5:
                cal.append(cur)
            cur += dt.timedelta(days=1)
        if not cal:
            return [resolved_end]
        return periodic_sessions(cal, resolved_start, resolved_end, rebalance_period)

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


def _nse_delivery_cost(side: str, qty: Decimal, price: Decimal) -> Decimal:
    from tantra_examples.backtest import nse_equity_delivery_fill_cost

    order_side = OrderSide.BUY if side == "buy" else OrderSide.SELL
    return nse_equity_delivery_fill_cost(order_side, qty, price)


def _simulate_pit_backtest(
    payload: dict[str, Any],
    *,
    exchange: str,
    data_dir: Path | None,
    initial_capital: Decimal,
    sip_amount: Decimal,
    no_of_sip: int | None,
    apply_costs: bool,
) -> dict[str, Any]:
    rebalances: list[dict[str, Any]] = payload["rebalances"]
    if not rebalances:
        raise ValueError("Cannot run backtest with empty rebalance schedule")

    root = Path(data_dir) if data_dir is not None else find_data_root(REPO_ROOT)
    all_symbols = sorted({sym for r in rebalances for sym in r["universe"]})
    start_d = dt.date.fromisoformat(rebalances[0]["date"])
    end_d = dt.date.fromisoformat(rebalances[-1]["date"])
    closes_by_date = load_daily_closes(
        root, all_symbols, exchange=exchange, start=start_d, end=end_d
    )
    cal = sorted(d for d in closes_by_date if start_d <= d <= end_d)
    if not cal:
        raise ValueError(f"No daily bars in [{start_d}, {end_d}] for {payload['universe']}")

    reb_by_date: dict[dt.date, list[str]] = {}
    for r in rebalances:
        rd = dt.date.fromisoformat(r["date"])
        # Snap to first available trading session >= rd
        snapped = next((d for d in cal if d >= rd), None)
        if snapped is not None:
            reb_by_date[snapped] = list(r["selected"])

    held: dict[str, Decimal] = {}
    lots_by_sym: dict[str, list[TaxLot]] = {}
    last_close: dict[str, Decimal] = {}
    cash = initial_capital
    total_invested = initial_capital
    total_fees = Decimal(0)
    realized_stcg = Decimal(0)
    realized_ltcg = Decimal(0)
    sips_executed = 0
    n_sells = 0
    n_buys = 0
    traded_notional = 0.0
    cash_inflows: dict[dt.date, float] = {}
    equity_curve: list[dict[str, Any]] = []
    day0 = cal[0]

    for day in cal:
        today_prices = {s: px for s, px in closes_by_date[day].items() if px > 0}
        last_close.update(today_prices)

        if day in reb_by_date:
            selected = [s for s in reb_by_date[day] if s in today_prices]
            is_day0 = day == day0
            count_ok = (no_of_sip is None) or (sips_executed < no_of_sip)
            day_allows_sip = (not is_day0) if initial_capital > 0 else True
            if sip_amount > 0 and day_allows_sip and count_ok:
                cash += sip_amount
                total_invested += sip_amount
                sips_executed += 1
                cash_inflows[day] = float(sip_amount)

            if selected:
                holdings_val = sum(
                    (held.get(s, Decimal(0)) * last_close[s] for s in held if s in last_close),
                    Decimal(0),
                )
                equity = cash + holdings_val
                per_stock_target = equity / Decimal(len(selected))
                desired = {
                    s: (per_stock_target / today_prices[s]).to_integral_value(rounding=ROUND_DOWN)
                    for s in selected
                }

                # Sell non-selected or overweight positions first
                for sym in sorted(list(held)):
                    cur_q = held.get(sym, Decimal(0))
                    tgt_q = desired.get(sym, Decimal(0))
                    if cur_q > tgt_q and sym in today_prices:
                        sell_q = cur_q - tgt_q
                        px = today_prices[sym]
                        fee = _nse_delivery_cost("sell", sell_q, px) if apply_costs else Decimal(0)
                        rem, stcg, ltcg, _ = consume_fifo_lots(
                            lots_by_sym.get(sym, []),
                            sell_qty=sell_q,
                            sell_price=px,
                            sell_date=day,
                        )
                        lots_by_sym[sym] = rem
                        realized_stcg += stcg
                        realized_ltcg += ltcg
                        held[sym] = tgt_q
                        if tgt_q == 0:
                            held.pop(sym, None)
                        cash += sell_q * px - fee
                        total_fees += fee
                        n_sells += 1
                        traded_notional += float(sell_q * px)

                # Buy underweight selected positions
                for sym in selected:
                    cur_q = held.get(sym, Decimal(0))
                    tgt_q = desired[sym]
                    if tgt_q > cur_q:
                        px = today_prices[sym]
                        want = tgt_q - cur_q
                        unit_cost = px * Decimal("1.002") if apply_costs else px
                        afford = (cash / unit_cost).to_integral_value(rounding=ROUND_DOWN)
                        buy_q = min(want, afford)
                        if buy_q > 0:
                            fee = (
                                _nse_delivery_cost("buy", buy_q, px) if apply_costs else Decimal(0)
                            )
                            if buy_q * px + fee > cash and buy_q > 1:
                                buy_q -= Decimal(1)
                                fee = (
                                    _nse_delivery_cost("buy", buy_q, px)
                                    if apply_costs
                                    else Decimal(0)
                                )
                            if buy_q > 0 and buy_q * px + fee <= cash:
                                lots_by_sym.setdefault(sym, []).append(
                                    TaxLot(qty=buy_q, cost_per_share=px, acquired_date=day)
                                )
                                held[sym] = cur_q + buy_q
                                cash -= buy_q * px + fee
                                total_fees += fee
                                n_buys += 1
                                traded_notional += float(buy_q * px)

        holdings_val = sum((held[s] * last_close[s] for s in held if s in last_close), Decimal(0))
        equity_curve.append(
            {"date": day.isoformat(), "value": float(cash + holdings_val), "cash": float(cash)}
        )

    final_val = equity_curve[-1]["value"]
    net_profit = final_val - float(total_invested)
    c_metrics = {
        k: float(v)
        for k, v in curve_metrics(
            equity_curve,
            float(initial_capital),
            cash_inflows=cash_inflows,
            total_invested=float(total_invested),
        ).items()
    }
    exposure = {k: float(v) for k, v in exposure_metrics(equity_curve, traded_notional).items()}
    return {
        "start": cal[0].isoformat(),
        "end": cal[-1].isoformat(),
        "initial_capital": float(initial_capital),
        "sip_amount": float(sip_amount),
        "sips_executed": sips_executed,
        "total_invested": float(total_invested),
        "final_value": final_val,
        "final_cash": float(cash),
        "net_profit": net_profit,
        "xirr_pct": round(c_metrics.get("xirr_pct", 0.0), 2),
        "cagr_pct": round(c_metrics.get("cagr_pct", 0.0), 2),
        "max_drawdown_pct": round(c_metrics.get("max_drawdown_pct", 0.0), 2),
        "sharpe": round(c_metrics.get("sharpe", 0.0), 2),
        "total_fees": round(float(total_fees), 2),
        "turnover": round(exposure["turnover"], 2),
        "n_sells": n_sells,
        "n_buys": n_buys,
        "realized_stcg": round(float(realized_stcg), 2),
        "realized_ltcg": round(float(realized_ltcg), 2),
        "final_holdings": {s: int(q) for s, q in sorted(held.items()) if q > 0},
    }


def run_rotation(
    *,
    universe: str = "nifty_midcap_150",
    exchange: str = "NSE",
    rebalance_dates: list[dt.date] | None = None,
    asof: dt.date | None = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    duration: str | None = None,
    rebalance_period: str = "1m",
    lookback_bars: int = 20,
    skip_recent_bars: int = 0,
    min_return_pct: Decimal | None = None,
    top: int = 5,
    data_dir: Path | None = None,
    master_db: Path | None = None,
    backtest: bool = False,
    initial_capital: Decimal = Decimal("1000000"),
    sip_amount: Decimal = Decimal("0"),
    no_of_sip: int | None = None,
    apply_costs: bool = True,
    allow_current_universe: bool = False,
) -> dict[str, Any]:
    """Run PIT universe resolution, trailing-momentum ranking, and optional backtest."""
    if lookback_bars < 1:
        raise ValueError("lookback_bars must be >= 1")
    if skip_recent_bars < 0:
        raise ValueError("skip_recent_bars must be >= 0")
    if top < 1:
        raise ValueError("top must be >= 1")

    data_root = Path(data_dir) if data_dir is not None else find_data_root(REPO_ROOT)
    catalog_dir: Path | None = None
    if data_dir is not None and (data_dir / "catalog" / "1D" / exchange).is_dir():
        catalog_dir = data_dir / "catalog" / "1D" / exchange
    else:
        try:
            catalog_dir = find_catalog_path(data_dir)
        except FileNotFoundError:
            catalog_dir = None

    resolved_master = (
        master_db if master_db is not None else find_instrument_master_db_path(data_dir)
    )
    dates = _resolve_dates(
        rebalance_dates,
        asof,
        resolved_master,
        start=start,
        end=end,
        duration=duration,
        rebalance_period=rebalance_period,
    )

    min_ret = (min_return_pct / Decimal("100")) if min_return_pct is not None else None
    closes_cache: dict[dt.date, dict[str, Decimal]] | None = None
    sorted_cache_dates: list[dt.date] = []
    rebalances: list[dict[str, Any]] = []

    for reb_date in dates:
        try:
            members = resolve_universe(
                universe,
                as_of=reb_date,
                exchange=exchange,
                data_dir=data_dir,
                master_db=resolved_master,
            )
            member_symbols = sorted(m.symbol for m in members)
        except Exception:
            member_symbols = _resolve_reference_members(
                data_root,
                universe,
                reb_date,
                exchange,
                allow_current=allow_current_universe,
            )
            if not member_symbols:
                raise

        if catalog_dir is None and closes_cache is None and member_symbols:
            min_d = min(dates) - dt.timedelta(days=max(400, (lookback_bars + skip_recent_bars) * 3))
            closes_cache = load_daily_closes(
                data_root, member_symbols, exchange=exchange, start=min_d, end=max(dates)
            )
            sorted_cache_dates = sorted(closes_cache)

        scored: list[tuple[str, Decimal]] = []
        for sym in member_symbols:
            if catalog_dir is not None:
                ret = _trailing_return(
                    catalog_dir, sym, reb_date, lookback_bars, skip_recent_bars=skip_recent_bars
                )
            elif closes_cache is not None:
                ret = _trailing_return_from_closes(
                    closes_cache,
                    sorted_cache_dates,
                    sym,
                    reb_date,
                    lookback_bars,
                    skip_recent_bars=skip_recent_bars,
                )
            else:
                ret = None
            if ret is not None and (min_ret is None or ret >= min_ret):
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

    payload: dict[str, Any] = {
        "universe": universe,
        "lookback_bars": lookback_bars,
        "skip_recent_bars": skip_recent_bars,
        "top": top,
        "rebalances": rebalances,
    }
    if backtest:
        payload["backtest"] = _simulate_pit_backtest(
            payload,
            exchange=exchange,
            data_dir=data_dir,
            initial_capital=initial_capital,
            sip_amount=sip_amount,
            no_of_sip=no_of_sip,
            apply_costs=apply_costs,
        )
    return payload


def _emit(
    payload: dict[str, Any],
    fmt: str,
    *,
    show_scores: bool = False,
    width: int | None = 140,
) -> None:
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

    out_fmt = OutputFormat.TABLE
    rows = []
    for r in rebalances:
        if show_scores:
            sel_str = ", ".join(
                f"{s} ({float(r['scores'][s]) * 100:+.1f}%)"
                for s in r["selected"]
                if s in r["scores"]
            )
        else:
            sel_str = ", ".join(r["selected"])
        rows.append(
            {
                "date": str(r["date"]),
                "universe": len(r["universe"]),
                "priced": len(r["scores"]),
                "selected": sel_str or "-",
            }
        )
    render(
        rows,
        [
            Column("date", "Rebalance Date", style="cyan"),
            Column("universe", "PIT Members", align="right", style="white"),
            Column("priced", "Ranked", align="right", style="dim"),
            Column("selected", "Selected", style="bold green"),
        ],
        fmt=out_fmt,
        title=(
            f"PIT Momentum Rotation ({payload['universe']}, "
            f"lookback={payload['lookback_bars']}, top={payload['top']})"
        ),
        width=width,
    )

    if "backtest" in payload:
        bt = payload["backtest"]
        kv_rows = [
            {"metric": "Window", "value": f"{bt['start']} -> {bt['end']}"},
            {"metric": "Initial Capital", "value": format_inr(bt["initial_capital"], decimals=0)},
            {"metric": "SIPs Executed", "value": str(bt["sips_executed"])},
            {"metric": "Total Invested", "value": format_inr(bt["total_invested"], decimals=0)},
            {"metric": "Final Value", "value": format_inr(bt["final_value"], decimals=0)},
            {"metric": "Final Cash", "value": format_inr(bt["final_cash"], decimals=0)},
            {
                "metric": "Net Profit",
                "value": format_inr(bt["net_profit"], decimals=0, signed=True),
            },
            {"metric": "XIRR / CAGR", "value": f"{bt['xirr_pct']:+.2f}% / {bt['cagr_pct']:+.2f}%"},
            {"metric": "Max Drawdown", "value": f"{bt['max_drawdown_pct']:.2f}%"},
            {"metric": "Sharpe / Turnover", "value": f"{bt['sharpe']:.2f} / {bt['turnover']:.2f}x"},
            {"metric": "Trades (Sells / Buys)", "value": f"{bt['n_sells']} / {bt['n_buys']}"},
            {"metric": "Total Fees", "value": format_inr(bt["total_fees"], decimals=0)},
            {
                "metric": "Realized STCG / LTCG",
                "value": (
                    f"{format_inr(bt['realized_stcg'], decimals=0)} / "
                    f"{format_inr(bt['realized_ltcg'], decimals=0)}"
                ),
            },
        ]
        render(
            kv_rows,
            [
                Column("metric", "Metric", style="bold cyan"),
                Column("value", "Value", align="right", style="bold green"),
            ],
            fmt=out_fmt,
            title=f"PIT Momentum Rotation Backtest ({payload['universe']})",
            width=width,
        )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument(
        "--universe",
        type=str,
        default="nifty_midcap_150",
        help="PIT universe name (default: nifty_midcap_150)",
    )
    parser.add_argument("--exchange", type=str, default="NSE", help="Exchange code (default: NSE)")
    parser.add_argument("--asof", type=str, default=None, help="Single rebalance date (YYYY-MM-DD)")
    parser.add_argument(
        "--rebalance-dates",
        dest="rebalance_dates",
        type=str,
        default=None,
        help="Comma-separated rebalance dates (YYYY-MM-DD,YYYY-MM-DD)",
    )
    parser.add_argument("--start", type=str, default=None, help="Start date (YYYY-MM-DD)")
    parser.add_argument("--end", type=str, default=None, help="End date (YYYY-MM-DD)")
    parser.add_argument(
        "--duration", type=str, default=None, help="Lookback horizon (e.g. 2y, 12m)"
    )
    parser.add_argument(
        "--rebalance-period",
        type=str,
        default="1m",
        help="Cadence when using --start/--duration: 1w, 2w, 1m, 2m, 3m (default: 1m)",
    )
    parser.add_argument(
        "--lookback-bars", type=int, default=20, help="Lookback bar count (default: 20)"
    )
    parser.add_argument(
        "--skip-recent-bars",
        type=int,
        default=0,
        help="Skip most recent N bars to avoid short-term reversal (default: 0)",
    )
    parser.add_argument(
        "--min-return-pct",
        type=str,
        default=None,
        help="Minimum trailing return %% filter (e.g. 0 for positive momentum only)",
    )
    parser.add_argument("--top", type=int, default=5, help="Top N members to select (default: 5)")
    parser.add_argument(
        "--backtest",
        action="store_true",
        help="Simulate PIT equal-weight portfolio rotation across the rebalance dates",
    )
    parser.add_argument(
        "--initial-capital",
        type=str,
        default="1000000",
        help="Initial capital in INR for --backtest (default: 1000000)",
    )
    parser.add_argument(
        "--sip-amount",
        type=str,
        default="0",
        help="Fixed SIP amount per rebalance in INR for --backtest (default: 0)",
    )
    parser.add_argument(
        "--no-of-sip",
        type=int,
        default=None,
        help="Max SIP installments for --backtest (omit for till-end)",
    )
    parser.add_argument(
        "--no-costs",
        dest="apply_costs",
        action="store_false",
        help="Disable NSE equity-delivery statutory fees in --backtest",
    )
    parser.add_argument(
        "--allow-current-universe",
        action="store_true",
        help="Allow current index_membership snapshot for historical dates (waives PIT check)",
    )
    parser.add_argument(
        "--show-scores", action="store_true", help="Show momentum %% next to selected symbols"
    )
    parser.add_argument("--data-dir", type=Path, default=None, help="Data root directory")
    parser.add_argument(
        "--master-db", type=Path, default=None, help="Path to instrument_master.duckdb"
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("output") / "11_midcap_momentum",
        help="Output directory",
    )
    parser.add_argument("--write-json", action="store_true", help="Write payload JSON to --out-dir")
    parser.add_argument(
        "--format",
        dest="fmt",
        choices=_FORMAT_CHOICES,
        default="table",
        help="Output format (default: table)",
    )
    parser.add_argument("--width", type=int, default=140, help="Table output width (default: 140)")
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
        start_date = dt.date.fromisoformat(args.start) if args.start else None
        end_date = dt.date.fromisoformat(args.end) if args.end else None
        payload = run_rotation(
            universe=args.universe,
            exchange=args.exchange,
            rebalance_dates=dates,
            asof=asof_date,
            start=start_date,
            end=end_date,
            duration=args.duration,
            rebalance_period=args.rebalance_period,
            lookback_bars=args.lookback_bars,
            skip_recent_bars=args.skip_recent_bars,
            min_return_pct=Decimal(str(args.min_return_pct)) if args.min_return_pct else None,
            top=args.top,
            data_dir=args.data_dir,
            master_db=args.master_db,
            backtest=bool(args.backtest),
            initial_capital=Decimal(str(args.initial_capital)),
            sip_amount=Decimal(str(args.sip_amount)),
            no_of_sip=args.no_of_sip,
            apply_costs=bool(args.apply_costs),
            allow_current_universe=bool(args.allow_current_universe),
        )
    except (FileNotFoundError, ValueError, LookupError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    _emit(payload, args.fmt, show_scores=bool(args.show_scores), width=args.width)
    if args.write_json:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        out_file = args.out_dir / "rotation.json"
        out_file.write_text(json.dumps(payload, indent=2, default=str))
        print(f"[Out] {out_file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
