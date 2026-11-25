"""Parse a time the user typed into seconds from the first frame of a log (Qt-free)."""

from __future__ import annotations

import datetime
import re

__all__ = ["NoStartTimeError", "TimeFormatError", "parse_time"]

_NUMBER = re.compile(r"[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)")
_FRACTION = r"(?:[.,](\d{1,9}))?"
_TIME_OF_DAY = re.compile(rf"(\d{{1,2}}):(\d{{2}}):(\d{{2}}){_FRACTION}")
_DATE_TIME = re.compile(rf"(\d{{4}})-(\d{{1,2}})-(\d{{1,2}})[ T](\d{{1,2}}):(\d{{2}}):(\d{{2}}){_FRACTION}")
_DAY = datetime.timedelta(days=1)


class TimeFormatError(ValueError):
    """The text is none of the accepted forms, or names a time that does not exist."""


class NoStartTimeError(ValueError):
    """A time of day or a date was typed but the log has no wall-clock start."""


def _epoch(date: datetime.date, hour: str, minute: str, second: str, digits: str | None) -> float:
    """Seconds since the epoch of a local date and time of day."""
    try:
        moment = datetime.datetime.combine(date, datetime.time(int(hour), int(minute), int(second)))
        return moment.timestamp() + (float(f"0.{digits}") if digits else 0.0)
    except (ValueError, OverflowError, OSError) as error:
        raise TimeFormatError(f"Not a valid time: {error}") from None


def parse_time(text: str, start_epoch: float, origin_ns: int) -> float:
    """Seconds from the first frame of the log that ``text`` names.

    Accepted forms: a number of seconds (``12.5`` or ``12,5``), a time of day
    (``HH:MM:SS[.ffffff]``) or a local date and time (``YYYY-MM-DD HH:MM:SS[.ffffff]``).
    The last two need the log's wall-clock start: the absolute time of second ``t`` is
    ``start_epoch + origin_ns / 1e9 + t``, the way the trace shows Absolute times. A time
    of day names the day the log starts on, or the next one when that would be before the start.

    The result is not clamped; the caller decides whether it lies inside the log.
    Raises :class:`TimeFormatError` for an unreadable text and :class:`NoStartTimeError`
    when the log has no wall-clock start; both are :class:`ValueError`.
    """
    value = text.strip()
    if not value:
        raise TimeFormatError("Enter a time.")
    if _NUMBER.fullmatch(value):
        return float(value.replace(",", "."))

    time_of_day = _TIME_OF_DAY.fullmatch(value)
    date_time = None if time_of_day else _DATE_TIME.fullmatch(value)
    if not time_of_day and not date_time:
        raise TimeFormatError(f"Not a time: {value!r}")
    if not start_epoch > 0:
        raise NoStartTimeError("This log has no start time: use seconds from the first frame.")

    log_start = start_epoch + origin_ns / 1e9
    if date_time:
        year, month, day, *clock = date_time.groups()
        try:
            date = datetime.date(int(year), int(month), int(day))
        except ValueError as error:
            raise TimeFormatError(f"Not a valid date: {error}") from None
        target = _epoch(date, *clock)
    else:
        clock = time_of_day.groups()
        date = datetime.datetime.fromtimestamp(log_start).date()
        target = _epoch(date, *clock)
        if target < log_start:
            target = _epoch(date + _DAY, *clock)
    return target - log_start
