"""Qt-free log viewer engine: channel-scoped DBCs, filters, find, fixed mode and statistics."""

from __future__ import annotations

from pathlib import Path

import can
import numpy as np
import pytest

from can_toolbox.canlog import open_log
from can_toolbox.canlog.database import ALL_CHANNELS, DbcAssignment, LogDatabase, decode_frame
from can_toolbox.canlog.reader import LogFile, frames_from_messages
from can_toolbox.canlog.view import FrameFilter, FrameQuery, IdMatch, LogView, format_data, format_id, frame_type

_DBC_ALL = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 Engine: 8 ECU
 SG_ Rpm : 0|16@1+ (0.25,0) [0|16383] "rpm" ECU
 SG_ Gear : 16|3@1+ (1,0) [0|7] "" ECU
BO_ 2566848513 Diag: 8 ECU
 SG_ Code : 0|8@1+ (1,0) [0|255] "" ECU
VAL_ 256 Gear 0 "Park" 1 "Drive" ;
"""
_DBC_CH2 = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 BodyStatus: 2 ECU
 SG_ Door : 0|1@1+ (1,0) [0|1] "" ECU
"""


@pytest.fixture
def dbcs(tmp_path) -> tuple[Path, Path]:
    common = tmp_path / "powertrain.dbc"
    common.write_text(_DBC_ALL, encoding="ascii")
    body = tmp_path / "body.dbc"
    body.write_text(_DBC_CH2, encoding="ascii")
    return common, body


def _log(messages) -> LogFile:
    return LogFile(Path("synthetic.blf"), frames_from_messages(messages), "BLF")


def _messages():
    return [
        can.Message(is_extended_id=False, timestamp=10.000, arbitration_id=0x100, data=bytes([0x40, 0x1F, 1, 0, 0, 0, 0, 0]), channel=0),
        can.Message(is_extended_id=False, timestamp=10.010, arbitration_id=0x100, data=bytes([1, 0]), channel=1),
        can.Message(timestamp=10.005, arbitration_id=0x18FF0001, is_extended_id=True, data=b"\x07" * 8, channel=0,
                    is_rx=False),
        can.Message(is_extended_id=False, timestamp=10.020, arbitration_id=0x100, data=bytes([0x80, 0x1F, 0, 0, 0, 0, 0, 0]), channel=0),
        can.Message(is_extended_id=False, timestamp=10.030, is_error_frame=True, channel=0),
        can.Message(is_extended_id=False, timestamp=10.040, arbitration_id=0x200, is_remote_frame=True, dlc=2, channel=1),
    ]


def test_channel_specific_dbc_wins_over_all_channels(dbcs, tmp_path):
    common, body = dbcs
    broken = tmp_path / "broken.dbc"
    broken.write_text("BO_ nonsense", encoding="ascii")
    database = LogDatabase.load([DbcAssignment(common), DbcAssignment(body, channel=2), DbcAssignment(broken)])
    assert database.message_name(0x100, 1) == "Engine"
    assert database.message_name(0x100, 2) == "BodyStatus"
    assert database.message_name(0x18FF0001 | 0x80000000, 1) == "Diag"
    assert database.message_name(0x18FF0001, 1) == ""
    assert len(database.errors) == 1 and "broken.dbc" in database.errors[0]
    assert {scope for scope, _ in database.messages()} == {ALL_CHANNELS, 2}


def test_decode_frame_reports_physical_raw_unit_and_label(dbcs):
    database = LogDatabase.load([DbcAssignment(dbcs[0])])
    values = {value.name: value for value in decode_frame(database.codec(0x100, 1), bytes([0x40, 0x1F, 1, 0, 0, 0, 0, 0]))}
    assert values["Rpm"].physical == 2000.0 and values["Rpm"].raw == 0x1F40 and values["Rpm"].unit == "rpm"
    assert values["Gear"].label == "Drive" and values["Gear"].physical == 1
    assert decode_frame(database.codec(0x100, 1), b"\x01") == []


def test_view_sorts_by_time_and_names_frames_per_channel(dbcs):
    view = LogView(_log(_messages()), LogDatabase.load([DbcAssignment(dbcs[0]), DbcAssignment(dbcs[1], 2)]))
    assert view.order.tolist() == [0, 2, 1, 3, 4, 5]
    assert [view.message_name(row) for row in view.rows] == ["Engine", "Diag", "BodyStatus", "Engine", "", ""]
    assert view.origin_ns == view.frames.time_ns[0]


