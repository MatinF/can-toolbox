"""signal_counts: how many signal rows each frame expands to, checked frame by frame against decode_frame (Qt-free)."""

from __future__ import annotations

import random
from pathlib import Path

import numpy as np
import pytest

from can_toolbox.canlog import database as database_module
from can_toolbox.canlog.blf import ReadCancelled
from can_toolbox.canlog.database import DbcAssignment, LogDatabase, decode_frame, signal_counts
from can_toolbox.canlog.decode import message_key
from can_toolbox.canlog.table import FLAG_ERROR, FLAG_EXTENDED, FLAG_REMOTE, FLAG_RX, FrameTable

_DBC = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 Engine: 8 ECU
 SG_ Rpm : 0|16@1+ (0.25,0) [0|16383] "rpm" ECU
 SG_ Gear : 16|3@1+ (1,0) [0|7] "" ECU
 SG_ Temp : 24|8@1- (1,-40) [-40|215] "C" ECU
BO_ 257 Brake: 8 ECU
 SG_ Pressure : 0|8@1+ (1,0) [0|255] "bar" ECU
BO_ 512 Mux: 8 ECU
 SG_ Sel M : 0|8@1+ (1,0) [0|255] "" ECU
 SG_ Always : 8|8@1+ (1,0) [0|255] "" ECU
 SG_ A m0 : 16|8@1+ (1,0) [0|255] "" ECU
 SG_ B m1 : 16|16@1+ (1,0) [0|65535] "" ECU
 SG_ C m1 : 32|8@1+ (1,0) [0|255] "" ECU
BO_ 513 Nested: 8 ECU
 SG_ Outer M : 0|4@1+ (1,0) [0|15] "" ECU
 SG_ Inner m1M : 4|4@1+ (1,0) [0|15] "" ECU
 SG_ X m0 : 8|8@1+ (1,0) [0|255] "" ECU
 SG_ Y m5 : 16|8@1+ (1,0) [0|255] "" ECU
 SG_ Z m0 : 24|8@1+ (1,0) [0|255] "" ECU
BO_ 768 BigEndian: 4 ECU
 SG_ Speed : 7|16@0+ (1,0) [0|65535] "km/h" ECU
 SG_ Flag : 23|1@0+ (1,0) [0|1] "" ECU
BO_ 2415919105 Ext: 8 ECU
 SG_ Level : 0|8@1+ (1,0) [0|255] "" ECU
