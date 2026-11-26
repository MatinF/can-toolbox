"""Bitrates a DBC declares in its database attributes Baudrate and BaudrateCANFD (Qt-free)."""

from __future__ import annotations

from pathlib import Path

from can_toolbox.canlog.bitrate import DbcBitrate
from can_toolbox.canlog.database import DbcAssignment, LogDatabase

_HEAD = """VERSION ""
NS_ :
 BA_DEF_
 BA_
BS_:
BU_: ECU
BO_ 256 Engine: 8 ECU
 SG_ Rpm : 0|16@1+ (1,0) [0|65535] "rpm" ECU
"""
_DEFINITIONS = 'BA_DEF_ "Baudrate" INT 0 1000000;\nBA_DEF_ "BaudrateCANFD" INT 0 16000000;\n'


def _dbc(folder: Path, name: str, *attributes: str) -> Path:
    path = folder / name
    body = _HEAD + (_DEFINITIONS + "".join(f"{line}\n" for line in attributes) if attributes else "")
    path.write_text(body, encoding="ascii")
    return path


def test_baudrate_and_baudrate_canfd_are_read_with_the_scope_of_the_assignment(tmp_path):
    both = _dbc(tmp_path, "body.dbc", 'BA_ "Baudrate" 500000;', 'BA_ "BaudrateCANFD" 2000000;')
    only_nominal = _dbc(tmp_path, "chassis.dbc", 'BA_ "Baudrate" 250000;')
    database = LogDatabase.load([DbcAssignment(both, 1), DbcAssignment(only_nominal)])
    assert database.bitrates == (
        DbcBitrate(1, "body.dbc", 500_000, 2_000_000),
        DbcBitrate(0, "chassis.dbc", 250_000, None),
    )


def test_a_value_outside_the_ranges_is_ignored_with_a_note(tmp_path):
    dbc = _dbc(tmp_path, "kbit.dbc", 'BA_ "Baudrate" 500;', 'BA_ "BaudrateCANFD" 2000000;')
    (declared,) = LogDatabase.load([DbcAssignment(dbc, 2)]).bitrates
    assert declared.nominal is None and declared.data == 2_000_000 and declared.scope == 2
    assert declared.note == "Baudrate 500 is outside 10000-1000000 bit/s"


def test_a_data_bitrate_below_the_nominal_one_is_ignored_with_a_note(tmp_path):
    dbc = _dbc(tmp_path, "odd.dbc", 'BA_ "Baudrate" 500000;', 'BA_ "BaudrateCANFD" 250000;')
    (declared,) = LogDatabase.load([DbcAssignment(dbc)]).bitrates
    assert (declared.nominal, declared.data) == (500_000, None)
    assert "below Baudrate" in declared.note


def test_a_dbc_without_the_attributes_declares_nothing(tmp_path):
    database = LogDatabase.load([DbcAssignment(_dbc(tmp_path, "plain.dbc"))])
    assert database.bitrates == () and database  # the messages still load


def test_an_unreadable_dbc_declares_nothing_and_is_reported(tmp_path):
    broken = tmp_path / "broken.dbc"
    broken.write_text("this is not a dbc", encoding="ascii")
    database = LogDatabase.load([DbcAssignment(broken)])
    assert database.bitrates == () and database.errors


def test_an_unset_attribute_takes_its_default_value(tmp_path):
    only_default = _dbc(tmp_path, "default.dbc", "BA_DEF_DEF_ \"Baudrate\" 500000;")
    assert LogDatabase.load([DbcAssignment(only_default)]).bitrates == (
        DbcBitrate(0, "default.dbc", 500_000, None),)
    # A default of 0 means "not set": no bitrate and no note.
    unset = _dbc(tmp_path, "zero.dbc", "BA_DEF_DEF_ \"Baudrate\" 0;")
    assert LogDatabase.load([DbcAssignment(unset)]).bitrates == ()
    # An explicit value wins over the default.
    both = _dbc(tmp_path, "both.dbc", "BA_DEF_DEF_ \"Baudrate\" 500000;", 'BA_ "Baudrate" 250000;')
    assert LogDatabase.load([DbcAssignment(both)]).bitrates[0].nominal == 250_000