def test_query_parsing_and_filters(dbcs):
    view = LogView(_log(_messages()), LogDatabase.load([DbcAssignment(dbcs[0])]))
    query = FrameQuery.parse("100, 18ff0000x-18FF00FFx diag 0x7FF")
    assert query.ids == (IdMatch(0x100, 0x100), IdMatch(0x18FF0000, 0x18FF00FF, True), IdMatch(0x7FF, 0x7FF))
    assert query.names == ("diag",)
    assert view.apply(FrameFilter(FrameQuery.parse("engine"))).tolist() == [0, 1, 3]
    assert view.apply(FrameFilter(FrameQuery.parse("18FF0001x"))).tolist() == [2]
    assert view.apply(FrameFilter(FrameQuery.parse("18FF0001"))).tolist() == [2]
    assert view.apply(FrameFilter(channels=frozenset({2}))).tolist() == [1, 5]
    assert view.apply(FrameFilter(direction="tx")).tolist() == [2]
    assert view.apply(FrameFilter(include_errors=False, include_remote=False)).tolist() == [0, 2, 1, 3]
    assert view.apply(FrameFilter(FrameQuery.parse("nothing-here"))).tolist() == []


def test_find_wraps_in_both_directions_and_time_lookup():
    view = LogView(_log(_messages()))
    query = FrameQuery.parse("100")
    assert view.find(query, -1) == 0
    assert view.find(query, 0) == 2
    assert view.find(query, 3) == 0
    assert view.find(query, 0, forward=False) == 3
    assert view.find(FrameQuery.parse("5AA"), 0) == -1
    origin = view.origin_ns
    assert view.position_at_time(origin + 12_000_000) == 2
    assert view.position_at_time(origin - 1) == 0


def test_fixed_index_shows_the_newest_frame_per_channel_and_id_at_a_time():
    view = LogView(_log(_messages()))
    fixed = view.fixed_index()
    origin = view.origin_ns
    # Channel 1: error frame (ID 0), 0x100, 18FF0001x; channel 2: 0x100, 0x200.
    rows, present = fixed.rows_at(origin + 10**12)
    assert rows.tolist() == [4, 3, 2, 1, 5] and present.all()
    rows, present = fixed.rows_at(origin + 6_000_000)
    assert present.tolist() == [False, True, True, False, False]
    assert rows[present].tolist() == [0, 2]
    # Rows not seen yet still carry their first frame, so the row keeps its message.
    assert rows[~present].tolist() == [4, 1, 5]
    assert fixed.rows_at(origin - 1)[1].tolist() == [False] * 5
    assert fixed.rows_at(origin)[1].tolist() == [False, True, False, False, False]
    assert fixed.first_rows().tolist() == [4, 0, 2, 1, 5]


def test_fixed_index_follows_the_filter_and_survives_huge_time_spans():
    view = LogView(_log(_messages()))
    view.apply(FrameFilter(channels=frozenset({2})))
    fixed = view.fixed_index()
    assert len(fixed) == 2
    assert fixed.rows_at(view.origin_ns + 10**12)[0].tolist() == [1, 5]
    # Many rows over a long span take the per-row search instead of one combined key.
    rng = np.random.default_rng(0)
    times = np.sort(rng.integers(0, 2**61, 5000)).astype(np.int64)
    pairs = rng.integers(0, 3000, 5000).astype(np.int64)
    from can_toolbox.canlog.view import FixedIndex

    narrow_times = np.sort(rng.integers(0, 10**12, 5000)).astype(np.int64)
    for stamps, combined in ((times, False), (narrow_times, True)):
        index = FixedIndex(stamps, np.arange(5000), pairs)
        assert (index._key is not None) == combined
        for moment in (int(stamps[0]) - 1, int(stamps[2500]), int(stamps[-1])):
            rows, present = index.rows_at(moment)
            for pair, row, seen in zip(index.pairs.tolist(), rows.tolist(), present.tolist()):
                mine = np.flatnonzero((pairs == pair) & (stamps <= moment))
                assert seen == bool(len(mine)) and (not seen or row == int(mine[-1]))


