"""Example 10: Alpha-30 equal-weight dynamic lot-sized SIP backtest (whole shares).

Solves the non-fractional SIP sizing problem for an equal-weight 30-stock basket:

1. **Dynamic SIP sizing** - on each SIP session (``1w``, ``2w``, ``3w``, ``1m``,
   ``2m``, ``3m``, or ``Nd``), sum current prices of basket members
   (``basket_unit_cost`` = cost of 1 share of each stock) and multiply by
   ``--lots`` (e.g. 2-6 lots) to set that period's SIP installment. When
   ``--initial-corpus > 0`` without ``--lots``, SIPs are not assumed (``lots=0``
   runs Day-0 lump-sum allocation + cashless periodic rebalances).
2. **Whole-share allocation** - divide pool equity by the active basket count
   (30 in Alpha-30) and floor-divide by each stock's price. Stocks whose price
   exceeds the per-stock target are skipped (0 shares); residual cash stays in
   the pool or sweeps into underweight affordable stocks (or pass
   ``--ignore-unaffordable`` to drop them from the basket permanently).
3. **Horizon & SIP cap** - invest across ``--duration`` (default ``2y``) and/or up
   to ``--no-of-sip`` installments (e.g. ``10``), continuing cashless equal-weight
   rebalances for the rest of the window once the SIP cap is reached.

Run::

    python examples/universes/10_alpha30_lot_sip_backtest.py --lots 5 --sip-period 1m --duration 2y
    python examples/universes/10_alpha30_lot_sip_backtest.py --lots 5 --sip-period 2m --no-of-sip 10
    python examples/universes/10_alpha30_lot_sip_backtest.py \\
        --start 2025-01-10 --initial-corpus 1000000
    python examples/universes/10_alpha30_lot_sip_backtest.py \\
        --lots 5 --duration 2y --ignore-unaffordable
    python examples/universes/10_alpha30_lot_sip_backtest.py \\
        --duration 2y --sweep-lots 2,3,4,5,6 --sweep-periods 1w,2w,1m,3m

Pitfalls::

    - Survivorship bias: ``resolve_universe("nifty200_alpha_30")`` returns today's
      30 constituents, so backtesting earlier windows trades names selected for
      later momentum; youngest listings (e.g. GVT&D from 2024-11-05) only enter
      once priced.
    - Same-close observation and fill: each SIP session computes dynamic basket
      prices and fills at that session's close; this flatters next-open execution
      slightly relative to 07's T+1 open fills.
    - High-price outliers: expensive single shares (e.g. POWERINDIA) may exceed
      ``equity / 30`` in early 2-6 lot tranches and remain unbought (0 shares)
      until accumulated corpus lifts ``equity / 30 >= price`` (unless
      ``--ignore-unaffordable`` drops them permanently on the first tranche).
    - Dynamic SIP cashflows: because each installment scales with current basket
      prices, compare runs via money-weighted **XIRR %** alongside CAGR and
      max drawdown.
"""

from __future__ import annotations

import argparse
import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

from tantra.display import Column, render
from tantra.instrument import InstrumentId
from tantra.markets.india.universes import (
    ALPHA30_VARIANTS,
    DEFAULT_ALPHA30_VARIANT,
    alpha30_instruments,
)
from tantra.store import find_data_root
from tantra_strategies.sdk.sizing import equal_weight_lot_sip_plan

from tantra_examples.artifact import write_run_json
from tantra_examples.bars import load_daily_closes
from tantra_examples.base import REPO_ROOT, TantraExample
from tantra_examples.ewr import (
    SimResult,
    add_period,
    parse_duration_to_days,
    print_lot_plan,
    print_summary,
    simulate_lot_sip,
    subtract_period,
)
from tantra_examples.output import OutputFormat, format_inr, print_holdings, print_run_header

SCHEMA = "tantra-examples/10-alpha30-lot-sip/v1"

__all__ = [
    "Alpha30LotSipExample",
    "main",
    "resolve_horizon_window",
]


def _date(text: str) -> dt.date:
    return dt.date.fromisoformat(text)


def resolve_horizon_window(
    available_dates: list[dt.date],
    *,
    start: dt.date | None,
    end: dt.date | None,
    duration: str | None,
) -> tuple[dt.date, dt.date]:
    """Resolve ``(start_date, end_date)`` from explicit dates and/or ``duration`` (e.g. ``2y``)."""
    if not available_dates:
        raise ValueError("No trading sessions available")
    latest = max(available_dates)
    earliest = min(available_dates)

    if start is not None and end is not None:
        resolved_start, resolved_end = start, end
    elif start is not None:
        resolved_start = start
        resolved_end = min(latest, add_period(start, duration)) if duration else latest
    else:
        resolved_end = end if end is not None else latest
        resolved_start = subtract_period(resolved_end, duration) if duration else earliest

    if resolved_start > resolved_end:
        raise ValueError(f"start date {resolved_start} is after end date {resolved_end}")
    return resolved_start, resolved_end


