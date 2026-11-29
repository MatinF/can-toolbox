"""A :class:`LogView` that grows while a capture runs (Qt-free).

:meth:`LiveView.extend` takes the capture's newest snapshot, which only ever adds frames at the end, and
does work for the new frames alone: pair codes, message names, the filter, message statistics, the latest
frame of every message and the bits sent on every channel. Nothing is proportional to the whole capture except
a filter change (:meth:`LiveView.apply`) and the rare appearance of a new message, which renumbers the codes once.

Rows are in arrival order, which is time order except for the few late frames a capture counts and keeps; for
those ``row_times`` is not monotonic, so :meth:`position_at_time` can be off by a late frame.
"""

from __future__ import annotations

import numpy as np

from can_toolbox.canlog.busstats import slice_bits
from can_toolbox.canlog.decode import keys_of
from can_toolbox.canlog.table import FrameTable
from can_toolbox.canlog.view import FrameFilter, LogView, MessageStats, _pair_keys, _split_pair


class _Growing:
    """An append-only numpy array with amortised appends; :attr:`view` is the used part."""

    def __init__(self, dtype, capacity: int = 1024) -> None:
        self._data = np.empty(capacity, dtype)
        self._n = 0

    @property
    def view(self) -> np.ndarray:
        return self._data[: self._n]

    def append(self, values: np.ndarray) -> None:
        end = self._n + len(values)
        if end > len(self._data):
            grown = np.empty(max(end, 2 * len(self._data)), self._data.dtype)
            grown[: self._n] = self._data[: self._n]
            self._data = grown
        self._data[self._n: end] = values
        self._n = end

    def reset(self, values: np.ndarray) -> None:
        self._n = 0
        self.append(values)

    def astype(self, dtype) -> None:
        self._data = self._data.astype(dtype)


class _LiveLog:
    """The ``FrameSet`` a LogView reads: the current snapshot and the capture's notes."""

    def __init__(self, frames: FrameTable) -> None:
        self.frames = frames
        self.warnings: tuple[str, ...] = ()


