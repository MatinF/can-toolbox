"""The columnar MF4 reader gives the table python-can's MF4Reader + frames_from_messages gives."""

from __future__ import annotations

import subprocess
import sys

import can
import numpy as np
import pytest

from can_toolbox.canlog import mf4 as mf4_module
from can_toolbox.canlog.blf import ReadCancelled
from can_toolbox.canlog.mf4 import _payload, read_mf4
from can_toolbox.canlog.reader import frames_from_messages, open_log

COLUMNS = ("time_ns", "arbitration_id", "channel", "dlc", "flags", "offsets", "payload")


def _messages() -> list[can.Message]:
    messages = []
    for step in range(60):
        time = 100.0 + step * 0.0137
        channel = step % 3
        kind = step % 6
        if kind == 0:
            messages.append(can.Message(timestamp=time, arbitration_id=0x100 + step, channel=channel,
                                        data=bytes(range(step % 9)), is_extended_id=False, is_rx=bool(step % 2)))
        elif kind == 1:
            messages.append(can.Message(timestamp=time, arbitration_id=0x1ABCDE00 + step, channel=channel,
                                        data=bytes([step] * 8), is_extended_id=True))
        elif kind == 2:
            size = (12, 20, 64)[step % 3]
            messages.append(can.Message(timestamp=time, arbitration_id=0x200 + step, channel=channel,
                                        data=bytes(range(size)), is_fd=True, bitrate_switch=bool(step % 4),
                                        error_state_indicator=bool(step % 5), is_extended_id=False))
        elif kind == 3:
            messages.append(can.Message(timestamp=time, arbitration_id=0x300 + step, channel=channel,
                                        is_remote_frame=True, dlc=step % 9, is_extended_id=False))
        elif kind == 4:
            messages.append(can.Message(timestamp=time, is_error_frame=True, channel=channel))
        else:
            messages.append(can.Message(timestamp=time, arbitration_id=0x400, channel=None, data=b"\x01\x02"))
    # Two frames at one time, and a time shared with another group.
    messages.append(can.Message(timestamp=100.0, arbitration_id=0x500, channel=1, data=b"\xaa"))
    messages.append(can.Message(timestamp=100.0, arbitration_id=0x501, channel=1, data=b"\xbb"))
    messages.sort(key=lambda message: message.timestamp)
    return messages


def _write(path, messages) -> None:
    with can.Logger(str(path)) as writer:
        for message in messages:
            writer.on_message_received(message)


def _reference(path):
    with can.LogReader(str(path)) as reader:
        return frames_from_messages(reader)


def _assert_same(got, want) -> None:
    for name in COLUMNS:
        assert np.array_equal(getattr(got, name), getattr(want, name)), name
    assert got.start_time == want.start_time


@pytest.fixture()
def mf4_file(tmp_path):
    path = tmp_path / "bus.mf4"
    _write(path, _messages())
    return path


def test_every_column_matches_python_can(mf4_file):
    table, warnings = read_mf4(mf4_file)
    assert warnings == ()
    assert len(table) > 60
    _assert_same(table, _reference(mf4_file))


def test_chunks_join_into_the_same_table(mf4_file, monkeypatch):
    monkeypatch.setattr(mf4_module, "CHUNK_RECORDS", 7)
    table, _ = read_mf4(mf4_file)
    _assert_same(table, _reference(mf4_file))


def test_variable_length_data_bytes_give_the_same_payload():
    lengths = np.array([3, 0, 5, 2], np.uint8)
    matrix = np.zeros((4, 8), np.uint8)
    for row, size in enumerate(lengths):
        matrix[row, :size] = np.arange(size) + 10 * row
    objects = np.empty(4, object)
    for row in range(4):
        objects[row] = bytes(matrix[row])
    a, payload_a = _payload(matrix, lengths)
    b, payload_b = _payload(objects, lengths)
    assert np.array_equal(a, b) and np.array_equal(payload_a, payload_b)
    assert a.tolist() == [3, 0, 5, 2]


def test_bus_objects_that_are_not_can_are_counted_and_the_can_frames_kept(tmp_path):
    from asammdf import MDF, Signal
    from asammdf.blocks.v4_blocks import SourceInformation
    from asammdf.blocks.v4_constants import BUS_TYPE_LIN, FLAG_CG_BUS_EVENT, SOURCE_BUS

    path = tmp_path / "mixed.mf4"
    _write(path, _messages())
    mdf = MDF(str(path))
    try:
        mdf.append(
            Signal(
                samples=np.zeros(12, np.uint8),
                timestamps=np.arange(12, dtype=np.float64),
                name="LIN_Frame",
            )
        )
        group = mdf.groups[-1].channel_group
        group.acq_source = SourceInformation(source_type=SOURCE_BUS, bus_type=BUS_TYPE_LIN)
        group.flags |= FLAG_CG_BUS_EVENT
        mixed = tmp_path / "mixed2.mf4"
        mdf.save(str(mixed), overwrite=True)
    finally:
        mdf.close()
    table, warnings = read_mf4(mixed)
    assert warnings == ("Skipped non-CAN objects: 12 LIN_Frame",)
    _assert_same(table, _reference(path))


