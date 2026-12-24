"""Headless tests for Import ETABS Model dialog, viewer panel and MainWindow wiring."""

from __future__ import annotations

from types import MethodType, SimpleNamespace

import pytest
from PySide6.QtWidgets import QMainWindow, QTabWidget, QWidget

from civiltools.commands.base import CommandResult
from civiltools.core.etabs_model_import import ImportOptions


class _FakeVisualization:
    def __init__(self, extracted):
        self.extracted = extracted
        self.calls = []

    def extract_model(self, selected_only=False):
        self.calls.append(selected_only)
        return self.extracted


class _FakeEtabs:
    def __init__(self, extracted):
        self.visualization = _FakeVisualization(extracted)
        self.units = ("N", "mm")
        self.unit_calls = []

    def get_current_unit(self):
        return self.units

    def set_current_unit(self, force, length):
        self.unit_calls.append((force, length))
        self.units = (force, length)


def _extracted():
    return {
        "model_name": "DialogModel",
        "stories": [SimpleNamespace(name="Story1", elevation=3.0, height=3.0)],
        "frames": [
            SimpleNamespace(
                name="F1", obj_type="beam", story="Story1",
                start=(0, 0, 3), end=(6, 0, 3), width=0.3, height=0.5,
                rotation=0.0, local2=(0, 0, 1), local3=(0, -1, 0),
                label="1", section="B1", section_type=8, section_shape="R",
                section_category="REC", tw=0.0, tf=0.0,
                cardinal_point=5, insertion_offset=(0, 0),
            ),
            SimpleNamespace(
                name="F2", obj_type="column", story="Story1",
                start=(0, 0, 0), end=(0, 0, 3), width=0.4, height=0.4,
                rotation=0.0, local2=(1, 0, 0), local3=(0, 1, 0),
                label="1", section="C1", section_type=9, section_shape="C",
                section_category="CIRCLE", tw=None, tf=None,
                cardinal_point=5, insertion_offset=(0, 0),
            ),
        ],
        "areas": [
            SimpleNamespace(
                name="A1", obj_type="floor", story="Story1",
                vertices=[(0, 0, 3), (6, 0, 3), (6, 4, 3), (0, 4, 3)],
                label="1", design_type=2,
            ),
        ],
    }


# ═══════════════════════════════════════════════════════════════════════════
# Options dialog (no viewer inside the dialog)
# ═══════════════════════════════════════════════════════════════════════════

def test_options_map_checkbox_state(qapp):
    from civiltools.gui.dialogs.import_model_dialog import ImportModelDialog

    dlg = ImportModelDialog(_FakeEtabs(_extracted()))
    assert dlg.options() == ImportOptions()

    dlg.cb_braces.setChecked(False)
    dlg.cb_walls.setChecked(False)
    dlg.cb_new_model.setChecked(False)
    opts = dlg.options()
    assert opts.import_braces is False
    assert opts.import_walls is False
    assert opts.new_model is False
    assert opts.import_beams is True


def test_dialog_has_no_embedded_3d_viewer(qapp):
    from civiltools.gui.dialogs.import_model_dialog import ImportModelDialog

    dlg = ImportModelDialog(_FakeEtabs(_extracted()))
    assert not hasattr(dlg, "_viewer")
    assert not hasattr(dlg, "btn_export_ifc")


def test_import_sets_metres_restores_units_and_hands_model_to_main_window(qapp):
    from civiltools.gui.dialogs.import_model_dialog import ImportModelDialog

    fake = _FakeEtabs(_extracted())
    dlg = ImportModelDialog(fake)
    dlg.cb_selections.setChecked(True)

    model = dlg.import_from_etabs()

    assert fake.visualization.calls == [True]
    assert fake.unit_calls == [("kgf", "m"), ("N", "mm")]
    assert fake.units == ("N", "mm")
    assert model.project_name == "DialogModel"
    assert [e.element_type for e in model.elements] == ["beam", "column", "floor"]
    assert dlg.viewer_model is model
    assert isinstance(dlg.result, CommandResult)
    assert dict(dlg.result.rows) == {"beam": 1, "column": 1, "floor": 1}
    assert "3 elements imported" in dlg.result.summary


def test_second_import_without_new_model_uses_existing_model(qapp):
    from civiltools.gui.dialogs.import_model_dialog import ImportModelDialog

    first_dlg = ImportModelDialog(_FakeEtabs(_extracted()))
    first_dlg.cb_beams.setChecked(False)
    first_dlg.cb_columns.setChecked(False)
    first = first_dlg.import_from_etabs()
    assert [e.element_type for e in first.elements] == ["floor"]

    second_dlg = ImportModelDialog(_FakeEtabs(_extracted()))
    second_dlg.set_existing_model(first)
    second_dlg.cb_new_model.setChecked(False)
    second_dlg.cb_columns.setChecked(False)
    second_dlg.cb_floors.setChecked(False)
    merged = second_dlg.import_from_etabs()
    assert merged is first
    assert sorted(e.element_type for e in merged.elements) == ["beam", "floor"]


def test_import_button_accepts_dialog(qapp):
    from civiltools.gui.dialogs.import_model_dialog import ImportModelDialog

    dlg = ImportModelDialog(_FakeEtabs(_extracted()))
    accepted = []
    dlg.accepted.connect(lambda: accepted.append(True))
    dlg._on_import()
    assert accepted == [True]
    assert dlg.viewer_model is not None


# ═══════════════════════════════════════════════════════════════════════════
# Main-window viewer panel
# ═══════════════════════════════════════════════════════════════════════════

