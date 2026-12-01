"""Cash-flow delivery in ``run_portfolio_backtest`` (tantra-ffi gap 0013)."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from tantra.bar import Bar
from tantra.base import Strategy
from tantra.funding import CashFlow
from tantra.instrument import InstrumentId
from tantra.money import Currency, Money

from tantra_examples.backtest import run_portfolio_backtest
from tantra_examples.synthetic import bar, weekdays

INR = Currency.INR
DAYS = weekdays(dt.date(2026, 6, 1), 10)
SYMS = ("AAA", "BBB", "CCC")


def zero_cost(side: Any, qty: Any, px: Any) -> Money:
    return Money.zero(INR)


def series() -> list[Bar]:
    out = []
    for i, d in enumerate(DAYS):
        for j, s in enumerate(SYMS):
            o = 100.0 + 10 * j + i
            out.append(bar(s, d, o, close=o + 0.5))
    return out


class DepositBuyer(Strategy):
    """Records each cash flow and buys one AAA share with it."""

    name = "deposit_buyer"

    def __init__(self) -> None:
        self.flows: list[tuple[CashFlow, int]] = []
        self.bars_seen_at_flow: list[int] = []
        self._bars = 0

    def on_bar(self, bar: Bar, ctx: Any = None) -> None:
        self._bars += 1

    def on_cashflow(self, flow: CashFlow) -> None:
        self.flows.append((flow, self._bars))
        self.bars_seen_at_flow.append(self._bars)
        self.buy(InstrumentId("AAA", "NSE"), 1)


def flow(day: dt.date, rupees: int, n: int) -> CashFlow:
    return CashFlow(date=day, amount=Money.from_major(rupees, INR), installment=n)


def run(strategy: Strategy, capital_minor: int = 0, **kw: Any) -> Any:
    params: dict[str, Any] = {
        "test_start": DAYS[0],
        "test_end": DAYS[-1],
        "capital_minor": capital_minor,
        "settlement_days": 0,
        "costs": zero_cost,
    }
    params.update(kw)
    return run_portfolio_backtest(strategy, series(), **params)


def test_flows_delivered_once_each_in_order_before_that_sessions_bars() -> None:
    strat = DepositBuyer()
    flows = [flow(DAYS[4], 500, 2), flow(DAYS[2], 500, 1), flow(DAYS[6], 500, 3)]
    run(strat, cashflows=flows)
    assert [f.installment for f, _ in strat.flows] == [1, 2, 3]
    # bars are fed per session (3 instruments each), flow arrives before that session's bars
    assert strat.bars_seen_at_flow == [2 * 3, 4 * 3, 6 * 3]


def test_ending_cash_and_positions_reflect_deposits() -> None:
    result = run(DepositBuyer(), cashflows=[flow(DAYS[1], 500, 1), flow(DAYS[3], 500, 2)])
    assert result.final_positions["AAA"] == 2
    spent = sum(f.notional_minor for f in result.fills)
    assert result.curve[-1]["cash_minor"] == 2 * 50_000 - spent


def test_zero_capital_with_flows_works() -> None:
    result = run(DepositBuyer(), capital_minor=0, cashflows=[flow(DAYS[2], 1_000, 1)])
    assert len(result.fills) == 1
    assert result.final_positions["AAA"] == 1


@pytest.mark.parametrize("bad", [DAYS[0] - dt.timedelta(days=1), DAYS[-1] + dt.timedelta(days=1)])
def test_out_of_window_flow_raises(bad: dt.date) -> None:
    with pytest.raises(ValueError, match="outside"):
        run(DepositBuyer(), cashflows=[flow(bad, 100, 1)])


def test_run_without_cashflows_is_unchanged() -> None:
    a = run(DepositBuyer(), capital_minor=1_000_000)
    b = run(DepositBuyer(), capital_minor=1_000_000, cashflows=())
    assert a.curve == b.curve
    assert a.fills == b.fills


def test_flow_after_last_session_raises() -> None:
    # A flow inside the window but after the last session open could never be credited.
    end = DAYS[-1] + dt.timedelta(days=1)
    with pytest.raises(ValueError, match="after the last session"):
        run(DepositBuyer(), test_end=end, cashflows=[flow(end, 1000, 1)])
