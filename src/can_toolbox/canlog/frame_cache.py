"""On-disk cache of decoded logs, so opening a log again skips decompression and parsing (Qt-free).

Each cached log is a folder named after the SHA-1 of its resolved path: one raw
column file per :class:`FrameTable` field plus ``meta.json``. An entry is used
only when the log's size and modification time and both format versions match;
anything else is a miss and the log is read again. A damaged entry is never
trusted: the reader rebuilds it and says so in the log's warnings.

Entries are written while the log is read and become visible with an atomic
rename, so a cancelled or failed read leaves nothing behind. Cached columns are
read through a memory map and copied, so no file stays open and entries can be
pruned or cleared while logs are open.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import uuid
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from can_toolbox.canlog.table import FrameTable

# Bump when the folder layout or meta.json changes.
# 2: meta.json carries a CRC-32 per column.
CACHE_FORMAT = 2
# Bump when any reader returns different frames for the same file: cached logs
# written by an older reader are then read again.
READER_VERSION = 1
META = "meta.json"
_TEMPORARY = ".tmp-"
# A temporary folder this old belongs to no running write (a killed process left it).
_STALE_TEMPORARY_S = 3600
# Columns are checked and copied in slices this large, so a cancel is seen quickly.
_SLICE_BYTES = 64 * 1024 * 1024
_COLUMNS = {
    "time_ns": np.int64,
    "arbitration_id": np.uint32,
    "channel": np.uint16,
    "dlc": np.uint8,
    "flags": np.uint8,
    "offsets": np.int64,
    "payload": np.uint8,
}
DEFAULT_LIMIT_BYTES = 5 * 1024**3


def cache_version() -> str:
    """What a cached log must have been written by; a new release always reads logs again."""
    from can_toolbox import __version__

    return f"{READER_VERSION}/{__version__}"


class CacheCorrupt(RuntimeError):
    """A cache entry exists for the log but cannot be trusted."""


class CacheSkipped(RuntimeError):
    """The log is not cached, e.g. because it is larger than the cache may grow."""


@dataclass(frozen=True)
class CachedLog:
    frames: FrameTable
    format: str
    warnings: tuple[str, ...]
    channel_counts: dict[int, int]


def _identity(path: Path, reader_version: str) -> dict:
    stat = path.stat()
    return {
        "cache_format": CACHE_FORMAT,
        "reader_version": reader_version,
        "path": str(path),
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
    }


def channel_counts(channel: np.ndarray) -> dict[int, int]:
    counts = np.bincount(np.asarray(channel, np.int64), minlength=1) if len(channel) else np.zeros(0, np.int64)
    return {int(number): int(count) for number, count in enumerate(counts) if count}


class FrameCache:
    """Cached logs under ``root``, trimmed to ``limit_bytes`` (least recently used first)."""

    def __init__(self, root: Path | str, reader_version: str, limit_bytes: int = DEFAULT_LIMIT_BYTES) -> None:
        self.root = Path(root)
        self.reader_version = reader_version
        self.limit_bytes = max(int(limit_bytes), 0)

    def entry_dir(self, path: Path) -> Path:
        key = os.path.normcase(str(Path(path).resolve()))
        return self.root / hashlib.sha1(key.encode("utf-8")).hexdigest()

    # -- reading -------------------------------------------------------------------

    def load(self, path: Path, channels: frozenset[int] | None = None,
             cancel: Callable[[], bool] | None = None) -> CachedLog | None:
        """The cached frames of ``path`` (only ``channels`` when given), or ``None`` on a miss.

        Every column must match the CRC-32 written with it. Raises :class:`CacheCorrupt`
        when an entry with the right identity is damaged, and ``ReadCancelled`` once
        ``cancel()`` returns true.
        """
        path = Path(path).resolve()
        folder = self.entry_dir(path)
        meta_path = folder / META
        if not meta_path.is_file():
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CacheCorrupt(f"unreadable {META}: {exc}") from exc
        if not isinstance(meta, dict) or meta.get("identity") != _identity(path, self.reader_version):
            return None
        try:
            count = int(meta["frames"])
            payload_size = int(meta["payload_bytes"])
            sizes = {name: count for name in _COLUMNS}
            sizes["offsets"] = count + 1
            sizes["payload"] = payload_size
            maps = {}
            for name, dtype in _COLUMNS.items():
                file = folder / f"{name}.bin"
                expected = sizes[name] * np.dtype(dtype).itemsize
                if not file.is_file() or file.stat().st_size != expected:
                    raise CacheCorrupt(f"column {name} is missing or has the wrong size")
                maps[name] = np.memmap(file, dtype=dtype, mode="r", shape=(sizes[name],)) if sizes[name] else \
                    np.zeros(0, dtype)
            offsets = maps["offsets"]
            if int(offsets[0]) != 0 or int(offsets[-1]) != payload_size or \
                    (count and not bool(np.all(np.diff(offsets) >= 0))):
                raise CacheCorrupt("payload offsets are inconsistent")
            checksums = meta["crc32"]
            for name, column in maps.items():
                if _crc32(column, cancel) != int(checksums[name]):
                    raise CacheCorrupt(f"column {name} does not match its checksum")
            _check_cancel(cancel)
            frames = _copy_table(maps, float(meta["start_time"]), channels)
            _check_cancel(cancel)
            del maps
            counts = {int(key): int(value) for key, value in meta["channel_counts"].items()}
            cached = CachedLog(frames, str(meta["format"]), tuple(str(item) for item in meta["warnings"]), counts)
        except CacheCorrupt:
            raise
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise CacheCorrupt(f"invalid entry: {exc}") from exc
        try:
            os.utime(meta_path)  # least-recently-used order
        except OSError:
            pass
        return cached

    # -- writing -------------------------------------------------------------------

    def writer(self, path: Path) -> CacheWriter:
        return CacheWriter(self, Path(path).resolve())

    def discard(self, path: Path) -> None:
        shutil.rmtree(self.entry_dir(path), ignore_errors=True)

    # -- housekeeping --------------------------------------------------------------

    def entries(self) -> list[tuple[Path, int, float]]:
        """``(folder, bytes, last used)`` of every finished entry."""
        return [(folder, size, used) for folder, size, used, finished in self._folders() if finished]

    def _folders(self) -> list[tuple[Path, int, float, bool]]:
        """Every folder under the root with its size, last use and whether it is a finished entry."""
        if not self.root.is_dir():
            return []
        found = []
        for folder in self.root.iterdir():
            try:
                if not folder.is_dir():
                    continue
                meta = folder / META
                finished = not folder.name.startswith(_TEMPORARY) and meta.is_file()
                size = sum(item.stat().st_size for item in folder.iterdir() if item.is_file())
                used = (meta if finished else folder).stat().st_mtime
            except OSError:  # deleted or locked while listing
                continue
            found.append((folder, size, used, finished))
        return found

    def size(self) -> int:
        """Bytes on disk, leftovers of interrupted writes included."""
        return sum(size for _, size, _, _ in self._folders())

    def prune(self, keep: Path | None = None) -> None:
        """Delete leftovers and least recently used entries until the cache fits; ``keep`` survives."""
        now = time.time()
        folders = []
        for folder, size, used, finished in self._folders():
            if not finished and now - used > _STALE_TEMPORARY_S:
                shutil.rmtree(folder, ignore_errors=True)
            else:
                folders.append((folder, size, used, finished))
        total = sum(size for _, size, _, _ in folders)
        for folder, size, _, finished in sorted(folders, key=lambda item: item[2]):
            if total <= self.limit_bytes:
                break
            if not finished or (keep is not None and folder == keep):
                continue
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists():
                total -= size

    def clear(self) -> None:
        """Delete every entry, including leftovers of interrupted writes."""
        if not self.root.is_dir():
            return
        for folder in self.root.iterdir():
            if folder.is_dir():
                shutil.rmtree(folder, ignore_errors=True)


class CacheWriter:
    """Append frame chunks of one log, then :meth:`commit` or :meth:`abort`."""

    def __init__(self, cache: FrameCache, path: Path) -> None:
        self._cache = cache
        self._path = path
        self._identity = _identity(path, cache.reader_version)
        cache.root.mkdir(parents=True, exist_ok=True)
        self._folder = cache.root / f"{_TEMPORARY}{uuid.uuid4().hex}"
        self._folder.mkdir()
        self._files = {name: open(self._folder / f"{name}.bin", "wb") for name in _COLUMNS}
        self._crc = dict.fromkeys(_COLUMNS, 0)
        self._write("offsets", np.zeros(1, np.int64).tobytes())
        self._frames = 0
        self._payload = 0
        self._bytes = 0
        self._counts = np.zeros(0, np.int64)
        self._start_time: float | None = None
        self._closed = False

    def append(self, table: FrameTable) -> None:
        if not len(table):
            return
        if self._start_time is None:
            self._start_time = table.start_time
        elif table.start_time != self._start_time:
            raise ValueError("Cached chunks must share one start time")
        for name in ("time_ns", "arbitration_id", "channel", "dlc", "flags", "payload"):
            self._write(name, np.ascontiguousarray(getattr(table, name), _COLUMNS[name]).tobytes())
        self._write("offsets", (table.offsets[1:] + self._payload).astype(np.int64).tobytes())
        self._frames += len(table)
        self._payload += len(table.payload)
        self._bytes += table.nbytes
        if self._bytes > self._cache.limit_bytes:
            # A log larger than the whole cache would only evict everything else.
            raise CacheSkipped(f"the log needs more than the {self._cache.limit_bytes / 1024**3:.1f} GB cache limit")
        counts = np.bincount(table.channel.astype(np.int64))
        if len(counts) > len(self._counts):
            counts[: len(self._counts)] += self._counts
            self._counts = counts
        else:
            self._counts[: len(counts)] += counts

    def _write(self, name: str, data: bytes) -> None:
        self._files[name].write(data)
        self._crc[name] = zlib.crc32(data, self._crc[name])

    @property
    def channel_counts(self) -> dict[int, int]:
        return {int(number): int(count) for number, count in enumerate(self._counts) if count}

    def commit(self, start_time: float, format_name: str, warnings: tuple[str, ...]) -> None:
        """Publish the entry; a failure leaves no temporary folder behind."""
        try:
            self._close_files(sync=True)
            if self._start_time is not None and self._start_time != start_time:
                raise ValueError("Cached chunks and the log disagree on the start time")
            meta = {
                "identity": self._identity,
                "frames": self._frames,
                "payload_bytes": self._payload,
                "start_time": start_time,
                "format": format_name,
                "warnings": list(warnings),
                "channel_counts": {str(key): value for key, value in self.channel_counts.items()},
                "crc32": self._crc,
                "written": time.time(),
            }
            # The columns are on disk before meta.json says the entry is complete.
            (self._folder / META).write_text(json.dumps(meta, indent=1), encoding="utf-8")
            target = self._cache.entry_dir(self._path)
            if target.exists():
                # Move the old entry aside first: a locked file can then never leave a half-deleted entry.
                retired = self._cache.root / f"{_TEMPORARY}{uuid.uuid4().hex}"
                os.replace(target, retired)
                shutil.rmtree(retired, ignore_errors=True)
            os.replace(self._folder, target)
        except BaseException:
            self.abort()
            raise
        try:
            self._cache.prune(keep=target)
        except OSError:
            pass  # trimming is housekeeping; the entry itself is written

    def abort(self) -> None:
        self._close_files()
        shutil.rmtree(self._folder, ignore_errors=True)

    def _close_files(self, *, sync: bool = False) -> None:
        if self._closed:
            return
        self._closed = True
        for handle in self._files.values():
            try:
                if sync:
                    handle.flush()
                    os.fsync(handle.fileno())
            finally:
                handle.close()


def _check_cancel(cancel: Callable[[], bool] | None) -> None:
    if cancel is not None and cancel():
        from can_toolbox.canlog.blf import ReadCancelled

        raise ReadCancelled("Reading cancelled")


def _crc32(column: np.ndarray, cancel: Callable[[], bool] | None) -> int:
    """CRC-32 of a column's bytes, slice by slice."""
    data = memoryview(np.ascontiguousarray(column)).cast("B") if len(column) else memoryview(b"")
    crc = 0
    for start in range(0, len(data), _SLICE_BYTES):
        _check_cancel(cancel)
        crc = zlib.crc32(data[start : start + _SLICE_BYTES], crc)
    return crc


def _copy_table(maps: dict[str, np.ndarray], start_time: float, channels: frozenset[int] | None) -> FrameTable:
    """Copy the mapped columns into memory, keeping only ``channels`` when given."""
    if channels is None:
        columns = {name: np.array(column) for name, column in maps.items()}
        return FrameTable(start_time=start_time, **columns)
    view = FrameTable(start_time=start_time, **maps)
    mask = np.isin(np.asarray(maps["channel"]), np.asarray(sorted(channels), np.int64))
    taken = view.take(mask)
    return FrameTable(
        time_ns=np.array(taken.time_ns),
        arbitration_id=np.array(taken.arbitration_id),
        channel=np.array(taken.channel),
        dlc=np.array(taken.dlc),
        flags=np.array(taken.flags),
        offsets=np.array(taken.offsets),
        payload=np.array(taken.payload),
        start_time=start_time,
    )
