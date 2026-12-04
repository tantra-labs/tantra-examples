"""tantra_examples.bars: bucket bars into a higher timeframe and load daily equity bars/closes.

Tantra has no resampler of its own, and none of the examples may reach for the
network to get higher-timeframe bars: an aggregation example has to show the
rule. This is that rule, pure and deterministic - the same inputs always give
the same bars, in the same order.

Bucketing is UTC (``Bar.ts`` is unix nanoseconds). ``ts`` of an aggregated bar is
the timestamp of the **first** bar that fell into its bucket, so a daily bar
built from NSE intraday bars lands on the 09:15 IST session open, which is the
stamp the Parquet store uses for daily bars.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

from tantra.bar import Bar
from tantra.instrument import InstrumentId

__all__ = [
    "SUPPORTED_TIMEFRAMES",
    "aggregate",
    "bucket_start",
    "load_daily_bars",
    "load_daily_closes",
    "timeframe_seconds",
]

_NS_PER_SECOND = 1_000_000_000
_SECONDS = {
    "1m": 60,
    "5m": 5 * 60,
    "15m": 15 * 60,
    "30m": 30 * 60,
    "1h": 60 * 60,
    "1d": 24 * 60 * 60,
}
_WEEK = 7 * 24 * 60 * 60

SUPPORTED_TIMEFRAMES: tuple[str, ...] = (*_SECONDS, "1w")
"""The vocabulary tantra's query parser speaks (``1m`` ... ``1d``, plus ``1w``)."""


def timeframe_seconds(timeframe: str) -> int:
    """Bucket length in seconds, or ``ValueError`` naming the supported vocabulary."""
    try:
        return _WEEK if timeframe == "1w" else _SECONDS[timeframe]
    except KeyError:
        raise ValueError(
            f"unknown timeframe {timeframe!r}; supported: {', '.join(SUPPORTED_TIMEFRAMES)}"
        ) from None