def _run_artifact(
    *,
    example: Alpha30LotSipExample,
    universe: list[InstrumentId],
    result: SimResult,
    start: dt.date,
    end: dt.date,
    n_sessions: int,
    effective_lots: int,
) -> dict[str, Any]:
    config = {
        "strategy": "equal_weight_lot_sip",
        "universe_name": example.universe_name,
        "alpha30_list": example.alpha30_list,
        "exchange": example.exchange,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "lots": effective_lots,
        "sip_period": example.sip_period,
        "duration": example.duration,
        "no_of_sip": example.no_of_sip,
        "initial_corpus": example.initial_corpus,
        "sweep_residual": example.sweep,
        "apply_costs": example.apply_costs,
        "ignore_unaffordable": example.ignore_unaffordable,
    }
    coverage = {
        "n_members": len(universe),
        "n_missing": len(result.missing_data),
        "missing": list(result.missing_data),
        "never_held": list(result.never_held),
        "n_sessions": n_sessions,
    }
    body = {
        "metrics": result.metrics,
        "final_holdings": result.final_holdings,
        "rebalances": result.rebalances,
        "rebalance_changes": result.rebalance_changes,
        "equity_curve": result.equity_curve,
    }
    return write_run_json(
        schema=SCHEMA,
        config=config,
        universe=universe,
        coverage=coverage,
        run_result=body,
        bars=[],
        out_dir=example.ensure_out_dir(),
    )