def test_statistics_cycle_times(dbcs):
    messages = [can.Message(is_extended_id=False, timestamp=1 + 0.01 * i + (0.005 if i == 3 else 0), arbitration_id=0x100,
                            data=bytes(8), channel=0) for i in range(5)]
    messages.append(can.Message(timestamp=1.5, arbitration_id=0x18FF0001, is_extended_id=True, data=bytes(8)))
    view = LogView(_log(messages), LogDatabase.load([DbcAssignment(dbcs[0])]))
    stats = {item.name: item for item in view.statistics()}
    engine = stats["Engine"]
    assert engine.count == 5 and engine.channel == 1
    assert engine.cycle_min_ms == pytest.approx(5.0)
    assert engine.cycle_max_ms == pytest.approx(15.0)
    assert engine.cycle_avg_ms == pytest.approx(10.0)
    assert stats["Diag"].cycle_avg_ms is None
    assert stats["Diag"].first_s == pytest.approx(0.5)


def test_formatting_helpers():
    assert format_id(0x1AB, False) == "1AB"
    assert format_id(0x18FF0001, True) == "18FF0001x"
    assert format_data(b"\x01\xab") == "01 AB"
    assert [frame_type(flags) for flags in (0, 0x02, 0x06, 0x10, 0x20)] == ["CAN", "CAN FD", "CAN FD BRS", "Remote",
                                                                            "Error"]


def test_mf4_bus_logging_opens(tmp_path):
    path = tmp_path / "drive.mf4"
    messages = [can.Message(is_extended_id=False, timestamp=200 + i * 0.5, arbitration_id=0x100 + i, data=bytes([i] * 8), channel=i % 2)
                for i in range(6)]
    with can.MF4Writer(str(path)) as writer:
        for message in messages:
            writer.on_message_received(message)
    log = open_log(path)
    assert log.format == "MF4"
    assert log.frames.arbitration_id.tolist() == [0x100 + i for i in range(6)]
    assert log.frames.channel.tolist() == [1, 2, 1, 2, 1, 2]
    assert np.allclose(log.frames.seconds(), [0.5 * i for i in range(6)], atol=1e-6)


def test_peak_trace_opens(tmp_path):
    path = tmp_path / "drive.trc"
    messages = [can.Message(is_extended_id=False, timestamp=10 + i * 0.5, arbitration_id=0x100 + i,
                            data=bytes([i] * 8), channel=1) for i in range(4)]
    with can.TRCWriter(str(path)) as writer:
        for message in messages:
            writer.on_message_received(message)
    log = open_log(path)
    assert log.format == "TRC"
    assert log.frames.arbitration_id.tolist() == [0x100 + i for i in range(4)]
    assert np.allclose(log.frames.seconds(), [0.5 * i for i in range(4)], atol=1e-3)


def test_candump_log_opens_and_names_its_buses(tmp_path):
    """candump writes a bus name, not a number; each name gets a channel of its own."""
    path = tmp_path / "drive.log"
    with can.CanutilsLogWriter(str(path)) as writer:
        for index in range(4):
            writer.on_message_received(can.Message(
                is_extended_id=False, timestamp=5 + index * 0.25, arbitration_id=0x200 + index,
                data=bytes([index] * 4), channel="vcan0" if index % 2 == 0 else "vcan1"))
    log = open_log(path)
    assert log.format == "candump"
    assert log.frames.arbitration_id.tolist() == [0x200 + i for i in range(4)]
    assert log.frames.channel.tolist() == [1, 2, 1, 2]
    assert np.allclose(log.frames.seconds(), [0.25 * i for i in range(4)], atol=1e-6)


def test_a_named_bus_keeps_the_number_in_its_name():
    """candump calls the second bus can1 even when the first never appears."""
    from can_toolbox.canlog.reader import _channel_number

    named = {}
    assert _channel_number("can1", named) == 2
    assert _channel_number("vcan0", named) == 1
    assert _channel_number("can1", named) == 2  # the same name keeps its channel
    # A name with no number in it takes the lowest channel nothing else claimed.
    assert _channel_number("pcan_usb", named) == 3
    assert _channel_number(None, named) == 0
    assert _channel_number(0, named) == 1  # python-can numbers its own channels from 0


def _csv_source(tmp_path):
    messages = [
        can.Message(is_extended_id=False, timestamp=100.0, arbitration_id=0x100, data=b"\x01\x02", channel=0),
        can.Message(is_extended_id=True, timestamp=100.5, arbitration_id=0x18FF0001, data=bytes(range(8)),
                    channel=1, is_fd=True, bitrate_switch=True),
        can.Message(is_extended_id=False, timestamp=101.0, arbitration_id=0x200, data=b"", channel=0,
                    is_remote_frame=True, dlc=4),
    ]
    return frames_from_messages(messages)


