"""Alpha-30 flexible rule-based rebalancing backtest (single-config CLI & Python API).

Designed so a wrapping script can loop over parameter combinations by calling
``run_single_backtest(...)`` (and ``export_summaries_to_xlsx(...)``) or invoking
the CLI with scalar parameters:

    python examples/universes/11_alpha30_flexible_rebalance.py \\
        --initial-corpus 1000000 --sip-amount 100000 --sip-period 1m \\
        --sell-overweight-pct 12.5 --buy-underweight-pct 3.5 --window 4y
"""

from __future__ import annotations

import argparse
import datetime as dt
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from tantra.display import Column, render
from tantra.markets.india.universes import DEFAULT_ALPHA30_VARIANT, alpha30_instruments
from tantra.store import find_data_root

from tantra_examples.bars import load_daily_closes
from tantra_examples.base import REPO_ROOT
from tantra_examples.ewr.flexible_rebalance import (
    FlexibleBacktestSummary,
    simulate_flexible_alpha30,
)
from tantra_examples.ewr.xlsx_writer import SheetSpec, write_xlsx
from tantra_examples.output import format_inr

SellMode = Literal["to_target", "to_band", "to_half_excess"]


def _summary_row(s: FlexibleBacktestSummary) -> list[Any]:
    return [
        s.label,
        s.start.isoformat(),
        s.end.isoformat(),
        s.n_stocks,
        s.n_held,
        ", ".join(s.never_held) if s.never_held else "None",
        s.initial_corpus,
        s.sip_amount,
        s.sip_period,
        "Till End" if s.no_of_sip is None else s.no_of_sip,
        s.sips_executed,
        s.sell_overweight_pct,
        s.buy_underweight_pct,
        s.sell_target_mode,
        s.min_holding_days_for_sell,
        "Yes" if s.keep_cash_handy else "No",
        s.total_invested,
        round(s.final_value, 2),
        round(s.final_cash, 2),
        s.final_cash_pct,
        s.avg_cash_pct,
        round(s.net_profit, 2),
        s.xirr_pct,
        s.cagr_pct,
        s.max_drawdown_pct,
        s.sharpe,
        s.calmar,
        s.total_fees,
        s.turnover,
        s.n_rebalances,
        s.n_sells,
        s.n_buys,
        s.realized_stcg,
        s.realized_ltcg,
        s.est_stcg_tax,
        s.est_ltcg_tax,
        s.post_tax_profit,
    ]


_SWEEP_HEADERS = [
    "Scenario",
    "Start",
    "End",
    "Stocks",
    "Held at End",
    "Never Held",
    "Initial Corpus (INR)",
    "SIP Amount (INR)",
    "SIP Period",
    "No. of SIPs",
    "SIPs Executed",
    "Sell Overweight %",
    "Buy Underweight %",
    "Sell Target Mode",
    "Min Hold Days (STCG Guard)",
    "Keep Cash Handy",
    "Total Invested (INR)",
    "Final Value (INR)",
    "Final Cash (INR)",
    "Final Cash %",
    "Avg Cash %",
    "Pre-Tax Profit (INR)",
    "XIRR %",
    "CAGR %",
    "Max Drawdown %",
    "Sharpe",
    "Calmar",
    "Total Fees (INR)",
    "Turnover",
    "Rebalances",
    "Sell Orders",
    "Buy Orders",
    "Realized STCG (INR)",
    "Realized LTCG (INR)",
    "Est. STCG Tax 20% (INR)",
    "Est. LTCG Tax 12.5% (INR)",
    "Post-Tax Profit (INR)",
]


