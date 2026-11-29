"""TraceLayout: flat row mapping of the trace, checked against a naive reference (no Qt)."""

from __future__ import annotations

import ast
import random
import time
from pathlib import Path

import numpy as np
import pytest

from can_toolbox.ui.logview import trace_layout
from can_toolbox.ui.logview.trace_layout import MARKER_ROW, TraceLayout


class Reference:
    """Naive list-based layout: rebuilds the whole flat list after every change."""

    def __init__(self, top_count: int) -> None:
        self.top_count = top_count
        self.expanded: dict[int, int] = {}

    def flat(self) -> list[tuple[int, int]]:
        rows: list[tuple[int, int]] = []
        for position in range(self.top_count):
            rows.append((position, -1))
            rows.extend((position, child) for child in range(self.expanded.get(position, 0)))
        return rows

    def expand(self, position: int, count: int):
        if count == 0 or position in self.expanded:
            return None
        before = self.flat().index((position, -1))
        self.expanded[position] = count
        return before + 1, before + count

    def collapse(self, position: int):
        if position not in self.expanded:
            return None
        before = self.flat().index((position, -1))
        count = self.expanded.pop(position)
        return before + 1, before + count

    def expand_all(self, counts) -> None:
        self.expanded = {i: int(c) for i, c in enumerate(counts) if c > 0}


def assert_same(layout: TraceLayout, ref: Reference) -> None:
    flat = ref.flat()
    assert layout.top_count == ref.top_count
    assert layout.row_count() == len(flat)
    assert layout.expanded_positions().tolist() == sorted(ref.expanded)
    for row, expected in enumerate(flat):
        assert layout.locate(row) == expected, row
        if expected[1] == -1:
            assert layout.row_of(expected[0]) == row
    for position in range(ref.top_count):
        assert layout.is_expanded(position) == (position in ref.expanded)
        assert layout.child_count(position) == ref.expanded.get(position, 0)