class LiveView(LogView):
    def __init__(self, database=None, start_time: float = 0.0) -> None:
        self._live = _LiveLog(FrameTable.empty(start_time))
        super().__init__(self._live, database)
        self._count = 0
        self._index = np.arange(1024, dtype=np.int64)
        self._pairs_buffer = _Growing(np.int64)
        self._codes_buffer = _Growing(np.uint16)
        self._rows_buffer = _Growing(np.int64)
        self._times_buffer = _Growing(np.int64)
        self._plain = True  # no filter: rows is order
        # pair -> [count, first_ns, last_ns, gap_min_ns, gap_max_ns, gap_sum_ns, last_row]
        self._stats: dict[int, list[int]] = {}
        self._latest: dict[int, int] = {}
        self.channel_bits: dict[int, tuple[int, int]] = {}

    # -- growing

    def extend(self, frames: FrameTable) -> np.ndarray:
        """Take the capture's newest snapshot (the old one plus frames at the end). Returns the new frame-table
        rows that pass the filter, in order."""
        old, count = self._count, len(frames)
        if count < old:
            raise ValueError("A live view only grows: the snapshot has fewer frames than before.")
        self._live.frames = self.frames = frames
        if count == old:
            return np.zeros(0, np.int64)
        if count > len(self._index):
            size = len(self._index)
            while size < count:
                size *= 2
            self._index = np.arange(size, dtype=np.int64)
        self._count = count
        self.order = self._index[:count]
        self.order_times = frames.time_ns
        new_pairs = _pair_keys(frames.channel[old:count], frames.arbitration_id[old:count], frames.flags[old:count])
        self._pairs_buffer.append(new_pairs)
        self._pairs = self._pairs_buffer.view
        self._add_codes(new_pairs)
        self._add_bits(old, count)
        new_rows = self.order[old:count]
        if self._plain:
            kept = new_rows
            self.rows = self.order
            self.row_times = frames.time_ns
        else:
            kept = new_rows[self.filter.mask(frames, new_rows, self._names)]
            self._rows_buffer.append(kept)
            self._times_buffer.append(frames.time_ns[kept])
            self.rows = self._rows_buffer.view
            self.row_times = self._times_buffer.view
        self._add_statistics(kept)
        self._add_latest(kept)
        return kept

    def _add_codes(self, new_pairs: np.ndarray) -> None:
        unseen = np.setdiff1d(np.unique(new_pairs), self.pair_values)
        if len(unseen):
            merged = np.union1d(self.pair_values, unseen)
            if len(merged) > 0xFFFF and self._codes_buffer.view.dtype == np.uint16:
                self._codes_buffer.astype(np.uint32)
            if len(self._codes_buffer.view):
                remap = np.searchsorted(merged, self.pair_values).astype(self._codes_buffer.view.dtype)
                codes = self._codes_buffer.view
                codes[:] = remap[codes]
            self.pair_values = merged
            database = self.database
            for pair in unseen.tolist():
                channel, key = _split_pair(pair)
                name = database.message_name(key, channel) if database else ""
                if name:
                    self._names[(channel, key)] = name
        codes = np.searchsorted(self.pair_values, new_pairs).astype(self._codes_buffer.view.dtype)
        self._codes_buffer.append(codes)
        self.pair_codes = self._codes_buffer.view

    def _add_bits(self, start: int, end: int) -> None:
        frames = self.frames
        nominal, fast = slice_bits(frames, start, end)
        channels = frames.channel[start:end]
        for channel in np.unique(channels).tolist():
            here = channels == channel
            before = self.channel_bits.get(channel, (0, 0))
            self.channel_bits[channel] = (before[0] + int(nominal[here].sum(dtype=np.int64)),
                                          before[1] + int(fast[here].sum(dtype=np.int64)))

    def _add_latest(self, rows: np.ndarray) -> None:
        """The newest kept frame of every channel and ID, error and remote frames included (fixed position)."""
        if not len(rows):
            return
        pairs = self._pairs[rows][::-1]
        unique, first_from_end = np.unique(pairs, return_index=True)
        for pair, offset in zip(unique.tolist(), first_from_end.tolist()):
            self._latest[pair] = int(rows[len(rows) - 1 - offset])

    def _add_statistics(self, rows: np.ndarray) -> None:
        if not len(rows):
            return
        frames = self.frames
        data = rows[keys_of(frames.arbitration_id[rows], frames.flags[rows]) >= 0]
        if not len(data):
            return
        pairs = self._pairs[data]
        times = frames.time_ns[data]
        order = np.lexsort((times, pairs))
        data, pairs, times = data[order], pairs[order], times[order]
        bounds = np.flatnonzero(np.diff(pairs)) + 1
        for first, last in zip(np.concatenate(([0], bounds)).tolist(), np.concatenate((bounds, [len(pairs)])).tolist()):
            pair = int(pairs[first])
            span = times[first:last]
            row = int(data[last - 1])  # the group is sorted by time, ties in arrival order
            entry = self._stats.get(pair)
            gaps = np.diff(span) if entry is None else np.diff(np.concatenate(([entry[2]], span)))
            if entry is None:
                entry = [0, int(span[0]), int(span[-1]), 0, 0, 0, row]
                self._stats[pair] = entry
                low = int(gaps.min()) if len(gaps) else None
                high = int(gaps.max()) if len(gaps) else None
                entry[3], entry[4] = (low if low is not None else -1), (high if high is not None else -1)
            elif len(gaps):
                entry[3] = int(gaps.min()) if entry[3] < 0 else min(entry[3], int(gaps.min()))
                entry[4] = max(entry[4], int(gaps.max()))
            entry[0] += len(span)
            entry[2] = int(span[-1])
            entry[5] += int(gaps.sum()) if len(gaps) else 0
            entry[6] = row

    # -- what the base class computes from the whole table

    @property
    def origin_ns(self) -> int:
        return int(self.frames.time_ns[0]) if self._count else 0

    def apply(self, frame_filter: FrameFilter) -> np.ndarray:
        """Filter the whole capture so far (once); frames that arrive later are filtered by :meth:`extend`."""
        if frame_filter.frames is not None:
            raise ValueError("A signal condition applies to a finished log, not to a running capture.")
        self.filter = frame_filter
        self._plain = frame_filter == FrameFilter()
        self._stats.clear()
        self._latest.clear()
        if self._plain:
            self.rows = self.order
            self.row_times = self.frames.time_ns
            kept = self.order
        else:
            kept = self.order[frame_filter.mask(self.frames, self.order, self._names)]
            self._rows_buffer.reset(kept)
            self._times_buffer.reset(self.frames.time_ns[kept])
            self.rows = self._rows_buffer.view
            self.row_times = self._times_buffer.view
        self._add_statistics(kept)
        self._add_latest(kept)
        return self.rows

    def latest_rows(self) -> tuple[np.ndarray, np.ndarray]:
        """``(pairs, rows)``: the newest frame of every channel and ID that passes the filter, pairs ascending."""
        pairs = np.fromiter(sorted(self._latest), np.int64, len(self._latest))
        rows = np.fromiter((self._latest[int(pair)] for pair in pairs), np.int64, len(pairs))
        return pairs, rows

    def statistics(self) -> list[MessageStats]:
        origin = self.origin_ns
        result = []
        for pair in sorted(self._stats):
            count, first, last, low, high, total, _ = self._stats[pair]
            channel, key = _split_pair(pair)
            result.append(MessageStats(
                channel=channel, key=key, name=self._names.get((channel, key), ""), count=count,
                first_s=(first - origin) / 1e9, last_s=(last - origin) / 1e9,
                cycle_min_ms=low / 1e6 if count > 1 else None,
                cycle_avg_ms=total / (count - 1) / 1e6 if count > 1 else None,
                cycle_max_ms=high / 1e6 if count > 1 else None))
        return result
