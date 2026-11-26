"""Stable sort of trace rows by any column (Qt-free).

The sort is a permutation of positions: ``LogView.rows`` is never reordered. Every key means what the trace
cell of that column shows, and equal keys keep the order of the rows they came from, also when descending.
numpy only at import; the Data kernel needs Numba, which is imported on first use.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

# The column numbers of ``ui/logview/trace.py`` COLUMNS.
TIME, CHANNEL, ID, NAME, DIRECTION, TYPE, DLC, DATA, SOURCE = range(9)


@dataclass(frozen=True)
class TraceSort:
    column: int = TIME
    descending: bool = False

    @property
    def natural(self) -> bool:
        """(Time, ascending): the mode's own order (time order, or fixed-position slot order)."""
        return self.column == TIME and not self.descending

    def clicked(self, column: int) -> TraceSort:
        """Header click: the sorted column flips; Time from another column is natural; another column ascends."""
        if column == self.column:
            return TraceSort(column, not self.descending)
        if column == TIME:
            return TraceSort()
        return TraceSort(column, False)


def sort_positions(
    view, rows: np.ndarray, sort: TraceSort, source_names: Sequence[str] = (), present: np.ndarray | None = None
) -> np.ndarray:
    """A stable permutation (int64) of ``0..len(rows)-1`` putting ``rows`` (frame-table rows of ``view``) in ``sort``
    order; equal keys keep their order in ``rows``, also descending. ``natural`` gives ``arange``. ValueError for an
    unknown column.

    ``present`` (fixed position) marks the rows that show a frame at the cursor; the others have an empty cell in the
    columns that read the frame (every one but Channel, ID and Name), so they rank below every frame there (first
    ascending, last descending) and keep their order among themselves."""
    if not isinstance(sort.column, (int, np.integer)) or not TIME <= sort.column <= SOURCE:
        raise ValueError(f"unknown trace column {sort.column!r}")
    rows = np.asarray(rows, np.int64)
    count = len(rows)
    if sort.natural or count < 2:
        return np.arange(count, dtype=np.int64)
    blank = None
    if present is not None and sort.column not in (CHANNEL, ID, NAME):
        shown = np.asarray(present, bool)
        if len(shown) == count and not shown.all():
            blank = ~shown
    if sort.column == DATA:
        if blank is None:
            return _data_positions(view.frames, rows, sort.descending)
        keep = np.flatnonzero(~blank)
        inner = keep[_data_positions(view.frames, rows[keep], sort.descending)] if len(keep) else keep
        empty = np.flatnonzero(blank)
        return np.concatenate([inner, empty] if sort.descending else [empty, inner]).astype(np.int64)
    rank = _ranks(view, rows, sort.column, source_names)
    if blank is not None:
        rank = rank.copy()
        rank[blank] = (rank[~blank].min() - 1) if (~blank).any() else 0
    return np.argsort(-rank if sort.descending else rank, kind="stable").astype(np.int64)


def _ranks(view, rows: np.ndarray, column: int, source_names: Sequence[str]) -> np.ndarray:
    """int64 keys of the cell of ``column`` for every row: equal cells share a key, larger cells have a larger one."""
    from can_toolbox.canlog.table import FLAG_ERROR, FLAG_EXTENDED, FLAG_RX

    frames = view.frames
    if column == TIME:
        return frames.time_ns[rows].astype(np.int64)
    if column == CHANNEL:
        return frames.channel[rows].astype(np.int64)
    if column == ID:
        flags = frames.flags[rows]
        key = frames.arbitration_id[rows].astype(np.int64) * 2 + ((flags & FLAG_EXTENDED) != 0)
        key[(flags & FLAG_ERROR) != 0] = -1
        return key
    if column == NAME:
        return _name_ranks(view, rows)
    if column == DIRECTION:
        return ((frames.flags[rows] & FLAG_RX) == 0).astype(np.int64)  # Rx before Tx
    if column == TYPE:
        from can_toolbox.canlog.view import frame_type

        values, inverse = np.unique(frames.flags[rows], return_inverse=True)
        return _text_ranks([frame_type(int(value)) for value in values], inverse.reshape(-1), str)
    if column == DLC:
        return frames.dlc[rows].astype(np.int64)
    names = list(source_names)
    sources = getattr(view, "sources", None)
    if sources is None:
        return np.zeros(len(rows), np.int64)  # one source: every cell is the same
    index = np.asarray(sources, np.int64)[rows]
    texts = names + [""]
    # A source number outside the names shows an empty cell.
    index = np.where((index >= 0) & (index < len(names)), index, len(names))
    return _text_ranks(texts, index, str)


