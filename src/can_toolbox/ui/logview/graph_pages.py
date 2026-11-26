"""The Graphics tabs: each page is a signal list with its own lanes (a ``SignalSet``, its panel and its plot)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QPoint, Qt, Signal
from PySide6.QtWidgets import QInputDialog, QMenu, QSplitter, QTabWidget, QToolButton

if TYPE_CHECKING:  # the plot (pyqtgraph) is imported when the window builds its first page
    from can_toolbox.ui.graphics import GraphPanel
    from can_toolbox.ui.logview.signal_panel import SignalPanel
    from can_toolbox.ui.logview.signal_set import SignalSet


@dataclass(eq=False)
class GraphPage:
    signals: SignalSet
    panel: SignalPanel
    graph: GraphPanel
    splitter: QSplitter
    name: str = ""              # "" = the default "Graphics N"
    stale: bool = True          # lanes not drawn since the signal list or the series changed while hidden


class GraphPages(QObject):
    """The pages on a ``QTabWidget``; the one on screen is ``current``. Only it decodes and draws."""

    current_changed = Signal(object, object)       # (previous page or None, new page)
    page_added = Signal(object)
    page_removed = Signal(object)
    renamed = Signal(object)

    def __init__(self, tabs: QTabWidget, factory: Callable[[], GraphPage], binder) -> None:
        super().__init__(tabs)
        self._tabs = tabs
        self._factory = factory
        self._binder = binder
        self.pages: list[GraphPage] = []
        self._current: GraphPage | None = None
        tabs.setMovable(False)
        tabs.setDocumentMode(True)
        tabs.tabBar().setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tabs.tabBar().customContextMenuRequested.connect(self._show_menu)
        tabs.tabBar().tabBarDoubleClicked.connect(self._double_clicked)
        tabs.currentChanged.connect(self._tab_changed)
        self.add_button = QToolButton()
        self.add_button.setText("+")
        self.add_button.setAutoRaise(True)
        binder.bind(self.add_button.setToolTip, "New Graphics")
        self.add_button.clicked.connect(lambda: self.add())
        tabs.setCornerWidget(self.add_button)
        self.add(activate=True)

    @property
    def current(self) -> GraphPage:
        assert self._current is not None
        return self._current

    def title(self, page: GraphPage) -> str:
        return page.name or self._binder.tr("Graphics {number}", number=self.pages.index(page) + 1)

    def add(self, name: str = "", activate: bool = True) -> GraphPage:
        page = self._factory()
        page.name = name
        self.pages.append(page)
        self._tabs.blockSignals(True)
        self._tabs.addTab(page.splitter, "")
        self._tabs.blockSignals(False)
        if self._current is None:
            self._current = page
        self.retitle()
        self.page_added.emit(page)
        if activate:
            self.set_current(page)
        return page

    def remove(self, page: GraphPage) -> bool:
        if len(self.pages) <= 1 or page not in self.pages:
            return False
        if page is self._current:
            at = self.pages.index(page)
            neighbour = self.pages[at - 1] if at > 0 else self.pages[1]
            self.set_current(neighbour)
        index = self.pages.index(page)
        self._tabs.blockSignals(True)
        self._tabs.removeTab(index)
        self._tabs.blockSignals(False)
        self.pages.remove(page)
        self.retitle()
        self.page_removed.emit(page)
        page.splitter.setParent(None)
        page.splitter.deleteLater()
        page.signals.deleteLater()
        return True

    def rename(self, page: GraphPage, name: str) -> None:
        name = name.strip()
        if page.name == name:
            return
        page.name = name
        self.retitle()
        self.renamed.emit(page)

    def set_current(self, page: GraphPage) -> None:
        self._tabs.setCurrentIndex(self.pages.index(page))
        self._tab_changed(self._tabs.currentIndex())

    def reset(self) -> GraphPage:
        """One empty page, as a new window has (the first page is kept and renamed back to the default)."""
        first = self.pages[0]
        self.set_current(first)  # first, so no page about to be closed is drawn on the way
        for page in self.pages[1:]:
            self.remove(page)
        first.name = ""
        self.retitle()
        return first

    def retitle(self) -> None:
        """The tab texts (the default names follow the position and the language)."""
        for index, page in enumerate(self.pages):
            self._tabs.setTabText(index, self.title(page))

    # -- user interface ---------------------------------------------------------------

    def _tab_changed(self, index: int) -> None:
        if not 0 <= index < len(self.pages):
            return
        page = self.pages[index]
        previous = self._current
        if page is previous:
            return
        self._current = page
        self.current_changed.emit(previous, page)

    def _double_clicked(self, index: int) -> None:
        if 0 <= index < len(self.pages):
            self.ask_rename(self.pages[index])

    def ask_rename(self, page: GraphPage) -> None:
        tr = self._binder.tr
        text, accepted = QInputDialog.getText(self._tabs, tr("Rename Graphics"), tr("Name"), text=self.title(page))
        if accepted:
            self.rename(page, "" if text == self._default_title(page) else text)

    def _default_title(self, page: GraphPage) -> str:
        return self._binder.tr("Graphics {number}", number=self.pages.index(page) + 1)

    def _show_menu(self, point: QPoint) -> None:
        index = self._tabs.tabBar().tabAt(point)
        if index < 0:
            return
        page = self.pages[index]
        tr = self._binder.tr
        menu = QMenu(self._tabs)
        menu.addAction(tr("Rename…"), lambda: self.ask_rename(page))
        close = menu.addAction(tr("Close"), lambda: self.remove(page))
        close.setEnabled(len(self.pages) > 1)
        menu.exec(self._tabs.tabBar().mapToGlobal(point))
