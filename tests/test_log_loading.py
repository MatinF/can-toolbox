"""Log loading for long multi-bus logs: parallel inflate, every channel and warm-up."""

from __future__ import annotations

from pathlib import Path

import can
import numpy as np
import pytest

from can_toolbox.canlog import blf
from can_toolbox.canlog.blf import ReadCancelled, read_blf
from can_toolbox.canlog.blf_writer import write_blf
from can_toolbox.canlog.reader import open_log
from can_toolbox.canlog.table import FLAG_ERROR, FrameTable

_COLUMNS = ("time_ns", "arbitration_id", "channel", "dlc", "flags", "offsets", "payload")


def _table(frames: int = 60_000, channels: int = 4, seed: int = 3) -> FrameTable:
    rng = np.random.default_rng(seed)
    time_ns = np.sort(rng.integers(0, 120 * 10**9, frames)).astype(np.int64)
    lengths = rng.integers(0, 9, frames).astype(np.int64)
    offsets = np.zeros(frames + 1, np.int64)
    np.cumsum(lengths, out=offsets[1:])
    flags = np.where(rng.random(frames) < 0.01, FLAG_ERROR, 0).astype(np.uint8)
    return FrameTable(
        time_ns=time_ns,
        arbitration_id=rng.integers(0x100, 0x140, frames).astype(np.uint32),
        channel=rng.integers(1, channels + 1, frames).astype(np.uint16),
        dlc=lengths.astype(np.uint8),
        flags=flags,
        offsets=offsets,
        payload=rng.integers(0, 256, int(offsets[-1])).astype(np.uint8),
        start_time=1_700_000_000.0,
    )


def assert_same(left: FrameTable, right: FrameTable) -> None:
    for name in _COLUMNS:
        np.testing.assert_array_equal(getattr(left, name), getattr(right, name), err_msg=name)
    assert left.start_time == right.start_time


@pytest.fixture
def big_blf(tmp_path) -> Path:
    path = tmp_path / "multi_bus.blf"
    write_blf(path, _table())
    return path


def _sequential_read(path: Path, monkeypatch) -> FrameTable:
    monkeypatch.setattr(blf, "_INFLATE_WORKERS", 1)
    monkeypatch.setattr(blf, "_INFLATE_BACKLOG", 1)
    frames, _ = read_blf(path)
    monkeypatch.undo()
    return frames


# -- parallel inflate --------------------------------------------------------------


def test_parallel_inflate_matches_a_sequential_read_and_python_can(big_blf, monkeypatch):
    sequential = _sequential_read(big_blf, monkeypatch)
    monkeypatch.setattr(blf, "_INFLATE_WORKERS", 4)
    parallel, _ = read_blf(big_blf)
    assert_same(parallel, sequential)
    with can.BLFReader(str(big_blf)) as reader:
        reference = [message.arbitration_id for message in reader]
    assert parallel.arbitration_id.tolist() == reference


def test_cancel_stops_a_parallel_read(big_blf):
    calls = []

    def cancel() -> bool:
        calls.append(1)
        return len(calls) > 3

    with pytest.raises(ReadCancelled):
        read_blf(big_blf, cancel=cancel)


# -- every channel is read ---------------------------------------------------------


def test_a_blf_is_read_with_every_channel_and_counted_per_channel(big_blf):
    log = open_log(big_blf)
    assert sorted(log.channel_counts) == [1, 2, 3, 4]
    assert sum(log.channel_counts.values()) == len(log.frames)
    assert list(log.channel_counts) == sorted(log.channel_counts)
    assert log.frames.has_flag(FLAG_ERROR).any()


def test_text_and_mf4_logs_are_read_with_every_channel(tmp_path):
    for suffix, writer_type in ((".asc", can.ASCWriter), (".mf4", can.MF4Writer)):
        path = tmp_path / f"trace{suffix}"
        with writer_type(str(path)) as writer:
            for index in range(20):
                writer.on_message_received(
                    can.Message(timestamp=1_700_000_000.0 + index / 10, arbitration_id=0x100 + index % 2,
                                data=b"", channel=index % 2, is_extended_id=False)
                )
        log = open_log(path)
        assert set(log.frames.channel.tolist()) == {1, 2}
        assert log.channel_counts == {1: 10, 2: 10}


def test_open_log_and_read_blf_take_no_channel_choice(big_blf):
    with pytest.raises(TypeError):
        open_log(big_blf, channels=frozenset({1}))
    with pytest.raises(TypeError):
        read_blf(big_blf, channels=frozenset({1}))


# -- warm-up -----------------------------------------------------------------------


def test_warm_up_runs_the_kernels():
    from can_toolbox.canlog import warm_up

    warm_up()
