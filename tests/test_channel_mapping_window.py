"""Channel mapping in the real window: the editor, the Logs panel combo, the Channels dialog, workspaces."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox  # noqa: E402

from can_toolbox.canlog.channel_map import ChannelMapSet, ChannelPair  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401  (fixtures and helpers)
    _cell,
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui

TO3 = ChannelMapSet("to3", (ChannelPair(1, 3),))
SWAP = ChannelMapSet("swap", (ChannelPair(1, 3), ChannelPair(3, 1)))


def _settled(viewer):
    """Every worker is done and its result delivered (a finished thread may still have signals queued)."""
    for _ in range(3):
        QApplication.processEvents()
        wait_until(lambda: not viewer.is_busy() and not viewer.is_decoding())


def _trace_channels(viewer) -> set[str]:
    return {_cell(viewer, row, 1) for row in range(viewer.model.rowCount())}


def _catalog_channels(viewer) -> set[int]:
    return {entry.channel for entry in viewer.source.catalog()}


def _editor(viewer):
    viewer.show_dbc_panel("mapping")
    return viewer.mapping_editor


def _answer_name(monkeypatch, name):
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: (name, True))


def _pairs(viewer, name):
    return [(pair.source, pair.destination) for pair in viewer.logs.mapping_named(name).pairs]


def test_the_editor_creates_edits_and_applies_sets_at_once(window, log_files, monkeypatch):  # noqa: F811
    editor = _editor(window)
    assert editor.current_name() is None and not editor.table.isEnabled()
    _answer_name(monkeypatch, "Car A")
    editor.new_set()
    assert editor.current_name() == "Car A" and editor.table.isEnabled()
    assert [mapping.name for mapping in window.logs.mapping_sets] == ["Car A"]
    editor.add_row()  # CAN 1 -> CAN 1
    editor.table.item(0, 2).setText("3")  # what the spin box delegate stores: CAN 1 -> CAN 3
    assert _pairs(window, "Car A") == [(1, 3)]
    editor.quick_input.setText("2=4")
    editor.apply_quick_entry()
    assert _pairs(window, "Car A") == [(2, 4)] and editor.table.rowCount() == 1
    editor.add_row()  # next free source channel
    editor.table.item(1, 2).setText("5")
    assert _pairs(window, "Car A") == [(2, 4), (1, 5)]
    _answer_name(monkeypatch, "Car B")
    editor.copy_set()
    assert [mapping.name for mapping in window.logs.mapping_sets] == ["Car A", "Car B"]
    assert _pairs(window, "Car B") == _pairs(window, "Car A") and editor.current_name() == "Car B"
    combo = window.logs_panel.mapping_combo(0) if len(window.logs) else None
    assert combo is None
    _load(window, log_files[0])
    combo = window.logs_panel.mapping_combo(0)
    assert [combo.itemText(index) for index in range(combo.count())] == ["None", "Car A", "Car B"]


def test_a_log_using_the_set_follows_an_edit_of_its_pairs(window, log_files, monkeypatch):  # noqa: F811
    _load(window, log_files[0])
    window.apply_mapping_sets([ChannelMapSet("m", ())])
    window.set_source_mapping(window.logs.active, "m")
    _settled(window)
    editor = _editor(window)
    editor.add_row()  # 1 -> 1: the log is mapped again, and the editor is locked until that is done
    _settled(window)
    editor.table.item(0, 2).setText("3")
    _settled(window)
    assert _trace_channels(window) == {"2", "3"} and window.logs.active.mapping == "m"


def test_the_editor_refuses_bad_input_and_keeps_the_sets(window, monkeypatch):  # noqa: F811
    window.apply_mapping_sets([ChannelMapSet("one", ())])
    editor = _editor(window)
    editor.quick_input.setText("1=2, 1=3")
    editor.apply_quick_entry()
    assert "twice" in editor.error_label.text() and editor.table.rowCount() == 0
    editor.add_row()
    editor.add_row()
    assert [pair.source for pair in window.logs.mapping_named("one").pairs] == [1, 2]
    editor.table.item(1, 1).setText("1")  # the same source channel twice
    assert "mapped twice" in editor.error_label.text()
    assert _pairs(window, "one") == [(1, 1), (2, 2)] and editor.table.item(1, 1).text() == "2"
    _answer_name(monkeypatch, "ONE")
    editor.new_set()  # names differ only in case
    assert "named" in editor.error_label.text() and [m.name for m in window.logs.mapping_sets] == ["one"]
    _answer_name(monkeypatch, "  ")
    editor.new_set()
    assert "needs a name" in editor.error_label.text() and len(window.logs.mapping_sets) == 1


def test_rename_follows_the_logs_and_delete_asks_when_a_set_is_in_use(window, log_files, monkeypatch):  # noqa: F811
    _load(window, log_files[0])
    window.apply_mapping_sets([TO3, SWAP])
    window.set_source_mapping(window.logs.active, "to3")
    _settled(window)
    log = window.logs.active.log
    editor = _editor(window)
    editor.set_list.setCurrentRow(0)
    _answer_name(monkeypatch, "renamed")
    editor.rename_set()
    _settled(window)
    assert window.logs.active.mapping == "renamed" and window.logs.active.log is log  # no re-read
    assert editor.current_name() == "renamed"
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: asked.append(args[2])
                        or QMessageBox.StandardButton.No)
    editor.delete_set()
    assert asked and "1 log(s) use 'renamed'" in asked[0] and editor.current_name() == "renamed"
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    editor.delete_set()
    _settled(window)
    assert [mapping.name for mapping in window.logs.mapping_sets] == ["swap"]
    assert window.logs.active.mapping is None and _trace_channels(window) == {"1", "2"}
    editor.delete_set()  # not in use: no question
    assert window.logs.mapping_sets == [] and editor.current_name() is None


def test_the_editor_is_locked_while_a_log_is_read(window, log_files):  # noqa: F811
    editor = _editor(window)
    editor.set_editable(False)
    assert not editor.new_button.isEnabled()
    editor.set_editable(True)
    assert editor.new_button.isEnabled()


def test_a_set_picked_in_the_logs_panel_moves_the_channels_without_reading_the_file(window, log_files):  # noqa: F811
    _load(window, log_files[0])
    entry = window.logs.active
    log = entry.log
    assert _trace_channels(window) == {"1", "2"} and _catalog_channels(window) == {1}
    window.apply_mapping_sets([TO3])
    combo = window.logs_panel.mapping_combo(0)
    assert [combo.itemText(index) for index in range(combo.count())] == ["None", "to3"]

    combo.setCurrentIndex(combo.findData("to3"))
    combo.activated.emit(combo.currentIndex())
    _settled(window)
    assert entry.mapping == "to3" and entry.log is log  # the frames in memory were mapped again
    assert _trace_channels(window) == {"2", "3"} and _catalog_channels(window) == {3}
    assert window.logs_panel.mapping_combo(0).currentData() == "to3"
    assert not window.mapping_label.isHidden() and "drive.blf: to3" in window.mapping_label.toolTip()
    assert "Channel Mapping: to3" in window.info.toPlainText()

    window.set_source_mapping(entry, None)
    _settled(window)
    assert entry.mapping is None and _trace_channels(window) == {"1", "2"} and window.mapping_label.isHidden()


def test_renaming_follows_and_deleting_releases_the_logs_using_a_set(window, log_files):  # noqa: F811
    _load(window, log_files[0])
    entry = window.logs.active
    window.apply_mapping_sets([TO3])
    window.set_source_mapping(entry, "to3")
    _settled(window)
    view = entry.view

    window.apply_mapping_sets([ChannelMapSet("renamed", TO3.pairs)], {"to3": "renamed"})
    assert entry.mapping == "renamed" and entry.view is view  # same pairs: nothing to rebuild
    assert window.logs_panel.mapping_combo(0).currentData() == "renamed"

    window.apply_mapping_sets([ChannelMapSet("renamed", (ChannelPair(1, 4),))])
    _settled(window)
    assert _trace_channels(window) == {"2", "4"}  # edited pairs map the log again

    window.apply_mapping_sets([], removed=("renamed",))
    _settled(window)
    assert entry.mapping is None and _trace_channels(window) == {"1", "2"}


def test_channel_mapping_is_saved_in_the_workspace_and_cleared_by_a_new_one(window, log_files, tmp_path):  # noqa: F811
    _load(window, log_files[0])
    window.apply_mapping_sets([TO3])
    window.set_source_mapping(window.logs.active, "to3")
    _settled(window)
    path = tmp_path / "mapped.cantoolbox.json"
    assert window.save_workspace(path)

    window._reset_workspace()
    assert window.logs.mapping_sets == [] and not len(window.logs) and window.mapping_label.isHidden()
    window.open_workspace(path)
    wait_until(lambda: window._pending_workspace is None and not window.is_busy() and not window.is_decoding())
    assert [mapping.name for mapping in window.logs.mapping_sets] == ["to3"]
    assert window.logs.active.mapping == "to3" and _trace_channels(window) == {"2", "3"}
    assert not window.mapping_label.isHidden()
