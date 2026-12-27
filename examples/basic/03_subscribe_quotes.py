"""03_subscribe_quotes: stream live quotes and compare them with one-shot snapshots.

``subscribe`` registers a callback and hands back a ``Subscription`` handle: every push
arrives as a ``StreamEvent`` (here a top-of-book ``QuoteTick``), and that handle is what
you later pass to ``unsubscribe`` — releasing it in a ``finally`` is what stops a run from
leaking subscriptions. ``quote`` is the one-shot counterpart: a single top-of-book
snapshot. Asking for a capability the adapter does not declare raises ``CapabilityError``
before any I/O, so an unsupported request costs nothing. The default adapter is ``fake``:
deterministic and offline, so the example runs anywhere; it only moves its feed when
``advance_prices`` asks, while a real broker pushes on its own.

The result is JSON-serialisable and deterministic: ``adapter``, ``advances`` (rounds of
price moves), ``subscription`` (``id``, ``mode``, ``instruments``), ``ticks`` (one pushed
quote per instrument per round), ``snapshot`` (a one-shot ``quote`` of RELIANCE taken
where the stream stopped) and ``unsupported`` (capabilities refused as data, keyed by
capability, valued by the refusal message).

Run::

    python examples/basic/03_subscribe_quotes.py
    python examples/basic/03_subscribe_quotes.py --out quotes.json

Pitfalls::

    - Streaming is mostly absent here: only the fake moves when advance_prices asks. With a real
      adapter the script subscribes, advances nothing, unsubscribes at once and so reports no ticks.
      A real consumer must wait for pushes, handle the callback running on the transport's thread,
      and survive disconnects.
    - Subscription limits and reconnection: brokers cap instruments per connection and per account,
      and a dropped socket silently ends the stream. The code does not resubscribe or detect a gap,
      so a real feed needs heartbeats, backoff, and a re-subscribe that does not double-count.
    - Quote versus snapshot: a streamed QuoteTick and a one-shot quote are both top of book. The mid
      is not a price you can trade at, a wide or one-sided book moves it, and a snapshot taken after
      the unsubscribe can be older than the last tick.
    - Capability refusals are checked before any I/O and reported as data (depth here). Treat an
      unsupported mode the same way in a live loop, rather than falling back to polling that breaks
      a rate limit.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any

from tantra.adapters.capabilities import Capability
from tantra.adapters.errors import AdapterNotFound, CapabilityError
from tantra.adapters.models import StreamMode
from tantra.adapters.registry import default_registry
from tantra.adapters.testing import FakeAdapter
from tantra.display import SYMBOL, Column, render
from tantra.instrument import InstrumentId

from tantra_examples.cli import add_out_arg, emit_json, make_parser
from tantra_examples.jsonable import jsonable
from tantra_examples.output import OutputFormat, add_output_args, resolve_output

#: The two instruments the fake adapter serves; a real run picks its own.
_INSTRUMENTS = (InstrumentId("RELIANCE", "NSE"), InstrumentId("TCS", "NSE"))


def _registry():
    registry = default_registry()
    if "fake" not in registry.available():
        registry.register("fake", FakeAdapter)
    return registry


def _quote_row(quote: Any) -> dict[str, Any]:
    iid = quote.instrument_id
    return {
        "symbol": iid.symbol,
        "exchange": iid.exchange,
        "ts": quote.ts,
        "bid_price": quote.bid_price,
        "ask_price": quote.ask_price,
        "bid_size": quote.bid_size,
        "ask_size": quote.ask_size,
        "mid_price": quote.mid_price,
    }


def _refusals(adapter: Any) -> dict[str, str]:
    """Capabilities this adapter will not serve, reported as data instead of a traceback.

    ``capabilities()`` is pure data, so asking it first refuses before any I/O; calling
    ``adapter.depth()`` anyway raises the same ``CapabilityError`` from the same
    descriptor, never from a failed request.
    """
    try:
        adapter.capabilities().require(Capability.DEPTH)
    except CapabilityError as exc:
        return {"depth": str(exc)}
    return {}


def _advance(
    adapter: Any, advances: int, instruments: tuple[InstrumentId, ...] = _INSTRUMENTS
) -> None:
    """Move the fake's feed ``advances`` times per subscribed instrument.

    ``advance_prices`` is a ``FakeAdapter`` test affordance, not part of the adapter
    contract: real brokers push quotes to the callback on their own, so there is nothing
    to advance there.
    """
    if not isinstance(adapter, FakeAdapter):
        return
    for _ in range(advances):
        for instrument_id in instruments:
            adapter.advance_prices(instrument_id)


async def _stream(
    adapter: Any,
    advances: int = 2,
    instruments: tuple[InstrumentId, ...] = _INSTRUMENTS,
) -> dict[str, Any]:
    """Connect, subscribe, let the feed move, then release everything on the way out.

    Both handles are dropped in a ``finally``: a callback that raises mid-stream still
    unsubscribes, and a failed unsubscribe still disconnects.
    """
    await adapter.connect()
    try:
        ticks: list[Any] = []
        subscription = await adapter.subscribe(
            instruments=instruments, mode=StreamMode.QUOTE, callback=ticks.append
        )
        try:
            _advance(adapter, advances, instruments)
        finally:
            await adapter.unsubscribe(subscription.id)
        snapshot = await adapter.quote(instruments[0])
        return {
            "adapter": adapter.name,
            "advances": advances,
            "subscription": jsonable(subscription),
            "ticks": [_quote_row(tick) for tick in ticks],
            "snapshot": _quote_row(snapshot),
            "unsupported": _refusals(adapter),
        }
    finally:
        await adapter.disconnect()


def run(
    adapter: str = "fake",
    config: dict[str, str] | None = None,
    advances: int = 2,
    symbols: tuple[str, ...] | None = None,
    exchange: str = "NSE",
) -> dict[str, Any]:
    """Stream quotes and take a snapshot, returning a JSON-serializable, deterministic
    result (shape documented in the module docstring)."""
    instruments = (
        tuple(InstrumentId(s.strip().upper(), exchange) for s in symbols if s.strip())
        if symbols
        else _INSTRUMENTS
    )
    return asyncio.run(
        _stream(_registry().create(adapter, **(config or {})), advances, instruments)
    )


def _parse_config(pairs: list[str]) -> dict[str, str]:
    config: dict[str, str] = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise SystemExit(f"--config expects KEY=VALUE, got {pair!r}")
        config[key] = value
    return config


def main(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument("--adapter", default="fake", help="registered adapter name")
    parser.add_argument("--config", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument(
        "--advances", type=int, default=2, help="price advances per instrument (fake only)"
    )
    parser.add_argument(
        "--symbols",
        default="RELIANCE,TCS",
        help="comma-separated symbols to subscribe (default: RELIANCE,TCS)",
    )
    parser.add_argument("--exchange", default="NSE", help="exchange code (default: NSE)")
    add_out_arg(parser)
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    symbols = tuple(s.strip() for s in args.symbols.split(",") if s.strip())
    try:
        result = run(
            args.adapter,
            _parse_config(args.config),
            args.advances,
            symbols=symbols,
            exchange=args.exchange,
        )
    except AdapterNotFound as exc:
        raise SystemExit(str(exc)) from exc

    if opts.fmt is OutputFormat.JSON or args.out:
        emit_json(result, args.out)
    else:
        rows = [
            *result["ticks"],
            {**result["snapshot"], "symbol": f"{result['snapshot']['symbol']} (snap)"},
        ]
        cols = [
            Column("symbol", "Symbol", style=SYMBOL),
            Column("exchange", "Exchange", style="magenta"),
            Column("bid_price", "Bid", align="right", style="cyan", fmt=lambda v: f"{v:,.2f}"),
            Column("ask_price", "Ask", align="right", style="yellow", fmt=lambda v: f"{v:,.2f}"),
            Column("mid_price", "Mid", align="right", style="green", fmt=lambda v: f"{v:,.2f}"),
            Column("bid_size", "Bid Sz", align="right", style="dim"),
            Column("ask_size", "Ask Sz", align="right", style="dim"),
        ]
        render(
            rows,
            cols,
            opts.fmt,
            title=f"Quote Stream & Snapshot ({result['adapter']})",
            width=opts.width,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
