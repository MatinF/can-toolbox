"""LiveBuffer: an append-only FrameTable read by other threads without copying."""

from __future__ import annotations

import threading

import numpy as np

from can_toolbox.canlog.live import LiveBuffer
from can_toolbox.canlog.table import FLAG_FD, FrameTable


def _batch(first: int, count: int, *, fd_every: int = 0) -> FrameTable:
    """``count`` frames numbered from ``first``: id = number, payload of (number % 9) bytes (64 for FD)."""
    numbers = np.arange(first, first + count)
    lengths = np.array([64 if fd_every and n % fd_every == 0 else n % 9 for n in numbers], np.int64)
    offsets = np.zeros(count + 1, np.int64)
    np.cumsum(lengths, out=offsets[1:])
    payload = np.concatenate([np.full(length, n % 251, np.uint8) for n, length in zip(numbers, lengths)]
                             or [np.zeros(0, np.uint8)])
    flags = np.array([FLAG_FD if fd_every and n % fd_every == 0 else 0 for n in numbers], np.uint8)
    return FrameTable(time_ns=numbers.astype(np.int64) * 1000, arbitration_id=numbers.astype(np.uint32),
                      channel=np.full(count, 1, np.uint16), dlc=np.zeros(count, np.uint8), flags=flags,
                      offsets=offsets, payload=payload, start_time=0.0)


def _check(table: FrameTable, count: int) -> None:
    assert len(table) == count
    assert np.array_equal(table.arbitration_id, np.arange(count, dtype=np.uint32))
    assert int(table.offsets[-1]) == len(table.payload)
    for row in (0, count // 2, count - 1) if count else ():
        expected = row % 251
        assert set(table.data(row)) <= {expected}


def test_growth_across_several_doublings_keeps_every_frame():
    buffer = LiveBuffer(10.0, frame_capacity=8, payload_capacity=16)
    total = 0
    for size in (3, 50, 1, 700, 4000, 13):
        assert buffer.append(_batch(total, size, fd_every=7)) == size
        total += size
    snapshot = buffer.snapshot()
    _check(snapshot, total)
    assert snapshot.start_time == 10.0 and len(buffer) == total
    assert np.array_equal(snapshot.time_ns, np.arange(total) * 1000)
    assert int(snapshot.flags.sum()) == sum(FLAG_FD for n in range(total) if n % 7 == 0)


def test_a_snapshot_shares_memory_and_an_old_one_survives_growth():
    buffer = LiveBuffer(0.0, frame_capacity=4, payload_capacity=8)
    buffer.append(_batch(0, 3))
    first = buffer.snapshot()
    again = buffer.snapshot()
    assert np.shares_memory(first.arbitration_id, again.arbitration_id)
    before = first.arbitration_id.copy(), first.payload.copy()
    buffer.append(_batch(3, 5000, fd_every=3))
    assert np.array_equal(first.arbitration_id, before[0]) and np.array_equal(first.payload, before[1])
    assert len(first) == 3 and len(buffer.snapshot()) == 5003


def test_an_empty_buffer_gives_an_empty_table():
    snapshot = LiveBuffer(5.0).snapshot()
    assert len(snapshot) == 0 and snapshot.start_time == 5.0 and len(snapshot.offsets) == 1


def test_the_memory_cap_keeps_what_fits_and_counts_the_rest():
    buffer = LiveBuffer(0.0, max_frames=100)
    assert buffer.append(_batch(0, 60)) == 60 and not buffer.full
    assert buffer.append(_batch(60, 60)) == 40
    assert buffer.full and buffer.dropped == 20 and len(buffer) == 100
    assert buffer.append(_batch(120, 5)) == 0 and buffer.dropped == 25
    _check(buffer.snapshot(), 100)


def test_a_reader_never_sees_a_torn_table_while_a_writer_appends():
    buffer = LiveBuffer(0.0, frame_capacity=4, payload_capacity=8)
    total, step = 6000, 25
    done = threading.Event()

    def write() -> None:
        for first in range(0, total, step):
            buffer.append(_batch(first, step, fd_every=11))
        done.set()

    thread = threading.Thread(target=write)
    thread.start()
    lengths = []
    for _ in range(1000):
        snapshot = buffer.snapshot()  # FrameTable validates that columns agree
        lengths.append(len(snapshot))
        if len(snapshot):
            last = len(snapshot) - 1
            assert int(snapshot.arbitration_id[last]) == last
            assert set(snapshot.data(last)) <= {last % 251}
    thread.join()
    assert done.is_set() and lengths == sorted(lengths)
    _check(buffer.snapshot(), total)
