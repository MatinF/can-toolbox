"""Row layout of the trace: top-level frames, the signal rows of the expanded ones, and marker rows.

The trace shows a flat list. Every frame is one top-level row; an expanded frame is followed by one
row per signal; a marker is one row between two frames. This module keeps the mapping between flat
rows and (frame position, child index) without Qt, so the table model only has to answer for the
rows on screen and the cost does not depend on the number of frames.
"""

from __future__ import annotations

import numpy as np

MARKER_ROW = -2  # the child index ``locate`` reports for a marker row (-1 is a frame row)


class TraceLayout:
    """Flat rows of a trace: top-level frames plus the signal rows of the expanded ones.

    Only the expanded frames are stored, as two sorted arrays: ``positions`` (top-level positions)
    and ``counts`` (child rows of each). Two derived arrays make every lookup a binary search:
    ``_before[i]`` is the number of child rows of the first ``i`` expanded frames, and
    ``_starts[i]`` is the flat row of expanded frame ``i``.

    Markers are kept as ``anchors`` (sorted, each in ``0..top_count``): marker ``k`` sits right
    before the frame row of position ``anchors[k]``, after the signal rows of the frame before it.
    ``_gaps[k]`` is the row it would take with no marker above it (``_marker_rows[k] - k``); the
    rows with markers are looked up by removing the markers first.
    """

    def __init__(self, top_count: int = 0) -> None:
        self._top_count = 0
        self._positions = np.empty(0, dtype=np.int64)
        self._counts = np.empty(0, dtype=np.int64)
        self._before = np.zeros(1, dtype=np.int64)
        self._starts = np.empty(0, dtype=np.int64)
        self._anchors = np.empty(0, dtype=np.int64)
        self._marker_rows = np.empty(0, dtype=np.int64)
        self.reset(top_count)

    def reset(self, top_count: int) -> None:
        """Collapse everything, remove the markers and set the number of top-level rows."""
        top_count = int(top_count)
        if top_count < 0:
            raise ValueError(f"top_count must not be negative: {top_count}")
        self._top_count = top_count
        self._anchors = np.empty(0, dtype=np.int64)
        self._set_expanded(np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64))

    @property
    def top_count(self) -> int:
        """Number of top-level rows."""
        return self._top_count

    def grow(self, count: int) -> None:
        """Append ``count`` top-level rows after everything; expanded rows stay as they are.

        A marker could be anchored after the last frame, which the new rows would move it before: the layout
        shows no markers while it grows (``ValueError`` otherwise).
        """
        if count < 0:
            raise ValueError(f"cannot grow by {count} rows")
        if len(self._anchors):
            raise ValueError("a trace with marker rows cannot grow")
        self._top_count += int(count)

    def set_markers(self, anchors: np.ndarray) -> None:
        """Show one marker row per entry of ``anchors`` (sorted ascending, each in ``0..top_count``).

        Marker ``k`` sits right before the frame row of position ``anchors[k]``, after the signal rows
        of the frame before it; ``top_count`` puts it after everything. Equal anchors keep their order.
        Expanding and collapsing keep the markers; :meth:`reset` removes them. ``ValueError`` for an
        unsorted array or an anchor out of range.
        """
        anchors = np.asarray(anchors, dtype=np.int64).reshape(-1)
        if len(anchors) and (int(anchors.min()) < 0 or int(anchors.max()) > self._top_count):
            raise ValueError(f"marker anchors must lie in 0..{self._top_count}")
        if len(anchors) > 1 and bool(np.any(anchors[1:] < anchors[:-1])):
            raise ValueError("marker anchors must be sorted")
        self._anchors = anchors.copy()
        self._place_markers()

    def marker_count(self) -> int:
        """Number of marker rows."""
        return len(self._anchors)

    def marker_index(self, row: int) -> int:
        """The marker shown in flat ``row``, or -1 for a frame or signal row (``IndexError`` out of range)."""
        row = self._check_row(row)
        index = int(np.searchsorted(self._marker_rows, row, side="left"))
        if index < len(self._marker_rows) and int(self._marker_rows[index]) == row:
            return index
        return -1

    def marker_row(self, marker: int) -> int:
        """The flat row of marker ``marker``."""
        marker = int(marker)
        if not 0 <= marker < len(self._anchors):
            raise IndexError(f"marker {marker} is outside 0..{len(self._anchors) - 1}")
        return int(self._marker_rows[marker])

    def row_count(self) -> int:
        """Number of flat rows: ``top_count``, the children of the expanded rows and the markers."""
        return self._top_count + int(self._before[-1]) + len(self._anchors)

    def _check_row(self, row: int) -> int:
        row = int(row)
        if not 0 <= row < self.row_count():
            raise IndexError(f"row {row} is outside 0..{self.row_count() - 1}")
        return row

    def locate(self, row: int) -> tuple[int, int]:
        """Return ``(top position, child index)`` of a flat row; the child index is -1 for a top row.

        A marker row gives ``(its anchor, MARKER_ROW)``: the position of the frame it sits before
        (``top_count`` for a marker after the last frame).

        Raises ``IndexError`` when ``row`` is outside ``0 <= row < row_count()``.
        """
        row = self._check_row(row)
        marker = self.marker_index(row)
        if marker >= 0:
            return int(self._anchors[marker]), MARKER_ROW
        row -= int(np.searchsorted(self._marker_rows, row, side="right"))
        # The expanded frame whose block starts at or before the row (-1 when none does).
        index = int(np.searchsorted(self._starts, row, side="right")) - 1
        if index >= 0:
            start = int(self._starts[index])
            count = int(self._counts[index])
            if row <= start + count:
                return int(self._positions[index]), row - start - 1
        # A top row: every expanded block before ``index + 1`` lies fully above it.
        return row - int(self._before[index + 1]), -1

    def positions_of(self, rows: np.ndarray) -> np.ndarray:
        """Top-level positions behind flat rows (a signal row gives its frame), vectorised ``locate``.

        A marker row gives -1. Every row must satisfy ``0 <= row < row_count()``.
        """
        rows = np.asarray(rows, dtype=np.int64)
        if not len(self._anchors):
            return self._frame_positions(rows)
        found = np.searchsorted(self._marker_rows, rows, side="left")
        is_marker = (found < len(self._marker_rows)) & (
            self._marker_rows[np.minimum(found, len(self._marker_rows) - 1)] == rows)
        inner = np.maximum(rows - np.searchsorted(self._marker_rows, rows, side="right"), 0)
        return np.where(is_marker, -1, self._frame_positions(inner))

    def children_of(self, rows: np.ndarray) -> np.ndarray:
        """Child indexes of flat rows, vectorised ``locate``: -1 for a frame row, ``MARKER_ROW`` for a marker."""
        rows = np.asarray(rows, dtype=np.int64)
        if len(self._anchors):
            found = np.searchsorted(self._marker_rows, rows, side="left")
            is_marker = (found < len(self._marker_rows)) & (
                self._marker_rows[np.minimum(found, len(self._marker_rows) - 1)] == rows)
            inner = np.maximum(rows - np.searchsorted(self._marker_rows, rows, side="right"), 0)
        else:
            is_marker = np.zeros(len(rows), np.bool_)
            inner = rows
        child = np.full(len(rows), -1, np.int64)
        if len(self._starts):
            index = np.searchsorted(self._starts, inner, side="right") - 1
            safe = np.maximum(index, 0)
            inside = (index >= 0) & (inner <= self._starts[safe] + self._counts[safe])
            child = np.where(inside, inner - self._starts[safe] - 1, -1)
        return np.where(is_marker, MARKER_ROW, child)

    def _frame_positions(self, rows: np.ndarray) -> np.ndarray:
        """``positions_of`` for rows counted without markers."""
        index = np.searchsorted(self._starts, rows, side="right") - 1
        if not len(self._starts):
            return rows.copy()
        safe = np.maximum(index, 0)
        inside = (index >= 0) & (rows <= self._starts[safe] + self._counts[safe])
        return np.where(inside, self._positions[safe], rows - self._before[index + 1])

    def row_of(self, position: int) -> int:
        """Return the flat row of a top-level position.

        Raises ``IndexError`` when ``position`` is outside ``0 <= position < top_count``.
        """
        position = self._check_position(position)
        inner = self._inner_row(position)
        return inner + int(np.searchsorted(self._gaps, inner, side="right"))

    def _inner_row(self, position: int) -> int:
        """The row of a top-level position counted without markers."""
        index = int(np.searchsorted(self._positions, position, side="left"))
        return position + int(self._before[index])

    def is_expanded(self, position: int) -> bool:
        """Whether the top-level position currently shows child rows."""
        return self._find(position) >= 0

    def child_count(self, position: int) -> int:
        """Number of child rows shown under a top-level position; 0 when collapsed."""
        index = self._find(position)
        return int(self._counts[index]) if index >= 0 else 0

    def expand(self, position: int, count: int) -> tuple[int, int] | None:
        """Show ``count`` child rows under ``position``.

        Returns the inserted flat rows ``(first, last)``, or ``None`` when ``count`` is 0 (a leaf)
        or the position is already expanded.
        """
        position = self._check_position(position)
        count = int(count)
        if count < 0:
            raise ValueError(f"count must not be negative: {count}")
        if count == 0 or self._find(position) >= 0:
            return None
        index = int(np.searchsorted(self._positions, position, side="left"))
        first = self.row_of(position) + 1
        self._set_expanded(
            np.insert(self._positions, index, position),
            np.insert(self._counts, index, count),
        )
        return first, first + count - 1

    def collapse(self, position: int) -> tuple[int, int] | None:
        """Hide the child rows of ``position``.

        Returns the removed flat rows ``(first, last)``, or ``None`` when it is not expanded.
        """
        position = self._check_position(position)
        index = self._find(position)
        if index < 0:
            return None
        first = self.row_of(position) + 1
        last = first + int(self._counts[index]) - 1
        self._set_expanded(np.delete(self._positions, index), np.delete(self._counts, index))
        return first, last

    def expand_all(self, counts: np.ndarray) -> None:
        """Expand every top-level row; ``counts[i]`` is the child count of position ``i`` (0 = leaf).

        Replaces the current expansion. Builds in O(``top_count``).
        """
        counts = np.asarray(counts)
        if counts.shape != (self._top_count,):
            raise ValueError(f"counts must have shape ({self._top_count},), got {counts.shape}")
        if not np.issubdtype(counts.dtype, np.integer):
            raise TypeError(f"counts must be integers, got {counts.dtype}")
        if counts.size and int(counts.min()) < 0:
            raise ValueError("counts must not be negative")
        positions = np.flatnonzero(counts).astype(np.int64, copy=False)
        self._set_expanded(positions, counts[positions].astype(np.int64))

    def collapse_all(self) -> None:
        """Hide every frame's child rows; the markers stay."""
        self._set_expanded(np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64))

    def expanded_positions(self) -> np.ndarray:
        """Sorted top-level positions that are expanded (a copy)."""
        return self._positions.copy()

    def _check_position(self, position: int) -> int:
        position = int(position)
        if not 0 <= position < self._top_count:
            raise IndexError(f"position {position} is outside 0..{self._top_count - 1}")
        return position

    def _find(self, position: int) -> int:
        """Index of ``position`` in the expanded arrays, or -1."""
        position = self._check_position(position)
        index = int(np.searchsorted(self._positions, position, side="left"))
        if index < len(self._positions) and int(self._positions[index]) == position:
            return index
        return -1

    def _set_expanded(self, positions: np.ndarray, counts: np.ndarray) -> None:
        """Store the expanded frames and rebuild the prefix sums."""
        self._positions = positions
        self._counts = counts
        before = np.zeros(len(counts) + 1, dtype=np.int64)
        np.cumsum(counts, out=before[1:])
        self._before = before
        self._starts = positions + before[:-1]
        self._place_markers()

    def _place_markers(self) -> None:
        """Find the flat row of every marker for the current expansion."""
        anchors = self._anchors
        inner = anchors + self._before[np.searchsorted(self._positions, anchors, side="left")]
        self._gaps = inner
        self._marker_rows = inner + np.arange(len(anchors), dtype=np.int64)
