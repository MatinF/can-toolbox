"""Row layout of the trace: top-level frames plus the signal rows of the expanded ones.

The trace shows a flat list. Every frame is one top-level row; an expanded frame is followed by one
row per signal. This module keeps the mapping between flat rows and (frame position, child index)
without Qt, so the table model only has to answer for the rows on screen and the cost does not
depend on the number of frames.
"""

from __future__ import annotations

import numpy as np


class TraceLayout:
    """Flat rows of a trace: top-level frames plus the signal rows of the expanded ones.

    Only the expanded frames are stored, as two sorted arrays: ``positions`` (top-level positions)
    and ``counts`` (child rows of each). Two derived arrays make every lookup a binary search:
    ``_before[i]`` is the number of child rows of the first ``i`` expanded frames, and
    ``_starts[i]`` is the flat row of expanded frame ``i``.
    """

    def __init__(self, top_count: int = 0) -> None:
        self._top_count = 0
        self._positions = np.empty(0, dtype=np.int64)
        self._counts = np.empty(0, dtype=np.int64)
        self._before = np.zeros(1, dtype=np.int64)
        self._starts = np.empty(0, dtype=np.int64)
        self.reset(top_count)

    def reset(self, top_count: int) -> None:
        """Collapse everything and set the number of top-level rows."""
        top_count = int(top_count)
        if top_count < 0:
            raise ValueError(f"top_count must not be negative: {top_count}")
        self._top_count = top_count
        self._set_expanded(np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64))

    @property
    def top_count(self) -> int:
        """Number of top-level rows."""
        return self._top_count

    def row_count(self) -> int:
        """Number of flat rows: ``top_count`` plus the children of the expanded rows."""
        return self._top_count + int(self._before[-1])

    def locate(self, row: int) -> tuple[int, int]:
        """Return ``(top position, child index)`` of a flat row; the child index is -1 for a top row.

        Raises ``IndexError`` when ``row`` is outside ``0 <= row < row_count()``.
        """
        row = int(row)
        if not 0 <= row < self.row_count():
            raise IndexError(f"row {row} is outside 0..{self.row_count() - 1}")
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

        Every row must satisfy ``0 <= row < row_count()``.
        """
        rows = np.asarray(rows, dtype=np.int64)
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
        first = position + int(self._before[index]) + 1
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
        first = int(self._starts[index]) + 1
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
