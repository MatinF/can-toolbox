# ruff: noqa: F811  (fixtures imported from the other test modules)
"""Dragging trace rows onto the graph and the signal list: the payload, the drag itself and the drops."""

from __future__ import annotations

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import QEvent, QModelIndex, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QDropEvent, QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.canlog.refs import SignalRef  # noqa: E402
from can_toolbox.canlog.table import FLAG_ERROR  # noqa: E402
from can_toolbox.ui.graphics import MessageDrop, messages_from_mime, messages_to_mime, refs_from_mime  # noqa: E402
from can_toolbox.ui.logview.trace import TraceModel  # noqa: E402
from tests.test_logview_window import _load, legacy, log_files, settings, wait_until, window  # noqa: E402, F401
from tests.test_trace_model import (  # noqa: E402, F401  (app and database are fixtures)
    app,
    database,
    marker_set,
    shown_trace,
    synthetic_view,
)

pytestmark = pytest.mark.gui

ENGINE = MessageDrop(1, 0x100, "Engine", ("Rpm", "Gear"))
BRAKE = MessageDrop(1, 0x101, "Brake", ("Pressure",))


def _model(database, count=6):
    """Frames cycle Engine, Brake, 0x200 (no DBC message): positions 0 and 3 are Engine, 1 and 4 Brake."""
    view = synthetic_view(count, database)
    model = TraceModel()
    model.set_rows(view, view.rows)
    return model


# -- the payload ----------------------------------------------------------------------


def test_message_rows_carry_their_message_with_every_signal_in_dbc_order(app, database):
    model = _model(database)
    mime = model.drag_mime([0, 3, 1])
    assert messages_from_mime(mime) == [ENGINE, BRAKE]
    assert refs_from_mime(mime) == []


def test_frames_without_a_message_carry_nothing(app, database):
    model = _model(database)
    assert model.drag_mime([2, 5]) is None
    assert model.drag_mime([]) is None
    view = model.view
    view.frames.flags[0] = FLAG_ERROR  # position 0 is an error frame now
    model.set_rows(view, view.rows)
    assert model.drag_mime([0]) is None
    assert messages_from_mime(model.drag_mime([0, 1])) == [BRAKE]


def test_signal_rows_carry_their_signal_and_may_travel_with_messages(app, database):
    model = _model(database)
    model.expand(0)  # Engine: rows 1 (Rpm) and 2 (Gear) follow the frame row 0
    assert refs_from_mime(model.drag_mime([2])) == [SignalRef(1, 0x100, "Engine", "Gear").follow()]
    assert messages_from_mime(model.drag_mime([2])) == []
    both = model.drag_mime([0, 1, 3])  # Engine frame, its Rpm row and the Brake frame
    assert messages_from_mime(both) == [ENGINE, BRAKE]
    assert refs_from_mime(both) == [SignalRef(1, 0x100, "Engine", "Rpm").follow()]


def test_marker_rows_and_frames_not_shown_yet_carry_nothing(app, database):
    view = synthetic_view(4, database)
    model = TraceModel()
    model.set_rows(view, view.rows, markers=marker_set(0.5))  # Engine, marker, Brake, 0x200, Engine
    assert model.drag_mime([1]) is None
    assert messages_from_mime(model.drag_mime([0, 1, 2])) == [ENGINE, BRAKE]
    fixed = TraceModel()
    fixed.set_rows(view, view.rows, present=np.array([True, False, True, True]))
    assert fixed.drag_mime([1]) is None  # the Brake frame has not appeared yet at the cursor


def test_a_bad_message_payload_reads_as_nothing(app):
    from PySide6.QtCore import QMimeData

    from can_toolbox.ui.graphics import MESSAGE_MIME

    for raw in (b"not json", b'[{"channel": 1}]', b'{"a": 1}'):
        data = QMimeData()
        data.setData(MESSAGE_MIME, raw)
        assert messages_from_mime(data) == []
    assert messages_from_mime(QMimeData()) == []
    assert messages_from_mime(messages_to_mime([ENGINE])) == [ENGINE]


# -- the drag -------------------------------------------------------------------------


def _event(kind, pos: QPoint, buttons=Qt.MouseButton.LeftButton):
    held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else buttons
    return QMouseEvent(kind, QPointF(pos), QPointF(pos), Qt.MouseButton.LeftButton, held,
                       Qt.KeyboardModifier.NoModifier)


