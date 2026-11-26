"""The Bitrates dialog: the bus bitrate of every channel, for the bus-load estimate."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from can_toolbox.canlog.bitrate import Bitrate, BitrateError
from can_toolbox.ui.widgets import TextBinder, dialog_buttons

COLUMNS = ("Channel", "Nominal (kbit/s)", "Data (kbit/s)", "From")


def _kbit(rate: int | None) -> str:
    return "" if rate is None else f"{rate / 1000:g}"


def _parse_kbit(text: str) -> int | None:
    """kbit/s typed in a cell to bit/s; ``None`` for an empty cell, ValueError for anything else."""
    text = text.strip().replace(",", ".")
    if not text:
        return None
    value = float(text) * 1000
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError(text)
    return round(value)


class BitrateDialog(QDialog):
    """One row per channel: Nominal and Data in kbit/s. An empty cell uses the DBC's bitrate, if it has one."""

    def __init__(self, parent, binder: TextBinder, channels: list[int], user: dict[int, Bitrate],
                 declared: dict[int, Bitrate]) -> None:
        """``declared`` is what the DBCs give each channel when the user typed nothing."""
        super().__init__(parent)
        self._tr = binder.tr
        self._channels = list(channels)
        self._declared = declared
        self._result: dict[int, Bitrate] = {}
        self.setWindowTitle(self._tr("Bitrates"))
        self.resize(520, 320)
        layout = QVBoxLayout(self)
        hint = QLabel(self._tr("Used for the estimated bus load. Leave a cell empty to take the bitrate from "
                               "the DBC (Baudrate, BaudrateCANFD) when it has one."))
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.table = QTableWidget(len(self._channels), len(COLUMNS))
        self.table.setHorizontalHeaderLabels([self._tr(name) for name in COLUMNS])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.nominal_inputs: dict[int, QLineEdit] = {}
        self.data_inputs: dict[int, QLineEdit] = {}
        for row, channel in enumerate(self._channels):
            name = f"CAN {channel}" if channel else self._tr("No channel")
            item = QTableWidgetItem(name)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 0, item)
            typed = user.get(channel)
            behind = declared.get(channel)
            for column, inputs, value, hint_value in (
                (1, self.nominal_inputs, typed and typed.nominal, behind and behind.nominal),
                (2, self.data_inputs, typed and typed.data, behind and behind.data),
            ):
                box = QLineEdit(_kbit(value))
                box.setPlaceholderText(_kbit(hint_value))
                box.textChanged.connect(lambda _text, row=row: self._show_origin(row))
                inputs[channel] = box
                self.table.setCellWidget(row, column, box)
            origin = QTableWidgetItem()
            origin.setFlags(origin.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 3, origin)
            self._show_origin(row)
        layout.addWidget(self.table)
        self.error_label = QLabel()
        self.error_label.setObjectName("errorLabel")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        buttons = dialog_buttons(binder.language, QDialogButtonBox.StandardButton.Save,
                                 QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def bitrates(self) -> dict[int, Bitrate]:
        """The bitrates typed, by channel; valid after the dialog was accepted."""
        return dict(self._result)

    def _show_origin(self, row: int) -> None:
        channel = self._channels[row]
        typed = self.nominal_inputs[channel].text().strip() or self.data_inputs[channel].text().strip()
        behind = self._declared.get(channel)
        text = self._tr("user") if typed else (behind.origin if behind is not None else "")
        self.table.item(row, 3).setText(text)

    def _accept(self) -> None:
        result: dict[int, Bitrate] = {}
        for channel in self._channels:
            try:
                nominal = _parse_kbit(self.nominal_inputs[channel].text())
                data = _parse_kbit(self.data_inputs[channel].text())
                if nominal is None and data is None:
                    continue
                if nominal is None:
                    # Only the data rate typed: the nominal one is the DBC's (what the empty cell shows).
                    behind = self._declared.get(channel)
                    if behind is None:
                        raise BitrateError("the nominal bitrate is missing")
                    nominal = behind.nominal
                result[channel] = Bitrate(nominal, data)
            except (ValueError, BitrateError):
                self.error_label.setText(self._tr(
                    "Channel {channel}: the nominal bitrate must be 10 to 1000 kbit/s, the data bitrate 10 to "
                    "15000 kbit/s and not below the nominal one.", channel=channel))
                return
        self._result = result
        self.accept()
