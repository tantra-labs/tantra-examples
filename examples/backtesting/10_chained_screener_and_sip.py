"""backtesting/10_chained_screener_and_sip.py: Chained Screener and Forward SIP Backtest.

Demonstrates point-in-time prospective multibagger and Benjamin Graham value
screening with in-sample historical data and subsequent out-of-sample forward
backtesting with systematic capital accumulation:
    [Stage 1: Prospective Screener (2-5 Years In-Sample Base & Sweet-Spot Momentum / Value)]
                                      │
                               (top candidates)
                                      ▼
    [Stage 2: Out-of-Sample Forward Backtest for Confirmation]
       (Initial Capital on Asof Date + Recurring Monthly SIP Until Till Date)

Theoretical Foundations:
    1. Multibaggers (2x, 3x, 5x, 10x+) compound via the "Twin Engines" (Phelps & Mayer):
        Return Multiple = (EPS Expansion) x (P/E Multiple Re-rating)
       - Minervini Stage 2 Trend Template: Price >= SMA50 >= SMA200, rising 200 SMA.
       - Consolidation Base & Anti-Exhaustion Guard (near 52w high, capped 1y return).
       - Momentum Acceleration & Institutional Volume Footprints.
       - Capital Efficiency (ROCE >= 12%) and conservative Debt-to-Equity (<= 1.2).

    2. Benjamin Graham Value (*The Intelligent Investor*):
        - Graham Number = sqrt(22.5 * EPS * BVPS)
        - Margin of Safety = (Graham Value - Price) / Graham Value * 100
        - Valuation Discipline: P/E <= 15-20, P/B <= 1.5-2.0, P/E x P/B <= 22.5
        - Solvency: Low Debt-to-Equity, robust Current Ratio, positive audited earnings.

Systematic Execution Model (Chained Screener + SIP):
    - Initial capital deployed across screened candidates on the evaluation date.
    - Allocation model: '52w-ratio' (proximity to 52w high), 'equal', or 'score'.
    - Recurring monthly SIP deployed on the first trading day of each month until terminal date.
    - Calculates terminal valuation, net profit, SIP multiple, lump-sum multiple, peak multiple,
      and exact annualized XIRR.

Usage Examples::

    # 1. Screen prospective multibaggers as of 2024-01-01 and backtest forward SIP to present:
    python examples/backtesting/10_chained_screener_and_sip.py --strategy multibagger \\
        --train-years 3 --asof 2024-01-01 --top 3 --capital 100000 --sip 10000

    # 2. Screen Benjamin Graham Defensive value candidates and run forward SIP:
    python examples/backtesting/10_chained_screener_and_sip.py --strategy graham \\
        --graham-mode defensive --asof 2024-01-01 --top 3 --capital 100000 --sip 10000

    # 3. Equal allocation model benchmark:
    python examples/backtesting/10_chained_screener_and_sip.py --strategy multibagger \\
        --asof 2024-01-01 --top 3 --capital 100000 --sip 10000 --allocation equal

    # 4. Prospective screening as of today (live forward monitoring):
    python examples/backtesting/10_chained_screener_and_sip.py --strategy graham \\
        --screen-only --top 5

Pitfalls::

    - Fill timing: the screeners read bars up to and including --asof, and simulate_portfolio_sip
      buys the lump sum at the open of the next session after --asof, so the decision day's close
      is not traded. The fill is still the plain open price, with no gap, auction or liquidity
      model.
    - Fundamentals dating: ROCE and debt/equity are chosen with fiscal_date <= asof minus
      --fiscal-lag-days (default 90), the period end plus a flat lag, not the date the results
      were published. The store holds no filing dates, so a late filer or a restatement can still
      let the screen use numbers the market did not have yet, which flatters quality screens.
    - Survivorship: the screener ranks every symbol under the catalog directory, whatever is on disk
      today, and --universe is not passed to it. A symbol with no bar after --asof is now listed
      (summary.unpriced_symbols, marked delisted) and a symbol with no data in skipped_symbols, but
      the unpriced name is held flat as idle cash, so a collapse or delisting shows 0 percent, not
      a loss, and the sample is still biased to names that exist today.
    - Friction: the forward SIP buys fractional shares at the month's first open with no brokerage,
      STT, stamp duty, slippage or liquidity check, and never rebalances or sells. Net returns are
      overstated, most for small caps.
    - One draw: a single --asof, three to five names and one market regime. The 2x/3x 'Multibagger'
      label uses the forward peak high, a number from the future that suits illustration, not a
      signal. Repeat over many --asof dates and compare with a plain index SIP.
    - Defence shown: the screen reads only data up to --asof, --screen-only prints candidates with
      no forward peek, and an --asof at the end of the data yields no forward window (the horizon
      notice) instead of a fake result.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
from rich.console import Console
from tantra.cli.data import parse_symbols, read_symbols

# Ensure tantra-examples root is on path
from tantra.display import OutputFormat  # wheel surface (ex 0004 closure)
from tantra.instrument import InstrumentId
from tantra.store import find_data_root

from tantra_examples.artifact import write_json_report
from tantra_examples.bars import load_daily_bars, load_daily_closes
from tantra_examples.base import REPO_ROOT, TantraExample, ts_to_date
from tantra_examples.screening import (
    find_catalog_path,
    get_latest_market_date,
)
from tantra_examples.screening.cli_args import add_chain_args
from tantra_examples.screening.dispatch import run_screener, symbol_stub
from tantra_examples.screening.paths import resolve_eval_window
from tantra_examples.screening.render import (
    render_backtest_table,
    render_horizon_notice,
    render_screener_table,
)
from tantra_examples.sip import (
    SipPortfolioStrategy,
    allocation_weights,
    calculate_xirr,
    simulate_portfolio_sip,
)

__all__ = ["ChainedScreenerSipExample", "SipPortfolioStrategy", "main"]

logger = logging.getLogger(__name__)
console = Console()
err_console = Console(stderr=True)


def _resolve_catalog_dir(data_dir: Path | None, timeframe: str, exchange: str) -> Path | None:
    """Return legacy ``catalog/<timeframe>/<exchange>`` if present, else ``None``."""
    if data_dir is not None:
        candidate = Path(data_dir) / "catalog" / timeframe / exchange
        if candidate.is_dir():
            return candidate.resolve()
        try:
            return find_catalog_path(data_dir)
        except FileNotFoundError:
            return None
    root = find_data_root(REPO_ROOT)
    candidate = root / "catalog" / timeframe / exchange
    if candidate.is_dir():
        return candidate.resolve()
    try:
        return find_catalog_path()
    except FileNotFoundError:
        return None


def _latest_market_date_v3(data_root: Path, exchange: str) -> dt.date:
    """Resolve the latest trading date from Lakehouse v3 ``views/`` or ``ParquetBarStore``."""
    tf_dir = (
        data_root
        / "views"
        / "market"
        / "bars"
        / f"exchange={exchange}"
        / "asset_class=equity"
        / "timeframe=1d"
    )
    if tf_dir.is_dir():
        years = sorted(p for p in tf_dir.iterdir() if p.is_dir() and p.name.startswith("year="))
        for yr in reversed(years):
            parquets = sorted(yr.glob("*.parquet"))
            if parquets:
                con = duckdb.connect(":memory:")
                try:
                    row = con.execute(
                        "SELECT max(trade_date) FROM read_parquet(?)",
                        [[str(p) for p in parquets]],
                    ).fetchone()
                    if row and row[0] is not None:
                        return (
                            row[0]
                            if isinstance(row[0], dt.date)
                            else dt.date.fromisoformat(str(row[0]))
                        )
                finally:
                    con.close()
    closes = load_daily_closes(data_root, ["RELIANCE", "TCS", "INFY"], exchange=exchange)
    if closes:
        return max(closes.keys())
    return dt.datetime.now(dt.UTC).date()


def _resolve_reference_members(
    data_root: Path, universe: str, as_of_date: dt.date, exchange: str
) -> list[str]:
    """Read ``reference/index_membership`` Parquet snapshot for ``universe``."""
    ref_dir = data_root / "reference" / "index_membership"
    if not ref_dir.is_dir():
        return []
    snapshots = sorted(p for p in ref_dir.iterdir() if p.is_dir() and p.name.startswith("date="))
    if not snapshots:
        return []
    target_norm = universe.lower().replace("_", "")
    snap_glob = str(snapshots[-1] / "*.parquet")
    con = duckdb.connect(":memory:")
    try:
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
            [snap_glob, target_norm, exchange, as_of_date, as_of_date],
        ).fetchall()
        if not rows:
            rows = con.execute(
                """
                SELECT DISTINCT symbol
                FROM read_parquet(?)
                WHERE lower(replace(index_id, '_', '')) = ?
                  AND upper(exchange) = upper(?)
                ORDER BY symbol
                """,
                [snap_glob, target_norm, exchange],
            ).fetchall()
    finally:
        con.close()
    return [str(r[0]) for r in rows]


def _screen_v3(
    data_root: Path,
    universe: str,
    asof_date: dt.date,
    train_years: int,
    top: int,
    exchange: str,
) -> list[dict[str, Any]]:
    """Rank ``reference/index_membership`` constituents using Lakehouse v3 ``load_daily_closes``."""
    members = _resolve_reference_members(data_root, universe, asof_date, exchange)
    if not members:
        return []
    start_d = asof_date - dt.timedelta(days=max(1, train_years) * 366)
    closes = load_daily_closes(data_root, members, exchange=exchange, start=start_d, end=asof_date)
    if not closes:
        return []
    sorted_dates = sorted(closes.keys())
    scored: list[dict[str, Any]] = []
    for sym in members:
        series = [closes[d][sym] for d in sorted_dates if sym in closes[d]]
        if len(series) < 2 or series[0] <= Decimal("0"):
            continue
        latest = series[-1]
        oldest = series[0]
        high52 = max(series[-252:])
        low52 = min(series[-252:])
        train_ret = float((latest - oldest) / oldest * Decimal("100"))
        one_y_base = series[max(0, len(series) - 252)]
        ret_1y = float((latest - one_y_base) / one_y_base * Decimal("100"))
        pct_from_high = float((latest - high52) / high52 * Decimal("100")) if high52 > 0 else 0.0
        pct_from_low = float((latest - low52) / low52 * Decimal("100")) if low52 > 0 else 0.0
        cand = symbol_stub(sym, asof_date)
        cand.update(
            {
                "close": float(latest),
                "ret_1y": round(ret_1y, 2),
                "train_ret_pct": round(train_ret, 2),
                "pct_from_high": round(pct_from_high, 2),
                "pct_from_low": round(pct_from_low, 2),
                "low52": float(low52),
                "mb_score": round(max(0.0, train_ret), 2),
            }
        )
        scored.append(cand)
    scored.sort(key=lambda c: c["train_ret_pct"], reverse=True)
    return scored[:top] if top > 0 else scored


def _simulate_portfolio_sip_v3(
    data_root: Path,
    symbols: list[str],
    start_date: dt.date,
    end_date: dt.date,
    *,
    initial_capital: float | None,
    monthly_sip: float | None,
    sip_mode: str,
    weights: dict[str, float] | None,
    exchange: str,
) -> dict[str, Any]:
    """Forward SIP simulation backed by ``load_daily_bars`` (Lakehouse v3)."""
    cal_months = max(
        1, (end_date.year - start_date.year) * 12 + (end_date.month - start_date.month)
    )
    if not symbols:
        return {
            "summary": {
                "candidate_count": 0,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "window_months": cal_months,
                "initial_capital": 0.0,
                "monthly_sip": monthly_sip or 0.0,
                "portfolio_monthly_sip": monthly_sip or 0.0,
                "monthly_sip_per_stock": 0.0,
                "sip_amount": monthly_sip or 0.0,
                "sip_mode": sip_mode,
                "total_sip_invested": 0.0,
                "total_invested": 0.0,
                "total_value": 0.0,
                "total_profit": 0.0,
                "portfolio_multiple": 1.0,
                "portfolio_xirr": None,
                "unpriced_symbols": [],
                "skipped_symbols": [],
                "delisted_symbols": [],
            },
            "stocks": [],
        }

    instruments = [InstrumentId(s, exchange) for s in symbols]
    bars = load_daily_bars(
        data_root, instruments, start=start_date + dt.timedelta(days=1), end=end_date
    )
    by_sym: dict[str, list[tuple[dt.date, float, float]]] = {}
    for b in bars:
        by_sym.setdefault(b.instrument_id.symbol, []).append(
            (ts_to_date(b.ts), float(b.open), float(b.close))
        )

    n_syms = len(symbols)
    eff_w: dict[str, float] = {}
    if weights:
        sw = sum(weights.get(s, 0.0) for s in symbols)
        if sw > 0:
            eff_w = {s: weights.get(s, 0.0) / sw for s in symbols}
    if not eff_w:
        eff_w = {s: 1.0 / n_syms for s in symbols}

    if monthly_sip is not None and monthly_sip > 0:
        port_sip = float(monthly_sip) if sip_mode == "portfolio" else float(monthly_sip) * n_syms
    elif initial_capital is None or initial_capital <= 0:
        port_sip = 10000.0
    else:
        port_sip = 0.0
    init_cap = (
        float(initial_capital) if initial_capital is not None and initial_capital > 0 else 0.0
    )

    stocks: list[dict[str, Any]] = []
    unpriced: list[str] = []
    all_flows: list[tuple[dt.date, float]] = []
    total_sip_inv = 0.0
    total_inv = 0.0
    total_val = 0.0

    for sym in symbols:
        w = eff_w[sym]
        series = by_sym.get(sym, [])
        if not series:
            unpriced.append(sym)
            alloc_init = init_cap * w
            total_inv += alloc_init
            total_val += alloc_init
            stocks.append(
                {
                    "symbol": sym,
                    "weight_pct": round(w * 100.0, 2),
                    "shares": 0.0,
                    "total_invested": round(alloc_init, 2),
                    "final_price": 0.0,
                    "final_val": round(alloc_init, 2),
                    "profit": 0.0,
                    "lump_multiple": 1.0,
                    "sip_multiple": 1.0,
                    "peak_multiple": 1.0,
                    "xirr_pct": 0.0,
                    "status": "unpriced",
                }
            )
            continue

        shares = 0.0
        sym_inv = 0.0
        sym_flows: list[tuple[dt.date, float]] = []
        if init_cap > 0:
            amt = init_cap * w
            d0, op0, _ = series[0]
            if op0 > 0:
                shares += amt / op0
            sym_inv += amt
            sym_flows.append((d0, -amt))
            all_flows.append((d0, -amt))

        if port_sip > 0:
            seen_months: set[tuple[int, int]] = set()
            for d, op, _ in series:
                ym = (d.year, d.month)
                if ym in seen_months or op <= 0:
                    continue
                seen_months.add(ym)
                amt = port_sip * w
                shares += amt / op
                sym_inv += amt
                total_sip_inv += amt
                sym_flows.append((d, -amt))
                all_flows.append((d, -amt))

        last_d, _, last_close = series[-1]
        first_open = series[0][1]
        peak_close = max(px for _, _, px in series)
        val = shares * last_close
        profit = val - sym_inv
        sym_flows.append((last_d, val))
        xirr = calculate_xirr(sym_flows)
        total_inv += sym_inv
        total_val += val
        stocks.append(
            {
                "symbol": sym,
                "weight_pct": round(w * 100.0, 2),
                "shares": round(shares, 4),
                "total_invested": round(sym_inv, 2),
                "final_price": round(last_close, 2),
                "final_val": round(val, 2),
                "profit": round(profit, 2),
                "lump_multiple": round(last_close / first_open, 2) if first_open > 0 else 1.0,
                "sip_multiple": round(val / sym_inv, 2) if sym_inv > 0 else 1.0,
                "peak_multiple": round(peak_close / first_open, 2) if first_open > 0 else 1.0,
                "xirr_pct": round(xirr, 2) if xirr is not None else 0.0,
                "status": "ok",
            }
        )

    all_flows.append((end_date, total_val))
    port_xirr = calculate_xirr(all_flows) if total_inv > 0 else None
    return {
        "summary": {
            "candidate_count": len(symbols),
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "window_months": cal_months,
            "initial_capital": round(init_cap, 2),
            "monthly_sip": round(port_sip, 2),
            "portfolio_monthly_sip": round(port_sip, 2),
            "monthly_sip_per_stock": round(port_sip / n_syms, 2) if n_syms else 0.0,
            "sip_amount": round(port_sip, 2),
            "sip_mode": sip_mode,
            "total_sip_invested": round(total_sip_inv, 2),
            "total_invested": round(total_inv, 2),
            "total_value": round(total_val, 2),
            "total_profit": round(total_val - total_inv, 2),
            "portfolio_multiple": round(total_val / total_inv, 2) if total_inv > 0 else 1.0,
            "portfolio_xirr": round(port_xirr, 2) if port_xirr is not None else None,
            "unpriced_symbols": unpriced,
            "skipped_symbols": [],
            "delisted_symbols": [],
        },
        "stocks": stocks,
    }


class ChainedScreenerSipExample(TantraExample):
    """Chained In-Sample Screener and Out-of-Sample Forward SIP Backtest.

    Inherits from TantraExample to provide standardized CLI configuration:
    - `--capital` / `--initial-capital`: Initial capital deployed on asof date
    - `--universe`, `--exchange`, `--timeframe`
    - `--start` / `--asof`: In-sample screening evaluation date
    - `--end` / `--end-date`: Out-of-sample forward backtest terminal date
    - `--data-dir`, `--out-dir`, `--format`
    """

    universe_name: str = "nifty50"
    exchange: str = "NSE"
    timeframe: str = "1D"
    start_date: dt.date = dt.date(2023, 1, 1)
    end_date: dt.date = dt.date(2026, 12, 31)
    initial_capital: float | None = None
    warmup_days: int = 0
    date_range_args: bool = True

    # Custom attributes defined as class attributes so TantraExample.parse_args sets them
    strategy: str = "multibagger"
    graham_mode: str = "defensive"
    asof_str: str | None = None
    end_date_str: str | None = None
    train_years: int = 3
    sip_amount: float | None = None
    sip_mode: str = "portfolio"
    allocation: str = "52w-ratio"
    top: int = 5
    max_stale_days: int = 10
    allow_missing: bool = False
    fiscal_lag_days: int = 90
    screen_only: bool = False
    symbols: str | None = None
    out: Path | None = None

    def add_custom_args(self, parser: argparse.ArgumentParser) -> None:
        """Add screener and SIP specific options alongside TantraExample base args."""
        add_chain_args(
            parser,
            strategy=self.strategy,
            graham_mode=self.graham_mode,
            train_years=self.train_years,
            sip_mode=self.sip_mode,
            allocation=self.allocation,
            top=self.top,
        )

    def run(self) -> Any:
        """Execute Stage 1 screening and Stage 2 forward backtesting."""
        # 1. Resolve catalog path (with Lakehouse v3 fallback when catalog/1D/NSE is absent)
        data_root = Path(self.data_dir) if self.data_dir is not None else find_data_root(REPO_ROOT)
        catalog_dir = _resolve_catalog_dir(self.data_dir, self.timeframe, self.exchange)
        latest_data_date = (
            get_latest_market_date(catalog_dir)
            if catalog_dir is not None
            else _latest_market_date_v3(data_root, self.exchange)
        )

        # 2. Resolve in-sample date (asof) and terminal backtest date
        try:
            asof_eval_date, end_eval_date = resolve_eval_window(
                self.asof_str,
                self.start_date,
                self.end_date_str,
                self.end_date,
                latest_data_date,
                notify=lambda msg: err_console.print(f"[dim]{msg}[/dim]"),
            )
        except ValueError as exc:
            err_console.print(f"[red]Error:[/red] {exc}")
            return 1

        init_capital_val = float(self.initial_capital) if self.initial_capital is not None else None

        # 3. Resolve target symbols: explicit --symbols > stdin pipe > screener
        candidates: list[dict[str, Any]] = []
        target_symbols: list[str] = []
        screened = False

        if self.symbols is not None and self.symbols.strip() not in ("", "-"):
            # Explicit comma-separated list
            target_symbols = [s.strip().upper() for s in self.symbols.split(",") if s.strip()]
            err_console.print(
                f"[dim]Backtesting {len(target_symbols)} explicitly-provided symbols "
                f"({asof_eval_date} to {end_eval_date}).[/dim]"
            )
        else:
            stdin_requested = self.symbols is not None and self.symbols.strip() == "-"
            # Auto-detect a piped stream only when stdin is not an interactive terminal.
            target_symbols = self._read_symbols_from_stdin()
            if not target_symbols:
                if stdin_requested:
                    err_console.print(
                        "[red]Error:[/red] --symbols - requested but no symbols arrived on stdin."
                    )
                    return 1
            else:
                err_console.print(
                    f"[dim]Ingested {len(target_symbols)} symbols from stdin "
                    f"({asof_eval_date} to {end_eval_date}).[/dim]"
                )

        if not target_symbols and not screened:
            if catalog_dir is not None:
                candidates = run_screener(
                    self.strategy,
                    catalog_dir,
                    asof_eval_date,
                    self.train_years,
                    self.top,
                    self.graham_mode,
                    max_stale_days=self.max_stale_days,
                    allow_missing=self.allow_missing,
                    fiscal_lag_days=self.fiscal_lag_days,
                )
            else:
                candidates = _screen_v3(
                    data_root,
                    self.universe_name,
                    asof_eval_date,
                    self.train_years,
                    self.top,
                    self.exchange,
                )
            target_symbols = [c["symbol"] for c in candidates]
            screened = True
            err_console.print(
                f"[dim]Screened {len(target_symbols)} candidates as of {asof_eval_date}.[/dim]"
            )

        # Slice piped/explicit symbol lists to --top (screening already applied it)
        if not screened and self.top and self.top > 0:
            target_symbols = target_symbols[: self.top]

        if not screened:
            candidates = [symbol_stub(s, asof_eval_date) for s in target_symbols]

        # Handle plain symbols output
        if self.output_format == OutputFormat.PLAIN:
            print(" ".join(target_symbols))
            return 0

        if not target_symbols:
            err_console.print(
                f"[yellow]No candidates for '{self.strategy}' as of {asof_eval_date}.[/yellow]"
            )
            return 0

        # Display Stage 1 screener results only when we actually screened (if not JSON)
        if screened and self.output_format != OutputFormat.JSON:
            render_screener_table(
                candidates,
                asof_eval_date,
                self.strategy,
                self.train_years,
                self.graham_mode,
                console,
            )

        # Check if out-of-sample forward backtest can be performed
        has_forward_window = asof_eval_date < end_eval_date

        # If --screen-only requested or no future forward window exists
        if self.screen_only or not has_forward_window:
            if self.output_format == OutputFormat.JSON:
                print(json.dumps({"stage": "screening", "candidates": candidates}, indent=2))
                return 0

            if not self.screen_only and not has_forward_window:
                render_horizon_notice(
                    len(candidates),
                    asof_eval_date,
                    latest_data_date,
                    self.strategy,
                    self.top,
                    console,
                )
            return 0

        # Compute portfolio allocation weights
        weights = allocation_weights(self.allocation, candidates)

        # 4. Stage 2: Out-of-Sample Forward Backtest (initial capital on asof + monthly SIP)
        if catalog_dir is not None:
            portfolio_results = simulate_portfolio_sip(
                catalog_dir=catalog_dir,
                symbols=target_symbols,
                start_date=asof_eval_date,
                end_date=end_eval_date,
                initial_capital=init_capital_val,
                monthly_sip=self.sip_amount,
                sip_mode=self.sip_mode,
                weights=weights,
            )
        else:
            portfolio_results = _simulate_portfolio_sip_v3(
                data_root,
                target_symbols,
                asof_eval_date,
                end_eval_date,
                initial_capital=init_capital_val,
                monthly_sip=self.sip_amount,
                sip_mode=self.sip_mode,
                weights=weights,
                exchange=self.exchange,
            )

        combined_output = {
            "asof_date": asof_eval_date.isoformat(),
            "train_years": self.train_years,
            "end_date": end_eval_date.isoformat(),
            "strategy": self.strategy,
            "graham_mode": self.graham_mode
            if self.strategy in ("graham", "intelligent_investor")
            else None,
            "allocation": self.allocation,
            "initial_capital": init_capital_val,
            "sip_amount": self.sip_amount,
            "sip_mode": self.sip_mode,
            "screening_candidates": candidates,
            "portfolio_backtest": portfolio_results,
        }

        if self.out:
            write_json_report(self.out, combined_output)
            console.print(f"[green]Saved full report to {self.out}[/green]")

        if self.output_format == OutputFormat.JSON:
            print(json.dumps(combined_output, indent=2))
            return 0

        render_backtest_table(
            portfolio_results, asof_eval_date, end_eval_date, self.allocation, console
        )
        return 0

    @classmethod
    def _read_symbols_from_stdin(cls) -> list[str]:
        """Read a symbol stream from stdin; never blocks on a TTY."""
        try:
            return read_symbols()
        except Exception:
            # pytest and other harnesses raise instead of blocking; treat as "no pipe".
            return []

    _parse_symbols_stream = staticmethod(parse_symbols)


def main(argv: list[str] | None = None) -> Any:
    return ChainedScreenerSipExample().main(argv)


if __name__ == "__main__":
    sys.exit(main())
