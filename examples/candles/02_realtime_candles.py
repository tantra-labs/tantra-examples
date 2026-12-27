"""02_realtime_candles: build 1-minute OHLC frames from a stream of quote ticks.

Candles are not fetched, they are folded out of ticks. ``subscribe`` registers a callback
that runs inline on the transport — each push returns only after the frame is updated —
and every top-of-book ``QuoteTick`` opens a frame for its (instrument, UTC minute) pair if
there is none yet, otherwise extends the high/low and moves the close to the mid price.
Releasing the subscription and the connection in ``finally`` is what stops a run from
leaking either. The default adapter is ``fake``: deterministic and offline, it moves its
feed only when ``advance_prices`` asks — a ``FakeAdapter``-only test affordance, since a
real broker pushes on its own. Its clock is a fixed epoch advancing 1 ms per event, so a
run's ticks share one minute and the report shows a single frame; a real feed spread over
minutes yields one frame per minute.

The result is JSON-serialisable and deterministic: ``adapter``, ``advances`` (rounds of
price moves), ``timeframe`` (the frame interval), ``subscription`` (``id``, ``mode``,
``instruments``), ``ticks`` (one pushed quote per round, raw nanosecond ``ts``) and
``frames`` (one row per instrument-minute: ``symbol``, ``date``, OHLC, ``tick_count``).

Run::

    python examples/candles/02_realtime_candles.py
    python examples/candles/02_realtime_candles.py --out frames.json
    python examples/candles/02_realtime_candles.py --advances 5

Pitfalls::

    - Partial last frame: the frame for the current minute is still forming. A strategy that reads
      the newest frame as a finished bar sees a close that will change; act only on frames whose
      minute has passed, and decide that from the tick timestamps, not the local clock.
    - Mid price is not a trade: frames fold the quote mid, so a wide, stale or one-sided book moves
      OHLC without any trade, and tick_count is a number of quotes, not volume. The frames cannot be
      compared with exchange bars built from trades.
    - Order and clock: ticks fold in arrival order, so a late tick is merged into its own minute but
      can become that frame's close, and a run whose ticks span a minute boundary is split by the
      tick's event time. Each frame is keyed by instrument and minute (it used to start a new frame
      whenever two instruments interleaved). UTC minutes line up with IST minutes.
    - Offline stand-in: the fake only moves when asked, with a 1 ms clock, so a run produces one
      frame. Real feeds drop, reorder and reconnect; subscriptions have limits and need re-
      subscribing.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import sys
from typing import Any

from tantra.adapters.errors import AdapterNotFound
from tantra.adapters.models import StreamMode
from tantra.adapters.registry import default_registry
from tantra.adapters.testing import FakeAdapter
from tantra.display import SYMBOL, Column, render
from tantra.instrument import InstrumentId

from tantra_examples.bars import bucket_start
from tantra_examples.cli import add_out_arg, emit_json, make_parser
from tantra_examples.jsonable import jsonable
from tantra_examples.output import OutputFormat, add_output_args, resolve_output

#: One candle series: the fake serves only RELIANCE and TCS, this example follows one.
_INSTRUMENT = InstrumentId("RELIANCE", "NSE")
#: Frame interval: ticks are bucketed exactly as ``1m`` bars are bucketed.
_TIMEFRAME = "1m"


def _registry():
    registry = default_registry()
    if "fake" not in registry.available():
        registry.register("fake", FakeAdapter)
    return registry


def _iso(ts: int) -> str:
    """ISO-8601 UTC instant of a nanosecond timestamp."""
    return dt.datetime.fromtimestamp(ts / 1e9, tz=dt.UTC).isoformat()


def _tick_row(tick: Any) -> dict[str, Any]:
    iid = tick.instrument_id
    return {
        "symbol": iid.symbol,
        "exchange": iid.exchange,
        "ts": tick.ts,
        "bid_price": tick.bid_price,
        "ask_price": tick.ask_price,
        "bid_size": tick.bid_size,
        "ask_size": tick.ask_size,
        "mid_price": tick.mid_price,
    }


def _fold(ticks: list[Any], timeframe: str = _TIMEFRAME) -> list[dict[str, Any]]:
    """Fold ticks into OHLC frames bucketed per instrument per timeframe bucket.

    A tick opens a frame when its (instrument, bucket) pair has none yet; otherwise it
    extends the high/low and moves the close to its mid price. The frame's ``date`` is the
    first nanosecond of the bucket, the stamp a bar of that timeframe would carry.
    """
    frames: dict[tuple[InstrumentId, int], dict[str, Any]] = {}
    for tick in ticks:
        price = tick.mid_price
        key = (tick.instrument_id, bucket_start(tick.ts, timeframe))
        frame = frames.get(key)
        if frame is None:
            frames[key] = {
                "symbol": tick.instrument_id.symbol,
                "date": _iso(key[1]),
                "open": price,
                "high": price,
                "low": price,
                "close": price,
                "tick_count": 1,
            }
            continue
        frame["high"] = max(frame["high"], price)
        frame["low"] = min(frame["low"], price)
        frame["close"] = price
        frame["tick_count"] += 1
    return list(frames.values())


def _advance(adapter: Any, advances: int, instrument: InstrumentId = _INSTRUMENT) -> None:
    """Move the fake's feed ``advances`` times.

    ``advance_prices`` is a ``FakeAdapter`` test affordance, not part of the adapter
    contract: real brokers push quotes to the callback on their own, so there is nothing
    to advance there.
    """
    if not isinstance(adapter, FakeAdapter):
        return
    for _ in range(advances):
        adapter.advance_prices(instrument)


async def _stream(
    adapter: Any,
    advances: int = 3,
    *,
    instrument: InstrumentId = _INSTRUMENT,
    timeframe: str = _TIMEFRAME,
) -> dict[str, Any]:
    """Connect, subscribe, let the feed move, then release everything on the way out.

    The callback appends inline, so a tick is already collected when ``advance_prices``
    returns; both handles are dropped in a ``finally``, so a fold that raises mid-stream
    still unsubscribes, and a failed unsubscribe still disconnects.
    """
    await adapter.connect()
    try:
        ticks: list[Any] = []
        subscription = await adapter.subscribe(
            instruments=(instrument,), mode=StreamMode.QUOTE, callback=ticks.append
        )
        try:
            _advance(adapter, advances, instrument)
        finally:
            await adapter.unsubscribe(subscription.id)
        return {
            "adapter": adapter.name,
            "advances": advances,
            "timeframe": timeframe,
            "subscription": jsonable(subscription),
            "ticks": [_tick_row(tick) for tick in ticks],
            "frames": _fold(ticks, timeframe),
        }
    finally:
        await adapter.disconnect()


def run(
    adapter: str = "fake",
    config: dict[str, str] | None = None,
    advances: int = 3,
    *,
    symbol: str = "RELIANCE",
    timeframe: str = _TIMEFRAME,
) -> dict[str, Any]:
    """Stream quotes, fold them into frames, and return a JSON-serializable, deterministic
    result (shape documented in the module docstring)."""
    instrument = InstrumentId(symbol, "NSE")
    return asyncio.run(
        _stream(
            _registry().create(adapter, **(config or {})),
            advances,
            instrument=instrument,
            timeframe=timeframe,
        )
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
    parser.add_argument("--advances", type=int, default=3, help="price advances (fake only)")
    parser.add_argument(
        "--symbol", default="RELIANCE", help="symbol to subscribe (default: RELIANCE)"
    )
    parser.add_argument("--timeframe", default=_TIMEFRAME, help="frame interval (default: 1m)")
    add_out_arg(parser)
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    try:
        result = run(
            args.adapter,
            _parse_config(args.config),
            args.advances,
            symbol=args.symbol,
            timeframe=args.timeframe,
        )
    except AdapterNotFound as exc:
        raise SystemExit(str(exc)) from exc

    if opts.fmt is OutputFormat.JSON or args.out:
        emit_json(result, args.out)
    else:
        cols = [
            Column("symbol", "Symbol", style=SYMBOL),
            Column("date", "Bucket", style="cyan"),
            Column("open", "Open", align="right", style="white", fmt=lambda v: f"{v:,.2f}"),
            Column("high", "High", align="right", style="green", fmt=lambda v: f"{v:,.2f}"),
            Column("low", "Low", align="right", style="red", fmt=lambda v: f"{v:,.2f}"),
            Column("close", "Close", align="right", style="bold yellow", fmt=lambda v: f"{v:,.2f}"),
            Column("tick_count", "Ticks", align="right", style="magenta"),
        ]
        render(
            result["frames"],
            cols,
            opts.fmt,
            title=f"Realtime Frames ({result['timeframe']} | {result['adapter']})",
            width=opts.width,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
