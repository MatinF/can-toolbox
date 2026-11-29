"""LiveView: growing it in steps gives what LogView gives for the final table."""

from __future__ import annotations

import time

import numpy as np
import pytest

from can_toolbox.canlog.busstats import frame_bits
from can_toolbox.canlog.database import DbcAssignment, LogDatabase
from can_toolbox.canlog.live_view import LiveView
from can_toolbox.canlog.reader import frames_from_messages
from can_toolbox.canlog.refs import SignalRef
from can_toolbox.canlog.signals import SignalSource, decode_window
from can_toolbox.canlog.table import FrameTable
from can_toolbox.canlog.view import FrameFilter, FrameQuery, LogView
from tests.golden_support import write_dbcs
from tests.test_canlog import _mixed_messages


class _Log:
    def __init__(self, frames: FrameTable) -> None:
        self.frames = frames
        self.warnings = ()


def _sorted(table: FrameTable) -> FrameTable:
    return table.take(np.argsort(table.time_ns, kind="stable"))


@pytest.fixture(scope="module")
def mixed() -> FrameTable:
    return _sorted(frames_from_messages(_mixed_messages(3000, seed=7)))


@pytest.fixture
def database(tmp_path):
    powertrain, body = write_dbcs(tmp_path)
    return LogDatabase.load([DbcAssignment(powertrain), DbcAssignment(body, 2)])


def _grow(table: FrameTable, steps: list[int]) -> list[FrameTable]:
    """Snapshots that are prefixes of ``table`` (views, as a LiveBuffer hands them out)."""
    snapshots = []
    for end in steps:
        end = min(end, len(table))
        snapshots.append(FrameTable(
            time_ns=table.time_ns[:end], arbitration_id=table.arbitration_id[:end], channel=table.channel[:end],
            dlc=table.dlc[:end], flags=table.flags[:end], offsets=table.offsets[: end + 1],
            payload=table.payload[: int(table.offsets[end])], start_time=table.start_time))
    return snapshots


def _live(table, database, steps=(1, 40, 41, 700, 1500, 3000), frame_filter=None):
    view = LiveView(database, table.start_time)
    if frame_filter is not None:
        view.apply(frame_filter)
    added = []
    for snapshot in _grow(table, list(steps) + [len(table)]):
        added.append(view.extend(snapshot))
    return view, added


def _same_stats(left, right):
    assert len(left) == len(right)
    for a, b in zip(left, right):
        assert (a.channel, a.key, a.name, a.count) == (b.channel, b.key, b.name, b.count)
        assert a.first_s == pytest.approx(b.first_s) and a.last_s == pytest.approx(b.last_s)
        for field in ("cycle_min_ms", "cycle_avg_ms", "cycle_max_ms"):
            x, y = getattr(a, field), getattr(b, field)
            assert (x is None) == (y is None)
            if x is not None:
                assert x == pytest.approx(y, rel=1e-9)


def _check_equal(live: LiveView, table: FrameTable, database, frame_filter=None):
    reference = LogView(_Log(table), database)
    if frame_filter is not None:
        reference.apply(frame_filter)
    assert np.array_equal(live.order, reference.order)
    assert np.array_equal(live.rows, reference.rows)
    assert np.array_equal(live.row_times, reference.row_times)
    assert np.array_equal(live.pair_values, reference.pair_values)
    assert np.array_equal(live.pair_codes, reference.pair_codes)
    assert live._names == reference._names
    assert live.origin_ns == reference.origin_ns
    _same_stats(live.statistics(), reference.statistics())
    # Fixed position: the newest frame of each channel and ID is what FixedIndex shows at the end of the log.
    pairs, latest = live.latest_rows()
    index = reference.fixed_index()
    expected, present = index.rows_at(int(table.time_ns[-1]))
    assert list(index.pairs) == list(pairs) and np.array_equal(expected[present], latest[present])
    # Bits per channel equal the one-pass kernel over the whole table.
    nominal, fast = frame_bits(table)
    for channel in np.unique(table.channel).tolist():
        here = table.channel == channel
        assert live.channel_bits[channel] == (int(nominal[here].sum()), int(fast[here].sum()))


def test_growing_in_steps_equals_the_log_view_of_the_final_table(mixed, database):
    live, added = _live(mixed, database)
    _check_equal(live, mixed, database)
    assert sum(len(rows) for rows in added) == len(mixed)
    assert np.array_equal(np.concatenate(added), np.arange(len(mixed)))


