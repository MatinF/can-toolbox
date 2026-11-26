"""The flat trace model and its view: structure, expansion, keys and the cost of building it (offscreen Qt)."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import QEvent, QModelIndex, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QMouseEvent, QPixmap  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.canlog.database import DbcAssignment, LogDatabase, signal_counts  # noqa: E402
from can_toolbox.canlog.reader import LogFile  # noqa: E402
from can_toolbox.canlog.table import FLAG_ERROR, FLAG_RX, FrameTable  # noqa: E402
from can_toolbox.canlog.view import FrameFilter, LogView  # noqa: E402
from can_toolbox.ui.logview.panels import ARROW_WIDTH, TraceView, build_trace_view  # noqa: E402
from can_toolbox.ui.logview.trace import (  # noqa: E402
    DATA_COLUMN,
    DIFF_ROLE,
    EXPAND_ROLE,
    NAME_COLUMN,
    REFERENCE_ROLE,
    SOURCE_COLUMN,
    TraceModel,
)

pytestmark = pytest.mark.gui

_DBC = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 Engine: 8 ECU
 SG_ Rpm : 0|16@1+ (0.25,0) [0|16383] "rpm" ECU
 SG_ Gear : 16|3@1+ (1,0) [0|7] "" ECU
BO_ 257 Brake: 8 ECU
 SG_ Pressure : 0|8@1+ (1,0) [0|255] "bar" ECU
"""


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def database(tmp_path_factory) -> LogDatabase:
    path = tmp_path_factory.mktemp("dbc") / "engine.dbc"
    path.write_text(_DBC, encoding="ascii")
    return LogDatabase.load([DbcAssignment(Path(path), 0)])


def synthetic_table(count: int, ids: tuple[int, ...] = (0x100, 0x101, 0x200)) -> FrameTable:
    """``count`` frames 1 ms apart that cycle through ``ids`` (0x100 and 0x101 are in the DBC)."""
    arbitration = np.resize(np.asarray(ids, np.uint32), count)
    return FrameTable(
        time_ns=np.arange(count, dtype=np.int64) * 1_000_000,
        arbitration_id=arbitration,
        channel=np.ones(count, np.uint16),
        dlc=np.full(count, 8, np.uint8),
        flags=np.full(count, FLAG_RX, np.uint8),
        offsets=np.arange(count + 1, dtype=np.int64) * 8,
        payload=(np.arange(count * 8) % 251).astype(np.uint8),
        start_time=1_700_000_000.0,
    )


def synthetic_view(count: int, database: LogDatabase) -> LogView:
    view = LogView(LogFile(Path("synthetic.blf"), synthetic_table(count), "BLF"), database)
    view.apply(FrameFilter())
    return view