def test_module_does_not_import_qt():
    tree = ast.parse(Path(trace_layout.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert imported == {"__future__", "numpy"}


def test_random_operations_match_the_reference():
    rng = random.Random(20261125)
    layout = TraceLayout()
    ref = Reference(0)
    operations = 0
    for round_number in range(8):
        top_count = rng.choice([0, 1, 2, 7, 40, 150]) if round_number else 40
        layout.reset(top_count)
        ref = Reference(top_count)
        assert_same(layout, ref)
        for _ in range(300):
            operations += 1
            action = rng.random()
            if top_count == 0:
                break
            position = rng.randrange(top_count)
            if action < 0.4:
                count = rng.choice([0, 1, 1, 2, 5, 12])
                assert layout.expand(position, count) == ref.expand(position, count)
            elif action < 0.75:
                assert layout.collapse(position) == ref.collapse(position)
            elif action < 0.8:
                counts = np.array([rng.choice([0, 0, 1, 3, 8]) for _ in range(top_count)], dtype=np.int64)
                layout.expand_all(counts)
                ref.expand_all(counts)
            elif action < 0.85:
                layout.reset(top_count)
                ref = Reference(top_count)
            else:
                assert layout.is_expanded(position) == (position in ref.expanded)
                assert layout.child_count(position) == ref.expanded.get(position, 0)
                if rng.random() < 0.5:
                    row = rng.randrange(layout.row_count())
                    assert layout.locate(row) == ref.flat()[row]
                else:
                    assert layout.row_of(position) == ref.flat().index((position, -1))
            if operations % 10 == 0:
                assert_same(layout, ref)
        assert_same(layout, ref)
    assert operations >= 2000


def test_empty_layout():
    layout = TraceLayout()
    assert layout.top_count == 0
    assert layout.row_count() == 0
    assert layout.expanded_positions().size == 0
    layout.reset(0)
    layout.expand_all(np.empty(0, dtype=np.int64))
    assert layout.row_count() == 0
    for call in (layout.locate, layout.row_of, layout.is_expanded, layout.child_count, layout.collapse):
        with pytest.raises(IndexError):
            call(0)
    with pytest.raises(IndexError):
        layout.expand(0, 1)


def test_reset_collapses_everything_and_changes_the_size():
    layout = TraceLayout(5)
    layout.expand(2, 3)
    assert layout.row_count() == 8
    layout.reset(4)
    assert layout.top_count == 4
    assert layout.row_count() == 4
    assert not layout.is_expanded(2)
    assert layout.expanded_positions().size == 0
    with pytest.raises(ValueError):
        layout.reset(-1)


def test_expand_and_collapse_report_flat_rows():
    layout = TraceLayout(5)
    assert layout.expand(1, 2) == (2, 3)
    assert layout.expand(3, 4) == (6, 9)  # position 3 sits on row 5
    assert layout.expand(0, 1) == (1, 1)
    assert layout.row_count() == 12
    assert layout.collapse(3) == (7, 10)  # position 3 moved to row 6 after expanding position 0
    assert layout.collapse(0) == (1, 1)
    assert layout.row_count() == 7
    assert layout.locate(3) == (1, 1)


def test_expand_last_row():
    layout = TraceLayout(3)
    assert layout.expand(2, 3) == (3, 5)
    assert layout.row_count() == 6
    assert [layout.locate(row) for row in range(6)] == [(0, -1), (1, -1), (2, -1), (2, 0), (2, 1), (2, 2)]
    assert layout.row_of(2) == 2
    with pytest.raises(IndexError):
        layout.locate(6)


def test_collapse_first_row():
    layout = TraceLayout(3)
    layout.expand(0, 2)
    layout.expand(1, 1)
    assert layout.collapse(0) == (1, 2)
    assert layout.row_count() == 4
    assert layout.row_of(1) == 1
    assert layout.locate(2) == (1, 0)
    assert layout.locate(3) == (2, -1)


def test_expand_with_zero_count_changes_nothing():
    layout = TraceLayout(3)
    assert layout.expand(1, 0) is None
    assert not layout.is_expanded(1)
    assert layout.row_count() == 3
    assert layout.collapse(1) is None


def test_double_expand_and_double_collapse():
    layout = TraceLayout(4)
    assert layout.expand(1, 2) == (2, 3)
    assert layout.expand(1, 5) is None
    assert layout.child_count(1) == 2
    assert layout.row_count() == 6
    assert layout.collapse(1) == (2, 3)
    assert layout.collapse(1) is None
    assert layout.row_count() == 4


def test_expand_rejects_a_negative_count():
    layout = TraceLayout(2)
    with pytest.raises(ValueError):
        layout.expand(0, -1)


def test_out_of_range_access_raises_index_error():
    layout = TraceLayout(3)
    layout.expand(1, 2)
    for row in (-1, 5, 100):
        with pytest.raises(IndexError):
            layout.locate(row)
    for position in (-1, 3, 100):
        with pytest.raises(IndexError):
            layout.row_of(position)
        with pytest.raises(IndexError):
            layout.is_expanded(position)
        with pytest.raises(IndexError):
            layout.child_count(position)
        with pytest.raises(IndexError):
            layout.expand(position, 1)
        with pytest.raises(IndexError):
            layout.collapse(position)
    assert layout.locate(4) == (2, -1)


def test_expand_all_validates_counts():
    layout = TraceLayout(3)
    with pytest.raises(ValueError):
        layout.expand_all(np.array([1, 2], dtype=np.int64))
    with pytest.raises(ValueError):
        layout.expand_all(np.array([1, -1, 0], dtype=np.int64))
    with pytest.raises(TypeError):
        layout.expand_all(np.array([1.0, 2.0, 0.0]))
    assert layout.row_count() == 3


def test_expand_all_replaces_the_expansion_and_leaves_leaves_closed():
    layout = TraceLayout(4)
    layout.expand(0, 9)
    layout.expand_all(np.array([0, 2, 0, 1], dtype=np.uint16))
    assert layout.expanded_positions().tolist() == [1, 3]
    assert layout.row_count() == 7
    assert not layout.is_expanded(0)
    assert layout.expand(0, 1) == (1, 1)  # still usable afterwards
    layout.expand_all(np.zeros(4, dtype=np.int64))
    assert layout.row_count() == 4
    assert layout.expanded_positions().size == 0


def test_expanded_positions_is_a_copy():
    layout = TraceLayout(3)
    layout.expand(1, 1)
    layout.expanded_positions()[0] = 0
    assert layout.expanded_positions().tolist() == [1]


def test_expand_all_with_a_million_rows():
    rng = np.random.default_rng(7)
    top_count = 1_000_000
    counts = rng.choice(np.array([0, 0, 1, 3, 17], dtype=np.int64), size=top_count)
    layout = TraceLayout(top_count)

    started = time.perf_counter()
    layout.expand_all(counts)
    elapsed = time.perf_counter() - started
    print(f"expand_all(1M) took {elapsed:.4f} s")
    assert elapsed < 2.0

    # row_of(p) == p + sum(counts[:p]); children of p follow it.
    cumulative = np.concatenate(([0], np.cumsum(counts)))
    assert layout.row_count() == top_count + int(counts.sum())
    assert layout.expanded_positions().tolist() == np.flatnonzero(counts).tolist()

    samples = rng.integers(0, top_count, size=3000)
    for position in samples.tolist():
        row = position + int(cumulative[position])
        assert layout.row_of(position) == row
        assert layout.locate(row) == (position, -1)
        assert layout.child_count(position) == int(counts[position])
        assert layout.is_expanded(position) == (counts[position] > 0)
        for child in {0, int(counts[position]) - 1}:
            if 0 <= child < counts[position]:
                assert layout.locate(row + 1 + child) == (position, child)

    for row in rng.integers(0, layout.row_count(), size=3000).tolist():
        position, child = layout.locate(row)
        assert 0 <= position < top_count
        top_row = position + int(cumulative[position])
        assert row == top_row + child + 1
        assert -1 <= child < counts[position]

    last = layout.row_count() - 1
    assert layout.locate(last)[0] == top_count - 1
    with pytest.raises(IndexError):
        layout.locate(last + 1)

    # Single edits on the large layout stay consistent with the prefix sums.
    position = int(np.flatnonzero(counts)[1000])
    before = layout.row_of(position)
    assert layout.collapse(position) == (before + 1, before + int(counts[position]))
    assert layout.row_count() == top_count + int(counts.sum()) - int(counts[position])
    assert layout.row_of(position + 1) == position + 1 + int(cumulative[position + 1] - counts[position])


def test_positions_of_matches_locate_for_every_row():
    layout = TraceLayout(6)
    assert layout.positions_of(np.arange(6)).tolist() == list(range(6))
    layout.expand(1, 3)
    layout.expand(4, 2)
    rows = np.arange(layout.row_count())
    assert layout.positions_of(rows).tolist() == [layout.locate(int(row))[0] for row in rows]
    assert layout.positions_of(np.zeros(0, np.int64)).tolist() == []


class MarkedReference(Reference):
    """The reference with markers: marker k is one row right before the frame row of ``anchors[k]``."""

    def __init__(self, top_count: int) -> None:
        super().__init__(top_count)
        self.anchors: list[int] = []

    def flat(self) -> list[tuple[int, int]]:
        rows: list[tuple[int, int]] = []
        for position in range(self.top_count + 1):
            rows.extend((anchor, MARKER_ROW) for anchor in self.anchors if anchor == position)
            if position < self.top_count:
                rows.append((position, -1))
                rows.extend((position, child) for child in range(self.expanded.get(position, 0)))
        return rows

    def marker_rows(self) -> list[int]:
        return [row for row, (_, child) in enumerate(self.flat()) if child == MARKER_ROW]


def assert_same_with_markers(layout: TraceLayout, ref: MarkedReference) -> None:
    flat = ref.flat()
    marker_rows = ref.marker_rows()
    assert layout.row_count() == len(flat)
    assert layout.marker_count() == len(ref.anchors)
    for row, expected in enumerate(flat):
        assert layout.locate(row) == expected, row
        assert layout.marker_index(row) == (marker_rows.index(row) if row in marker_rows else -1)
        if expected[1] == -1:
            assert layout.row_of(expected[0]) == row
    for marker, row in enumerate(marker_rows):
        assert layout.marker_row(marker) == row
    positions = layout.positions_of(np.arange(len(flat)))
    assert positions.tolist() == [-1 if child == MARKER_ROW else position for position, child in flat]


def test_random_operations_with_markers_match_the_reference():
    rng = random.Random(20261126)
    for top_count in (0, 1, 2, 7, 40, 120):
        layout = TraceLayout(top_count)
        ref = MarkedReference(top_count)
        for _ in range(250):
            action = rng.random()
            position = rng.randrange(top_count) if top_count else 0
            if action < 0.25 and top_count:
                count = rng.choice([0, 1, 2, 5])
                assert layout.expand(position, count) == ref.expand(position, count)
            elif action < 0.45 and top_count:
                assert layout.collapse(position) == ref.collapse(position)
            elif action < 0.5 and top_count:
                counts = np.array([rng.choice([0, 0, 1, 3]) for _ in range(top_count)], dtype=np.int64)
                layout.expand_all(counts)
                ref.expand_all(counts)
            elif action < 0.55:
                layout.reset(top_count)
                ref = MarkedReference(top_count)
            else:
                ref.anchors = sorted(rng.choice([0, top_count, rng.randrange(top_count + 1)])
                                     for _ in range(rng.choice([0, 1, 3, 3, 9])))
                layout.set_markers(np.array(ref.anchors, dtype=np.int64))
            assert_same_with_markers(layout, ref)


def test_markers_survive_expanding_and_go_with_reset():
    layout = TraceLayout(4)
    layout.set_markers(np.array([0, 2, 2, 4]))
    assert [layout.marker_row(k) for k in range(4)] == [0, 3, 4, 7]
    assert layout.expand(1, 3) == (3, 5)  # the frame is row 2; its signals come before the marker at 2
    assert [layout.marker_row(k) for k in range(4)] == [0, 6, 7, 10]
    assert layout.locate(6) == (2, MARKER_ROW) and layout.locate(5) == (1, 2)
    assert layout.collapse(1) == (3, 5)
    layout.reset(4)
    assert layout.marker_count() == 0 and layout.row_count() == 4


def test_marker_validation():
    layout = TraceLayout(3)
    with pytest.raises(ValueError):
        layout.set_markers(np.array([2, 1]))
    with pytest.raises(ValueError):
        layout.set_markers(np.array([-1]))
    with pytest.raises(ValueError):
        layout.set_markers(np.array([4]))
    layout.set_markers(np.array([0, 3]))  # before everything and after everything
    assert layout.row_count() == 5 and layout.locate(4) == (3, MARKER_ROW)
    with pytest.raises(IndexError):
        layout.marker_row(2)
    with pytest.raises(IndexError):
        layout.marker_index(5)
    empty = TraceLayout(0)
    empty.set_markers(np.array([0, 0]))
    assert empty.row_count() == 2 and empty.locate(1) == (0, MARKER_ROW)


def test_children_of_matches_locate_for_every_row_with_and_without_markers():
    layout = TraceLayout(7)
    rows = np.arange(layout.row_count())
    assert layout.children_of(rows).tolist() == [-1] * 7
    layout.expand(1, 3)
    layout.expand(4, 2)
    for anchors in ([], [0, 2, 2, 7]):
        layout.set_markers(np.array(anchors, np.int64))
        rows = np.arange(layout.row_count())
        assert layout.children_of(rows).tolist() == [layout.locate(int(row))[1] for row in rows]
    assert layout.children_of(np.zeros(0, np.int64)).tolist() == []


def test_grow_adds_rows_after_everything_and_keeps_the_expanded_ones():
    layout = TraceLayout(5)
    layout.expand(2, 3)
    before = [layout.locate(row) for row in range(layout.row_count())]
    layout.grow(4)
    assert layout.top_count == 9 and layout.row_count() == 12
    assert [layout.locate(row) for row in range(len(before))] == before
    assert layout.locate(11) == (8, -1)
    layout.grow(0)
    assert layout.row_count() == 12
    with pytest.raises(ValueError):
        layout.grow(-1)
    layout.set_markers(np.array([9]))
    with pytest.raises(ValueError):
        layout.grow(1)
