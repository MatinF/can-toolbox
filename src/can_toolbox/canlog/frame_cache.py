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
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from can_toolbox.canlog.table import FrameTable

# Bump when the folder layout or meta.json changes.
CACHE_FORMAT = 1
META = "meta.json"
_TEMPORARY = ".tmp-"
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


class CacheCorrupt(RuntimeError):
    """A cache entry exists for the log but cannot be trusted."""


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

    def load(self, path: Path, channels: frozenset[int] | None = None) -> CachedLog | None:
        """The cached frames of ``path`` (only ``channels`` when given), or ``None`` on a miss.

        Raises :class:`CacheCorrupt` when an entry with the right identity is damaged.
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
            frames = _copy_table(maps, float(meta["start_time"]), channels)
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
        if not self.root.is_dir():
            return []
        found = []
        for folder in self.root.iterdir():
            meta = folder / META
            if not folder.is_dir() or folder.name.startswith(_TEMPORARY) or not meta.is_file():
                continue
            size = sum(item.stat().st_size for item in folder.iterdir() if item.is_file())
            found.append((folder, size, meta.stat().st_mtime))
        return found

    def size(self) -> int:
        return sum(size for _, size, _ in self.entries())

    def prune(self, keep: Path | None = None) -> None:
        """Delete least recently used entries until the cache fits its limit; ``keep`` survives."""
        entries = sorted(self.entries(), key=lambda item: item[2])
        total = sum(size for _, size, _ in entries)
        for folder, size, _ in entries:
            if total <= self.limit_bytes:
                break
            if keep is not None and folder == keep:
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
        self._files["offsets"].write(np.zeros(1, np.int64).tobytes())
        self._frames = 0
        self._payload = 0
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
            self._files[name].write(np.ascontiguousarray(getattr(table, name), _COLUMNS[name]).tobytes())
        self._files["offsets"].write((table.offsets[1:] + self._payload).astype(np.int64).tobytes())
        self._frames += len(table)
        self._payload += len(table.payload)
        counts = np.bincount(table.channel.astype(np.int64))
        if len(counts) > len(self._counts):
            counts[: len(self._counts)] += self._counts
            self._counts = counts
        else:
            self._counts[: len(counts)] += counts

    @property
    def channel_counts(self) -> dict[int, int]:
        return {int(number): int(count) for number, count in enumerate(self._counts) if count}

    def commit(self, start_time: float, format_name: str, warnings: tuple[str, ...]) -> None:
        """Publish the entry; a failure leaves the previous state and no temporary folder."""
        try:
            self._close_files()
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
                "written": time.time(),
            }
            (self._folder / META).write_text(json.dumps(meta, indent=1), encoding="utf-8")
            target = self._cache.entry_dir(self._path)
            if target.exists():
                shutil.rmtree(target)
            os.replace(self._folder, target)
        except BaseException:
            self.abort()
            raise
        self._cache.prune(keep=target)

    def abort(self) -> None:
        self._close_files()
        shutil.rmtree(self._folder, ignore_errors=True)

    def _close_files(self) -> None:
        if self._closed:
            return
        self._closed = True
        for handle in self._files.values():
            handle.close()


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