def bucket_start(ts: int, timeframe: str) -> int:
    """First nanosecond of the UTC bucket ``ts`` belongs to.

    Minutes, hours and days floor from the epoch; weeks floor to the preceding
    Monday 00:00 UTC.
    """
    if timeframe == "1w":
        epoch_day = ts // (_NS_PER_SECOND * 86_400)
        monday = epoch_day - ((epoch_day - 4) % 7)  # 1970-01-01 was a Thursday
        return monday * 86_400 * _NS_PER_SECOND
    seconds = timeframe_seconds(timeframe)
    return (ts // (seconds * _NS_PER_SECOND)) * seconds * _NS_PER_SECOND


def aggregate(bars: Sequence[Bar], timeframe: str) -> list[Bar]:
    """One bar per instrument per bucket: open from the first, high/low as extremes,
    close from the last, volume summed, ``ts`` taken from the first bar in the bucket.

    Input order does not matter: bars are grouped by instrument and sorted by time,
    so shuffled input produces the identical list.
    """
    timeframe_seconds(timeframe)  # fail fast on an unknown vocabulary
    grouped: dict[InstrumentId, list[Bar]] = {}
    for bar in bars:
        grouped.setdefault(bar.instrument_id, []).append(bar)

    out: list[Bar] = []
    for _inst_id, series in sorted(
        grouped.items(), key=lambda item: (item[0].symbol, item[0].exchange)
    ):
        series = sorted(series, key=lambda bar: bar.ts)
        current: list[Bar] = []
        bucket = 0
        for bar in series:
            start = bucket_start(bar.ts, timeframe)
            if current and start != bucket:
                out.append(_merge(current))
                current = []
            bucket = start
            current.append(bar)
        if current:
            out.append(_merge(current))
    return out


def _merge(series: list[Bar]) -> Bar:
    first, last = series[0], series[-1]
    return Bar(
        first.instrument_id,
        first.ts,
        first.open,
        max(bar.high for bar in series),
        min(bar.low for bar in series),
        last.close,
        sum((bar.volume for bar in series), Decimal(0)),
    )


def _views_1d_dir(data_dir: Path, exchange: str) -> Path:
    return (
        data_dir
        / "views"
        / "market"
        / "bars"
        / f"exchange={exchange}"
        / "asset_class=equity"
        / "timeframe=1d"
    )


def load_daily_bars(
    data_dir: Path,
    instruments: Sequence[InstrumentId],
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
) -> list[Bar]:
    """Load exact ``Decimal`` OHLCV daily :class:`Bar` objects from Lakehouse v3 ``views/``."""
    if not instruments:
        return []
    by_exchange: dict[str, dict[str, InstrumentId]] = {}
    for iid in instruments:
        by_exchange.setdefault(iid.exchange, {})[iid.symbol] = iid

    import polars as pl

    out: list[Bar] = []
    for exchange, sym_map in by_exchange.items():
        tf_dir = _views_1d_dir(data_dir, exchange)
        if not tf_dir.is_dir():
            continue
        lf = pl.scan_parquet(str(tf_dir / "year=*" / "*.parquet")).filter(
            pl.col("symbol").is_in(list(sym_map))
        )
        if start is not None:
            lf = lf.filter(pl.col("trade_date") >= start)
        if end is not None:
            lf = lf.filter(pl.col("trade_date") <= end)
        df = lf.select(
            [
                "symbol",
                pl.col("ts").dt.epoch("ns").alias("ts_ns"),
                "open",
                "high",
                "low",
                "close",
                "volume",
            ]
        ).collect()
        for sym, ts_ns, op, hi, lo, cl, vol in df.iter_rows():
            iid = sym_map[sym]
            o_d = op if isinstance(op, Decimal) else Decimal(str(op))
            h_d = hi if isinstance(hi, Decimal) else Decimal(str(hi))
            l_d = lo if isinstance(lo, Decimal) else Decimal(str(lo))
            c_d = cl if isinstance(cl, Decimal) else Decimal(str(cl))
            v_d = vol if isinstance(vol, Decimal) else Decimal(str(vol))
            out.append(Bar(iid, int(ts_ns), o_d, h_d, l_d, c_d, v_d))
    out.sort(key=lambda b: (b.ts, b.instrument_id.symbol))
    return out


def load_daily_closes(
    data_dir: Path,
    symbols: Sequence[str],
    *,
    exchange: str = "NSE",
    start: dt.date | None = None,
    end: dt.date | None = None,
) -> dict[dt.date, dict[str, Decimal]]:
    """Load exact ``Decimal`` daily closes from Lakehouse v3 views or ``ParquetBarStore``.

    Prefers ``<data_dir>/views/market/bars/exchange=<EXCHANGE>/asset_class=equity/timeframe=1d``
    via Polars pushdown and falls back to ``ParquetBarStore`` when views are absent.
    """
    tf_dir = _views_1d_dir(data_dir, exchange)
    if tf_dir.is_dir():
        import polars as pl

        pattern = str(tf_dir / "year=*" / "*.parquet")
        lf = pl.scan_parquet(pattern).filter(pl.col("symbol").is_in(list(symbols)))
        if start is not None:
            lf = lf.filter(pl.col("trade_date") >= start)
        if end is not None:
            lf = lf.filter(pl.col("trade_date") <= end)
        df = lf.select(["trade_date", "symbol", "close"]).sort(["trade_date", "symbol"]).collect()
        by_date: dict[dt.date, dict[str, Decimal]] = {}
        for trade_date, symbol, close in df.iter_rows():
            px = close if isinstance(close, Decimal) else Decimal(str(close))
            if px > 0:
                by_date.setdefault(trade_date, {})[symbol] = px
        return by_date

    from tantra.coverage import DateInterval
    from tantra.store import ParquetBarStore

    from tantra_examples.base import ts_to_date

    store = ParquetBarStore(data_dir)
    s_date = start or dt.date(2005, 1, 1)
    e_date = (end or dt.datetime.now(dt.UTC).date()) + dt.timedelta(days=1)
    interval = DateInterval(s_date, e_date)
    by_date = {}
    for sym in symbols:
        for bar in store.read(InstrumentId(sym, exchange), "1D", interval):
            day = ts_to_date(bar.ts)
            if bar.close > 0:
                by_date.setdefault(day, {})[sym] = bar.close
    return dict(sorted(by_date.items()))
