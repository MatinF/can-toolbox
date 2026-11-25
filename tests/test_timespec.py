"""Go to Time: typed times to seconds from the first frame (no Qt)."""

from __future__ import annotations

import datetime

import pytest

from can_toolbox.canlog.timespec import NoStartTimeError, TimeFormatError, parse_time

# The log file starts at 2024-05-01 10:00:00 local time and its first frame comes 3.25 s later,
# so t = 0 is 10:00:03.25.
START = datetime.datetime(2024, 5, 1, 10, 0, 0).timestamp()
ORIGIN_NS = 3_250_000_000


def parse(text: str) -> float:
    return parse_time(text, START, ORIGIN_NS)


@pytest.mark.parametrize("text, expected", [
    ("12.5", 12.5),
    ("12,5", 12.5),
    ("  7 ", 7.0),
    ("0", 0.0),
    (".5", 0.5),
    ("-1.5", -1.5),
])
def test_seconds_are_relative_to_the_first_frame(text, expected):
    assert parse(text) == pytest.approx(expected)


def test_seconds_need_no_start_time():
    assert parse_time("12,5", 0.0, 0) == pytest.approx(12.5)


def test_a_time_of_day_is_measured_from_the_first_frame():
    # t = 0 is 10:00:03.25
    assert parse("10:00:03.25") == pytest.approx(0.0, abs=1e-6)
    assert parse("10:00:13.750000") == pytest.approx(10.5, abs=1e-6)
    assert parse("10:01:03") == pytest.approx(59.75, abs=1e-6)
    assert parse("10:00:13,75") == pytest.approx(10.5, abs=1e-6)


def test_a_time_of_day_before_the_start_names_the_next_day():
    # A log past midnight: the trace shows 00:00:10 for what is a day later than the start.
    late = datetime.datetime(2024, 5, 1, 23, 59, 50).timestamp()
    assert parse_time("00:00:10", late, 0) == pytest.approx(20.0, abs=1e-6)
    assert parse_time("23:59:55", late, 0) == pytest.approx(5.0, abs=1e-6)


def test_a_date_and_time_is_local_and_absolute():
    assert parse("2024-05-01 10:00:13.75") == pytest.approx(10.5, abs=1e-6)
    assert parse("2024-05-01T10:00:13.75") == pytest.approx(10.5, abs=1e-6)
    assert parse("2024-05-02 10:00:03.25") == pytest.approx(86400.0, abs=1e-6)
    assert parse("2024-05-01 09:59:00") == pytest.approx(-63.25, abs=1e-6)  # before the log: the caller rejects it


def test_absolute_forms_need_a_start_time():
    for text in ("10:00:00", "2024-05-01 10:00:00"):
        with pytest.raises(NoStartTimeError, match="no start time"):
            parse_time(text, 0.0, 0)


@pytest.mark.parametrize("text", [
    "", "   ", "abc", "1.2.3", "1e5", "nan", "inf", "1_0", "12:34", "25:00:00", "10:61:00", "10:00:61",
    "2024-13-01 10:00:00", "2024-02-30 10:00:00", "2024-05-01", "2024-05-01 10:00", "10:00:00.1234567890",
])
def test_unreadable_texts_raise_value_error(text):
    with pytest.raises(ValueError):
        parse(text)
    assert issubclass(TimeFormatError, ValueError) and issubclass(NoStartTimeError, ValueError)


def test_an_unreadable_text_is_a_format_error_not_a_missing_start():
    with pytest.raises(TimeFormatError):
        parse("12:34")
    with pytest.raises(TimeFormatError):
        parse_time("12:34", 0.0, 0)  # the shape is wrong whatever the log
