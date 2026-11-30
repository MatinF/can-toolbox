"""Measurement → Hardware Configuration…: which CAN interface channel feeds which CAN n of a live capture."""

from __future__ import annotations

import math
import queue
import threading

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QVBoxLayout,
)

from can_toolbox.ui.widgets import NoWheelComboBox, TextBinder

COLUMNS = ("CAN", "Interface", "Channel", "Serial", "Bitrate (kbit/s)", "CAN FD", "Data (kbit/s)", "Listen only")
MAX_CHANNELS = 64
INTERFACE_NAMES = {"vector": "Vector", "pcan": "PEAK PCAN", "virtual": "Virtual (test)"}


def _scan_in_thread(interfaces: tuple[str, ...], answers: queue.Queue) -> None:
    """Ask the drivers which channels they see, off the GUI thread (a driver call can take seconds). The answer goes
    into a plain queue the dialog polls: no Qt object is touched from this thread, so a scan that outlives its
    dialog, or the process, has nothing to crash."""
    from can_toolbox.canlog.live import detect_channels

    try:
        answers.put(detect_channels(interfaces))
    except Exception as exc:  # detect_channels reports driver problems itself; this is a bug in it
        answers.put(([], {"scan": f"{type(exc).__name__}: {exc}"}))


def _kbit(rate: int | None) -> str:
    return "" if rate is None else f"{rate / 1000:g}"


def _parse_kbit(text: str) -> int:
    """kbit/s typed in a cell to bit/s; 0 for an empty or invalid cell, which the configuration reports."""
    try:
        value = float(text.strip().replace(",", ".")) * 1000
        return round(value) if math.isfinite(value) else 0
    except (ValueError, OverflowError):
        return 0