class _FakeOccViewer(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.is_initialized = False
        self.models = []
        self.actions = []

    def init_viewer(self):
        self.is_initialized = True

    def load_model(self, model):
        self.models.append(model)

    def view_fit(self):
        self.actions.append("fit")

    def view_iso(self):
        self.actions.append("iso")

    def view_top(self):
        self.actions.append("top")

    def view_front(self):
        self.actions.append("front")

    def toggle_wireframe(self):
        self.actions.append("wireframe")
        return True


def test_panel_loads_model_into_occ_viewer(qtbot, monkeypatch):
    import civiltools.viewer.occ_widget as occ_widget
    from civiltools.gui.dialogs.import_model_dialog import ImportModelDialog
    from civiltools.gui.model_viewer_panel import ModelViewerPanel

    monkeypatch.setattr(occ_widget, "OccViewerWidget", _FakeOccViewer)
    dlg = ImportModelDialog(_FakeEtabs(_extracted()))
    model = dlg.import_from_etabs()

    panel = ModelViewerPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.show_model(model)
    qtbot.waitUntil(lambda: panel.viewer is not None and len(panel.viewer.models) == 1)

    assert panel.model is model
    assert panel.viewer.models == [model]
    assert "beam" in panel._status.text()
    assert panel.btn_export_ifc.isEnabled()

    panel.btn_fit.click()
    panel.btn_wireframe.click()
    assert panel.viewer.actions == ["fit", "wireframe"]
    assert panel.btn_wireframe.isChecked()


def test_panel_export_ifc_writes_file(qtbot, tmp_path):
    pytest.importorskip("ifcopenshell")
    from civiltools.gui.dialogs.import_model_dialog import ImportModelDialog
    from civiltools.gui.model_viewer_panel import ModelViewerPanel

    dlg = ImportModelDialog(_FakeEtabs(_extracted()))
    model = dlg.import_from_etabs()

    panel = ModelViewerPanel()
    qtbot.addWidget(panel)
    panel.show_model(model)
    path = panel.export_ifc_to(tmp_path / "out.ifc")

    assert path.exists()
    assert str(path) in panel._status.text()


def test_panel_export_without_model_raises(qtbot):
    from civiltools.gui.model_viewer_panel import ModelViewerPanel

    panel = ModelViewerPanel()
    qtbot.addWidget(panel)
    with pytest.raises(RuntimeError, match="No model"):
        panel.export_ifc_to("x.ifc")


# ═══════════════════════════════════════════════════════════════════════════
# MainWindow integration: dialog closes, viewer tab opens in the main window
# ═══════════════════════════════════════════════════════════════════════════

class _FakePanel(QWidget):
    _is_model_viewer = True

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = None
        self.shown = []

    @property
    def model(self):
        return self._model

    def show_model(self, model):
        self._model = model
        self.shown.append(model)


def test_main_window_opens_and_reuses_viewer_tab(qapp, monkeypatch):
    import civiltools.gui.model_viewer_panel as panel_module
    from civiltools.gui.main_window import MainWindow

    monkeypatch.setattr(panel_module, "ModelViewerPanel", _FakePanel)

    window = QMainWindow()
    window._tabs = QTabWidget()
    window._sync_poll_with_current_tab = lambda index: None
    window._current_viewer_model = MethodType(
        MainWindow._current_viewer_model, window
    )
    window._open_model_viewer_tab = MethodType(
        MainWindow._open_model_viewer_tab, window
    )

    model1 = SimpleNamespace(elements=[])
    idx1 = window._open_model_viewer_tab(model1)
    assert window._tabs.tabText(idx1) == "ETABS Model"
    assert window._tabs.currentIndex() == idx1
    panel = window._tabs.widget(idx1)
    assert isinstance(panel, _FakePanel)
    assert panel.shown == [model1]
    assert window._current_viewer_model() is model1

    model2 = SimpleNamespace(elements=[])
    idx2 = window._open_model_viewer_tab(model2)
    assert idx2 == idx1
    assert window._tabs.count() == 1
    assert panel.shown == [model1, model2]
    assert window._current_viewer_model() is model2


def test_run_dialog_command_hands_viewer_model_to_main_window(qapp, monkeypatch):
    import civiltools.gui.dialogs.import_model_dialog as dialog_module
    import civiltools.gui.model_viewer_panel as panel_module
    from civiltools.gui.main_window import MainWindow

    monkeypatch.setattr(panel_module, "ModelViewerPanel", _FakePanel)

    model = SimpleNamespace(elements=[])
    received_existing = []

    class _FakeDialog:
        def __init__(self, etabs, parent=None):
            self.viewer_model = model
            self.result = CommandResult(title="Import ETABS Model", ok=True)

        def set_existing_model(self, existing):
            received_existing.append(existing)

        def exec(self):
            return self.DialogCode.Accepted

    class _DialogCode:
        Accepted = 1

    _FakeDialog.DialogCode = _DialogCode
    monkeypatch.setattr(dialog_module, "ImportModelDialog", _FakeDialog)

    class _Conn:
        etabs = object()

    window = QMainWindow()
    window._conn = _Conn()
    window._tabs = QTabWidget()
    window._tabs.addTab(QWidget(), "Welcome")
    window._sync_poll_with_current_tab = lambda index: None
    window._current_viewer_model = MethodType(
        MainWindow._current_viewer_model, window
    )
    window._open_model_viewer_tab = MethodType(
        MainWindow._open_model_viewer_tab, window
    )

    class _Cmd:
        dialog_class = "civiltools.gui.dialogs.import_model_dialog.ImportModelDialog"

    result = MainWindow._run_dialog_command(window, _Cmd)

    assert result is not None
    assert received_existing == [None]
    assert window._pending_viewer_tab == 1
    panel = window._tabs.widget(1)
    assert isinstance(panel, _FakePanel)
    assert panel.model is model