class CountingModel(TraceModel):
    """Counts what a view asks of the model."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        self.calls += 1
        return super().data(index, role)

    def rowCount(self, parent=QModelIndex()):
        self.calls += 1
        return super().rowCount(parent)

    def index(self, row, column, parent=QModelIndex()):
        self.calls += 1
        return super().index(row, column, parent)


class FakeModel(TraceModel):
    """Frame ``row`` has ``counts[row]`` signal rows; no log needed."""

    def __init__(self, counts) -> None:
        super().__init__()
        self.counts = list(counts)

    def _decode(self, row: int) -> list:
        return [SimpleNamespace(name=f"signal {row}.{child}", label=None, physical=float(child), unit="V", raw=child)
                for child in range(self.counts[row])]

    def has_signals(self, position: int) -> bool:
        return self.is_present(position) and self.counts[self.frame_row(position)] > 0


def fake_model(counts, rows=None, present=None) -> FakeModel:
    """A model whose top-level rows show frames ``rows`` (default: all, in order) of a table of that many."""
    model = FakeModel(counts)
    view = LogView(LogFile(Path("synthetic.blf"), synthetic_table(len(counts)), "BLF"))
    model.set_rows(view, np.arange(len(counts)) if rows is None else np.asarray(rows), present)
    return model


def structure(model) -> list[tuple[int, int]]:
    return [model.locate(model.index(row, 0)) for row in range(model.rowCount())]


# -- cost of building ---------------------------------------------------------------


@pytest.mark.parametrize("expanded", [False, True])
def test_building_and_painting_the_trace_costs_the_same_for_any_number_of_frames(app, database, expanded):
    """The view asks the model only about the rows it shows; the frame count does not matter."""
    calls = {}
    for count in (100_000, 1_000_000):
        view = synthetic_view(count, database)
        model = CountingModel()
        trace = build_trace_view(model)
        trace.resize(900, 420)
        trace.show()
        app.processEvents()
        model.calls = 0
        model.set_rows(view, view.rows)
        if expanded:
            assert model.expand(0) and model.expand(1)  # Engine (2 signals) and Brake (1)
            assert model.rowCount() == count + 3
        app.processEvents()
        trace.grab()
        calls[count] = model.calls
        assert model.top_count() == count
        trace.close()
        trace.deleteLater()
    assert 0 < calls[100_000] < 50_000
    assert calls[1_000_000] < 50_000
    assert calls[1_000_000] <= calls[100_000]


def test_a_huge_trace_scrolls_and_selects_without_asking_for_every_row(app, database):
    view = synthetic_view(1_000_000, database)
    model = CountingModel()
    trace = build_trace_view(model)
    trace.resize(900, 420)
    trace.show()
    model.set_rows(view, view.rows)
    app.processEvents()
    model.calls = 0
    last = model.top_index(999_999)
    trace.setCurrentIndex(last)
    trace.scrollTo(last, trace.ScrollHint.PositionAtCenter)
    trace.scrollToBottom()
    trace.grab()
    assert model.calls < 50_000
    assert model.locate(trace.currentIndex()) == (999_999, -1)
    trace.close()
    trace.deleteLater()


# -- layout in the model ---------------------------------------------------------------


def test_expand_and_collapse_insert_and_remove_the_signal_rows(app):
    model = fake_model([2, 0, 3, 1])
    inserted, removed = [], []
    model.rowsInserted.connect(lambda _parent, first, last: inserted.append((first, last)))
    model.rowsRemoved.connect(lambda _parent, first, last: removed.append((first, last)))
    assert model.rowCount() == model.top_count() == 4

    assert model.expand(2)
    assert inserted == [(3, 5)] and model.rowCount() == 7
    assert structure(model) == [(0, -1), (1, -1), (2, -1), (2, 0), (2, 1), (2, 2), (3, -1)]
    assert not model.expand(2)  # already open
    assert not model.expand(1)  # a frame without signals

    assert model.expand(0)
    assert inserted[-1] == (1, 2) and model.rowCount() == 9
    assert all(model.top_index(position).row() == row for position, row in ((0, 0), (1, 3), (2, 4), (3, 8)))

    assert model.collapse(2)
    assert removed == [(5, 7)] and model.rowCount() == 6
    assert not model.collapse(2) and not model.collapse(1)
    assert structure(model) == [(0, -1), (0, 0), (0, 1), (1, -1), (2, -1), (3, -1)]
    model.toggle(0)
    assert model.rowCount() == 4 and not model.is_expanded(0)
    model.toggle(0)
    assert model.is_expanded(0) and model.rowCount() == 6


def test_every_displayed_row_locates_back_to_its_frame_and_signal(app):
    counts = [1, 0, 4, 2, 0, 3]
    model = fake_model(counts)
    for position in (5, 0, 3, 2):
        model.expand(position)
    expected = [(position, -1) if child < 0 else (position, child)
                for position, count in enumerate(counts)
                if model.is_expanded(position) or True
                for child in ([-1] + (list(range(count)) if model.is_expanded(position) else []))]
    assert structure(model) == expected
    for row, (position, child) in enumerate(expected):
        if child < 0:
            assert model.top_index(position).row() == row
        else:
            assert model.data(model.index(row, 3)) == f"signal {position}.{child}"


def test_expand_all_and_collapse_all_keep_the_selection(app):
    counts = [2, 0, 3, 1]
    model = fake_model(counts)
    trace = build_trace_view(model)
    model.expand(2)
    trace.setCurrentIndex(model.index(4, 0))  # the second signal of frame 2
    assert model.locate(trace.currentIndex()) == (2, 1)

    model.expand_all(np.array(counts))
    assert model.rowCount() == 4 + sum(counts) and all(model.is_expanded(p) for p in (0, 2, 3))
    assert not model.is_expanded(1)
    assert model.locate(trace.currentIndex()) == (2, 1)  # followed its row to the new place
    assert trace.currentIndex().row() == 1 + 2 + 1 + 1 + 1  # frame 0 + its 2, frame 1, frame 2, signal 0

    model.collapse_all()
    assert model.rowCount() == 4 and not any(model.is_expanded(p) for p in range(4))
    assert model.locate(trace.currentIndex()) == (2, -1)  # its signal row is gone: the frame is selected
    trace.deleteLater()


def test_the_expand_role_tells_the_delegate_what_to_draw(app):
    model = fake_model([2, 0])
    assert model.data(model.index(0, 0), EXPAND_ROLE) is False
    assert model.data(model.index(1, 0), EXPAND_ROLE) is None
    assert model.data(model.index(0, 1), EXPAND_ROLE) is None
    model.expand(0)
    assert model.data(model.index(0, 0), EXPAND_ROLE) is True
    assert model.data(model.index(1, 0), EXPAND_ROLE) is None  # a signal row


# -- fixed position: frames swap under open rows -----------------------------------------


def test_frames_swapping_under_open_rows_resize_them_and_keep_the_selection(app):
    # Two rows over a table of six frames. Frames 0, 3, 4 and 5 are one message at four moments: 3, 1, 0
    # and 4 signals. The other row always shows frame 1 (2 signals).
    model = fake_model([3, 2, 0, 1, 0, 4], rows=[0, 1])
    trace = build_trace_view(model)
    resets = []
    model.modelReset.connect(lambda: resets.append(1))
    model.expand(0)
    model.expand(1)
    trace.setCurrentIndex(model.index(3, 0))  # signal 2 of position 0
    assert model.locate(trace.currentIndex()) == (0, 2) and model.rowCount() == 2 + 3 + 2

    # Position 0 now shows frame 3 (one signal): the selected signal row disappears, its frame is selected.
    model.update_rows(np.array([3, 1]))
    assert model.rowCount() == 2 + 1 + 2 and model.is_expanded(0) and model.is_expanded(1)
    assert model.locate(trace.currentIndex()) == (0, -1)

    # Back to a frame with three: the row grows again; the selected frame stays selected.
    trace.setCurrentIndex(model.index(1, 0))  # signal 0 of position 0 (the one that remains)
    model.update_rows(np.array([0, 1]))
    assert model.rowCount() == 2 + 3 + 2
    assert model.locate(trace.currentIndex()) == (0, 0)  # a signal that still exists stays selected

    # A frame without signals: the open row empties but remembers it was open.
    model.update_rows(np.array([4, 1]))
    assert model.rowCount() == 2 + 2 and model.top_count() == 2
    assert model.locate(trace.currentIndex()) == (0, -1)
    model.update_rows(np.array([5, 1]))
    assert model.is_expanded(0) and model.rowCount() == 2 + 4 + 2
    assert not resets
    trace.deleteLater()


def test_a_row_that_was_never_opened_stays_closed_when_signals_appear(app):
    model = fake_model([0, 2], rows=[0])
    model.update_rows(np.array([1]))
    assert not model.is_expanded(0) and model.rowCount() == 1
    model.expand(0)
    model.update_rows(np.array([0]))
    model.collapse(0)  # closing a row that is empty right now forgets it
    model.update_rows(np.array([1]))
    assert not model.is_expanded(0) and model.rowCount() == 1


def test_update_rows_reports_the_changed_cells_including_open_signal_rows(app):
    model = fake_model([2, 2, 2])
    model.expand(0)
    changes = []
    model.dataChanged.connect(lambda top_left, bottom_right, *_: changes.append((top_left.row(), bottom_right.row())))
    model.update_rows(np.array([1, 1, 2]))
    # Position 0 (flat rows 0..2, signal rows included) changed; its two signal rows were rewritten.
    assert changes == [(0, 2)]
    changes.clear()
    model.update_rows(np.array([1, 1, 2]))
    assert changes == []  # nothing differs


# -- the view: arrow, keys, double-click --------------------------------------------------


def shown_trace(app, model):
    trace = build_trace_view(model)
    trace.resize(900, 300)
    trace.show()
    app.processEvents()
    return trace


def arrow_point(trace: TraceView, row: int) -> QPoint:
    index = trace.model().index(row, 0)
    return QPoint(trace.columnViewportPosition(0) + ARROW_WIDTH // 2, trace.visualRect(index).center().y())


def test_clicking_the_arrow_expands_and_collapses_without_selecting(app):
    model = fake_model([2, 0, 3])
    trace = shown_trace(app, model)
    QTest.mouseClick(trace.viewport(), Qt.MouseButton.LeftButton, pos=arrow_point(trace, 0))
    assert model.is_expanded(0) and model.rowCount() == 5
    assert not trace.selectionModel().hasSelection()
    QTest.mouseClick(trace.viewport(), Qt.MouseButton.LeftButton, pos=arrow_point(trace, 0))
    assert not model.is_expanded(0) and model.rowCount() == 3

    # A frame without signals has no arrow: the click selects the row as usual.
    QTest.mouseClick(trace.viewport(), Qt.MouseButton.LeftButton, pos=arrow_point(trace, 1))
    assert model.locate(trace.currentIndex()) == (1, -1) and model.rowCount() == 3
    # Outside the arrow a click only selects.
    cell = QPoint(trace.columnViewportPosition(0) + 100, trace.visualRect(model.index(0, 0)).center().y())
    QTest.mouseClick(trace.viewport(), Qt.MouseButton.LeftButton, pos=cell)
    assert not model.is_expanded(0) and model.locate(trace.currentIndex()) == (0, -1)
    trace.close()
    trace.deleteLater()


def double_click(trace: TraceView, pos: QPoint) -> None:
    """The events a real double-click delivers (QTest.mouseDClick sends another order)."""
    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                 QEvent.Type.MouseButtonDblClick, QEvent.Type.MouseButtonRelease):
        pressed = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
        event = QMouseEvent(kind, QPointF(pos), QPointF(pos), Qt.MouseButton.LeftButton, pressed,
                            Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(trace.viewport(), event)


def test_double_click_toggles_once_and_the_arrow_is_not_toggled_twice(app):
    model = fake_model([2, 0, 3])
    trace = shown_trace(app, model)
    cell = QPoint(trace.columnViewportPosition(3) + 20, trace.visualRect(model.index(0, 3)).center().y())
    double_click(trace, cell)
    assert model.is_expanded(0)
    double_click(trace, cell)
    assert not model.is_expanded(0)
    # A double-click on the arrow is two clicks on it: open, then (the second is ignored) still open.
    double_click(trace, arrow_point(trace, 0))
    assert model.is_expanded(0)
    trace.close()
    trace.deleteLater()


def test_arrow_keys_open_close_and_climb_to_the_frame(app):
    model = fake_model([2, 0, 3])
    trace = shown_trace(app, model)
    trace.setCurrentIndex(model.index(0, 0))
    QTest.keyClick(trace, Qt.Key.Key_Right)
    assert model.is_expanded(0) and model.rowCount() == 5
    assert model.locate(trace.currentIndex()) == (0, -1)

    QTest.keyClick(trace, Qt.Key.Key_Down)
    QTest.keyClick(trace, Qt.Key.Key_Down)
    assert model.locate(trace.currentIndex()) == (0, 1)
    QTest.keyClick(trace, Qt.Key.Key_Left)  # from a signal row: up to its frame, still open
    assert model.locate(trace.currentIndex()) == (0, -1) and model.is_expanded(0)
    QTest.keyClick(trace, Qt.Key.Key_Left)  # from the frame: close it
    assert not model.is_expanded(0) and model.rowCount() == 3

    QTest.keyClick(trace, Qt.Key.Key_Return)
    assert model.is_expanded(0)
    QTest.keyClick(trace, Qt.Key.Key_Down)
    QTest.keyClick(trace, Qt.Key.Key_Down)
    QTest.keyClick(trace, Qt.Key.Key_Return)  # on a signal row Enter closes the frame and selects it
    assert not model.is_expanded(0) and model.locate(trace.currentIndex()) == (0, -1)

    trace.setCurrentIndex(model.top_index(1))
    QTest.keyClick(trace, Qt.Key.Key_Right)  # no signals: nothing to open
    assert model.rowCount() == 3
    trace.close()
    trace.deleteLater()


def test_the_trace_renders_with_open_rows_in_both_themes(app, database, tmp_path):
    """Draw the trace offscreen with some rows open; the PNGs are for a human to look at."""
    import tempfile

    from can_toolbox.ui import theme as app_theme

    frames = synthetic_table(12, ids=(0x100, 0x101, 0x200))
    flags = frames.flags.copy()
    flags[5] = FLAG_ERROR
    table = FrameTable(frames.time_ns, frames.arbitration_id, frames.channel, frames.dlc, flags, frames.offsets,
                       frames.payload, frames.start_time)
    view = LogView(LogFile(Path("synthetic.blf"), table, "BLF"), database)
    view.apply(FrameFilter())
    model = TraceModel()
    model.set_rows(view, view.rows)
    trace = build_trace_view(model)
    trace.resize(820, 330)
    model.expand(0)
    model.expand(4)
    trace.setCurrentIndex(model.index(2, 0))
    saved = []
    style, palette, sheet = app.style().objectName(), app.palette(), app.styleSheet()
    try:
        for name in ("light", "dark"):
            assert app_theme.configure_appearance(app, name).name == name
            trace.show()
            app.processEvents()
            target = Path(tempfile.gettempdir()) / f"can_toolbox_trace_{name}.png"
            pixmap: QPixmap = trace.grab()
            assert pixmap.save(str(target)) and target.stat().st_size > 1000
            saved.append(target)
            # The arrow is drawn in the theme's colour on a frame with signals, not on one without.
            image = pixmap.toImage()
            origin = trace.viewport().mapTo(trace, QPoint(0, 0))

            def arrow_pixel(row: int) -> str:
                centre = trace.visualRect(model.index(row, 0)).center()
                return image.pixelColor(origin.x() + ARROW_WIDTH // 2, origin.y() + centre.y()).name()

            chevron = QColor(app_theme.current_theme().chevron).name()
            assert arrow_pixel(0) == chevron  # open
            assert arrow_pixel(3) == chevron  # closed (Brake)
            assert arrow_pixel(4) != chevron  # ID 200 is in no DBC
            assert arrow_pixel(1) != chevron  # a signal row
    finally:
        app_theme.configure_appearance(app, "light")
        app.setStyle(style)
        app.setPalette(palette)
        app.setStyleSheet(sheet)
        trace.close()
        trace.deleteLater()
    assert len(saved) == 2


def test_ids_data_and_signal_values_follow_the_display_options(app, database):
    from can_toolbox.canlog.workspace import TraceDisplay

    view = synthetic_view(3, database)
    model = TraceModel()
    model.set_rows(view, view.rows)
    model.expand(0)
    first = model.index(0, 0)
    assert [first.siblingAtColumn(column).data() for column in (2, 7)] == ["100", "00 01 02 03 04 05 06 07"]

    changed = []
    model.dataChanged.connect(lambda *_args: changed.append(True))
    model.set_display(TraceDisplay(id_hex=False, data_hex=False))
    assert changed  # the view repaints
    assert [first.siblingAtColumn(column).data() for column in (2, 7)] == ["256", "0 1 2 3 4 5 6 7"]
    model.set_display(TraceDisplay(id_hex=False, data_hex=False))
    assert len(changed) == 1  # the same display repaints nothing
    extended = model.index(model.rowCount() - 1, 2).data()
    assert extended.isdigit()  # no hex letters left in a decimal ID


def test_an_extended_id_keeps_its_x_in_decimal(app, database):
    from can_toolbox.canlog.table import FLAG_EXTENDED
    from can_toolbox.canlog.workspace import TraceDisplay

    table = synthetic_table(1, ids=(0x18FF0001,))
    flags = table.flags | FLAG_EXTENDED
    table = FrameTable(table.time_ns, table.arbitration_id, table.channel, table.dlc, flags, table.offsets,
                       table.payload, table.start_time)
    view = LogView(LogFile(Path("synthetic.blf"), table, "BLF"), database)
    view.apply(FrameFilter())
    model = TraceModel()
    model.set_rows(view, view.rows)
    assert model.index(0, 2).data() == "18FF0001x"
    model.set_display(TraceDisplay(id_hex=False))
    assert model.index(0, 2).data() == f"{0x18FF0001}x"


def test_a_named_value_shows_as_a_number_when_values_are_numeric(app, tmp_path):
    from can_toolbox.canlog.workspace import TraceDisplay

    dbc = tmp_path / "gear.dbc"
    dbc.write_text(_DBC + 'VAL_ 256 Gear 0 "Park" 1 "Drive" ;\n', encoding="ascii")
    database = LogDatabase.load([DbcAssignment(dbc, 0)])
    table = synthetic_table(1, ids=(0x100,))
    payload = table.payload.copy()
    payload[2] = 1  # Gear = 1
    table = FrameTable(table.time_ns, table.arbitration_id, table.channel, table.dlc, table.flags, table.offsets,
                       payload, table.start_time)
    view = LogView(LogFile(Path("synthetic.blf"), table, "BLF"), database)
    view.apply(FrameFilter())
    model = TraceModel()
    model.set_rows(view, view.rows)
    model.expand(0)
    gear = next(model.index(row, DATA_COLUMN) for row in range(model.rowCount())
                if model.index(row, NAME_COLUMN).data() == "Gear")
    assert gear.data() == "Drive (1)"
    model.set_display(TraceDisplay(symbolic=False))
    assert gear.data() == "1"


def test_timestamps_follow_the_configured_decimals(app, database):
    view = synthetic_view(3, database)
    model = TraceModel()
    model.set_rows(view, view.rows)
    assert model.index(1, 0).data() == "0.001000"  # six decimals by default
    for digits, text in ((3, "0.001"), (9, "0.001000000")):
        model.set_time_digits(digits)
        assert model.index(1, 0).data() == text
    model.set_time_digits(3)
    model.set_absolute_time(True)
    fraction = model.index(1, 0).data().split(".")[1]
    assert len(fraction) == 3
    model.set_time_digits(9)
    assert len(model.index(1, 0).data().split(".")[1]) == 9


def test_frame_rows_at_maps_table_rows_to_the_frames_behind_them(app, database):
    view = synthetic_view(6, database)  # IDs 100, 101, 200, 100, 101, 200: the DBC knows 100 and 101
    model = TraceModel()
    model.set_rows(view, view.rows)
    assert model.frame_rows_at([4, 1, 1, 0]).tolist() == [0, 1, 4]  # sorted, each frame once
    model.expand(0)  # table rows: frame 0, its two signals, then frames 1...
    assert model.rowCount() == 8
    assert model.frame_rows_at([1, 2]).tolist() == [0]  # signal rows stand for their frame
    assert model.frame_rows_at([0, 1, 3]).tolist() == [0, 1]
    assert model.frame_rows_at([99, -1]).tolist() == []  # rows that are not there are ignored
    assert TraceModel().frame_rows_at([0]).tolist() == []


def test_frame_rows_at_leaves_out_frames_not_shown_yet(app, database):
    view = synthetic_view(3, database)
    model = TraceModel()
    model.set_rows(view, np.asarray([2, 0, 1]), present=np.asarray([True, False, True]))
    # Fixed position: the middle row shows no frame yet at the cursor, so it has nothing to export.
    assert model.frame_rows_at([0, 1, 2]).tolist() == [2, 1]  # table order; the cut sorts by time


def test_copy_text_writes_a_header_and_the_cells_as_shown(app, database):
    from can_toolbox.canlog.workspace import TraceDisplay

    view = synthetic_view(3, database)
    model = TraceModel()
    model.set_rows(view, view.rows)
    model.expand(0)
    lines = model.copy_text([2, 0, 1], [0, 2, NAME_COLUMN, DATA_COLUMN]).split("\n")
    assert lines[0] == "Time\tID\tName\tData"
    assert lines[1].split("\t")[:3] == ["0.000000", "100", "Engine"]
    assert lines[2].split("\t")[2] == "Rpm" and lines[2].split("\t")[0] == ""  # a signal row
    assert lines[3].split("\t")[2] == "Gear" and len(lines) == 4
    model.set_display(TraceDisplay(id_hex=False))
    assert model.copy_text([0], [2]).split("\n")[1] == "256"


def test_copy_refuses_more_rows_than_the_limit(app, database, monkeypatch):
    from can_toolbox.ui.logview import trace as trace_module

    view = synthetic_view(5, database)
    model = TraceModel()
    model.set_rows(view, view.rows)
    monkeypatch.setattr(trace_module, "COPY_LIMIT", 3)
    assert model.copy_text(range(3), [0]).count("\n") == 3
    with pytest.raises(trace_module.CopyTooLarge) as caught:
        model.copy_text(range(4), [0])
    assert caught.value.count == 4


# -- marker rows ---------------------------------------------------------------------


def marker_set(*stamps_ms: float):
    from can_toolbox.canlog.markers import MarkerSet

    markers = MarkerSet()
    for stamp in stamps_ms:
        markers, _ = markers.add(int(stamp * 1_000_000), f"M{stamp:g}", comment="a\nb", group="G")
    return markers.visible()


def row_texts(model, column=NAME_COLUMN):
    return [model.index(row, column).data() for row in range(model.rowCount())]


def test_marker_rows_sit_between_the_frames_around_their_time(app, database):
    view = synthetic_view(4, database)  # frames at 0, 1, 2, 3 ms: Engine, Brake, 0x200, Engine
    model = TraceModel()
    model.set_rows(view, view.rows, markers=marker_set(0.5, 1.0, 9))
    # M1 at 1 ms shares its time with a frame and goes after it; 9 ms is past the last frame.
    assert row_texts(model) == ["Engine", "M0.5", "Brake", "M1", "", "Engine", "M9"]
    marker = model.marker_at(model.index(1, 0))
    assert marker.name == "M0.5" and model.marker_at(model.index(0, 0)) is None
    assert model.index(1, 5).data() == "Marker" and model.index(1, 0).data() == "0.000500"
    assert model.index(1, DATA_COLUMN).data() == "a b"
    assert model.index(1, 3).data(Qt.ItemDataRole.ToolTipRole) == "M0.5\nG\na\nb"
    assert model.index(1, 0).data(EXPAND_ROLE) is None
    assert model.index(1, 0).data(Qt.ItemDataRole.BackgroundRole) is not None
    assert model.locate(model.index(1, 0)) == (1, -2) and model.frame_position(model.index(1, 0)) is None
    assert model.frame_position(model.index(2, 0)) == 1


def test_markers_keep_their_row_when_a_frame_is_expanded_and_the_selection_follows(app, database):
    view = synthetic_view(4, database)
    model = TraceModel()
    model.set_rows(view, view.rows, markers=marker_set(0.5))
    trace = shown_trace(app, model)
    trace.setCurrentIndex(model.index(1, 0))  # the marker row
    model.expand(0)  # Engine's two signals go between the frame and the marker
    assert row_texts(model)[:4] == ["Engine", "Rpm", "Gear", "M0.5"]
    assert model.marker_at(trace.currentIndex()).name == "M0.5"
    model.expand_all(signal_counts(view.frames, model.rows, view.database))
    assert model.marker_at(trace.currentIndex()).name == "M0.5"
    model.collapse_all()
    assert model.marker_at(trace.currentIndex()).name == "M0.5" and trace.currentIndex().row() == 1


def test_changing_the_markers_moves_a_selected_marker_row_or_hands_it_to_a_frame(app, database):
    view = synthetic_view(4, database)
    model = TraceModel()
    first, second = marker_set(0.5, 2.5)
    model.set_rows(view, view.rows, markers=(first, second))
    trace = shown_trace(app, model)
    trace.setCurrentIndex(model.index(model.marker_row(second.id), 0))
    model.set_markers((second,))
    assert model.marker_at(trace.currentIndex()).id == second.id
    model.set_markers(())
    assert model.marker_at(trace.currentIndex()) is None and trace.currentIndex().isValid()
    assert model.rowCount() == 4


def test_marker_rows_are_copied_but_not_exported(app, database):
    view = synthetic_view(3, database)
    model = TraceModel()
    model.set_rows(view, view.rows, markers=marker_set(0.5))
    lines = model.copy_text([0, 1, 2], [0, NAME_COLUMN, 5, SOURCE_COLUMN]).split("\n")
    assert lines[2].split("\t")[:3] == ["0.000500", "M0.5", "Marker"]
    assert model.frame_rows_at([0, 1, 2]).tolist() == [0, 1]  # the marker row stands for no frame
    assert model.frame_rows_at([1]).tolist() == []


def test_a_log_marker_row_names_its_file_and_a_fixed_position_trace_has_none(app, database):
    from dataclasses import replace

    from can_toolbox.canlog.markers import Marker, MarkerOrigin

    view = synthetic_view(3, database)
    model = TraceModel()
    model.source_names = ["a.blf", "b.blf"]
    log = Marker(1, 500_000, "Start", origin=MarkerOrigin.LOG, locked=True, source=1)
    model.set_rows(view, view.rows, markers=(log,))
    assert model.index(1, SOURCE_COLUMN).data() == "b.blf"
    model.set_rows(view, view.rows)  # what fixed position does
    assert model.rowCount() == 3 and all(model.marker_at(model.index(r, 0)) is None for r in range(3))
    assert replace(log, source=None).source is None


# -- reference frame ------------------------------------------------------------------


def table_of(frames) -> FrameTable:
    """Frames 1 ms apart from ``(arbitration_id, channel, data)``; IDs above 0x7FF are extended."""
    from can_toolbox.canlog.table import FLAG_EXTENDED

    count = len(frames)
    flags = np.array([FLAG_RX | (FLAG_EXTENDED if ident > 0x7FF else 0) for ident, _, _ in frames], np.uint8)
    sizes = [len(data) for _, _, data in frames]
    return FrameTable(
        time_ns=np.arange(count, dtype=np.int64) * 1_000_000,
        arbitration_id=np.array([ident for ident, _, _ in frames], np.uint32),
        channel=np.array([channel for _, channel, _ in frames], np.uint16),
        dlc=np.array(sizes, np.uint8), flags=flags,
        offsets=np.concatenate(([0], np.cumsum(sizes))).astype(np.int64),
        payload=np.frombuffer(b"".join(data for _, _, data in frames), np.uint8).copy(),
        start_time=1_700_000_000.0,
    )


def reference_model(frames, database):
    view = LogView(LogFile(Path("ref.blf"), table_of(frames), "BLF"), database)
    view.apply(FrameFilter())
    model = TraceModel()
    model.set_rows(view, view.rows)
    return model


def test_time_reads_signed_delta_to_the_reference_in_the_configured_digits(app, database):
    model = reference_model([(0x100, 1, b"\x00")] * 4, database)
    model.set_time_mode("reference")
    assert model.index(2, 0).data() == "0.002000"  # no reference yet: as relative
    model.set_reference(1)
    assert [model.index(row, 0).data() for row in range(4)] == ["-0.001000", "+0.000000", "+0.001000", "+0.002000"]
    model.set_time_digits(3)
    assert model.index(3, 0).data() == "+0.002"
    model.set_time_mode("relative")
    assert model.index(3, 0).data() == "0.003"
    model.set_reference(None)
    model.set_time_mode("reference")
    assert model.index(3, 0).data() == "0.003"


def test_changed_bytes_are_those_that_differ_from_the_reference_of_the_same_message(app, database):
    model = reference_model([
        (0x100, 1, bytes([1, 2, 3, 4])),       # 0: the reference
        (0x100, 1, bytes([1, 9, 3, 7])),       # 1: bytes 1 and 3 changed
        (0x100, 1, bytes([1, 2, 3, 4])),       # 2: identical
        (0x100, 2, bytes([9, 9, 9, 9])),       # 3: another channel
        (0x100, 1, bytes([1, 2, 3, 4, 5, 6])),  # 4: longer (CAN FD): the extra bytes differ
        (0x100, 1, bytes([1, 2])),             # 5: shorter: the missing bytes differ
        (0x80000100, 1, bytes([9, 9, 9, 9])),  # 6: the extended ID with the same number
    ], database)
    assert all(model.index(row, DATA_COLUMN).data(DIFF_ROLE) is None for row in range(7))
    model.set_reference(0)
    changed = [model.index(row, DATA_COLUMN).data(DIFF_ROLE) for row in range(7)]
    assert changed == [None, (1, 3), None, None, (4, 5), (2, 3), None]
    assert model.index(1, 0).data(DIFF_ROLE) is None  # only the Data column answers
    assert [model.index(row, 0).data(REFERENCE_ROLE) for row in range(3)] == [True, False, False]
    assert model.index(0, DATA_COLUMN).data(REFERENCE_ROLE) is False


def test_the_changed_bytes_do_not_depend_on_how_the_data_is_written(app, database):
    from can_toolbox.canlog.workspace import TraceDisplay

    model = reference_model([(0x100, 1, bytes([10, 20])), (0x100, 1, bytes([10, 99]))], database)
    model.set_reference(0)
    model.set_display(TraceDisplay(data_hex=False))
    assert model.index(1, DATA_COLUMN).data() == "10 99" and model.index(1, DATA_COLUMN).data(DIFF_ROLE) == (1,)
    model.set_display(TraceDisplay(data_hex=True))
    assert model.index(1, DATA_COLUMN).data() == "0A 63"


def test_the_trace_paints_changed_bytes_on_the_highlight_in_both_themes(app, database):
    from can_toolbox.ui import theme as app_theme

    model = reference_model([(0x100, 1, bytes([1, 2, 3, 4])), (0x100, 1, bytes([1, 2, 3, 9]))], database)
    model.set_reference(0)
    trace = shown_trace(app, model)
    trace.setCurrentIndex(model.index(0, 0))  # the second row is not selected
    for name in ("light", "dark"):
        app_theme.manager.apply(app, name)
        theme = app_theme.current_theme()
        rect = trace.visualRect(model.index(1, DATA_COLUMN))
        image = trace.viewport().grab().toImage()
        highlight = QColor(theme.diff_bg).rgb()
        found = {image.pixelColor(x, rect.center().y()).rgb() for x in range(rect.left(), rect.right())}
        assert highlight in found, name



def test_expand_all_takes_the_counts_and_decodes_nothing(app):
    counts = np.array([2, 0, 3, 1])
    model = fake_model(counts)
    decoded = []
    model._decode = lambda row: decoded.append(row) or []
    model.expand_all(counts)
    assert model.rowCount() == 4 + 6 and decoded == [] and model._decoded == {}
    model.expand_all(np.zeros(4, np.int64))
    assert model.rowCount() == 4


def test_frames_after_the_cursor_have_no_signals_when_everything_expands(app):
    counts = np.array([2, 2, 2])
    model = fake_model(counts, present=np.array([True, False, True]))
    model.expand_all(counts)
    assert [model.is_expanded(p) for p in range(3)] == [True, False, True]


def test_the_decoded_signals_cache_is_capped_and_forgets_the_oldest(app, monkeypatch):
    from can_toolbox.ui.logview import trace as trace_module

    monkeypatch.setattr(trace_module, "DECODE_CACHE", 3)
    model = fake_model([1] * 6)
    for row in range(5):
        model._decode_cached(row)
        assert len(model._decoded) <= 3
    assert list(model._decoded) == [2, 3, 4]
    model._decode_cached(2)  # touched: now the newest
    model._decode_cached(5)
    assert list(model._decoded) == [4, 2, 5]


def test_expand_all_counts_again_the_positions_whose_frame_changed_during_the_count(app):
    counts = [2, 1, 3]
    model = fake_model(counts, rows=[0, 1, 2])
    counted = model.rows
    model.update_rows(np.array([2, 1, 0]))  # the cursor moved: other frames under positions 0 and 2
    model.expand_all(np.array([2, 1, 3]), counted)  # counts of the old frames
    assert [model._layout.child_count(p) for p in range(3)] == [3, 1, 2]
