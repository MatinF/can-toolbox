"""The Signal Browser's tree: messages and signals of the open log, with their DBC descriptions."""

from __future__ import annotations

import re

from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QMenu, QTreeWidget, QTreeWidgetItem

from can_toolbox.canlog.refs import SignalRef
from can_toolbox.canlog.text import one_line
from can_toolbox.ui.graphics import refs_to_mime

SIGNAL_COLUMN = 0
DESCRIPTION_COLUMN = 1
OWNER_ROLE = Qt.ItemDataRole.UserRole + 1


class SignalTree(QTreeWidget):
    """Messages and signals that the log and DBCs provide; drag a signal onto the graph.

    The second column shows the DBC comment of each message and signal on one line (the full
    text is the tooltip). A right click on the header hides or shows it.
    """

    signal_activated = Signal(object)
    description_toggled = Signal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setColumnCount(2)
        self.setHeaderLabels(["Signal", "Description"])
        self.setDragEnabled(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        header = self.header()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(SIGNAL_COLUMN, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(DESCRIPTION_COLUMN, QHeaderView.ResizeMode.Stretch)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._header_menu)
        self.setColumnWidth(SIGNAL_COLUMN, 190)
        self.itemDoubleClicked.connect(self._activate)

    def set_headers(self, signal: str, description: str) -> None:
        self.setHeaderLabels([signal, description])

    def description_visible(self) -> bool:
        return not self.isColumnHidden(DESCRIPTION_COLUMN)

    def set_description_visible(self, visible: bool) -> None:
        self.setColumnHidden(DESCRIPTION_COLUMN, not visible)

    def _header_menu(self, position) -> None:
        menu = QMenu(self)
        action = menu.addAction(self.headerItem().text(DESCRIPTION_COLUMN))
        action.setCheckable(True)
        action.setChecked(self.description_visible())
        chosen = menu.exec(self.header().mapToGlobal(position))
        if chosen is action:
            self.set_description_visible(action.isChecked())
            self.description_toggled.emit(action.isChecked())

    def populate(self, entries) -> None:
        from can_toolbox.canlog.refs import BUS_KEY
        from can_toolbox.canlog.view import format_key

        self.clear()
        for entry in entries:
            where = f"CAN {entry.channel}" if entry.key == BUS_KEY else f"{format_key(entry.key)}, CAN {entry.channel}"
            parent = QTreeWidgetItem([f"{entry.message}  [{where}]", one_line(entry.comment)])
            parent.setToolTip(SIGNAL_COLUMN, f"{entry.frames:,} frames")
            if entry.comment:
                parent.setToolTip(DESCRIPTION_COLUMN, entry.comment)
            parent.setFlags(parent.flags() & ~Qt.ItemFlag.ItemIsDragEnabled)
            parent.setData(0, OWNER_ROLE, (entry.channel, entry.message))
            descriptions = tuple(entry.descriptions) + ("",) * (len(entry.signals) - len(entry.descriptions))
            for name, description in zip(entry.signals, descriptions):
                child = QTreeWidgetItem([name, one_line(description)])
                if description:
                    child.setToolTip(DESCRIPTION_COLUMN, description)
                child.setData(0, Qt.ItemDataRole.UserRole, SignalRef(entry.channel, entry.key, entry.message, name).follow())
                parent.addChild(child)
            self.addTopLevelItem(parent)

    def apply_filter(self, text: str, *, channel=None, message=None, regex: bool = False) -> None:
        """Show the signals whose name or description matches the search text, in ``channel`` and ``message``.

        Plain text is a case-insensitive substring; with ``regex`` it is a case-insensitive
        regular expression. An invalid expression raises :class:`re.error` before anything changes.
        """
        text = text.strip()
        if regex and text:
            pattern = re.compile(text, re.IGNORECASE)

            def matches(item) -> bool:
                return any(pattern.search(item.text(column)) for column in (SIGNAL_COLUMN, DESCRIPTION_COLUMN))
        else:
            needle = text.casefold()

            def matches(item) -> bool:
                return any(needle in item.text(column).casefold() for column in (SIGNAL_COLUMN, DESCRIPTION_COLUMN))
        searching = bool(text)
        for index in range(self.topLevelItemCount()):
            parent = self.topLevelItem(index)
            owner = parent.data(0, OWNER_ROLE) or (None, None)
            if (channel is not None and owner[0] != channel) or (message is not None and owner[1] != message):
                parent.setHidden(True)
                continue
            parent_hit = matches(parent)
            visible = 0
            for child_index in range(parent.childCount()):
                child = parent.child(child_index)
                hit = not searching or parent_hit or matches(child)
                child.setHidden(not hit)
                visible += hit
            parent.setHidden(visible == 0)
            parent.setExpanded((searching or message is not None) and visible > 0)

    def selected_refs(self) -> list[SignalRef]:
        return [ref for item in self.selectedItems() if (ref := item.data(0, Qt.ItemDataRole.UserRole))]

    def mimeData(self, items):
        refs = [item.data(0, Qt.ItemDataRole.UserRole) for item in items]
        refs = [ref for ref in refs if ref]
        return refs_to_mime(refs) if refs else QMimeData()

    def _activate(self, item, _column) -> None:
        ref = item.data(0, Qt.ItemDataRole.UserRole)
        if ref:
            self.signal_activated.emit(ref)