def test_a_filter_set_before_and_after_growth_gives_the_same_rows(mixed, database):
    wanted = FrameFilter(query=FrameQuery.parse("100-1FF"), channels=frozenset({1, 2}), include_errors=False)
    before, added = _live(mixed, database, frame_filter=wanted)
    _check_equal(before, mixed, database, wanted)
    assert np.array_equal(np.concatenate(added), before.rows)
    after, _ = _live(mixed, database)
    after.apply(wanted)
    _check_equal(after, mixed, database, wanted)
    after.apply(FrameFilter())
    _check_equal(after, mixed, database)


def test_a_filter_by_message_name_sees_names_of_frames_that_arrive_later(mixed, database):
    wanted = FrameFilter(query=FrameQuery.parse("Engine"))
    live, _ = _live(mixed, database, steps=(5, 60), frame_filter=wanted)
    _check_equal(live, mixed, database, wanted)


def test_a_signal_condition_cannot_be_applied_to_a_running_capture(mixed, database):
    live, _ = _live(mixed, database, steps=(10,))
    with pytest.raises(ValueError, match="finished log"):
        live.apply(FrameFilter(condition="x > 1", frames=np.ones(len(mixed), np.bool_)))


def test_a_new_message_renumbers_the_codes_once_and_keeps_old_rows(mixed, database):
    live = LiveView(database, mixed.start_time)
    seen = set()
    for snapshot in _grow(mixed, [30, 31, 32, 500, 3000]):
        live.extend(snapshot)
        seen = set(live.pair_values.tolist())
        assert np.array_equal(live.pair_values[live.pair_codes], live._pairs)  # codes stay consistent
    assert len(seen) > 3


def test_the_snapshot_may_not_shrink(mixed, database):
    live, _ = _live(mixed, database, steps=(100,))
    with pytest.raises(ValueError, match="only grows"):
        live.extend(_grow(mixed, [50])[0])
    assert len(live.extend(_grow(mixed, [len(mixed)])[0])) == 0  # the same snapshot again adds nothing


def test_an_empty_view_answers_everything(database):
    live = LiveView(database)
    assert live.statistics() == [] and len(live.rows) == 0 and live.origin_ns == 0
    assert live.latest_rows()[0].size == 0 and live.channel_bits == {}


def test_decode_window_equals_the_series_restricted_to_the_window(tmp_path):
    from tests.golden_support import make_periodic

    log, database = make_periodic(tmp_path)
    table = _sorted(log.frames)
    live, _ = _live(table, database, steps=(100, 150))
    refs = [SignalRef(1, 0x100, "Engine", "Rpm")]
    full = SignalSource(LogView(_Log(table), database)).series(refs[0])
    low, high = 0.6, 1.2
    start = int(table.time_ns[0])
    window = decode_window(live, refs, start + int(low * 1e9), start + int(high * 1e9))[refs[0]]
    inside = (full.time >= low) & (full.time <= high)
    assert np.allclose(window.time, full.time[inside]) and np.allclose(window.values, full.values[inside])
    assert window.unit == full.unit
    assert decode_window(live, [SignalRef(1, 0x999, "Nope", "x")], 0, 10**12) == {}


def test_one_tick_costs_the_new_frames_not_the_capture(database):
    count = 400_000
    rng = np.random.default_rng(1)
    ids = rng.integers(0x100, 0x140, count).astype(np.uint32)
    table = FrameTable(
        time_ns=np.arange(count, dtype=np.int64) * 1000, arbitration_id=ids, channel=np.ones(count, np.uint16),
        dlc=np.full(count, 8, np.uint8), flags=np.zeros(count, np.uint8),
        offsets=np.arange(count + 1, dtype=np.int64) * 8, payload=np.zeros(count * 8, np.uint8),
        start_time=1.0)
    live = LiveView(database, 1.0)
    big, small = _grow(table, [count - 1000, count])
    live.extend(big)
    live.extend(small)  # warm up the compiled kernels on the same shapes
    live2 = LiveView(database, 1.0)
    live2.extend(_grow(table, [count - 1000])[0])
    started = time.perf_counter()
    live2.extend(small)
    assert time.perf_counter() - started < 0.25
    assert len(live.rows) == count
