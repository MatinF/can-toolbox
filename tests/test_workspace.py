"""Workspace files: round trip, portable paths and rejection of foreign or newer files."""

from __future__ import annotations

import json

import pytest

from can_toolbox.canlog.refs import SignalRef
from can_toolbox.canlog.workspace import (
    PlottedSignal,
    SignalGroup,
    Workspace,
    WorkspaceError,
    load_workspace,
    save_workspace,
)


def test_round_trip_with_paths_relative_to_the_workspace(tmp_path):
    project = tmp_path / "project"
    (project / "logs").mkdir(parents=True)
    log = project / "logs" / "drive.blf"
    dbc = project / "pt.dbc"
    workspace = Workspace(
        log=str(log), dbcs=((str(dbc), 0), (str(project / "body.dbc"), 2)), filter="100-1FF engine",
        channel=2, direction="tx", errors=False, mode="chronological", time="absolute",
        signals=(PlottedSignal(SignalRef(2, 0x98FF0001, "Diag", "Code"), visible=False, color=3),),
        groups=(SignalGroup("Powertrain", (PlottedSignal(SignalRef(1, 0x100, "Engine", "Rpm"), color=0),),
                            expanded=False),),
        cursors=(1.25, 3.5), measure=True, plot_mode=True,
    )
    path = save_workspace(project / "drive.cantoolbox.json", workspace)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["log"] == "logs/drive.blf" and raw["dbcs"][0] == {"path": "pt.dbc", "channel": 0}
    assert raw["version"] == 5 and raw["trace"]["mode"] == "chronological"

    moved = tmp_path / "moved"
    project.rename(moved)
    loaded = load_workspace(moved / "drive.cantoolbox.json")
    assert loaded.log == str((moved / "logs" / "drive.blf").resolve())
    assert loaded.dbcs[1] == (str((moved / "body.dbc").resolve()), 2)
    assert (loaded.filter, loaded.channel, loaded.direction, loaded.errors, loaded.mode, loaded.time) == (
        "100-1FF engine", 2, "tx", False, "chronological", "absolute")
    assert loaded.signals == workspace.signals and loaded.groups == workspace.groups
    assert loaded.cursors == (1.25, 3.5) and loaded.measure and loaded.plot_mode


@pytest.mark.parametrize(("content", "message"), [
    ("not json", "Cannot read"),
    ('{"format": "other"}', "not a CAN Toolbox workspace"),
    ('{"format": "can-toolbox-workspace", "version": 99}', "newer"),
    ('{"format": "can-toolbox-workspace", "version": 1, "graph": {"signals": [{"channel": 1}]}}', "invalid entry"),
])
def test_rejects_bad_files(tmp_path, content, message):
    path = tmp_path / "bad.cantoolbox.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(WorkspaceError, match=message):
        load_workspace(path)


def test_version_1_signals_load_as_visible_root_entries(tmp_path):
    """A workspace saved before groups existed still opens, with everything shown."""
    path = tmp_path / "old.cantoolbox.json"
    path.write_text(json.dumps({
        "format": "can-toolbox-workspace",
        "version": 1,
        "log": "drive.blf",
        "dbcs": [{"path": "pt.dbc", "channel": 0}],
        "trace": {"filter": "engine"},
        "graph": {
            "signals": [{"channel": 1, "id": 256, "message": "Engine", "signal": "Rpm"}],
            "cursors": [0.5, 1.5],
            "measure": True,
        },
    }), encoding="utf-8")
    loaded = load_workspace(path)
    assert loaded.groups == ()
    assert loaded.signals == (PlottedSignal(SignalRef(1, 256, "Engine", "Rpm"), visible=True, color=None),)
    assert loaded.cursors == (0.5, 1.5) and loaded.measure and not loaded.plot_mode


def _write(path, version, trace):
    path.write_text(json.dumps({"format": "can-toolbox-workspace", "version": version, "logs": ["a.blf"],
                                "trace": trace}), encoding="utf-8")
    return path


