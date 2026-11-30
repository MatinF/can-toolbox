"""The DBC Files panel: the DBC files of the window under the channel each one decodes, beside Channel Mapping."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.ui import theme as app_theme
from can_toolbox.ui.logview.dbc_set import MAX_CHANNEL_CHOICES, DbcSet
from can_toolbox.ui.logview.log_set import LogSet
from can_toolbox.ui.widgets import TextBinder

_DATA = Qt.ItemDataRole.UserRole


class _DbcTree(QTreeWidget):
    """The tree; a DBC dragged onto a channel node asks for the assignment instead of moving the item."""

    dropped = Signal(list, int)  # (path, channel) items, destination channel
    files_dropped = Signal(list, int)  # .dbc files dragged in from outside, destination channel
    delete_pressed = Signal()

    def channel_at(self, point) -> int | None:
        item = self.itemAt(point)
        if item is not None and item.parent() is not None:
            item = item.parent()
        return None if item is None else int(item.data(0, _DATA))

    def selected_dbcs(self) -> list[tuple[str, int]]:
        return [tuple(item.data(0, _DATA)) for item in self.selectedItems() if item.parent() is not None]

    @staticmethod
    def _dbc_urls(event) -> list[str]:
        mime = event.mimeData()
        urls = mime.urls() if mime.hasUrls() else []
        return [str(Path(url.toLocalFile())) for url in urls
                if url.isLocalFile() and url.toLocalFile().lower().endswith(".dbc")]

    def dragEnterEvent(self, event) -> None:
        if event.source() is self or self._dbc_urls(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        channel = self.channel_at(event.position().toPoint())
        internal = event.source() is self and bool(self.selected_dbcs())
        if channel is None or not (internal or self._dbc_urls(event)):
            event.ignore()
            return
        event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        channel = self.channel_at(event.position().toPoint())
        internal = event.source() is self
        items = self.selected_dbcs() if internal else []
        files = [] if internal else self._dbc_urls(event)
        event.ignore()  # the tree is rebuilt from the model, Qt must not move the item itself
        if channel is None:
            return
        if items:
            self.dropped.emit(items, channel)
        elif files:
            self.files_dropped.emit(files, channel)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_pressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class DbcPanel(QWidget):
    """Two sections side by side: **DBC Files** (this class) and **Channel Mapping** (set with :meth:`set_mapping`)."""

    add_requested = Signal(int)  # the channel to assign the chosen files to
    remove_requested = Signal(list)
    assign_requested = Signal(list, int)  # (path, channel) items, destination channel
    files_dropped = Signal(list, int)  # .dbc files dragged in from outside, destination channel
    locate_requested = Signal(object)

    def __init__(self, dbcs: DbcSet, logs: LogSet, binder: TextBinder, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._binder = binder
        self.dbcs = dbcs
        self.logs = logs
        # The window sets this to say which channels the open logs have.
        self.open_channels: Callable[[], set[int]] = set
        self._collapsed: set[int] = set()
        self._refreshing = False

        self.tree = _DbcTree()
        self.tree.setColumnCount(2)
        self.tree.setRootIsDecorated(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setDragEnabled(True)
        self.tree.setAcceptDrops(True)
        self.tree.setDropIndicatorShown(True)
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.add_button = QPushButton()
        self.remove_button = QPushButton()
        buttons = QHBoxLayout()
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.remove_button)
        buttons.addStretch()
        self.dbc_title = QLabel()
        self.dbc_title.setObjectName("sectionTitle")
        self.dbc_hint = QLabel()
        self.dbc_hint.setObjectName("hintLabel")
        self.dbc_hint.setWordWrap(True)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(6, 6, 6, 6)
        left_layout.addWidget(self.dbc_title)
        left_layout.addWidget(self.dbc_hint)
        left_layout.addWidget(self.tree, 1)
        left_layout.addLayout(buttons)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(left)
        self.mapping_title = QLabel()
        self.mapping_title.setObjectName("sectionTitle")
        self._right = QWidget()
        self._right_layout = QVBoxLayout(self._right)
        self._right_layout.setContentsMargins(6, 6, 6, 6)
        self._right_layout.addWidget(self.mapping_title)
        self.splitter.addWidget(self._right)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.splitter)

        self.add_button.clicked.connect(lambda: self.add_requested.emit(self.target_channel()))
        self.remove_button.clicked.connect(self._remove_selected)
        self.tree.delete_pressed.connect(self._remove_selected)
        self.tree.dropped.connect(self._drop_on)
        self.tree.files_dropped.connect(self.files_dropped)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        self.tree.itemCollapsed.connect(self._remember_collapsed)
        self.tree.itemExpanded.connect(self._remember_collapsed)
        self.tree.customContextMenuRequested.connect(self._show_menu)
        self.tree.itemSelectionChanged.connect(self._enable_buttons)
        dbcs.changed.connect(self.refresh)
        logs.changed.connect(self.refresh)
        logs.view_changed.connect(self.refresh)
        app_theme.manager.changed.connect(self._theme_changed)  # a bound method: dropped with the widget
        self._editable = True
        self.update_language()

    # -- the mapping section -------------------------------------------------------

    def set_mapping(self, widget: QWidget) -> None:
        """The Channel Mapping section: the editor the window built."""
        self._right_layout.addWidget(widget, 1)

    # -- contents ------------------------------------------------------------------

    def update_language(self) -> None:
        tr = self._binder.tr
        self.dbc_title.setText(tr("DBC Files"))
        self.dbc_hint.setText(tr("A DBC assigned to a channel wins over one assigned to all channels."))
        self.mapping_title.setText(tr("Channel Mapping"))
        self.add_button.setText(tr("Add…"))
        self.remove_button.setText(tr("Remove"))
        self.tree.setHeaderLabels([tr("DBC file"), tr("Folder")])
        self.refresh()

    def _theme_changed(self, _theme=None) -> None:
        self.refresh()

    def set_editable(self, editable: bool) -> None:
        """The tree follows the window: nothing changes the DBC set while a log is being read."""
        self._editable = editable
        self.tree.setEnabled(editable)
        self._enable_buttons()

    def _enable_buttons(self) -> None:
        self.add_button.setEnabled(self._editable)
        self.remove_button.setEnabled(self._editable and bool(self.tree.selected_dbcs()))

    def channel_name(self, channel: int) -> str:
        return self._binder.tr("All channels") if channel == 0 else f"CAN {channel}"

    def _channels(self) -> list[int]:
        return sorted({0, *self.dbcs.channels(), *self.open_channels()})

    def refresh(self) -> None:
        """Rebuild the tree: a node per channel in use, the DBC files of each below it, missing ones in grey."""
        self._refreshing = True
        selected = {tuple(item.data(0, _DATA)) for item in self.tree.selectedItems() if item.parent() is not None}
        try:
            self.tree.clear()
            grey = QBrush(QColor(app_theme.manager.theme.disabled_text))
            tr = self._binder.tr
            for channel in self._channels():
                node = QTreeWidgetItem([self.channel_name(channel), ""])
                node.setData(0, _DATA, channel)
                node.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDropEnabled)
                font = node.font(0)
                font.setBold(True)
                node.setFont(0, font)
                self.tree.addTopLevelItem(node)
                for path, assigned in self.dbcs.of_channel(channel):
                    folder = str(Path(path).parent)
                    missing = not Path(path).is_file()
                    child = QTreeWidgetItem([Path(path).name, f"{folder}  ({tr('Not found')})" if missing else folder])
                    child.setData(0, _DATA, (path, assigned))
                    child.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                                   | Qt.ItemFlag.ItemIsDragEnabled)
                    child.setToolTip(0, path)
                    child.setToolTip(1, path)
                    if missing:
                        child.setForeground(0, grey)
                        child.setForeground(1, grey)
                    node.addChild(child)
                    child.setSelected((path, assigned) in selected)
                node.setExpanded(channel not in self._collapsed)
        finally:
            self._refreshing = False
        self._enable_buttons()

    def _remember_collapsed(self, node) -> None:
        if self._refreshing or node.parent() is not None:
            return
        channel = int(node.data(0, _DATA))
        if node.isExpanded():
            self._collapsed.discard(channel)
        else:
            self._collapsed.add(channel)

    # -- actions -------------------------------------------------------------------

    def target_channel(self) -> int:
        """The channel a new file goes to: the selected node, or the channel of the selected file, else all."""
        for item in self.tree.selectedItems():
            return int((item.parent() or item).data(0, _DATA))
        return 0

    def _remove_selected(self) -> None:
        items = self.tree.selected_dbcs()
        if items and self._editable:
            self.remove_requested.emit(items)

    def _drop_on(self, items: list, channel: int) -> None:
        if not self._editable:
            return
        self.assign_requested.emit(list(items), channel)

    def drop_on_channel(self, items: list, channel: int) -> None:
        """What dropping ``items`` on the node of ``channel`` does (the drop event calls this)."""
        self._drop_on(items, channel)

    def _double_clicked(self, item, _column) -> None:
        if item.parent() is None or not self._editable:
            return
        path, channel = tuple(item.data(0, _DATA))
        if not Path(path).is_file():
            self.locate_requested.emit((path, channel))

    def _show_menu(self, point) -> None:
        items = self.tree.selected_dbcs()
        if not items or not self._editable:
            return
        tr = self._binder.tr
        menu = QMenu(self)
        assign_menu = menu.addMenu(tr("Assign to Channel"))
        current = {channel for _path, channel in items}
        choices = {}
        for channel in range(0, MAX_CHANNEL_CHOICES + 1):
            action = assign_menu.addAction(self.channel_name(channel))
            action.setCheckable(True)
            action.setChecked(current == {channel})
            choices[action] = channel
        locate_action = None
        if len(items) == 1 and not Path(items[0][0]).is_file():
            locate_action = menu.addAction(tr("Locate…"))
        remove_action = menu.addAction(tr("Remove"))
        chosen = menu.exec(self.tree.viewport().mapToGlobal(point))
        if chosen is None:
            return
        if chosen in choices:
            self.assign_requested.emit(list(items), choices[chosen])
        elif chosen is locate_action and locate_action is not None:
            self.locate_requested.emit(items[0])
        elif chosen is remove_action:
            self.remove_requested.emit(items)
