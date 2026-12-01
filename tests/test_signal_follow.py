"""A plotted DBC signal follows its message to the channel its DBC decodes it on (``SignalRef.follow``)."""

from __future__ import annotations

from pathlib import Path

import can
import numpy as np
import pytest

from can_toolbox.canlog.database import DbcAssignment, LogDatabase
from can_toolbox.canlog.live_signals import LiveSignalSource
from can_toolbox.canlog.live_view import LiveView
from can_toolbox.canlog.reader import LogFile, frames_from_messages
from can_toolbox.canlog.refs import AUTO_CHANNEL, SignalRef, bus_load_ref
from can_toolbox.canlog.signals import SignalSource, decode_window, matching_channels
from can_toolbox.canlog.view import LogView

_ENGINE = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 Engine: 8 ECU
 SG_ Rpm : 0|16@1+ (1,0) [0|65535] "rpm" ECU
"""
# The same ID on another bus, with another name.
_BODY = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 Doors: 8 ECU
 SG_ Open : 0|8@1+ (1,0) [0|255] "" ECU
"""

RPM = SignalRef(AUTO_CHANNEL, 0x100, "Engine", "Rpm")


def _frames(channels_values):
    """``[(channel numbered from 1, rpm), ...]``, 10 ms apart."""
    messages = [can.Message(timestamp=10.0 + index * 0.01, arbitration_id=0x100, is_extended_id=False,
                            data=int(value).to_bytes(2, "little") + bytes(6), channel=channel - 1)
                for index, (channel, value) in enumerate(channels_values)]
    return frames_from_messages(messages)


def _source(tmp_path, channels_values, assignments) -> SignalSource:
    paths = []
    for text, channel in assignments:
        path = tmp_path / f"{len(paths)}.dbc"
        path.write_text(text, encoding="ascii")
        paths.append(DbcAssignment(path, channel))
    view = LogView(LogFile(Path("x.blf"), _frames(channels_values), "BLF"), LogDatabase.load(paths))
    return SignalSource(view)


def test_follow_keeps_bus_signals_and_is_idempotent():
    pinned = SignalRef(2, 0x100, "Engine", "Rpm")
    assert pinned.follow() == RPM and RPM.follow() is RPM and RPM.follows and not pinned.follows
    assert bus_load_ref(3).follow() == bus_load_ref(3)
    assert RPM.label == "Rpm (Engine)" and pinned.label == "Rpm (Engine, CAN 2)"


def test_a_following_signal_is_decoded_on_the_channel_that_carries_it(tmp_path):
    source = _source(tmp_path, [(2, 10), (2, 20), (2, 30)], [(_ENGINE, 0)])
    assert source.has_signal(RPM) and source.channels_of(RPM) == (2,)
    series = source.series(RPM)
    assert series.ref is RPM and series.channel == 2 and series.other_channels == ()
    assert series.values.tolist() == [10, 20, 30] and series.label == "Rpm (Engine, CAN 2)"
    assert source.frame_values(RPM)[1].tolist() == [10, 20, 30]


def test_on_several_channels_the_lowest_is_drawn_and_the_others_are_named(tmp_path):
    source = _source(tmp_path, [(3, 1), (1, 2), (3, 3), (1, 4)], [(_ENGINE, 0)])
    series = source.series(RPM)
    assert (series.channel, series.other_channels) == (1, (3,))
    assert series.values.tolist() == [2, 4]


def test_a_dbc_assigned_to_one_channel_decides_where_the_message_is(tmp_path):
    # Engine on CAN 2 only; CAN 1 carries the same ID as Doors (another DBC on that channel).
    source = _source(tmp_path, [(1, 7), (2, 8), (1, 9)], [(_ENGINE, 2), (_BODY, 1)])
    assert source.channels_of(RPM) == (2,)
    assert source.series(RPM).values.tolist() == [8]
    doors = SignalRef(AUTO_CHANNEL, 0x100, "Doors", "Open")
    assert source.channels_of(doors) == (1,)
    assert matching_channels(source.view.database, RPM, [1, 2, 3]) == (2,)


def test_a_following_signal_that_is_not_in_the_log_is_reported_like_a_pinned_one(tmp_path):
    source = _source(tmp_path, [(1, 1)], [(_BODY, 0)])
    assert not source.has_signal(RPM) and source.channels_of(RPM) == ()
    with pytest.raises(KeyError):
        source.series(RPM)


def test_a_pinned_signal_stays_on_its_channel(tmp_path):
    source = _source(tmp_path, [(1, 5), (2, 6)], [(_ENGINE, 0)])
    on_two = SignalRef(2, 0x100, "Engine", "Rpm")
    assert source.series(on_two).values.tolist() == [6] and source.series(on_two).channel == 2
    assert not source.has_signal(SignalRef(3, 0x100, "Engine", "Rpm"))
    assert source.channels_of(on_two) == (2,)


def test_decode_window_uses_the_channels_it_is_given(tmp_path):
    source = _source(tmp_path, [(1, 1), (2, 2), (1, 3), (2, 4)], [(_ENGINE, 0)])
    view = source.view
    low, high = int(view.frames.time_ns.min()), int(view.frames.time_ns.max())
    resolved = decode_window(view, [RPM], low, high)
    assert resolved[RPM].values.tolist() == [1, 3] and resolved[RPM].other_channels == (2,)
    chosen = decode_window(view, [RPM], low, high, {RPM: (2,)})
    assert chosen[RPM].values.tolist() == [2, 4] and chosen[RPM].channel == 2


def test_a_capture_resolves_from_everything_seen_so_far(tmp_path):
    dbc = tmp_path / "e.dbc"
    dbc.write_text(_ENGINE, encoding="ascii")
    database = LogDatabase.load([DbcAssignment(dbc, 0)])
    live = LiveView(database)
    source = LiveSignalSource(live)
    # Described by the DBC but not seen yet: plottable, empty.
    assert source.has_signal(RPM)
    empty = source.series_for([RPM])[RPM]
    assert empty.values.tolist() == []
    assert empty.shown_channel is None and empty.label == "Rpm (Engine)"  # no channel until it is seen
    live.extend(_frames([(2, 11), (2, 12)]))
    assert source.channels_of(RPM) == (2,)
    found = source.series_for([RPM])[RPM]
    assert found.channel == 2 and np.asarray(found.values).tolist() == [11, 12]