def test_the_trace_mode_defaults_to_fixed_position(tmp_path):
    assert Workspace().mode == "fixed"
    # A file from 2.4 (version 3) has no mode, and neither has an empty trace section.
    assert load_workspace(_write(tmp_path / "v3.cantoolbox.json", 3, {"time": "absolute"})).mode == "fixed"
    assert load_workspace(_write(tmp_path / "empty.cantoolbox.json", 4, {})).mode == "fixed"


@pytest.mark.parametrize("version", [1, 2, 3, 4])
def test_a_stored_trace_mode_opens_as_it_was_saved(tmp_path, version):
    """Files from 2.3 and older (version 1 to 3) stored the mode; it opens again as saved."""
    path = _write(tmp_path / "old.cantoolbox.json", version, {"mode": "chronological", "time": "absolute"})
    loaded = load_workspace(path)
    assert loaded.mode == "chronological" and loaded.time == "absolute"
    assert load_workspace(_write(path, version, {"mode": "fixed"})).mode == "fixed"


def test_an_unknown_trace_mode_opens_in_fixed_position(tmp_path):
    assert load_workspace(_write(tmp_path / "odd.cantoolbox.json", 4, {"mode": "sideways"})).mode == "fixed"


def test_a_saved_mode_survives_a_round_trip(tmp_path):
    for mode in ("chronological", "fixed"):
        path = save_workspace(tmp_path / f"{mode}.cantoolbox.json", Workspace(log="a.blf", mode=mode))
        assert load_workspace(path).mode == mode


def test_the_order_of_the_groups_survives_a_round_trip(tmp_path):
    names = ("Chassis", "Powertrain", "Body")
    workspace = Workspace(
        log="", dbcs=(), groups=tuple(
            SignalGroup(name, (PlottedSignal(SignalRef(1, 0x100 + index, "Msg", "Sig"), color=index),))
            for index, name in enumerate(names)),
    )
    path = save_workspace(tmp_path / "order.cantoolbox.json", workspace)
    assert tuple(group.name for group in load_workspace(path).groups) == names


def test_the_trace_display_survives_a_round_trip(tmp_path):
    from can_toolbox.canlog.workspace import TraceDisplay

    display = TraceDisplay(id_hex=False, data_hex=False, symbolic=False)
    path = save_workspace(tmp_path / "display.cantoolbox.json", Workspace(log="a.blf", display=display))
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["version"] == 5 and raw["trace"]["display"] == {"id": "dec", "data": "dec", "values": "numeric"}
    assert load_workspace(path).display == display


def test_a_workspace_from_before_the_display_options_opens_the_way_the_trace_always_looked(tmp_path):
    from can_toolbox.canlog.workspace import TraceDisplay

    path = _write(tmp_path / "old.cantoolbox.json", 4, {"mode": "fixed"})
    assert load_workspace(path).display == TraceDisplay()
    odd = _write(tmp_path / "odd.cantoolbox.json", 5, {"display": {"id": "octal", "values": 3}})
    assert load_workspace(odd).display == TraceDisplay()  # anything unknown means the default


def test_the_filter_regex_flag_round_trips_and_defaults_to_plain_text(tmp_path):
    path = tmp_path / "w.cantoolbox.json"
    save_workspace(path, Workspace(filter="^Engine", filter_regex=True))
    assert load_workspace(path).filter_regex is True
    save_workspace(path, Workspace(filter="100-1FF"))
    assert load_workspace(path).filter_regex is False
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["trace"]["filter_regex"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert load_workspace(path).filter_regex is False


def test_a_display_block_that_is_not_an_object_is_a_workspace_error(tmp_path):
    path = tmp_path / "w.cantoolbox.json"
    save_workspace(path, Workspace())
    data = json.loads(path.read_text(encoding="utf-8"))
    data["trace"]["display"] = "hex"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(WorkspaceError):
        load_workspace(path)
