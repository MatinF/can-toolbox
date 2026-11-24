"""Log loading for long multi-bus logs: parallel inflate, the frame cache, channel selection and warm-up."""

from __future__ import annotations

import os
from pathlib import Path

import can
import numpy as np
import pytest

from can_toolbox.canlog import blf
from can_toolbox.canlog.blf import ReadCancelled, read_blf
from can_toolbox.canlog.blf_writer import write_blf
from can_toolbox.canlog.frame_cache import FrameCache, cache_version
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


@pytest.fixture
def cache(tmp_path) -> FrameCache:
    return FrameCache(tmp_path / "cache", cache_version())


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


# -- channel selection -------------------------------------------------------------


def test_channel_selection_keeps_only_those_channels_including_error_frames(big_blf):
    full = open_log(big_blf)
    some = open_log(big_blf, channels=frozenset({1, 3}))
    expected = full.frames.take(np.isin(full.frames.channel, [1, 3]))
    assert_same(some.frames, expected)
    assert some.frames.has_flag(FLAG_ERROR).any()
    assert some.channel_counts == full.channel_counts
    assert sum(full.channel_counts.values()) == len(full.frames)
    assert some.loaded_channels() == [1, 3]
    assert full.channels is None and full.loaded_channels() == [1, 2, 3, 4]


def test_channel_selection_applies_to_text_logs(tmp_path):
    path = tmp_path / "trace.asc"
    with can.ASCWriter(str(path)) as writer:
        for index in range(20):
            writer.on_message_received(
                can.Message(timestamp=1_700_000_000.0 + index / 10, arbitration_id=0x100 + index % 2, data=b"\x01",
                            channel=index % 2, is_extended_id=False)
            )
    log = open_log(path, channels=frozenset({2}))
    assert set(log.frames.channel.tolist()) == {2}
    assert log.channel_counts == {1: 10, 2: 10}


# -- frame cache -------------------------------------------------------------------


def test_cache_miss_writes_and_hit_returns_identical_frames(big_blf, cache):
    first = open_log(big_blf, cache=cache)
    assert not first.cached
    assert len(cache.entries()) == 1
    second = open_log(big_blf, cache=cache)
    assert second.cached
    assert_same(second.frames, first.frames)
    assert second.format == "BLF" and second.warnings == first.warnings
    assert second.channel_counts == first.channel_counts
    assert not any(item.name.startswith(".tmp-") for item in cache.root.iterdir())


def test_cache_hit_serves_any_channel_choice(big_blf, cache):
    full = open_log(big_blf, cache=cache)
    some = open_log(big_blf, channels=frozenset({2}), cache=cache)
    assert some.cached
    assert_same(some.frames, full.frames.take(full.frames.channel == 2))


def test_a_log_read_for_some_channels_is_cached_with_all(big_blf, cache):
    some = open_log(big_blf, channels=frozenset({4}), cache=cache)
    assert set(some.frames.channel.tolist()) == {4}
    full = open_log(big_blf, cache=cache)
    assert full.cached
    assert set(full.frames.channel.tolist()) == {1, 2, 3, 4}


def test_changed_log_or_reader_reads_again(big_blf, cache, tmp_path):
    open_log(big_blf, cache=cache)
    stat = big_blf.stat()
    os.utime(big_blf, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))
    assert not open_log(big_blf, cache=cache).cached
    assert open_log(big_blf, cache=cache).cached
    newer = FrameCache(cache.root, cache_version() + "-next")
    again = open_log(big_blf, cache=newer)
    assert not again.cached and not again.warnings


def test_damaged_cache_is_rebuilt_and_reported(big_blf, cache):
    first = open_log(big_blf, cache=cache)
    column = cache.entry_dir(big_blf) / "payload.bin"
    column.write_bytes(column.read_bytes()[:-3])
    rebuilt = open_log(big_blf, cache=cache)
    assert not rebuilt.cached
    assert any("Frame cache was invalid" in warning for warning in rebuilt.warnings)
    assert_same(rebuilt.frames, first.frames)
    healed = open_log(big_blf, cache=cache)
    assert healed.cached and not any("Frame cache" in warning for warning in healed.warnings)


def test_unreadable_meta_is_reported(big_blf, cache):
    open_log(big_blf, cache=cache)
    (cache.entry_dir(big_blf) / "meta.json").write_text("{", encoding="utf-8")
    log = open_log(big_blf, cache=cache)
    assert any("Frame cache was invalid" in warning for warning in log.warnings)


def test_cancelled_read_leaves_no_cache_entry(big_blf, cache):
    calls = []
    with pytest.raises(ReadCancelled):
        open_log(big_blf, cancel=lambda: calls.append(1) or len(calls) > 2, cache=cache)
    assert cache.entries() == []
    assert not any(cache.root.iterdir())


