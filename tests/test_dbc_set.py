"""The DBC model: an ordered list of (path, channel) that loads as stored and refuses duplicates on add."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6.QtCore")

from can_toolbox.ui.logview.dbc_set import DbcSet  # noqa: E402


def _counting(model):
    seen = []
    model.changed.connect(lambda: seen.append(True))
    return seen


def test_set_keeps_what_it_is_given_duplicates_and_far_channels_included():
    model = DbcSet()
    model.set([("a.dbc", 0), ("a.dbc", 0), ("b.dbc", 40)])
    assert model.assignments == (("a.dbc", 0), ("a.dbc", 0), ("b.dbc", 40))
    assert model.channels() == {40}


def test_add_refuses_the_same_file_on_the_same_channel_only():
    model = DbcSet([("C:/dbc/A.dbc", 1)])
    seen = _counting(model)
    other = "C:" + chr(92) + "dbc" + chr(92) + "a.dbc"  # the same file with Windows separators and case
    assert model.add([other], 1) == [other] and not seen
    assert model.add(["C:/dbc/A.dbc"], 2) == [] and len(seen) == 1
    assert model.assignments == (("C:/dbc/A.dbc", 1), ("C:/dbc/A.dbc", 2))


def test_assign_changes_the_channel_in_place():
    model = DbcSet([("a.dbc", 0), ("b.dbc", 0), ("c.dbc", 2)])
    seen = _counting(model)
    assert model.assign(("b.dbc", 0), 1)
    assert model.assignments == (("a.dbc", 0), ("b.dbc", 1), ("c.dbc", 2)) and len(seen) == 1
    assert not model.assign(("c.dbc", 2), 2)  # already there
    assert model.assign(("a.dbc", 0), 1) and len(seen) == 2
    assert not model.assign(("zzz.dbc", 0), 1)


def test_remove_and_replace_emit_once_and_keep_the_place():
    model = DbcSet([("a.dbc", 0), ("b.dbc", 1), ("c.dbc", 1)])
    seen = _counting(model)
    model.remove([("a.dbc", 0), ("c.dbc", 1)])
    assert model.assignments == (("b.dbc", 1),) and len(seen) == 1
    assert model.replace(("b.dbc", 1), "new.dbc") and model.assignments == (("new.dbc", 1),)
    assert len(seen) == 2
    model.remove([("nope.dbc", 0)])
    assert len(seen) == 2