def parse_window(raw: str, latest: dt.date) -> tuple[str, dt.date, dt.date]:
    """Parse ``'4y'``, ``'6m'``, or ``'YYYY-MM-DD:YYYY-MM-DD'`` into ``(label, start, end)``."""
    item = raw.strip().lower()
    if ":" in item:
        s_str, e_str = item.split(":", 1)
        s_dt = dt.date.fromisoformat(s_str)
        e_dt = dt.date.fromisoformat(e_str)
        return f"{s_dt.year}-{e_dt.year}", s_dt, e_dt
    if item.endswith("y"):
        yrs = int(item[:-1])
        return f"{yrs}Y", dt.date(latest.year - yrs, latest.month, latest.day), latest
    if item.endswith("m"):
        months = int(item[:-1])
        total_m = latest.year * 12 + (latest.month - 1) - months
        y, m = divmod(total_m, 12)
        return f"{months}M", dt.date(y, m + 1, min(latest.day, 28)), latest
    raise ValueError(f"Unsupported window spec: {raw!r} (use e.g. '4y', '6m', or START:END)")


def run_single_backtest(
    *,
    initial_corpus: Decimal = Decimal("1000000"),
    sip_amount: Decimal = Decimal("100000"),
    sip_period: str = "1m",
    no_of_sip: int | None = None,
    sell_overweight_pct: Decimal = Decimal("12.5"),
    buy_underweight_pct: Decimal = Decimal("3.5"),
    min_holding_days_for_sell: int = 0,
    sell_target_mode: SellMode = "to_target",
    window: str = "4y",
    target_weight_pct: Decimal | None = None,
    keep_cash_handy: bool = True,
    capture_sample_decisions: bool = False,
    label: str | None = None,
) -> FlexibleBacktestSummary:
    """Run one Alpha-30 flexible-rule backtest with scalar parameters."""
    root = find_data_root(REPO_ROOT)
    universe = alpha30_instruments(DEFAULT_ALPHA30_VARIANT, "NSE")
    symbols = [iid.symbol for iid in universe]
    closes_by_date = load_daily_closes(root, symbols, exchange="NSE")
    if not closes_by_date:
        raise SystemExit(f"No bars found in {root}")

    latest = max(closes_by_date)
    w_label, w_start, w_end = parse_window(window, latest)
    cap_lbl = "Till End" if no_of_sip is None else f"{no_of_sip} SIPs"
    guard_lbl = (
        f" STCG-Guard({min_holding_days_for_sell}d)" if min_holding_days_for_sell > 0 else ""
    )
    run_label = label or (
        f"Flexible{guard_lbl} Sell+{sell_overweight_pct}% Buy-{buy_underweight_pct}% "
        f"[{sell_target_mode}] ({w_label}, {sip_period}, {cap_lbl})"
    )

    return simulate_flexible_alpha30(
        closes_by_date,
        symbols,
        label=run_label,
        start=w_start,
        end=w_end,
        initial_corpus=initial_corpus,
        sip_amount=sip_amount,
        sip_period=sip_period,
        no_of_sip=no_of_sip,
        sell_overweight_pct=sell_overweight_pct,
        buy_underweight_pct=buy_underweight_pct,
        target_weight_pct=target_weight_pct,
        sell_target_mode=sell_target_mode,
        min_holding_days_for_sell=min_holding_days_for_sell,
        keep_cash_handy=keep_cash_handy,
        capture_sample_decisions=capture_sample_decisions,
    )


def export_summaries_to_xlsx(
    summaries: Sequence[FlexibleBacktestSummary],
    out_path: Path | None = None,
) -> Path:
    """Write a sequence of ``FlexibleBacktestSummary`` results to an ``.xlsx`` workbook."""
    if not summaries:
        raise ValueError("summaries must be non-empty")

    rows = [_summary_row(s) for s in summaries]
    sample_src = next((s for s in summaries if s.sample_decisions), None)
    sheets = [SheetSpec("Backtest Results", _SWEEP_HEADERS, rows)]

    if sample_src is not None:
        decision_headers = [
            "Date",
            "Symbol",
            "Side",
            "Qty",
            "Price (INR)",
            "Current Value (INR)",
            "Target Value (INR)",
            "Deviation %",
            "Flexible Rule Reason",
        ]
        decision_rows = [
            [
                d["date"],
                d["symbol"],
                d["side"].upper(),
                d["qty"],
                d["price"],
                round(d["value"], 2),
                round(d["target"], 2),
                round(d["deviation_pct"], 2),
                d["reason"],
            ]
            for d in sample_src.sample_decisions
        ]
        sheets.append(SheetSpec("Sample Rule Decisions", decision_headers, decision_rows))

    target_path = out_path or (
        REPO_ROOT / "tantra-examples" / "output" / "alpha30_flexible_rebalance_backtests.xlsx"
    )
    return write_xlsx(target_path, sheets)


