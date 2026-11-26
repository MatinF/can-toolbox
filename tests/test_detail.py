"""describe_frame: every field of one frame for the Detail view (Qt-free)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from can_toolbox.canlog.database import DbcAssignment, LogDatabase
from can_toolbox.canlog.detail import describe_frame
from can_toolbox.canlog.measurement import Measurement, Source
from can_toolbox.canlog.reader import LogFile
from can_toolbox.canlog.table import (
    FLAG_BRS,
    FLAG_ERROR,
    FLAG_ESI,
    FLAG_EXTENDED,
    FLAG_FD,
    FLAG_REMOTE,
    FLAG_RX,
    FrameTable,
)
from can_toolbox.canlog.view import FrameFilter, LogView

_DBC = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 Engine: 8 ECU
 SG_ Rpm : 0|16@1+ (0.25,0) [0|16383] "rpm" ECU
 SG_ Gear : 16|3@1+ (1,0) [0|7] "" ECU
CM_ BO_ 256 "The engine
state";
CM_ SG_ 256 Rpm "Crankshaft speed";
VAL_ 256 Gear 0 "Neutral" 1 "Drive";
"""


@pytest.fixture(scope="module")
def database(tmp_path_factory) -> LogDatabase:
    path = tmp_path_factory.mktemp("dbc") / "detail.dbc"
    path.write_text(_DBC, encoding="ascii")
    return LogDatabase.load([DbcAssignment(Path(path))])


def _table(frames, start_time=1_700_000_000.0) -> FrameTable:
    sizes = [len(data) for _, _, data, _ in frames]
    return FrameTable(
        time_ns=np.arange(len(frames), dtype=np.int64) * 1_000_000 + 5_000_000,
        arbitration_id=np.array([ident for ident, _, _, _ in frames], np.uint32),
        channel=np.array([channel for _, channel, _, _ in frames], np.uint16),
        dlc=np.array([min(size, 15) for size in sizes], np.uint8),
        flags=np.array([flags for _, _, _, flags in frames], np.uint8),
        offsets=np.concatenate(([0], np.cumsum(sizes))).astype(np.int64),
        payload=np.frombuffer(b"".join(data for _, _, data, _ in frames), np.uint8).copy(),
        start_time=start_time,
    )


def _view(frames, database, start_time=1_700_000_000.0) -> LogView:
    view = LogView(LogFile(Path("a.blf"), _table(frames, start_time), "BLF"), database)
    view.apply(FrameFilter())
    return view


def test_a_dbc_frame_has_its_decoded_signals_comments_and_value_names(database):
    view = _view([(0x100, 2, bytes([0x40, 0x1F, 1, 0, 0, 0, 0, 0]), FLAG_RX)], database)
    detail = describe_frame(view, 0)
    assert (detail.row, detail.channel, detail.arbitration_id, detail.extended) == (0, 2, 0x100, False)
    assert detail.name == "Engine" and detail.comment == "The engine\nstate"
    assert (detail.dlc, detail.length, detail.frame_type, detail.direction) == (8, 8, "CAN", "Rx")
    assert not (detail.fd or detail.brs or detail.esi or detail.remote or detail.error)
    assert detail.data == bytes([0x40, 0x1F, 1, 0, 0, 0, 0, 0]) and detail.source == 0
    rpm, gear = detail.signals
    assert (rpm.name, rpm.physical, rpm.raw, rpm.unit, rpm.label, rpm.comment) == ("Rpm", 2000.0, 0x1F40, "rpm", None,
                                                                                     "Crankshaft speed")
    assert (gear.name, gear.raw, gear.label, gear.comment) == ("Gear", 1, "Drive", "")
    assert detail.relative_s == 0.0 and detail.absolute == pytest.approx(1_700_000_000.005)


def test_flags_of_a_transmitted_fd_frame_and_the_error_and_remote_frames(database):
    view = _view([
        (0x100, 1, bytes(12), FLAG_FD | FLAG_BRS | FLAG_ESI),                    # Tx: no Rx flag
        (0x18FF0001, 1, bytes(3), FLAG_RX | FLAG_EXTENDED),
        (0, 1, b"", FLAG_RX | FLAG_ERROR),
        (0x100, 1, b"", FLAG_RX | FLAG_REMOTE),
    ], database)
    fd, extended, error, remote = (describe_frame(view, row) for row in range(4))
    assert (fd.fd, fd.brs, fd.esi, fd.direction, fd.frame_type, fd.length, fd.dlc) == (True, True, True, "Tx", "CAN FD BRS", 12, 12)
    assert fd.signals and fd.name == "Engine"
    assert extended.extended and extended.name == "" and extended.signals == () and extended.comment == ""
    assert error.error and error.frame_type == "Error" and error.signals == () and error.name == ""
    assert remote.remote and remote.frame_type == "Remote" and remote.signals == () and remote.length == 0


def test_a_log_without_a_start_time_has_no_absolute_time(database):
    view = _view([(0x100, 1, bytes(8), FLAG_RX), (0x100, 1, bytes(8), FLAG_RX)], database, start_time=0.0)
    detail = describe_frame(view, 1)
    assert detail.absolute is None and detail.relative_s == pytest.approx(0.001)


def test_a_merged_view_names_the_source_of_the_frame(database):
    first = LogFile(Path("a.blf"), _table([(0x100, 1, bytes(8), FLAG_RX)]), "BLF")
    second = LogFile(Path("b.blf"), _table([(0x100, 1, bytes(8), FLAG_RX)]), "BLF")
    view = LogView(Measurement((Source(first), Source(second, offset_ns=1_000_000_000))).build(), database)
    view.apply(FrameFilter())
    assert [describe_frame(view, row).source for row in range(2)] == [0, 1]
    assert describe_frame(view, 1).relative_s == pytest.approx(1.0)