def _send(trace, kind, pos):
    QApplication.sendEvent(trace.viewport(), _event(kind, pos))


def _row_point(trace, row: int) -> QPoint:
    return QPoint(trace.columnViewportPosition(3) + 10, trace.visualRect(trace.model().index(row, 0)).center().y())


@pytest.fixture
def drags(monkeypatch):
    from can_toolbox.ui.logview.panels import TraceView

    started = []
    monkeypatch.setattr(TraceView, "_start_drag", lambda self, mime: started.append(mime))
    return started


def test_pressing_on_a_selected_row_and_moving_drags_the_selection(app, database, drags):
    model = _model(database)
    trace = shown_trace(app, model)
    trace.selectRow(0)
    trace.selectionModel().select(model.index(1, 0), trace.selectionModel().SelectionFlag.Select
                                  | trace.selectionModel().SelectionFlag.Rows)
    first = _row_point(trace, 0)
    _send(trace, QEvent.Type.MouseButtonPress, first)
    assert drags == [] and len(trace.selected_rows()) == 2  # the selection survives the press
    _send(trace, QEvent.Type.MouseMove, first + QPoint(1, 0))
    assert drags == []  # not far enough yet
    _send(trace, QEvent.Type.MouseMove, first + QPoint(0, 40))
    assert len(drags) == 1 and messages_from_mime(drags[0]) == [ENGINE, BRAKE]
    _send(trace, QEvent.Type.MouseMove, first + QPoint(0, 60))
    _send(trace, QEvent.Type.MouseButtonRelease, first + QPoint(0, 60))
    assert len(drags) == 1 and len(trace.selected_rows()) == 2
    trace.close()
    trace.deleteLater()


def test_pressing_on_another_row_still_drag_selects(app, database, drags):
    model = _model(database)
    trace = shown_trace(app, model)
    trace.selectRow(0)
    _send(trace, QEvent.Type.MouseButtonPress, _row_point(trace, 2))
    _send(trace, QEvent.Type.MouseMove, _row_point(trace, 4))
    _send(trace, QEvent.Type.MouseButtonRelease, _row_point(trace, 4))
    assert drags == []
    assert trace.selected_rows().tolist() == [2, 3, 4]
    trace.close()
    trace.deleteLater()


def test_a_click_on_a_selected_row_selects_just_that_row(app, database, drags):
    model = _model(database)
    trace = shown_trace(app, model)
    trace.selectRow(0)
    trace.selectionModel().select(model.index(2, 0), trace.selectionModel().SelectionFlag.Select
                                  | trace.selectionModel().SelectionFlag.Rows)
    point = _row_point(trace, 2)
    _send(trace, QEvent.Type.MouseButtonPress, point)
    _send(trace, QEvent.Type.MouseButtonRelease, point)
    assert drags == [] and trace.selected_rows().tolist() == [2]
    assert trace.currentIndex() == model.index(2, 0) or trace.currentIndex().row() == 2
    trace.close()
    trace.deleteLater()


# -- the drops ------------------------------------------------------------------------


def _drop(widget, mime):
    event = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier)
    widget.dropEvent(event)
    return event


def test_dropping_a_message_on_the_graph_adds_a_group_and_its_lanes(window, log_files):
    _load(window, log_files[0])
    _drop(window.graph.canvas, messages_to_mime([ENGINE]))
    wait_until(lambda: not window.is_decoding())
    assert [group.name for group in window.signals.groups] == ["Engine"]
    assert [entry.ref.signal for entry in window.signals.groups[0].entries] == ["Rpm", "Gear"]
    assert [series.ref.signal for series in window.graph.series] == ["Rpm", "Gear"]
    assert "Added 2 signals of Engine." in window.status_label.text()

    _drop(window.graph.canvas, messages_to_mime([ENGINE]))
    assert len(window.signals.groups) == 1 and len(window.signals) == 2
    assert "All signals of Engine are already in the list." in window.status_label.text()


def test_dropping_a_message_on_the_signal_list_adds_the_group(window, log_files):
    _load(window, log_files[0])
    model = window.signal_panel.model
    assert model.dropMimeData(messages_to_mime([ENGINE]), Qt.DropAction.CopyAction, -1, 0, QModelIndex())
    wait_until(lambda: not window.is_decoding())
    assert [group.name for group in window.signals.groups] == ["Engine"]
    assert len(window.signals) == 2
