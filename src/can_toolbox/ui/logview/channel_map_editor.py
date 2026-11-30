"""The Channel Mapping section of the DBC Files panel: named sets of channel pairs, laid out like CANoe's tab.

Every finished edit is applied to the open logs at once through ``apply(sets, renames, removed)``, so the sets
the window holds are always valid; an edit that is not valid shows why and the table goes back to the sets.
"""

from __future__ import annotations

import dataclasses
from collections import Counter
from collections.abc import Callable, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.canlog.channel_map import (
    BUS_CAN,
    MAX_CHANNEL,
    MIN_CHANNEL,
    ChannelMapError,
    ChannelMapSet,
    ChannelPair,
    parse_pairs,
    validate_sets,
)
from can_toolbox.ui.logview.log_set import LogSet
from can_toolbox.ui.widgets import TextBinder

_BUS, _SOURCE, _DESTINATION = range(3)


class _ChannelDelegate(QStyledItemDelegate):
    """A spin box for a channel number; the value is stored when the editor closes, not on every arrow click."""

    def createEditor(self, parent, option, index):
        box = QSpinBox(parent)
        box.setRange(MIN_CHANNEL, MAX_CHANNEL)
        return box

    def setEditorData(self, editor, index) -> None:
        editor.setValue(int(index.data(Qt.ItemDataRole.EditRole) or MIN_CHANNEL))

    def setModelData(self, editor, model, index) -> None:
        editor.interpretText()
        model.setData(index, str(editor.value()), Qt.ItemDataRole.EditRole)