def render_summaries_table(
    summaries: Sequence[FlexibleBacktestSummary],
    *,
    title: str = "Alpha-30 Flexible Rebalance Backtest",
    width: int | None = 160,
) -> None:
    """Render one or more ``FlexibleBacktestSummary`` rows using ``tantra.display.render``."""
    if len(summaries) == 1:
        s = summaries[0]
        kv_rows = [
            {"metric": "Scenario", "value": s.label},
            {"metric": "Window", "value": f"{s.start} -> {s.end} ({s.n_held}/{s.n_stocks} held)"},
            {
                "metric": "Never Held",
                "value": ", ".join(s.never_held) if s.never_held else "None (all 30 held)",
            },
            {
                "metric": "SIPs Executed",
                "value": "Till End" if s.no_of_sip is None else f"{s.sips_executed}/{s.no_of_sip}",
            },
            {"metric": "Total Invested", "value": format_inr(s.total_invested, decimals=0)},
            {"metric": "Final Value", "value": format_inr(s.final_value, decimals=0)},
            {
                "metric": "Cash Kept Handy",
                "value": f"{format_inr(s.final_cash, decimals=0)} ({s.final_cash_pct:.2f}%)",
            },
            {
                "metric": "Pre-Tax Net PnL",
                "value": format_inr(s.net_profit, decimals=0, signed=True),
            },
            {"metric": "XIRR", "value": f"{s.xirr_pct:+.2f}%"},
            {"metric": "CAGR", "value": f"{s.cagr_pct:+.2f}%"},
            {"metric": "Max Drawdown", "value": f"{s.max_drawdown_pct:.2f}%"},
            {"metric": "Sharpe / Calmar", "value": f"{s.sharpe:.2f} / {s.calmar:.2f}"},
            {"metric": "Trades (Sells / Buys)", "value": f"{s.n_sells} / {s.n_buys}"},
            {"metric": "Total Fees", "value": format_inr(s.total_fees, decimals=0)},
            {"metric": "Realized STCG (<365d)", "value": format_inr(s.realized_stcg, decimals=0)},
            {"metric": "Realized LTCG (>=365d)", "value": format_inr(s.realized_ltcg, decimals=0)},
            {
                "metric": "Est. Tax (STCG 20% + LTCG 12.5%)",
                "value": format_inr(s.est_stcg_tax + s.est_ltcg_tax, decimals=0),
            },
            {
                "metric": "Post-Tax Net PnL",
                "value": format_inr(s.post_tax_profit, decimals=0, signed=True),
            },
        ]
        render(
            kv_rows,
            [
                Column("metric", "Metric", style="bold cyan"),
                Column("value", "Value", align="right", style="bold green"),
            ],
            title=title,
            width=width,
        )
        return

    rows = [
        {
            "scenario": s.label,
            "sips": "Till End" if s.no_of_sip is None else f"{s.sips_executed}/{s.no_of_sip}",
            "invested": format_inr(s.total_invested, decimals=0),
            "final": format_inr(s.final_value, decimals=0),
            "pnl": format_inr(s.net_profit, decimals=0, signed=True),
            "xirr": f"{s.xirr_pct:+.2f}%",
            "mdd": f"{s.max_drawdown_pct:.2f}%",
            "sells": s.n_sells,
            "stcg": format_inr(s.realized_stcg, decimals=0),
            "post_tax": format_inr(s.post_tax_profit, decimals=0, signed=True),
        }
        for s in summaries
    ]
    render(
        rows,
        [
            Column("scenario", "Scenario", style="bold cyan"),
            Column("sips", "SIPs", align="right", style="cyan"),
            Column("invested", "Invested", align="right", style="white"),
            Column("final", "Final Val", align="right", style="bold green"),
            Column("pnl", "Pre-Tax PnL", align="right", style="green"),
            Column("xirr", "XIRR", align="right", style="bold yellow"),
            Column("mdd", "Max DD", align="right", style="red"),
            Column("sells", "Sells", align="right", style="magenta"),
            Column("stcg", "STCG", align="right", style="red"),
            Column("post_tax", "Post-Tax PnL", align="right", style="bold green"),
        ],
        title=title,
        width=width,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Single-configuration Alpha-30 flexible rule-based rebalance backtest"
    )
    parser.add_argument(
        "--initial-corpus", default="1000000", help="Day-0 corpus in INR (default: 1000000)"
    )
    parser.add_argument(
        "--sip-amount", default="100000", help="Fixed SIP amount in INR (default: 100000)"
    )
    parser.add_argument(
        "--sip-period", default="1m", help="SIP/rebalance cadence: 1w, 2w, 1m, 2m, 3m (default: 1m)"
    )
    parser.add_argument(
        "--no-of-sip",
        type=int,
        default=None,
        help="Max SIP installments (omit for SIPs till end of backtest cycle)",
    )
    parser.add_argument(
        "--sell-overweight-pct",
        default="12.5",
        help="Sell threshold %% over target allocation (default: 12.5)",
    )
    parser.add_argument(
        "--buy-underweight-pct",
        default="3.5",
        help="Buy threshold %% under target allocation (default: 3.5)",
    )
    parser.add_argument(
        "--min-hold-days",
        type=int,
        default=0,
        help="Minimum holding days before selling (e.g. 365 for STCG guard; default: 0)",
    )
    parser.add_argument(
        "--sell-mode",
        choices=("to_target", "to_band", "to_half_excess"),
        default="to_target",
        help="How far to trim overweight stocks (default: to_target)",
    )
    parser.add_argument(
        "--window", default="4y", help="Lookback window: e.g. 4y, 2y, or START:END (default: 4y)"
    )
    parser.add_argument(
        "--target-weight-pct",
        default=None,
        help="Optional explicit per-stock target weight %% (e.g. 3.33 or 3.5; default: 100/N)",
    )
    parser.add_argument(
        "--no-keep-cash-handy",
        dest="keep_cash_handy",
        action="store_false",
        help="Sweep residual cash into non-underweight stocks instead of keeping it handy",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output .xlsx path",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    sell_mode: SellMode = args.sell_mode
    result = run_single_backtest(
        initial_corpus=Decimal(str(args.initial_corpus)),
        sip_amount=Decimal(str(args.sip_amount)),
        sip_period=str(args.sip_period),
        no_of_sip=args.no_of_sip,
        sell_overweight_pct=Decimal(str(args.sell_overweight_pct)),
        buy_underweight_pct=Decimal(str(args.buy_underweight_pct)),
        min_holding_days_for_sell=int(args.min_hold_days),
        sell_target_mode=sell_mode,
        window=str(args.window),
        target_weight_pct=Decimal(str(args.target_weight_pct)) if args.target_weight_pct else None,
        keep_cash_handy=bool(args.keep_cash_handy),
        capture_sample_decisions=True,
    )
    print(
        f"[Model] corpus={format_inr(result.initial_corpus, decimals=0)}, "
        f"sip={format_inr(result.sip_amount, decimals=0)}/{result.sip_period}, "
        f"no_of_sip={'Till End' if result.no_of_sip is None else result.no_of_sip}, "
        f"sell>=+{result.sell_overweight_pct}%, buy<=-{result.buy_underweight_pct}%, "
        f"mode={result.sell_target_mode}, hold>={result.min_holding_days_for_sell}d, "
        f"keep_cash_handy={result.keep_cash_handy}"
    )
    render_summaries_table(
        [result],
        title=f"Alpha-30 Flexible Rebalance ({result.start} -> {result.end})",
    )
    if args.out is not None:
        path = export_summaries_to_xlsx([result], args.out)
        print(f"Excel report written to: {path}")


if __name__ == "__main__":
    main()
