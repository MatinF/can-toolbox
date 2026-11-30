"""View → Display: each Hex / Dec / Symbolic group is named by a heading."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from tests.test_logview_window import MainWindow, app, legacy, settings  # noqa: E402, F401

pytestmark = pytest.mark.gui


def test_every_group_has_a_heading_that_says_what_it_changes(app, settings, legacy):  # noqa: F811
    window = MainWindow(settings, legacy=legacy)
    entries = [(action.text(), action.isSeparator(), action.isEnabled()) for action in window.display_menu.actions()]
    texts = [text for text, separator, _ in entries if not separator]
    assert texts == ["ID", "Hex", "Dec", "Data", "Hex", "Dec", "Signal values", "Symbolic", "Numeric"]
    headings = [action for action in window.display_menu.actions() if action.text() in ("ID", "Data", "Signal values")]
    assert len(headings) == 3 and not any(action.isEnabled() for action in headings)
    assert sum(1 for _, separator, _ in entries if separator) == 2
    window.set_gui_language("vi")
    assert [a.text() for a in window.display_menu.actions() if a.text()][0] == "ID"