class ChannelMapEditor(QWidget):
    """Create, copy, rename and delete channel mapping sets and edit the pairs of each."""

    def __init__(self, logs: LogSet, binder: TextBinder,
                 apply: Callable[[Sequence[ChannelMapSet], dict[str, str], tuple[str, ...]], None],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._binder = binder
        self._tr = binder.tr
        self.logs = logs
        self._apply = apply
        self._select: str | None = None
        self._loading = False
        self._editable = True

        self.set_label = QLabel()
        self.set_list = QListWidget()
        self.new_button = QPushButton()
        self.copy_button = QPushButton()
        self.rename_button = QPushButton()
        self.delete_button = QPushButton()
        left = QVBoxLayout()
        left.addWidget(self.set_label)
        left.addWidget(self.set_list, 1)
        for button in (self.new_button, self.copy_button, self.rename_button, self.delete_button):
            left.addWidget(button)

        self.table_label = QLabel()
        self.table = QTableWidget(0, 3)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                   | QAbstractItemView.EditTrigger.EditKeyPressed
                                   | QAbstractItemView.EditTrigger.AnyKeyPressed)
        delegate = _ChannelDelegate(self.table)
        self.table.setItemDelegateForColumn(_SOURCE, delegate)
        self.table.setItemDelegateForColumn(_DESTINATION, delegate)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(_BUS, QHeaderView.ResizeMode.ResizeToContents)
        self.add_row_button = QPushButton()
        self.remove_row_button = QPushButton()
        rows = QHBoxLayout()
        rows.addWidget(self.add_row_button)
        rows.addWidget(self.remove_row_button)
        rows.addStretch()
        self.quick_input = QLineEdit()
        self.quick_button = QPushButton()
        quick = QHBoxLayout()
        quick.addWidget(self.quick_input, 1)
        quick.addWidget(self.quick_button)
        self.hint = QLabel()
        self.hint.setObjectName("hintLabel")
        self.hint.setWordWrap(True)
        right = QVBoxLayout()
        right.addWidget(self.table_label)
        right.addWidget(self.table, 1)
        right.addLayout(rows)
        right.addLayout(quick)
        right.addWidget(self.hint)

        body = QHBoxLayout()
        body.addLayout(left)
        body.addLayout(right, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(body, 1)
        self.error_label = QLabel()
        self.error_label.setObjectName("errorLabel")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)

        self.set_list.currentItemChanged.connect(lambda *_args: self._show_pairs())
        self.new_button.clicked.connect(self.new_set)
        self.copy_button.clicked.connect(self.copy_set)
        self.rename_button.clicked.connect(self.rename_set)
        self.delete_button.clicked.connect(self.delete_set)
        self.add_row_button.clicked.connect(self.add_row)
        self.remove_row_button.clicked.connect(self.remove_row)
        self.quick_button.clicked.connect(self.apply_quick_entry)
        self.quick_input.returnPressed.connect(self.apply_quick_entry)
        self.table.itemChanged.connect(self._pair_edited)
        logs.changed.connect(self.refresh)
        self.update_language()

    # -- the sets ------------------------------------------------------------------

    def update_language(self) -> None:
        tr = self._tr
        self.set_label.setText(tr("Channel mapping sets"))
        self.table_label.setText(tr("Channels of the selected set"))
        for button, key in ((self.new_button, "New"), (self.copy_button, "Copy"), (self.rename_button, "Rename"),
                            (self.delete_button, "Delete"), (self.add_row_button, "Add Row"),
                            (self.remove_row_button, "Remove Row"), (self.quick_button, "Apply")):
            button.setText(tr(key))
        self.table.setHorizontalHeaderLabels([tr("Bus Type"), tr("Source Channel"), tr("Destination Channel")])
        self.quick_input.setPlaceholderText(tr("Quick entry, for example 1=3, 2=4"))
        self.hint.setText(tr("Channels a set does not list keep their number."))
        self.refresh()

    def set_editable(self, editable: bool) -> None:
        """Mapping edits rebuild the open logs: nothing changes them while a log is read or a capture runs."""
        self._editable = editable
        self._enable_buttons()

    @property
    def sets(self) -> list[ChannelMapSet]:
        return list(self.logs.mapping_sets)

    def current_name(self) -> str | None:
        item = self.set_list.currentItem()
        return item.text() if item is not None else None

    def refresh(self) -> None:
        """Show the sets of the window again, on the one that was selected (or the one just made)."""
        wanted = self._select or self.current_name()
        self._select = None
        names = [mapping.name for mapping in self.sets]
        self.set_list.blockSignals(True)
        self.set_list.clear()
        self.set_list.addItems(names)
        self.set_list.blockSignals(False)
        self.set_list.setCurrentRow(names.index(wanted) if wanted in names else (0 if names else -1))
        self._show_pairs()

    def _enable_buttons(self) -> None:
        has_set = self.current_name() is not None
        for button in (self.copy_button, self.rename_button, self.delete_button, self.add_row_button,
                       self.remove_row_button, self.quick_button):
            button.setEnabled(self._editable and has_set)
        self.new_button.setEnabled(self._editable)
        self.quick_input.setEnabled(self._editable and has_set)
        self.table.setEnabled(self._editable and has_set)
        self.set_list.setEnabled(True)

    def _show_pairs(self) -> None:
        self._enable_buttons()
        self._loading = True
        try:
            self.table.setRowCount(0)
            mapping = next((item for item in self.sets if item.name == self.current_name()), None)
            for pair in mapping.pairs if mapping is not None else ():
                self._append_row(pair.source, pair.destination)
        finally:
            self._loading = False

    def _append_row(self, source: int, destination: int) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        bus = QTableWidgetItem(BUS_CAN)
        bus.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        self.table.setItem(row, _BUS, bus)
        for column, value in ((_SOURCE, source), (_DESTINATION, destination)):
            self.table.setItem(row, column, QTableWidgetItem(str(value)))

    def _rows(self) -> list[tuple[int, int]]:
        return [(int(self.table.item(row, _SOURCE).text()), int(self.table.item(row, _DESTINATION).text()))
                for row in range(self.table.rowCount())]

    def _ask_name(self, title: str, default: str) -> str | None:
        text, accepted = QInputDialog.getText(self, title, self._tr("Name of the channel mapping:"), text=default)
        return text.strip() if accepted else None

    def _name_error(self, name: str, ignore: str | None = None) -> str:
        if not name:
            return self._tr("A channel mapping needs a name")
        if any(other.name.casefold() == name.casefold() for other in self.sets if other.name != ignore):
            return self._tr("Two channel mappings are named '{name}'", name=name)
        return ""

    def _fresh_name(self, base: str) -> str:
        name, number = base, 1
        while self._name_error(name):
            number += 1
            name = f"{base} {number}"
        return name

    def _commit(self, sets: list[ChannelMapSet], *, renames: dict[str, str] | None = None,
                removed: tuple[str, ...] = (), select: str | None = None) -> bool:
        """Apply ``sets`` to the open logs when they are valid; otherwise say why and show the sets as they are."""
        try:
            for mapping in sets:
                mapping.validate()
            validate_sets(sets)
        except ChannelMapError as exc:
            self.error_label.setText(str(exc))
            self._show_pairs()
            return False
        self.error_label.clear()
        self._select = select
        self._apply(sets, renames or {}, removed)
        self.refresh()  # the window emits ``changed`` only when it applied something; show the result either way
        return True

    def _replace(self, name: str, mapping: ChannelMapSet) -> list[ChannelMapSet]:
        return [mapping if item.name == name else item for item in self.sets]

    def new_set(self) -> None:
        name = self._ask_name(self._tr("New Channel Mapping"), self._fresh_name(self._tr("Mapping")))
        if name is None:
            return
        if message := self._name_error(name):
            self.error_label.setText(message)
            return
        self._commit([*self.sets, ChannelMapSet(name, ())], select=name)

    def copy_set(self) -> None:
        current = self.current_name()
        if current is None:
            return
        name = self._ask_name(self._tr("Copy Channel Mapping"), self._fresh_name(f"{current} {self._tr('copy')}"))
        if name is None:
            return
        if message := self._name_error(name):
            self.error_label.setText(message)
            return
        source = next(item for item in self.sets if item.name == current)
        self._commit([*self.sets, ChannelMapSet(name, source.pairs)], select=name)

    def rename_set(self) -> None:
        current = self.current_name()
        if current is None:
            return
        name = self._ask_name(self._tr("Rename Channel Mapping"), current)
        if name is None or name == current:
            return
        if message := self._name_error(name, ignore=current):
            self.error_label.setText(message)
            return
        source = next(item for item in self.sets if item.name == current)
        self._commit(self._replace(current, dataclasses.replace(source, name=name)),
                     renames={current: name}, select=name)

    def _confirm_delete(self, name: str, count: int) -> bool:
        answer = QMessageBox.question(
            self, self._tr("Delete Channel Mapping"),
            self._tr("{count} log(s) use '{name}'. Delete it and show their channels as logged?",
                     count=count, name=name))
        return answer == QMessageBox.StandardButton.Yes

    def delete_set(self) -> None:
        current = self.current_name()
        if current is None:
            return
        count = Counter(entry.mapping for entry in self.logs).get(current, 0)
        if count and not self._confirm_delete(current, count):
            return
        self._commit([item for item in self.sets if item.name != current], removed=(current,))

    # -- the pairs -----------------------------------------------------------------

    def _commit_pairs(self, pairs: list[tuple[int, int]]) -> None:
        current = self.current_name()
        if current is None:
            return
        mapping = ChannelMapSet(current, tuple(ChannelPair(source, destination) for source, destination in pairs))
        self._commit(self._replace(current, mapping), select=current)

    def _pair_edited(self, item) -> None:
        if self._loading or item.column() == _BUS:
            return
        try:
            pairs = self._rows()
        except ValueError:
            self._show_pairs()
            return
        self._commit_pairs(pairs)

    def add_row(self) -> None:
        if self.current_name() is None:
            return
        taken = {source for source, _destination in self._rows()}
        source = next((number for number in range(MIN_CHANNEL, MAX_CHANNEL + 1) if number not in taken), MIN_CHANNEL)
        self._commit_pairs([*self._rows(), (source, source)])

    def remove_row(self) -> None:
        rows = {index.row() for index in self.table.selectedIndexes()}
        if not rows and self.table.rowCount():
            rows = {self.table.rowCount() - 1}
        pairs = [pair for row, pair in enumerate(self._rows()) if row not in rows]
        self._commit_pairs(pairs)

    def apply_quick_entry(self) -> None:
        """Replace the pairs of the selected set by the typed ones (``1=3, 2=4``)."""
        if self.current_name() is None:
            return
        try:
            pairs = parse_pairs(self.quick_input.text())
        except ChannelMapError as exc:
            self.error_label.setText(str(exc))
            return
        self.quick_input.clear()
        self._commit_pairs([(pair.source, pair.destination) for pair in pairs])