def test_a_file_without_can_bus_logging_is_empty_with_a_warning(tmp_path):
    from asammdf import MDF, Signal

    path = tmp_path / "plain.mf4"
    mdf = MDF()
    mdf.append(Signal(samples=np.arange(5.0), timestamps=np.arange(5.0), name="Speed"))
    mdf.save(str(path), overwrite=True)
    mdf.close()
    table, warnings = read_mf4(path)
    assert len(table) == 0 and warnings == ("No CAN bus logging in this MF4",)


def test_open_log_does_not_go_through_python_can(mf4_file, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("python-can read an MF4")

    monkeypatch.setattr(can, "LogReader", refuse)
    log = open_log(mf4_file)
    assert log.format == "MF4" and len(log.frames) > 60


def test_cancel_stops_the_read_and_progress_ends_at_the_total(mf4_file, monkeypatch):
    monkeypatch.setattr(mf4_module, "CHUNK_RECORDS", 7)
    with pytest.raises(ReadCancelled):
        read_mf4(mf4_file, cancel=lambda: True)
    seen = []
    read_mf4(mf4_file, progress=lambda done, total: seen.append((done, total)))
    assert seen[-1][0] == seen[-1][1]
    assert [done for done, _ in seen] == sorted(done for done, _ in seen)
    assert len(seen) > 2


def test_importing_the_module_loads_no_asammdf():
    code = "import sys, can_toolbox.canlog.mf4; assert 'asammdf' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], check=True)


def _custom_file(path, dtype, rows, kind="CAN_DataFrame"):
    """A bus logging file whose frame group has exactly the columns of ``dtype`` (python-can always writes all)."""
    from asammdf import MDF, Signal
    from asammdf.blocks.v4_blocks import SourceInformation
    from asammdf.blocks.v4_constants import BUS_TYPE_CAN, SOURCE_BUS

    mdf = MDF(version="4.10")
    mdf.append(
        Signal(
            name=kind,
            samples=np.array(rows, dtype=dtype),
            timestamps=np.arange(len(rows), dtype=np.float64) * 0.5,
            source=SourceInformation(source_type=SOURCE_BUS, bus_type=BUS_TYPE_CAN),
        )
    )
    mdf.save(str(path), overwrite=True)
    mdf.close()


def test_optional_columns_default_like_python_can(tmp_path):
    dtype = [
        ("CAN_DataFrame.ID", "<u4"),
        ("CAN_DataFrame.DataLength", "u1"),
        ("CAN_DataFrame.DataBytes", "u1", (8,)),
    ]
    rows = [(0x123, 3, list(range(8))), (0x80000456, 8, list(range(8, 16)))]
    path = tmp_path / "bare.mf4"
    _custom_file(path, dtype, rows)
    table, warnings = read_mf4(path)
    want = _reference(path)
    _assert_same(table, want)
    assert warnings == ()
    assert table.channel.tolist() == [0, 0]  # no BusChannel column: channel unknown
    assert (table.flags & 0x01).all() and (table.flags != 0).all()  # extended and Rx by default


def test_a_text_direction_reads_like_python_can(tmp_path):
    dtype = [
        ("CAN_DataFrame.BusChannel", "u1"),
        ("CAN_DataFrame.ID", "<u4"),
        ("CAN_DataFrame.Dir", "S2"),
        ("CAN_DataFrame.DataLength", "u1"),
        ("CAN_DataFrame.DataBytes", "u1", (8,)),
    ]
    rows = [(0, 0x10, b"Rx", 2, [1] * 8), (1, 0x11, b"Tx", 4, [2] * 8)]
    path = tmp_path / "text_dir.mf4"
    _custom_file(path, dtype, rows)
    table, _ = read_mf4(path)
    _assert_same(table, _reference(path))


def test_an_error_frame_with_rtr_and_data_reads_like_python_can(tmp_path):
    dtype = [
        ("CAN_ErrorFrame.BusChannel", "u1"),
        ("CAN_ErrorFrame.RTR", "u1"),
        ("CAN_ErrorFrame.DataLength", "u1"),
        ("CAN_ErrorFrame.DataBytes", "u1", (8,)),
    ]
    rows = [(0, 1, 2, [5] * 8), (1, 0, 0, [0] * 8)]
    path = tmp_path / "error.mf4"
    _custom_file(path, dtype, rows, kind="CAN_ErrorFrame")
    table, _ = read_mf4(path)
    _assert_same(table, _reference(path))
    assert table.flags[0] & 0x20 or table.flags[0] != table.flags[1]


def test_a_frame_group_without_a_required_column_is_an_error(tmp_path):
    dtype = [("CAN_DataFrame.BusChannel", "u1"), ("CAN_DataFrame.ID", "<u4")]
    path = tmp_path / "no_data.mf4"
    _custom_file(path, dtype, [(0, 0x10)])
    with pytest.raises(ValueError, match="DataLength"):
        read_mf4(path)
