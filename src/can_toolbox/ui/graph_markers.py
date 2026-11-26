"""Markers on the graph: the flag strip above the lanes and the vertical lines through them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import pyqtgraph as pg
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPen
from PySide6.QtWidgets import QGraphicsWidget

MARKER_BAR_HEIGHT = 22        # px: the strip above the lanes that holds the marker flags
MAX_DRAWN_LABELS = 200        # more markers on screen than this: ticks only, no names
GRAB_DISTANCE_PX = 4          # a press this close to a flag grabs the marker
FLAG_PADDING_PX = 3
FLAG_SWATCH_PX = 8
LABEL_BACKDROP_ALPHA = 200
# Without a laid-out view box (hidden, offscreen) a pixel is this share of the range on screen.
FALLBACK_WIDTH_PX = 1000


@dataclass(frozen=True)
class MarkerMark:
    """A marker as the graph draws it: seconds on the graph's time axis, already converted by the window."""

    id: int
    seconds: float
    name: str
    color: str | None   # None: the theme's marker colour
    locked: bool
    tooltip: str


def _color(mark: MarkerMark, default: QColor) -> QColor:
    return QColor(mark.color) if mark.color else default


class MarkerLines(pg.GraphicsObject):
    """Vertical lines of the markers on screen, painted across one lane's view box (ignoreBounds)."""

    def __init__(self, default: QColor) -> None:
        super().__init__()
        self._marks: Sequence[MarkerMark] = ()
        self._default = QColor(default)
        self._rect = QRectF()

    def viewRangeChanged(self) -> None:
        # pyqtgraph calls this when the view box that holds the item changes its range.
        self.prepareGeometryChange()
        self._rect = self.viewRect() or QRectF()
        self.update()

    def set_marks(self, marks: Sequence[MarkerMark], default: QColor) -> None:
        self._marks = marks
        self._default = QColor(default)
        self.update()

    def boundingRect(self) -> QRectF:
        return self._rect

    def paint(self, painter, _option=None, _widget=None) -> None:
        rect = self._rect
        if not self._marks or rect.width() <= 0:
            return
        left, right = rect.left(), rect.right()
        for mark in self._marks:
            if not left <= mark.seconds <= right:
                continue
            pen = QPen(_color(mark, self._default), 1)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawLine(QPointF(mark.seconds, rect.top()), QPointF(mark.seconds, rect.bottom()))


class MarkerBar(QGraphicsWidget):
    """The strip above the lanes: a tick per visible marker, and its name beside it while there are few enough.

    It is a plain graphics widget, not a plot: it holds no view box, axis or link to a lane (a link to a lane
    that is removed later crashes Qt on Windows), only the time range and the pixel span of the lanes' plot
    area, which the panel hands over whenever either changes.
    """

    def __init__(self, axis_width: int, default: QColor, text: QColor, backdrop: QColor) -> None:
        super().__init__()
        self.setContentsMargins(0, 0, 0, 0)
        self.setMinimumHeight(MARKER_BAR_HEIGHT)
        self.setMaximumHeight(MARKER_BAR_HEIGHT)
        self._marks: Sequence[MarkerMark] = ()
        self._default, self._text, self._backdrop = QColor(default), QColor(text), QColor(backdrop)
        self._low, self._high = 0.0, 1.0
        self._left, self._width = float(axis_width), 0.0

    def configure(self, marks: Sequence[MarkerMark], default: QColor, text: QColor, backdrop: QColor) -> None:
        self._marks = marks
        self._default, self._text, self._backdrop = QColor(default), QColor(text), QColor(backdrop)
        self.update()

    def set_view(self, low: float, high: float, left: float, width: float) -> None:
        """The time range shown, and where the lanes' plot area starts and how wide it is (bar pixels)."""
        if (low, high, left, width) != (self._low, self._high, self._left, self._width):
            self._low, self._high, self._left, self._width = low, high, left, width
            self.update()

    @property
    def plot_width(self) -> float:
        return self._width

    def seconds_at(self, x: float) -> float:
        """The time under bar pixel ``x``."""
        width = self._width if self._width >= 1 else FALLBACK_WIDTH_PX
        return self._low + (x - self._left) / width * (self._high - self._low)

    def _x_of(self, seconds: float) -> float:
        width = self._width if self._width >= 1 else FALLBACK_WIDTH_PX
        span = self._high - self._low
        return self._left + ((seconds - self._low) / span * width if span > 0 else 0.0)

    def on_screen(self) -> list[MarkerMark]:
        return [mark for mark in self._marks if self._low <= mark.seconds <= self._high]

    def paint(self, painter, _option=None, _widget=None) -> None:
        shown = self.on_screen()
        if not shown or self._width < 1:
            return
        rect = self.rect()
        painter.save()
        try:
            painter.setClipRect(QRectF(self._left, rect.top(), self._width, rect.height()))
            labels = len(shown) <= MAX_DRAWN_LABELS
            metrics = QFontMetrics(painter.font())
            for mark in shown:
                x = self._x_of(mark.seconds)
                color = _color(mark, self._default)
                painter.setPen(QPen(color, 1))
                painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
                if not labels:
                    continue
                width = metrics.horizontalAdvance(mark.name) + 2 * FLAG_PADDING_PX + FLAG_SWATCH_PX + 2
                box = QRectF(x + 1, rect.top() + 1, width, rect.height() - 2)
                painter.fillRect(box, self._backdrop)
                painter.fillRect(QRectF(box.left(), box.top(), FLAG_SWATCH_PX, box.height()), color)
                painter.setPen(self._text)
                painter.drawText(
                    box.adjusted(FLAG_SWATCH_PX + FLAG_PADDING_PX, 0, 0, 0),
                    int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                    mark.name,
                )
        finally:
            painter.restore()
