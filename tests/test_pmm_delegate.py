"""Tests for the column P-M-M section-edit delegate.

The original ColumnsPMMAll let the user change a column's DesignSect from the
table with a combo delegate, pushing the choice to ETABS. The port had dropped
that: the table was read-only.
"""

from __future__ import annotations

import pandas as pd
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QStyleOptionViewItem, QWidget

from civiltools.gui.delegates import ColumnsPMMDelegate
from civiltools.gui.table_models import ColumnsPMMModel

# Creating editors needs a QApplication; pytest-qt's qapp fixture provides one.
pytestmark = pytest.mark.usefixtures("qapp")


class _FakeFrameObj:
    def __init__(self):
        self.calls = []

    def SetSection(self, name, section):
        self.calls.append((name, section))


class _FakeSapModel:
    def __init__(self):
        self.FrameObj = _FakeFrameObj()


class _FakeEtabs:
    def __init__(self):
        self.SapModel = _FakeSapModel()
        self.unlocked = 0

    def unlock_model(self):
        self.unlocked += 1


def _frame():
    return pd.DataFrame(
        {
            "Story": ["Story1", "Story1"],
            "Label": ["C1", "C2"],
            "UniqueName": ["31", "32"],
            "DesignSect": ["COL40X40", "COL50X50"],
            "PMMRatio": [0.4, 0.9],
        }
    )


@pytest.fixture
def model():
    return ColumnsPMMModel(
        _frame(),
        {"sections": ["COL40X40", "COL50X50", "COL60X60"], "etabs": _FakeEtabs()},
    )


@pytest.fixture
def delegate():
    return ColumnsPMMDelegate()


@pytest.fixture
def parent(qtbot):
    """Editor parent kept alive by qtbot for the length of the test."""
    widget = QWidget()
    qtbot.addWidget(widget)
    return widget


def _index(model, row, col):
    return model.index(row, col)


class TestEditability:
    def test_section_column_is_editable(self, model):
        col = list(model.df.columns).index("DesignSect")
        flags = model.flags(_index(model, 0, col))
        assert flags & Qt.ItemFlag.ItemIsEditable

    def test_ratio_column_is_not_editable(self, model):
        flags = model.flags(_index(model, 0, 4))
        assert not (flags & Qt.ItemFlag.ItemIsEditable)

    def test_set_data_updates_the_section_cell(self, model):
        col = list(model.df.columns).index("DesignSect")
        assert model.setData(_index(model, 0, col), "COL60X60", Qt.ItemDataRole.EditRole)
        assert model.df.iat[0, col] == "COL60X60"

    def test_set_data_refuses_the_ratio_column(self, model):
        assert not model.setData(_index(model, 0, 4), "0.1", Qt.ItemDataRole.EditRole)


class TestDelegateEditor:
    def test_editor_lists_every_section(self, model, delegate, parent):
        col = list(model.df.columns).index("DesignSect")
        editor = delegate.createEditor(
            parent, QStyleOptionViewItem(), _index(model, 0, col)
        )
        assert isinstance(editor, QComboBox)
        texts = [editor.itemText(i) for i in range(editor.count())]
        assert texts == ["COL40X40", "COL50X50", "COL60X60"]

    def test_no_editor_on_the_ratio_column(self, model, delegate, parent):
        editor = delegate.createEditor(
            parent, QStyleOptionViewItem(), _index(model, 0, 4)
        )
        assert editor is None

    def test_no_editor_without_sections(self, delegate, parent):
        bare = ColumnsPMMModel(_frame(), {})
        col = list(bare.df.columns).index("DesignSect")
        editor = delegate.createEditor(
            parent, QStyleOptionViewItem(), _index(bare, 0, col)
        )
        assert editor is None

    def test_editor_preselects_the_current_section(self, model, delegate, parent):
        col = list(model.df.columns).index("DesignSect")
        index = _index(model, 1, col)
        editor = delegate.createEditor(parent, QStyleOptionViewItem(), index)
        delegate.setEditorData(editor, index)
        assert editor.currentText() == "COL50X50"


class TestDelegateWriteBack:
    def test_choice_updates_the_model_and_etabs(self, model, delegate, parent, qtbot):
        etabs = model.kwargs["etabs"]
        col = list(model.df.columns).index("DesignSect")
        index = _index(model, 0, col)
        editor = delegate.createEditor(parent, QStyleOptionViewItem(), index)
        editor.setCurrentText("COL60X60")

        delegate.setModelData(editor, model, index)

        assert model.df.iat[0, col] == "COL60X60"
        # The ETABS call is deferred one event-loop tick.
        qtbot.wait(50)
        assert etabs.unlocked == 1
        assert etabs.SapModel.FrameObj.calls == [("31", "COL60X60")]

    def test_missing_etabs_still_updates_the_table(self, model, delegate, parent):
        model.kwargs["etabs"] = None
        col = list(model.df.columns).index("DesignSect")
        index = _index(model, 0, col)
        editor = delegate.createEditor(parent, QStyleOptionViewItem(), index)
        editor.setCurrentText("COL60X60")

        delegate.setModelData(editor, model, index)
        assert model.df.iat[0, col] == "COL60X60"
