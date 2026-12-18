"""Tests for the Log dock widget."""

from __future__ import annotations


def test_log_widget_has_no_duplicate_log_heading(qtbot):
    """The dock title already says "Log"; the panel must not repeat it."""
    from PySide6.QtWidgets import QLabel

    from civiltools.gui.log_widget import LogWidget

    widget = LogWidget()
    qtbot.addWidget(widget)
    texts = [
        label.text().replace("<b>", "").replace("</b>", "").strip()
        for label in widget.findChildren(QLabel)
    ]
    assert "Log" not in texts
    assert widget._btn_send is not None