class HardwareDialog(QDialog):
    """One row per CAN n: the interface, its channel and bitrates. OK is available while the configuration has
    no problem; Scan lists what the drivers report and a double click puts a channel into the table."""

    def __init__(self, parent, binder: TextBinder, config, capture_dir: str, *, allow_virtual: bool = False,
                 notice: str = "") -> None:
        super().__init__(parent)
        self._tr = binder.tr
        self._interfaces = ("vector", "pcan") + (("virtual",) if allow_virtual else ())
        self._scan: queue.Queue | None = None
        self._scan_timer = QTimer(self)
        self._scan_timer.setInterval(100)
        self._scan_timer.timeout.connect(self._poll_scan)
        self.setWindowTitle(self._tr("Hardware Configuration"))
        self.resize(900, 560)
        layout = QVBoxLayout(self)
        hint = QLabel(self._tr(
            "Each row reads one channel of a CAN interface and shows it as CAN n. A capture reads one kind of "
            "interface at a time and listens only while Listen only is ticked; without it the interface "
            "acknowledges frames like any other node."))
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([self._tr(name) for name in COLUMNS])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 3)

        row_buttons = QHBoxLayout()
        self.add_button = QPushButton(self._tr("Add"))
        self.remove_button = QPushButton(self._tr("Remove"))
        self.scan_button = QPushButton(self._tr("Scan"))
        for button in (self.add_button, self.remove_button, self.scan_button):
            row_buttons.addWidget(button)
        row_buttons.addStretch(1)
        layout.addLayout(row_buttons)

        self.detected = QListWidget()
        self.detected.setToolTip(self._tr("Double-click a channel to add it."))
        layout.addWidget(self.detected, 2)
        self.scan_label = QLabel()
        self.scan_label.setObjectName("hintLabel")
        self.scan_label.setWordWrap(True)
        if notice:
            self.scan_label.setText(notice)
        layout.addWidget(self.scan_label)

        folder_row = QHBoxLayout()
        folder_row.addWidget(QLabel(self._tr("Capture folder")))
        self.folder_input = QLineEdit(capture_dir)
        folder_row.addWidget(self.folder_input, 1)
        self.browse_button = QPushButton(self._tr("Browse…"))
        folder_row.addWidget(self.browse_button)
        layout.addLayout(folder_row)

        self.problem_label = QLabel()
        self.problem_label.setObjectName("errorLabel")
        self.problem_label.setWordWrap(True)
        layout.addWidget(self.problem_label)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self._tr("OK"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self._tr("Cancel"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        for channel in config.channels:
            self._add_row(channel)
        self.add_button.clicked.connect(lambda: self._add_row())
        self.remove_button.clicked.connect(self._remove_selected)
        self.scan_button.clicked.connect(self.scan)
        self.browse_button.clicked.connect(self._browse)
        self.table.model().rowsInserted.connect(self._limit_rows)
        self.table.model().rowsRemoved.connect(self._limit_rows)
        self.detected.itemDoubleClicked.connect(self._use_detected)
        self.folder_input.textChanged.connect(self._validate)
        self._limit_rows()
        self._validate()

    # -- table

    def _add_row(self, channel=None) -> None:
        from can_toolbox.canlog.live import HardwareChannel

        if self.table.rowCount() >= MAX_CHANNELS:
            return
        if channel is None:
            taken = {int(self.table.cellWidget(row, 0).value()) for row in range(self.table.rowCount())}
            number = next(n for n in range(1, MAX_CHANNELS + 1) if n not in taken)
            like = self.config().channels[-1] if self.table.rowCount() else None
            interface = like.interface if like else self._interfaces[0]
            device = {"vector": str(number - 1), "pcan": f"PCAN_USBBUS{number}"}.get(interface, f"virtual{number}")
            channel = HardwareChannel(number, interface, device, serial=like.serial if like else None,
                                      bitrate=like.bitrate if like and like.bitrate > 0 else 500_000)
        row = self.table.rowCount()
        self.table.insertRow(row)
        number = QSpinBox()
        number.setRange(1, 64)
        number.setValue(channel.app_channel)
        interface = NoWheelComboBox()
        for name in self._interfaces:
            interface.addItem(INTERFACE_NAMES[name], name)
        interface.setCurrentIndex(max(interface.findData(channel.interface), 0))
        device = QLineEdit(str(channel.channel))
        serial = QLineEdit("" if channel.serial is None else str(channel.serial))
        bitrate = QLineEdit(_kbit(channel.bitrate))
        fd = QCheckBox()
        fd.setChecked(channel.fd)
        data = QLineEdit(_kbit(channel.data_bitrate))
        listen = QCheckBox()
        listen.setChecked(channel.listen_only)
        for column, widget in enumerate((number, interface, device, serial, bitrate, fd, data, listen)):
            self.table.setCellWidget(row, column, widget)
            for signal in ("valueChanged", "currentIndexChanged", "textChanged", "toggled"):
                if hasattr(widget, signal):
                    getattr(widget, signal).connect(self._validate)
        data.setEnabled(channel.fd)
        fd.toggled.connect(data.setEnabled)
        # what the table has no column for travels with the row
        number.setProperty("extras", (channel.sample_point, channel.data_sample_point, channel.app_name))
        self._validate()

    def _limit_rows(self, *_args) -> None:
        self.add_button.setEnabled(self.table.rowCount() < MAX_CHANNELS)

    def _remove_selected(self) -> None:
        for row in sorted({index.row() for index in self.table.selectionModel().selectedRows()}, reverse=True):
            self.table.removeRow(row)
        self._validate()

    def config(self):
        """The configuration the table describes (not validated: see :meth:`problems`)."""
        from can_toolbox.canlog.live import HardwareChannel, HardwareConfig

        channels = []
        for row in range(self.table.rowCount()):
            cell = self.table.cellWidget
            serial = cell(row, 3).text().strip()
            fd = cell(row, 5).isChecked()
            sample, data_sample, app_name = cell(row, 0).property("extras")
            channels.append(HardwareChannel(
                app_channel=int(cell(row, 0).value()), interface=cell(row, 1).currentData(),
                channel=cell(row, 2).text().strip(), serial=int(serial) if serial.isdecimal() else None,
                bitrate=_parse_kbit(cell(row, 4).text()), sample_point=sample, fd=fd,
                data_bitrate=_parse_kbit(cell(row, 6).text()) or None if fd else None,
                data_sample_point=data_sample, listen_only=cell(row, 7).isChecked(), app_name=app_name))
        return HardwareConfig(tuple(channels))

    def capture_dir(self) -> str:
        return self.folder_input.text().strip()

    def problems(self) -> list[str]:
        found = [self._tr(text) if text == "No channel is configured." else text for text in self.config().problems()]
        for row in range(self.table.rowCount()):
            serial = self.table.cellWidget(row, 3).text().strip()
            if serial and not serial.isdecimal():
                found.append(self._tr("CAN {number}: the serial number is digits only.").format(
                    number=self.table.cellWidget(row, 0).value()))
        if not self.capture_dir():
            found.append(self._tr("Choose a folder for the capture files."))
        return found

    def _validate(self, *_args) -> None:
        if not hasattr(self, "buttons"):
            return
        found = self.problems()
        self.problem_label.setText("\n".join(found))
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(not found)

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, self._tr("Capture folder"), self.capture_dir())
        if folder:
            self.folder_input.setText(folder)

    # -- scanning

    def scan(self) -> None:
        if self._scan is not None:
            return
        self.scan_button.setEnabled(False)
        self.scan_label.setText(self._tr("Scanning…"))
        self.detected.clear()
        answers = self._scan = queue.Queue()
        interfaces = tuple(name for name in self._interfaces if name != "virtual")
        threading.Thread(target=_scan_in_thread, args=(interfaces, answers), daemon=True, name="hardware-scan").start()
        self._scan_timer.start()

    def _poll_scan(self) -> None:
        try:
            channels, problems = self._scan.get_nowait()
        except (queue.Empty, AttributeError):
            return
        self._scan_timer.stop()
        self._scanned(channels, problems)

    def _scanned(self, channels, problems) -> None:
        for found in channels:
            item = QListWidgetItem(f"{INTERFACE_NAMES.get(found.interface, found.interface)}: {found.label}"
                                   + (" · CAN FD" if found.supports_fd else "")
                                   + ("" if found.available else " · " + self._tr("in use")))
            item.setData(Qt.ItemDataRole.UserRole, found)
            if not found.available:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self.detected.addItem(item)
        lines = [f"{INTERFACE_NAMES.get(name, name)}: {text}" for name, text in problems.items()]
        if not channels and not problems:
            lines.append(self._tr("No CAN interface channel was found."))
        self.scan_label.setText("\n".join(lines))
        self._scan = None
        self.scan_button.setEnabled(True)

    def _use_detected(self, item: QListWidgetItem) -> None:
        from can_toolbox.canlog.live import HardwareChannel

        found = item.data(Qt.ItemDataRole.UserRole)
        if found is None:
            return
        taken = {int(self.table.cellWidget(row, 0).value()) for row in range(self.table.rowCount())}
        number = next((n for n in range(1, MAX_CHANNELS + 1) if n not in taken), None)
        if number is None:
            return
        self._add_row(HardwareChannel(number, found.interface, found.channel, serial=found.serial,
                                      fd=found.supports_fd, data_bitrate=2_000_000 if found.supports_fd else None))

    def done(self, result: int) -> None:
        """Close without waiting for a driver: a scan still running ends on its own and nobody listens."""
        self._scan_timer.stop()
        self._scan = None
        super().done(result)