def _text_ranks(texts: list[str], index: np.ndarray, key) -> np.ndarray:
    """Rank of ``texts[index[i]]`` when the texts are ordered by ``key``; equal texts rank alike."""
    order = sorted(range(len(texts)), key=lambda number: key(texts[number]))
    rank_of = np.zeros(len(texts), np.int64)
    rank = -1
    previous = None
    for number in order:
        current = key(texts[number])
        if current != previous:
            rank += 1
            previous = current
        rank_of[number] = rank
    return rank_of[index]


def _casefold_key(text: str) -> tuple[str, str]:
    return text.casefold(), text


def _name_ranks(view, rows: np.ndarray) -> np.ndarray:
    from can_toolbox.canlog.table import FLAG_ERROR

    # One name per distinct (channel, ID, IDE): the codes view.pair_codes already holds, never one lookup per frame.
    codes = np.asarray(view.pair_codes)[rows]
    unique, first, inverse = np.unique(codes, return_index=True, return_inverse=True)
    texts = [view.message_name(int(rows[position])) for position in first]
    texts.append("Error Frame")
    index = inverse.reshape(-1).astype(np.int64)
    index[(view.frames.flags[rows] & FLAG_ERROR) != 0] = len(unique)
    return _text_ranks(texts, index, _casefold_key)


_DATA_KERNEL = None


def _data_kernel():
    """The compiled stable merge sort, built on first use (so importing this module never loads Numba)."""
    global _DATA_KERNEL
    if _DATA_KERNEL is None:
        from can_toolbox.canlog.jit import njit

        @njit
        def data_order(starts, lengths, payload, descending):
            count = len(starts)
            order = np.arange(count)
            other = np.empty(count, np.int64)
            width = 1
            while width < count:
                for low in range(0, count, 2 * width):
                    middle = min(low + width, count)
                    high = min(low + 2 * width, count)
                    left = low
                    right = middle
                    out = low
                    while left < middle and right < high:
                        # Take the right element only when it is strictly before (ascending) or strictly after
                        # (descending) the left one, so equal data keep their order.
                        if descending:
                            x = order[left]
                            y = order[right]
                        else:
                            x = order[right]
                            y = order[left]
                        shared = min(lengths[x], lengths[y])
                        result = 0
                        for at in range(shared):
                            p = payload[starts[x] + at]
                            q = payload[starts[y] + at]
                            if p != q:
                                result = -1 if p < q else 1
                                break
                        if result == 0:
                            result = -1 if lengths[x] < lengths[y] else (1 if lengths[x] > lengths[y] else 0)
                        if result < 0:
                            other[out] = order[right]
                            right += 1
                        else:
                            other[out] = order[left]
                            left += 1
                        out += 1
                    while left < middle:
                        other[out] = order[left]
                        left += 1
                        out += 1
                    while right < high:
                        other[out] = order[right]
                        right += 1
                        out += 1
                order, other = other, order
                width *= 2
            return order

        _DATA_KERNEL = data_order
    return _DATA_KERNEL


def _data_positions(frames, rows: np.ndarray, descending: bool) -> np.ndarray:
    starts = np.ascontiguousarray(frames.offsets[rows], dtype=np.int64)
    lengths = np.ascontiguousarray(frames.lengths()[rows], dtype=np.int64)
    payload = np.ascontiguousarray(frames.payload, dtype=np.uint8)
    return np.asarray(_data_kernel()(starts, lengths, payload, bool(descending)), np.int64)
