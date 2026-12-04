"""Duration parsing, calendar period arithmetic, and rebalance-session scheduling."""

from __future__ import annotations

import calendar
import datetime as dt
import re
from collections.abc import Sequence

_PERIOD_RE = re.compile(r"^\s*(\d+)\s*([dwmy])\s*$", re.IGNORECASE)


def parse_period_spec(spec: str) -> tuple[int, str]:
    """Parse a period string like ``1w``, ``2w``, ``1m``, ``3m``, ``2y``, or ``15d``."""
    match = _PERIOD_RE.match(spec)
    if not match:
        raise ValueError(
            f"Invalid period {spec!r}; expected e.g. '1w', '2w', '1m', '3m', '2y', '15d'"
        )
    count = int(match.group(1))
    unit = match.group(2).lower()
    if count <= 0:
        raise ValueError(f"Invalid period {spec!r}: multiplier must be positive")
    return count, unit


def _shift_months(day: dt.date, months: int) -> dt.date:
    total_months = day.year * 12 + (day.month - 1) + months
    year, month0 = divmod(total_months, 12)
    month = month0 + 1
    last_day = calendar.monthrange(year, month)[1]
    return dt.date(year, month, min(day.day, last_day))


def add_period(day: dt.date, spec: str) -> dt.date:
    """Shift ``day`` forward by ``spec`` (e.g. ``1m``, ``2w``, ``2y``, ``15d``)."""
    count, unit = parse_period_spec(spec)
    if unit == "d":
        return day + dt.timedelta(days=count)
    if unit == "w":
        return day + dt.timedelta(days=count * 7)
    if unit == "m":
        return _shift_months(day, count)
    return _shift_months(day, count * 12)


def subtract_period(day: dt.date, spec: str) -> dt.date:
    """Shift ``day`` backward by ``spec`` (e.g. ``2y``, ``6m``, ``15d``)."""
    count, unit = parse_period_spec(spec)
    if unit == "d":
        return day - dt.timedelta(days=count)
    if unit == "w":
        return day - dt.timedelta(days=count * 7)
    if unit == "m":
        return _shift_months(day, -count)
    return _shift_months(day, -count * 12)


def periodic_sessions(
    trading_calendar: Sequence[dt.date],
    start: dt.date,
    end: dt.date,
    period: str,
    *,
    max_sessions: int | None = None,
) -> list[dt.date]:
    """Map target period dates in ``[start, end]`` to the first trading session >= target."""
    if not trading_calendar:
        return []
    count, unit = parse_period_spec(period)
    cal = sorted(d for d in trading_calendar if start <= d <= end)
    if not cal:
        return []

    targets: list[dt.date] = []
    step = 0
    while True:
        if max_sessions is not None and len(targets) >= max_sessions:
            break
        if unit == "d":
            target = start + dt.timedelta(days=step * count)
        elif unit == "w":
            target = start + dt.timedelta(days=step * count * 7)
        elif unit == "m":
            target = _shift_months(start, step * count)
        else:  # unit == "y"
            target = _shift_months(start, step * count * 12)
        if target > cal[-1]:
            break
        targets.append(target)
        step += 1

    sessions: list[dt.date] = []
    used: set[dt.date] = set()
    idx = 0
    for target in targets:
        while idx < len(cal) and cal[idx] < target:
            idx += 1
        if idx < len(cal) and cal[idx] not in used:
            sessions.append(cal[idx])
            used.add(cal[idx])
    return sessions


def parse_duration_to_days(
    val: str | int | None,
    *,
    start_date: dt.date | None = None,
) -> int | None:
    """Parse duration specified as string ('180d', '6m', '1y', '2y', ISO date) or integer days."""
    if val is None:
        return None
    if isinstance(val, int):
        if val < 0:
            raise ValueError(f"duration days must be non-negative, got {val}")
        return val
    s = str(val).strip()
    if not s:
        return None

    try:
        d = dt.date.fromisoformat(s)
        if start_date is not None:
            return max(0, (d - start_date).days)
    except ValueError:
        pass

    s_lower = s.lower()
    for suffix in ("days", "day", "d"):
        if s_lower.endswith(suffix):
            return int(s_lower[: -len(suffix)].strip())
    for suffix in ("weeks", "week", "wk", "w"):
        if s_lower.endswith(suffix):
            return int(s_lower[: -len(suffix)].strip()) * 7
    for suffix in ("months", "month", "mo", "m"):
        if s_lower.endswith(suffix):
            return int(s_lower[: -len(suffix)].strip()) * 30
    for suffix in ("years", "year", "yr", "y"):
        if s_lower.endswith(suffix):
            return int(s_lower[: -len(suffix)].strip()) * 365

    return int(s_lower)


def rebalance_sessions(
    calendar_days: list[dt.date], start: dt.date, rebalance_days: int
) -> set[dt.date]:
    """Map each ``start + k*rebalance_days`` (k >= 1) to the first session on/after it."""
    sessions: set[dt.date] = set()
    scheduled = start + dt.timedelta(days=rebalance_days)
    i = 0
    while scheduled <= calendar_days[-1]:
        while calendar_days[i] < scheduled:
            i += 1
        if calendar_days[i] != calendar_days[0]:
            sessions.add(calendar_days[i])
        scheduled += dt.timedelta(days=rebalance_days)
    return sessions