class Alpha30LotSipExample(TantraExample):
    """Alpha-30 equal-weight dynamic lot-sized SIP backtest."""

    universe_name: str = "nifty200_alpha_30"
    date_range_args: bool = False
    initial_capital: float | None = 0.0
    out_dir: Path = Path("output") / "10_alpha30_lot_sip"

    start: dt.date | None = None
    end: dt.date | None = None
    alpha30_list: str = DEFAULT_ALPHA30_VARIANT
    lots: int | None = None
    sip_period: str = "1m"
    duration: str | None = "2y"
    no_of_sip: int | None = None
    initial_corpus: float | None = None
    sweep_lots: str | None = None
    sweep_periods: str | None = None
    sweep: bool = True
    apply_costs: bool = True
    rebalance_after_sip: bool = True
    ignore_unaffordable: bool = False
    show_lot_plan: bool = False
    show_holdings: bool = False
    write_json: bool = False

    def load_universe(self) -> list[InstrumentId]:
        if self.universe_name == "nifty200_alpha_30":
            return alpha30_instruments(self.alpha30_list, self.exchange)
        return super().load_universe()

    def resolve_effective_lots(self, corpus: Decimal) -> int:
        """Return explicit ``--lots``, else ``0`` for corpus-only or ``5`` for SIP."""
        if self.lots is not None:
            return self.lots
        return 0 if corpus > 0 else 5

    def add_custom_args(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--start", type=_date, default=None, help="Start date (YYYY-MM-DD)")
        parser.add_argument("--end", type=_date, default=None, help="End date (YYYY-MM-DD)")
        parser.add_argument(
            "--alpha30-list",
            choices=ALPHA30_VARIANTS,
            default=self.alpha30_list,
            help="engine (default, matches 07/08) or seed snapshot",
        )
        parser.add_argument(
            "--lots",
            type=int,
            default=None,
            help="Lot multiplier per SIP (default: 0 when --initial-corpus > 0, else 5)",
        )
        parser.add_argument(
            "--sip-period",
            default=self.sip_period,
            help="Rebalance/SIP cadence: '1w', '2w', '3w', '1m', '2m', '3m', or 'Nd' (default: 1m)",
        )
        parser.add_argument(
            "--duration",
            "--sip-duration",
            dest="duration",
            default=self.duration,
            help="Investment horizon / SIP duration (e.g. '2y', '24m', '730d'; default: 2y)",
        )
        parser.add_argument(
            "--no-of-sip",
            "--sip-count",
            "--max-sips",
            dest="no_of_sip",
            type=int,
            default=self.no_of_sip,
            help="Maximum number of SIP installments (e.g. 10; 0 disables SIPs)",
        )
        parser.add_argument(
            "--initial-corpus",
            type=float,
            default=None,
            help="Day-0 lump sum in INR (overrides --initial-capital; disables default SIPs)",
        )
        parser.add_argument(
            "--sweep-lots",
            default=None,
            help="Comma-separated lot multipliers to compare (e.g. '2,3,4,5,6')",
        )
        parser.add_argument(
            "--sweep-periods",
            default=None,
            help="Comma-separated SIP periods to compare (e.g. '1w,2w,1m,3m')",
        )
        parser.add_argument(
            "--no-sweep",
            dest="sweep",
            action="store_false",
            help="Disable residual cash sweep into underweight affordable stocks",
        )
        parser.add_argument(
            "--no-costs",
            dest="apply_costs",
            action="store_false",
            help="Disable NSE equity-delivery statutory fees",
        )
        parser.add_argument(
            "--no-rebalance-after-sip",
            dest="rebalance_after_sip",
            action="store_false",
            help="Stop rebalancing once --no-of-sip or --duration cap is reached",
        )
        parser.add_argument(
            "--ignore-unaffordable",
            "--drop-unaffordable",
            dest="ignore_unaffordable",
            action="store_true",
            help="Drop stocks from the basket permanently if they do not fit in the first SIP",
        )
        parser.add_argument(
            "--show-lot-plan",
            action="store_true",
            help="Print the latest session's whole-share breakdown per stock",
        )
        parser.add_argument(
            "--show-holdings",
            action="store_true",
            help="Print the terminal holdings table via output.print_holdings",
        )
        parser.add_argument(
            "--write-json",
            action="store_true",
            help="Write structured run.json into --out-dir",
        )

    def run(self) -> SimResult | list[dict[str, Any]]:
        root = Path(self.data_dir) if self.data_dir is not None else find_data_root(REPO_ROOT)
        universe = self.load_universe()
        symbols = [iid.symbol for iid in universe]
        closes_by_date = load_daily_closes(
            root, symbols, exchange=self.exchange, start=self.start, end=self.end
        )
        if not closes_by_date:
            raise SystemExit(f"No bars found for {self.universe_name} in {root}")

        resolved_start, resolved_end = resolve_horizon_window(
            list(closes_by_date), start=self.start, end=self.end, duration=self.duration
        )
        window_closes = {
            d: p for d, p in closes_by_date.items() if resolved_start <= d <= resolved_end
        }
        if not window_closes:
            raise SystemExit(
                f"No sessions in [{resolved_start}, {resolved_end}] for {self.universe_name}"
            )

        corpus = Decimal(
            str(
                self.initial_corpus
                if self.initial_corpus is not None
                else (self.initial_capital if self.initial_capital is not None else 0)
            )
        )
        eff_lots = self.resolve_effective_lots(corpus)
        sip_duration_days = parse_duration_to_days(self.duration, start_date=resolved_start)
        output = self.output

        latest_date = max(window_closes)
        latest_prices = window_closes[latest_date]

        # Comparison sweep mode
        if self.sweep_lots or self.sweep_periods:
            lots_list = (
                [int(x.strip()) for x in self.sweep_lots.split(",") if x.strip()]
                if self.sweep_lots
                else [eff_lots]
            )
            periods_list = (
                [x.strip() for x in self.sweep_periods.split(",") if x.strip()]
                if self.sweep_periods
                else [self.sip_period]
            )
            if self.show_lot_plan:
                preview_lots = Decimal(max(eff_lots, 1))
                latest_plan = equal_weight_lot_sip_plan(
                    latest_prices, lots=preview_lots, basket_size=len(latest_prices)
                )
                print_lot_plan(latest_prices, latest_date, latest_plan, output)

            sweep_rows: list[dict[str, Any]] = []
            for period in periods_list:
                for lot_n in lots_list:
                    sim = simulate_lot_sip(
                        window_closes,
                        symbols,
                        start=resolved_start,
                        end=resolved_end,
                        lots=Decimal(lot_n),
                        sip_period=period,
                        no_of_sip=self.no_of_sip,
                        sip_duration_days=sip_duration_days,
                        initial_corpus=corpus,
                        sweep_residual=self.sweep,
                        apply_costs=self.apply_costs,
                        rebalance_after_sip=self.rebalance_after_sip,
                        ignore_unaffordable=self.ignore_unaffordable,
                    )
                    m = sim.metrics
                    xirr = m.get("xirr_pct")
                    sweep_rows.append(
                        {
                            "period": period,
                            "lots": lot_n,
                            "kept": len(sim.final_holdings),
                            "sips": sim.sips_executed,
                            "avg_sip": format_inr(sim.sip_amount, decimals=0),
                            "invested": format_inr(sim.total_invested, decimals=0),
                            "final": format_inr(m["final_value"], decimals=0),
                            "pnl": format_inr(m["net_profit"], decimals=0, signed=True),
                            "xirr": f"{xirr:+.2f}%" if xirr is not None else "n/a",
                            "cagr": f"{m['cagr_pct']:+.2f}%",
                            "mdd": f"{m['max_drawdown_pct']:.2f}%",
                            "sharpe": f"{m['sharpe']:.2f}",
                            "fees": format_inr(m["total_fees"], decimals=0),
                        }
                    )

            render(
                sweep_rows,
                [
                    Column("period", "Period"),
                    Column("lots", "Lots", align="right"),
                    Column("kept", "Held", align="right"),
                    Column("sips", "SIPs", align="right"),
                    Column("avg_sip", "Avg SIP", align="right"),
                    Column("invested", "Invested", align="right"),
                    Column("final", "Final Val", align="right"),
                    Column("pnl", "Net PnL", align="right"),
                    Column("xirr", "XIRR", align="right"),
                    Column("cagr", "CAGR", align="right"),
                    Column("mdd", "Max DD", align="right"),
                    Column("sharpe", "Sharpe", align="right"),
                    Column("fees", "Fees", align="right"),
                ],
                fmt=output.fmt,
                title=f"Alpha-30 Dynamic Lot SIP Sweep ({resolved_start} -> {resolved_end})",
                out=output.out,
                width=output.width,
            )
            return sweep_rows

        # Single-run mode: report in exact alignment with 07/08 Alpha-30 examples
        sim = simulate_lot_sip(
            window_closes,
            symbols,
            start=resolved_start,
            end=resolved_end,
            lots=Decimal(eff_lots),
            sip_period=self.sip_period,
            no_of_sip=self.no_of_sip,
            sip_duration_days=sip_duration_days,
            initial_corpus=corpus,
            sweep_residual=self.sweep,
            apply_costs=self.apply_costs,
            rebalance_after_sip=self.rebalance_after_sip,
            ignore_unaffordable=self.ignore_unaffordable,
        )
        if output.fmt in (OutputFormat.TABLE, OutputFormat.PLAIN):
            cap_str = f", max_sips={self.no_of_sip}" if self.no_of_sip is not None else ""
            dur_str = f", duration={self.duration}" if self.duration else ""
            corpus_str = f"corpus {format_inr(corpus, decimals=0)}, " if corpus > 0 else ""
            lot_str = f"{eff_lots} lots" if eff_lots > 0 else "no SIP (cashless EWR)"
            cost_str = "NSE delivery" if self.apply_costs else "zero fees"
            drop_str = ", ignore_unaffordable=True" if self.ignore_unaffordable else ""
            print(
                f"[Bars] {len(window_closes)} sessions, {resolved_start} -> {resolved_end} "
                f"({len(symbols) - len(sim.missing_data)}/{len(symbols)} symbols priced)"
            )
            print(
                f"[Model] {corpus_str}{lot_str}, period={self.sip_period}{dur_str}{cap_str}, "
                f"{cost_str}, sweep={self.sweep}{drop_str}"
            )
        else:
            print_run_header(
                {
                    "strategy": "equal_weight_lot_sip",
                    "universe": self.universe_name,
                    "start": resolved_start.isoformat(),
                    "end": resolved_end.isoformat(),
                    "initial_corpus": float(corpus),
                    "lots": eff_lots,
                    "sip_period": self.sip_period,
                    "duration": self.duration,
                    "max_sips": self.no_of_sip,
                    "ignore_unaffordable": self.ignore_unaffordable,
                },
                output,
            )

        print_summary(sim, output)
        if self.show_holdings:
            print_holdings(
                sim.final_holdings,
                output,
                prices={s: float(px) for s, px in latest_prices.items()},
            )
        if self.show_lot_plan:
            latest_plan = equal_weight_lot_sip_plan(
                latest_prices, lots=Decimal(max(eff_lots, 1)), basket_size=len(latest_prices)
            )
            print_lot_plan(latest_prices, latest_date, latest_plan, output)

        if self.write_json:
            artifact = _run_artifact(
                example=self,
                universe=universe,
                result=sim,
                start=resolved_start,
                end=resolved_end,
                n_sessions=len(window_closes),
                effective_lots=eff_lots,
            )
            print(f"run_hash {artifact['run_hash']}")
            print(f"[Out] {self.out_dir / 'run.json'}")
        return sim


def main(args: list[str] | None = None) -> Any:
    return Alpha30LotSipExample().main(args)


if __name__ == "__main__":
    main()