SG_MUL_VAL_ 513 Inner Outer 1-1;
SG_MUL_VAL_ 513 X Inner 0-0;
SG_MUL_VAL_ 513 Y Inner 5-5;
SG_MUL_VAL_ 513 Z Outer 0-0;
"""

IDS = (0x100, 0x101, 0x200, 0x201, 0x300, 0x400, 0x18FF0001)


@pytest.fixture(scope="module")
def database(tmp_path_factory) -> LogDatabase:
    path = tmp_path_factory.mktemp("dbc") / "counts.dbc"
    path.write_text(_DBC, encoding="ascii")
    return LogDatabase.load([DbcAssignment(Path(path), 1)])  # CAN 1 only


def _table(frames) -> FrameTable:
    """Frames 1 ms apart from ``(id, channel, data, flags)``."""
    sizes = [len(data) for _, _, data, _ in frames]
    return FrameTable(
        time_ns=np.arange(len(frames), dtype=np.int64) * 1_000_000,
        arbitration_id=np.array([ident & 0x1FFFFFFF for ident, _, _, _ in frames], np.uint32),
        channel=np.array([channel for _, channel, _, _ in frames], np.uint16),
        dlc=np.array(sizes, np.uint8),
        flags=np.array([flags for _, _, _, flags in frames], np.uint8),
        offsets=np.concatenate(([0], np.cumsum(sizes))).astype(np.int64),
        payload=np.frombuffer(b"".join(data for _, _, data, _ in frames), np.uint8).copy(),
        start_time=0.0,
    )


def _oracle(table: FrameTable, rows, database) -> list[int]:
    from can_toolbox.canlog.decode import frame_keys

    keys = frame_keys(table)
    out = []
    for row in rows:
        codec = database.codec(int(keys[row]), int(table.channel[row])) if keys[row] >= 0 else None
        out.append(len(decode_frame(codec, table.data(int(row)))) if codec is not None else 0)
    return out


def _random_frames(rng: random.Random, count: int):
    frames = []
    for _ in range(count):
        ident = rng.choice(IDS + (0x90000001,))
        extended = ident > 0x7FF
        channel = rng.choice((1, 1, 1, 2, 3))
        length = rng.choice((0, 1, 2, 3, 4, 5, 8, 8, 8, 12, 64)) if rng.random() < 0.8 else 8
        if ident in (0x200, 0x201):  # multiplexers: pick the selector values that matter more often
            data = bytearray(rng.randrange(256) for _ in range(length))
            if length and ident == 0x200:
                data[0] = rng.choice((0, 1, 2, 255))
            if length and ident == 0x201:
                data[0] = rng.choice((0x00, 0x01, 0x11, 0x51, 0x21, 0xF1, 0x10))
            data = bytes(data)
        else:
            data = bytes(rng.randrange(256) for _ in range(length))
        flags = FLAG_RX | (FLAG_EXTENDED if extended else 0)
        roll = rng.random()
        if roll < 0.04:
            flags |= FLAG_ERROR
        elif roll < 0.08:
            flags |= FLAG_REMOTE
        frames.append((ident & 0x1FFFFFFF if extended else ident, channel, data, flags))
    return frames


def test_the_counts_equal_decode_frame_for_every_frame_of_a_mixed_log(database, monkeypatch):
    rng = random.Random(20261126)
    table = _table(_random_frames(rng, 4000))
    rows = np.arange(len(table), dtype=np.int64)
    expected = _oracle(table, rows, database)
    assert len(set(expected)) > 3 and sum(expected) > 0  # the mix reaches several counts
    calls = []
    real = database_module.decode_frame
    monkeypatch.setattr(database_module, "decode_frame", lambda codec, data: calls.append(1) or real(codec, data))
    counts = signal_counts(table, rows, database)
    assert counts.dtype == np.int64 and counts.tolist() == expected
    assert len(calls) < 400  # one decode per class of frame, not per frame (4000 frames)


def test_a_subset_and_an_order_of_rows_are_followed(database):
    rng = random.Random(7)
    table = _table(_random_frames(rng, 600))
    rows = np.array(rng.sample(range(600), 250), np.int64)
    assert signal_counts(table, rows, database).tolist() == _oracle(table, rows, database)


def test_frames_the_dbc_does_not_describe_count_zero(database):
    table = _table([
        (0x100, 2, bytes(8), FLAG_RX),               # a channel with no DBC
        (0x999, 1, bytes(8), FLAG_RX),               # an ID the DBC lacks
        (0x100, 1, bytes(8), FLAG_RX | FLAG_ERROR),  # an error frame
        (0x100, 1, bytes(8), FLAG_RX | FLAG_REMOTE),
        (0x100, 1, bytes(8), FLAG_RX),               # the one that counts
    ])
    assert signal_counts(table, np.arange(5), database).tolist() == [0, 0, 0, 0, 3]


def test_empty_inputs(database):
    table = _table([(0x100, 1, bytes(8), FLAG_RX)])
    assert signal_counts(table, np.zeros(0, np.int64), database).tolist() == []
    assert signal_counts(table, np.arange(1), LogDatabase()).tolist() == [0]


def test_multiplexer_bytes_name_the_bytes_that_decide_the_signal_set(database):
    plain = database.codec(0x100, 1)
    mux = database.codec(0x200, 1)
    nested = database.codec(0x201, 1)
    assert plain.multiplexer_bytes() == () and mux.multiplexer_bytes() == (0,)
    assert nested.multiplexer_bytes() == (0,)  # Outer and Inner share byte 0
    assert message_key(0x201, False) == nested.key


def test_cancel_stops_the_count(database):
    table = _table([(0x100, 1, bytes(8), FLAG_RX), (0x101, 1, bytes(8), FLAG_RX)])
    with pytest.raises(ReadCancelled):
        signal_counts(table, np.arange(2), database, cancel=lambda: True)


def test_a_message_with_many_multiplexer_bytes_counts_the_same(database, monkeypatch):
    from can_toolbox.canlog.decode import MessageCodec

    rng = random.Random(3)
    table = _table(_random_frames(rng, 800))
    rows = np.arange(len(table), dtype=np.int64)
    expected = _oracle(table, rows, database)
    # More bytes than fit one packed integer: the slower path must agree (extra bytes only split classes).
    monkeypatch.setattr(MessageCodec, "multiplexer_bytes", lambda self: tuple(range(7)) if self.message.is_multiplexed() else ())
    assert signal_counts(table, rows, database).tolist() == expected


def test_a_log_whose_data_frames_all_have_no_payload_counts_zero(database):
    table = _table([(0x200, 1, b"", FLAG_RX), (0x200, 1, b"", FLAG_RX)])
    assert signal_counts(table, np.arange(2), database).tolist() == _oracle(table, np.arange(2), database)