def test_an_exported_csv_opens_again(tmp_path):
    from can_toolbox.canlog.export import export_table

    table = _csv_source(tmp_path)
    path = tmp_path / "cut.csv"
    export_table(table, path, "csv")
    log = open_log(path)
    assert log.format == "CSV"
    frames = log.frames
    assert frames.arbitration_id.tolist() == table.arbitration_id.tolist()
    assert frames.channel.tolist() == table.channel.tolist()
    assert frames.dlc.tolist() == table.dlc.tolist()
    assert frames.flags.tolist() == table.flags.tolist()
    assert [frames.data(i) for i in range(len(frames))] == [table.data(i) for i in range(len(table))]
    assert np.allclose(frames.seconds(), table.seconds(), atol=1e-6)


def test_a_python_can_csv_opens_and_a_foreign_one_is_rejected(tmp_path):
    path = tmp_path / "theirs.csv"
    with can.CSVWriter(str(path)) as writer:
        writer.on_message_received(can.Message(is_extended_id=False, timestamp=1.0,
                                               arbitration_id=0x123, data=b"\xaa\xbb"))
    log = open_log(path)
    assert log.format == "CSV"
    assert log.frames.arbitration_id.tolist() == [0x123]
    assert log.frames.data(0) == b"\xaa\xbb"

    stranger = tmp_path / "stranger.csv"
    stranger.write_text("a,b,c\n1,2,3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported CSV columns"):
        open_log(stranger)


def test_an_unknown_suffix_names_the_formats_that_open(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("not a log", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported log format"):
        open_log(path)


# -- channel counts, channel selection and the old cache folder --------------------------


def test_channel_counts_are_sorted_and_skip_empty_channels():
    from can_toolbox.canlog.table import channel_counts

    assert channel_counts(np.zeros(0, np.uint16)) == {}
    counts = channel_counts(np.asarray([3, 1, 3, 3, 0, 1], np.uint16))
    assert counts == {0: 1, 1: 2, 3: 3}
    assert list(counts) == [0, 1, 3]


def test_open_log_with_channels_matches_filtering_the_full_table(tmp_path):
    from can_toolbox.canlog.blf_writer import write_blf

    path = tmp_path / "two_buses.blf"
    table = frames_from_messages([
        can.Message(timestamp=1.0 + index / 100, arbitration_id=0x100 + index % 3, is_extended_id=False,
                    data=bytes([index]), channel=index % 3)
        for index in range(30)
    ])
    write_blf(path, table)
    full = open_log(path)
    for wanted in (frozenset({1}), frozenset({2, 3}), frozenset({9})):
        some = open_log(path, channels=wanted)
        expected = full.frames.take(np.isin(full.frames.channel, sorted(wanted)))
        assert some.frames.time_ns.tolist() == expected.time_ns.tolist()
        assert some.frames.arbitration_id.tolist() == expected.arbitration_id.tolist()
        assert some.frames.channel.tolist() == expected.channel.tolist()
        assert some.channel_counts == full.channel_counts == {1: 10, 2: 10, 3: 10}
    assert not hasattr(full, "cached")


def test_remove_legacy_cache_deletes_only_the_old_cache_folder(tmp_path):
    from can_toolbox.app_paths import remove_legacy_cache

    cache = tmp_path / "CAN Toolbox" / "cache"
    (cache / "entry").mkdir(parents=True)
    (cache / "entry" / "meta.json").write_text("{}", encoding="utf-8")
    other = tmp_path / "CAN Toolbox" / "workspaces"
    other.mkdir()
    foreign = tmp_path / "Other" / "cache"
    foreign.mkdir(parents=True)

    assert not remove_legacy_cache(other) and other.is_dir()
    assert not remove_legacy_cache(foreign) and foreign.is_dir()
    assert remove_legacy_cache(cache)
    assert not cache.exists() and (tmp_path / "CAN Toolbox").is_dir()
    assert not remove_legacy_cache(cache)


def test_remove_legacy_cache_leaves_a_junction_and_its_target(tmp_path):
    winapi = pytest.importorskip("_winapi")
    from can_toolbox.app_paths import remove_legacy_cache

    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep.txt").write_text("keep", encoding="utf-8")
    link = tmp_path / "CAN Toolbox" / "cache"
    link.parent.mkdir()
    winapi.CreateJunction(str(target), str(link))

    assert not remove_legacy_cache(link)
    assert (target / "keep.txt").is_file() and link.exists()


def test_legacy_cache_directory_is_under_local_app_data(monkeypatch, tmp_path):
    from can_toolbox.app_paths import legacy_cache_directory

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert legacy_cache_directory() == tmp_path / "CAN Toolbox" / "cache"
