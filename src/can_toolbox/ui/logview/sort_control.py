"""The trace's sort: its state, the worker that sorts, and the map between trace positions and view positions.

The sort is only a display permutation of the rows the trace lists (``LogView.rows``, or the fixed-position
slots at the cursor); ``LogView.rows`` itself stays in time order for export, statistics and Find. Until a
sort has finished the trace shows the natural order, so a long log never waits on the sort.
"""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QObject, Qt

from can_toolbox.canlog.trace_sort import TIME, TraceSort
from can_toolbox.ui.logview.tasks import Task


class TraceSortController(QObject):
    """The trace's sort: state, the worker that sorts, and the map between trace positions and view positions."""

    def __init__(self, window) -> None:
        super().__init__(window)
        self.window = window
        self.sort = TraceSort()  # current state; TraceSort() at start and after New/Open Workspace
        self.worker: Task | None = None
        self._generation = 0
        self._order: np.ndarray | None = None
        self._inverse: np.ndarray | None = None
        header = window.trace.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.sectionClicked.connect(self.header_clicked)
        self._show_indicator()

    # -- state -----------------------------------------------------------------------

    def header_clicked(self, column: int) -> None:
        """A header was clicked: the sort follows (see ``TraceSort.clicked``) and the window lists the trace again."""
        self.sort = self.sort.clicked(int(column))
        self._show_indicator()
        self.window._apply_filter()

    def reset(self) -> None:
        """Back to the natural order, with no worker running."""
        self.invalidate()
        self.sort = TraceSort()
        self._show_indicator()

    def invalidate(self) -> None:
        """The rows the trace lists are changing: drop the order and any sort in flight (``request`` starts anew)."""
        self._cancel()
        self._order = self._inverse = None

    def _show_indicator(self) -> None:
        """Chronological natural: the arrow on Time; fixed natural: no arrow; otherwise the sorted column."""
        header = self.window.trace.horizontalHeader()
        if self.sort.natural:
            column = -1 if self.window.filters.mode() == "fixed" else TIME
            order = Qt.SortOrder.AscendingOrder
        else:
            column = self.sort.column
            order = Qt.SortOrder.DescendingOrder if self.sort.descending else Qt.SortOrder.AscendingOrder
        header.setSortIndicator(column, order)

    # -- the permutation ---------------------------------------------------------------

    def order(self) -> np.ndarray | None:
        """Permutation of the base rows on screen; ``None`` = natural or still being worked out."""
        return self._order

    def trace_position(self, base_position: int) -> int:
        """Position in the trace of the row at ``base_position`` of the base rows (``view.rows``, or a fixed slot)."""
        if self._order is None:
            return base_position
        if self._inverse is None:
            self._inverse = np.empty(len(self._order), np.int64)
            self._inverse[self._order] = np.arange(len(self._order), dtype=np.int64)
        return int(self._inverse[base_position])

    def arrange(self, rows, present=None):
        """``(rows, present)`` in the trace order (unchanged while there is none)."""
        if self._order is None or len(self._order) != len(rows):
            return rows, present
        return rows[self._order], None if present is None else np.asarray(present)[self._order]

    def request(self, view, base_rows, present=None) -> None:
        """Start a sort of ``base_rows`` (the natural order the trace was just given); an older result is dropped."""
        self.invalidate()
        self._show_indicator()
        if self.sort.natural or not len(base_rows):
            return
        sort = self.sort
        names = list(self.window.model.source_names)
        generation = self._generation
        rows = np.asarray(base_rows, np.int64)
        shown = None if present is None else np.asarray(present, bool).copy()

        def work(_task):
            from can_toolbox.canlog.trace_sort import sort_positions

            return sort_positions(view, rows, sort, names, shown)

        worker = Task(work)
        worker.succeeded.connect(lambda order: self._done(worker, generation, view, rows, order))
        worker.failed.connect(lambda message: self._failed(worker, generation, message))
        self.worker = worker
        self.window._set_status("Sorting the trace…")
        worker.start()

    # -- worker ------------------------------------------------------------------------

    def _done(self, worker, generation: int, view, rows, order) -> None:
        if worker is not self.worker or generation != self._generation:
            return
        self._release(worker)
        if self.window.view is not view:
            return
        if len(order) != len(rows):
            return
        self._order = order
        self.window._show_sorted_trace()

    def _failed(self, worker, generation: int, message: str) -> None:
        if worker is not self.worker or generation != self._generation:
            return
        self._release(worker)
        self.sort = TraceSort()
        self._show_indicator()
        self.window._set_status("Cannot sort the trace: {error}", error=message)

    def _cancel(self) -> None:
        """Stop a running sort; its thread is kept until it ends."""
        self._generation += 1
        old, self.worker = self.worker, None
        if old is not None and old.isRunning():
            old.cancelled.set()
            self._retire(old)

    def _release(self, worker) -> None:
        self.worker = None
        if worker.isRunning():
            self._retire(worker)

    def _retire(self, worker) -> None:
        retired = self.window._retired
        retired.append(worker)
        worker.finished.connect(lambda: retired.remove(worker) if worker in retired else None)