def test_text_logs_are_cached(tmp_path, cache):
    path = tmp_path / "trace.asc"
    with can.ASCWriter(str(path)) as writer:
        for index in range(10):
            writer.on_message_received(
                can.Message(timestamp=1_700_000_000.0 + index, arbitration_id=0x123, data=bytes([index]), channel=0,
                            is_extended_id=False)
            )
    first = open_log(path, cache=cache)
    second = open_log(path, cache=cache)
    assert second.cached and second.format == "ASC"
    assert_same(second.frames, first.frames)


def test_prune_drops_least_recently_used_entries(tmp_path, cache):
    paths = []
    for index in range(3):
        path = tmp_path / f"log{index}.blf"
        write_blf(path, _table(frames=2000, seed=index))
        paths.append(path)
    for index, path in enumerate(paths):
        open_log(path, cache=cache)
        meta = cache.entry_dir(path) / "meta.json"
        os.utime(meta, (1_000_000 + index, 1_000_000 + index))
    one = max(size for _, size, _ in cache.entries())
    cache.limit_bytes = one * 2 + one // 2
    cache.prune()
    kept = {folder for folder, _, _ in cache.entries()}
    assert kept == {cache.entry_dir(paths[1]), cache.entry_dir(paths[2])}
    cache.clear()
    assert cache.entries() == [] and cache.size() == 0


def test_cache_never_evicts_the_entry_it_just_wrote(big_blf, cache, tmp_path):
    other = tmp_path / "other.blf"
    other.write_bytes(big_blf.read_bytes())
    open_log(other, cache=cache)
    one = cache.size()
    cache.limit_bytes = one + one // 2
    log = open_log(big_blf, cache=cache)
    assert not log.warnings
    assert [folder for folder, _, _ in cache.entries()] == [cache.entry_dir(big_blf)]


def test_a_failing_cache_write_never_fails_the_read(big_blf, cache, monkeypatch):
    from can_toolbox.canlog.frame_cache import CacheWriter

    def broken(self, table):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(CacheWriter, "append", broken)
    log = open_log(big_blf, cache=cache)
    assert len(log.frames) == 60_000 and not log.cached
    assert any("not cached" in warning for warning in log.warnings)
    assert not any(cache.root.iterdir())


def test_a_log_larger_than_the_cache_is_not_cached(big_blf, cache):
    cache.limit_bytes = 100_000
    log = open_log(big_blf, cache=cache)
    assert len(log.frames) == 60_000
    assert any("cache limit" in warning for warning in log.warnings)
    assert cache.entries() == [] and not any(cache.root.iterdir())


def test_zeroed_columns_of_the_right_size_are_not_trusted(big_blf, cache):
    first = open_log(big_blf, cache=cache)
    column = cache.entry_dir(big_blf) / "offsets.bin"
    column.write_bytes(bytes(column.stat().st_size))
    log = open_log(big_blf, cache=cache)
    assert not log.cached and any("Frame cache was invalid" in warning for warning in log.warnings)
    assert_same(log.frames, first.frames)


def test_same_size_corruption_inside_a_column_is_not_trusted(big_blf, cache):
    first = open_log(big_blf, cache=cache)
    column = cache.entry_dir(big_blf) / "offsets.bin"
    offsets = np.fromfile(column, np.int64)
    # Shift one boundary: still ordered, same size and same last offset.
    offsets[100] += 1 if offsets[101] > offsets[100] else 0
    offsets[200] -= 1 if offsets[200] > offsets[199] else 0
    offsets.tofile(column)
    log = open_log(big_blf, cache=cache)
    assert not log.cached and any("checksum" in warning for warning in log.warnings)
    assert_same(log.frames, first.frames)


def test_cancel_stops_a_cache_hit(big_blf, cache):
    open_log(big_blf, cache=cache)
    with pytest.raises(ReadCancelled):
        open_log(big_blf, cancel=lambda: True, cache=cache)
    assert open_log(big_blf, cache=cache).cached  # the entry itself is untouched


def test_prune_removes_leftovers_of_killed_writes(big_blf, cache):
    open_log(big_blf, cache=cache)
    stale = cache.root / ".tmp-left-behind"
    stale.mkdir()
    (stale / "payload.bin").write_bytes(b"x" * 1000)
    os.utime(stale, (1_000_000, 1_000_000))
    fresh = cache.root / ".tmp-running"
    fresh.mkdir()
    assert cache.size() >= 1000 + sum(size for _, size, _ in cache.entries())
    cache.prune()
    assert not stale.exists() and fresh.exists()
    assert len(cache.entries()) == 1


def test_a_rewritten_entry_replaces_the_old_one(big_blf, cache):
    open_log(big_blf, cache=cache)
    stat = big_blf.stat()
    os.utime(big_blf, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))
    open_log(big_blf, cache=cache)
    assert len(cache.entries()) == 1
    assert [item.name for item in cache.root.iterdir() if item.name.startswith(".tmp-")] == []
    assert open_log(big_blf, cache=cache).cached


# -- warm-up -----------------------------------------------------------------------


def test_warm_up_runs_the_kernels():
    from can_toolbox.canlog import warm_up

    warm_up()
