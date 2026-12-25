"""
Main application window — table-centric design.

The central area is a QTabWidget where each command's result opens
as a new tab (like FreeCAD's MDI area with ResultWidget sub-windows).

The 3D viewer is NOT the central widget — it's available only for
specific commands (wall loads, axes, etc.) and opens in a dock/dialog.

Menus:
  File    — Connect to Software, Quit
  Control — Torsion, Drift, Joint Shear, Design Columns, Dynamic Scale
  Tools   — Report (future)
  Help    — Help Panel, About
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QMainWindow, QTabWidget, QToolBar, QMessageBox,
    QApplication, QLabel, QDockWidget, QInputDialog,
)
from civiltools.gui.toggle_button import Switch

_DARK_STYLESHEET = """
QMainWindow, QDialog, QWidget {
    background: #202124;
    color: #e8eaed;
}
QMenuBar {
    background: #2b2d31;
    color: #e8eaed;
}
QMenuBar::item:selected {
    background: #3c4043;
}
QMenu {
    background: #2b2d31;
    color: #e8eaed;
    border: 1px solid #3c4043;
}
QMenu::item:selected {
    background: #1e88e5;
}
QToolBar {
    background: #2b2d31;
    border-bottom: 1px solid #3c4043;
}
QStatusBar {
    background: #2b2d31;
    color: #e8eaed;
}
QTabWidget::pane {
    border: 1px solid #3c4043;
    background: #202124;
}
QTabBar::tab {
    background: #2b2d31;
    color: #e8eaed;
    padding: 6px 12px;
    border: 1px solid #3c4043;
}
QTabBar::tab:selected {
    background: #1e88e5;
    color: white;
}
QGroupBox, QTreeWidget, QTableWidget, QTextEdit, QScrollArea, QListWidget {
    background: #2b2d31;
    color: #e8eaed;
}
QHeaderView::section {
    background: #3c4043;
    color: white;
}
QPushButton {
    background: #3c4043;
    color: white;
    padding: 6px 10px;
    border-radius: 4px;
    border: none;
}
QPushButton:hover {
    background: #4e5358;
}
QPushButton:disabled {
    background: #2b2d31;
    color: #666;
}
QComboBox {
    background: #3c4043;
    color: #e8eaed;
    border: 1px solid #555;
    border-radius: 3px;
    padding: 3px 6px;
}
QComboBox QAbstractItemView {
    background: #2b2d31;
    color: #e8eaed;
    selection-background-color: #1e88e5;
}
QLineEdit, QSpinBox, QDoubleSpinBox {
    background: #3c4043;
    color: #e8eaed;
    border: 1px solid #555;
    border-radius: 3px;
    padding: 3px;
}
QCheckBox, QRadioButton {
    color: #e8eaed;
    padding: 3px;
}
QProgressBar {
    border: 1px solid #555;
    border-radius: 4px;
    text-align: center;
    color: white;
}
QProgressBar::chunk {
    background: #1e88e5;
}
QDockWidget {
    color: #e8eaed;
}
QDockWidget::title {
    background: #2b2d31;
}
QSplitter::handle {
    background: #3c4043;
}
"""

from civiltools import __version__, __app_name__
from civiltools.config import Settings
from civiltools.etabs.connection import EtabsConnection
from civiltools.commands import REGISTRY
from civiltools.commands.base import BaseCommand, CommandResult
from civiltools.gui import table_models
from civiltools.gui import delegates
from civiltools.gui import frame_selection
from civiltools.gui.result_widget import ResultWidget
from civiltools.gui.result_persistence import persist_result_table
from civiltools.gui.connect_dialog import ConnectDialog
from civiltools.gui.param_dialog import ParamDialog
from civiltools.gui.icons import (
    APP_ICON,
    CONNECT_ICON,
    HELP_ICON,
    QUIT_ICON,
    REPORT_ICON,
    command_icon,
    icon,
)
from civiltools.gui.busy_dialog import BusyDialog
from civiltools.gui.log_widget import LogWidget, app_log


# Map command's table_model string → actual model class
_MODEL_MAP: dict[str, type] = {
    "PandasModel": table_models.PandasModel,
    "TorsionModel": table_models.TorsionModel,
    "IrregularityOfMassModel": table_models.IrregularityOfMassModel,
    "StoryStiffnessModel": table_models.StoryStiffnessModel,
    "DriftModel": table_models.DriftModel,
    "BaseShearModel": table_models.BaseShearModel,
    "JointShearBCCModel": table_models.JointShearBCCModel,
    "ColumnsPMMModel": table_models.ColumnsPMMModel,
    "ColumnsControlModel": table_models.ColumnsControlModel,
    "RebarModel": table_models.RebarModel,
    "RebarSummaryModel": table_models.RebarSummaryModel,
}

_DELEGATE_MAP: dict[str, type] = {
    "ColumnsControlModel": delegates.ColumnsControlDelegate,
    "ColumnsPMMModel": delegates.ColumnsPMMDelegate,
}

_LEGEND_MAP: dict[str, list[tuple[str, str]]] = {
    "ColumnsControlModel": table_models.COLUMNS_CONTROL_LEGEND,
    "ColumnsPMMModel": table_models.PMM_GRADIENT_LEGEND,
}


class MainWindow(QMainWindow):
    """civilTools main window — table-centric, like FreeCAD MDI area."""

    def __init__(self, license_info=None, settings: Settings | None = None, manager=None):
        super().__init__()
        self._settings = settings or Settings()
        self._license_info = license_info
        self._license_manager = manager
        self._company_keeper = None
        self._update_controller = None
        self._update_dialog = None
        self._conn = EtabsConnection()
        self._act_preview: QAction | None = None
        self._toolbar = None
        self._command_running = False

        self._refresh_title()
        if (
            license_info
            and getattr(license_info, "kind", "") == "company"
            and manager is not None
        ):
            QTimer.singleShot(500, self._ensure_company_keeper)
        from civiltools.updater.service import updates_base_url

        if updates_base_url():
            QTimer.singleShot(3000, self._check_updates_on_startup)
        self.setWindowIcon(icon(APP_ICON))
        self.resize(1200, 800)

        # ── Central widget: Tab area for results ────────────────────
        self._tabs = QTabWidget()
        self._tabs.setTabsClosable(True)
        self._tabs.setMovable(True)
        self._tabs.tabCloseRequested.connect(self._close_tab)
        self.setCentralWidget(self._tabs)

        # Welcome tab
        welcome = QLabel(
            f"<h2>Welcome to {__app_name__} {__version__}</h2>"
            "<p>Connect to ETABS first, then use <b>Control</b> menu "
            "to run checks.</p>"
            "<p><b>Steps:</b></p>"
            "<ol>"
            "<li>File → Connect to Software</li>"
            "<li>Control → Torsion / Drift / Joint Shear / …</li>"
            "<li>Results appear as tabs here</li>"
            "</ol>"
        )
        welcome.setAlignment(Qt.AlignmentFlag.AlignCenter)
        welcome.setWordWrap(True)
        welcome.setStyleSheet("padding: 40px; font-size: 14px;")
        self._tabs.addTab(welcome, "Welcome")

        # ── Right dock column: ETABS preview above the Log dock ─────
        from civiltools.gui.etabs_preview_panel import EtabsPreviewPanel

        self._preview_panel = EtabsPreviewPanel(self)
        self._preview_dock = QDockWidget("ETABS Preview", self)
        self._preview_dock.setObjectName("EtabsPreviewDock")
        self._preview_dock.setWidget(self._preview_panel)
        self._preview_dock.setAllowedAreas(
            Qt.DockWidgetArea.RightDockWidgetArea
            | Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.BottomDockWidgetArea
        )
        self.addDockWidget(
            Qt.DockWidgetArea.RightDockWidgetArea, self._preview_dock
        )

        self._log_widget = LogWidget(settings=self._settings, parent=self)
        log_dock = QDockWidget("Log", self)
        log_dock.setObjectName("LogDock")
        log_dock.setWidget(self._log_widget)
        log_dock.setAllowedAreas(
            Qt.DockWidgetArea.BottomDockWidgetArea
            | Qt.DockWidgetArea.TopDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
            | Qt.DockWidgetArea.LeftDockWidgetArea
        )
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, log_dock)
        self.splitDockWidget(
            self._preview_dock, log_dock, Qt.Orientation.Vertical
        )
        self.resizeDocks(
            [self._preview_dock, log_dock], [420, 280], Qt.Orientation.Vertical
        )
        self.resizeDocks(
            [self._preview_dock], [360], Qt.Orientation.Horizontal
        )
        self._preview_dock.visibilityChanged.connect(self._sync_preview_menu)
        app_log.attach(self._log_widget)
        app_log.info(f"{__app_name__} {__version__} started")

        # ── Help panel (right dock) — optional ──────────────────────
        try:
            from civiltools.help.help_engine import HelpEngine
            from civiltools.help.help_panel import HelpPanel

            self._help_engine = HelpEngine()
            self.help_panel = HelpPanel(
                self,
                engine=self._help_engine,
                lang=self._settings.get("language", "en"),
            )
            self.addDockWidget(
                Qt.DockWidgetArea.RightDockWidgetArea, self.help_panel
            )
            self.help_panel.hide()
        except Exception:
            self.help_panel = None

        # ── Menus & toolbar ─────────────────────────────────────────
        self._create_menus()
        self._create_toolbar()

        # Status bar with connection indicator
        self._conn_label = QLabel("  Not connected  ")
        self._conn_label.setStyleSheet(
            "color: #888; font-weight: bold; padding: 2px 8px;"
        )
        self.statusBar().addPermanentWidget(self._conn_label)
        self.statusBar().showMessage("Ready — connect to ETABS to begin")

        # ── Dark/Light theme toggle in status bar ───────────────────
        _theme_label = QLabel("  ☀  ")
        _theme_label.setToolTip("Light / Dark theme")
        self._theme_switch = Switch(track_radius=9, thumb_radius=7)
        self._theme_switch.setChecked(self._settings.get("dark_theme", False))
        self._theme_switch.setToolTip("Toggle dark / light theme")
        self._theme_switch.toggled.connect(self._apply_theme)
        _dark_label = QLabel("  🌙  ")
        self.statusBar().addPermanentWidget(_theme_label)
        self.statusBar().addPermanentWidget(self._theme_switch)
        self.statusBar().addPermanentWidget(_dark_label)
        # Apply saved theme on start
        self._apply_theme(self._settings.get("dark_theme", False))

        # Add Tools → Settings: Webhook URL entry
        # (handled via existing settings dialog or inline in Help > About)

        # ── 10-second polling timer ────────────────────────────────
        # FreeCAD had no background COM poll. Pause it for tabs that call
        # ETABS on every click (Columns Control) to avoid UI freezes.
        self._poll_busy: bool = False
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(10_000)
        self._poll_timer.timeout.connect(self._poll_etabs_status)
        self._poll_timer.start()
        self._tabs.currentChanged.connect(self._sync_poll_with_current_tab)
        self._restore_window_state()

    # ── Tab management ──────────────────────────────────────────────

    def _close_tab(self, index: int):
        widget = self._tabs.widget(index)
        if widget is getattr(self, "_model_viewer_panel", None):
            self._model_viewer_panel = None
        self._tabs.removeTab(index)
        if widget:
            widget.deleteLater()
        self._sync_poll_with_current_tab(self._tabs.currentIndex())

    # ── Imported model viewer tab ───────────────────────────────────

    def _current_viewer_model(self):
        """Model currently shown in the imported-model tab, if any."""
        panel = getattr(self, "_model_viewer_panel", None)
        if panel is None:
            return None
        try:
            return panel.model
        except RuntimeError:
            self._model_viewer_panel = None
            return None

    def _open_model_viewer_tab(self, model) -> int:
        """Show *model* in the main-window 3D viewer tab and activate it."""
        from civiltools.gui.model_viewer_panel import ModelViewerPanel

        panel = getattr(self, "_model_viewer_panel", None)
        idx = -1
        if panel is not None:
            try:
                idx = self._tabs.indexOf(panel)
            except RuntimeError:
                panel = None
        if panel is None or idx < 0:
            panel = ModelViewerPanel(self._tabs)
            self._model_viewer_panel = panel
            idx = self._tabs.addTab(
                panel, command_icon("import_model"), "ETABS Model"
            )
        set_etabs = getattr(panel, "set_etabs", None)
        if callable(set_etabs):
            conn = getattr(self, "_conn", None)
            set_etabs(getattr(conn, "etabs", None))
        panel.show_model(model)
        self._tabs.setCurrentIndex(idx)
        self._sync_poll_with_current_tab(idx)
        return idx

    def _add_result_tab(
        self, result: CommandResult, cmd_class: type[BaseCommand]
    ):
        """Create a ResultWidget tab from a CommandResult."""
        if result.error:
            QMessageBox.warning(self, result.title or "Error", result.error)
            return

        # Get the appropriate model class
        model_name = getattr(cmd_class, "table_model", "PandasModel")
        model_class = _MODEL_MAP.get(model_name, table_models.PandasModel)
        delegate_class = _DELEGATE_MAP.get(model_name)
        legend_items = _LEGEND_MAP.get(model_name)
        cell_selected = None
        pause_poll = False
        if model_name == "ColumnsControlModel":
            # FreeCAD ControlColumnResultWidget.row_clicked → etabs.view.show_frame
            cell_selected = self._columns_control_selection_handler(result.kwargs)
            pause_poll = True
        elif model_name == "ColumnsPMMModel":
            # FreeCAD show_results(function=show_frame_with_lable_and_story)
            cell_selected = self._columns_pmm_selection_handler(result)
            pause_poll = True

        # Build DataFrame
        if result.dataframe is not None:
            df = result.dataframe
        elif result.headers and result.rows:
            df = pd.DataFrame(result.rows, columns=result.headers)
        else:
            QMessageBox.information(
                self, result.title, "No data to display."
            )
            return

        widget = ResultWidget(
            df=df,
            model_class=model_class,
            delegate_class=delegate_class,
            legend_items=legend_items,
            sortable=model_name != "ColumnsControlModel",
            cell_selected=cell_selected,
            title=result.title,
            summary=result.summary,
            ok=result.ok,
            parent=self._tabs,
            kwargs=result.kwargs if result.kwargs else None,
        )
        widget._pause_etabs_poll = pause_poll  # type: ignore[attr-defined]

        # Set tab icon from command
        tab_icon = command_icon(getattr(cmd_class, 'command_id', ''))
        idx = self._tabs.addTab(widget, tab_icon, result.title)
        self._tabs.setCurrentIndex(idx)
        self._sync_poll_with_current_tab(idx)
        self._persist_result_table(widget, result, cmd_class)

    def _persist_result_table(
        self,
        widget: ResultWidget,
        result: CommandResult,
        cmd_class: type[BaseCommand],
    ) -> None:
        """Persist eligible ETABS result tabs without affecting the UI flow."""
        if (
            not getattr(cmd_class, "requires_etabs", True)
            or not self._conn.is_connected
            or not self._conn.model_path
            or not getattr(cmd_class, "command_id", "")
        ):
            return
        try:
            persist_result_table(
                widget._model,
                self._conn.model_path,
                cmd_class.command_id,
                result.title or cmd_class.label,
                result.params,
            )
        except Exception as exc:
            app_log.warning(f"Could not cache {cmd_class.label} results: {exc}")

    def _sync_poll_with_current_tab(self, index: int) -> None:
        """Stop background COM polling while Columns Control is active."""
        widget = self._tabs.widget(index) if index >= 0 else None
        pause = bool(getattr(widget, "_pause_etabs_poll", False))
        if pause:
            self._poll_timer.stop()
            self._poll_busy = False
        elif self._conn.is_connected and not self._poll_timer.isActive():
            self._poll_timer.start()

    def _columns_control_selection_handler(self, kwargs: dict):
        """Select the clicked column frame in ETABS on every click.

        The original called ``etabs.view.show_frame`` for each click; that
        clears the selection, selects the frame and refreshes the view. A
        "same as last time" guard was added during the port and made every
        click after the first do nothing, so it is gone.
        """
        etabs = kwargs.get("etabs")
        names_df = kwargs.get("columns_type_names_df")
        if etabs is None or names_df is None:
            return None

        def resolve(row: int, col: int):
            return names_df.iat[row, col]

        return frame_selection.make_cell_handler(etabs, resolve)

    def _columns_pmm_selection_handler(self, result):
        """Select the clicked column frame in ETABS from the P-M-M table.

        The original passed ``etabs.view.show_frame_with_lable_and_story`` and
        built its arguments from the Label and Story columns. Same here, so the
        frame is found by label + story rather than by a name column that the
        design summary may not carry.
        """
        etabs = result.kwargs.get("etabs") if result.kwargs else None
        df = result.dataframe
        if etabs is None or df is None:
            return None
        columns = list(df.columns)
        if "Label" not in columns or "Story" not in columns:
            return None
        i_label = columns.index("Label")
        i_story = columns.index("Story")

        def handler(row: int, col: int) -> None:
            try:
                label = df.iat[row, i_label]
                story = df.iat[row, i_story]
            except Exception:
                return
            frame_selection.select_frame_by_label_and_story(etabs, label, story)

        return handler

    # ── ETABS connection ────────────────────────────────────────────

    def _show_connect(self):
        dlg = ConnectDialog(self._conn, self)
        dlg.exec()
        self._update_conn_status()

    def _update_conn_status(self):
        if self._conn.is_connected:
            model = (
                Path(self._conn.model_path).name
                if self._conn.model_path
                else ""
            )
            ver = self._conn.version
            ver_str = f" v{ver}" if ver else ""
            self._conn_label.setText(
                f"  {self._conn.software}{ver_str}: {model}  "
            )
            self._conn_label.setStyleSheet(
                "color: #006400; font-weight: bold; padding: 2px 8px;"
            )
            self.statusBar().showMessage(
                f"Connected to {self._conn.software}{ver_str} — {model}"
            )
            app_log.info(f"Connected to {self._conn.software}{ver_str}: {model}")
            self._update_preview_panel(model)
        else:
            self._conn_label.setText("  Not connected  ")
            self._conn_label.setStyleSheet(
                "color: #888; font-weight: bold; padding: 2px 8px;"
            )
            self._update_preview_panel("")

    # ── Docked ETABS preview ────────────────────────────────────────

    def _update_preview_panel(self, model: str) -> None:
        """Point the docked preview at the current connection state."""
        if self._conn.is_connected:
            self._preview_panel.set_context(self._conn.software, model)
        self._preview_panel.sync_target()

    def _toggle_preview_dock(self, checked: bool):
        dock = getattr(self, "_preview_dock", None)
        set_visible = getattr(dock, "setVisible", None)
        if callable(set_visible):
            set_visible(bool(checked))

    def _sync_preview_menu(self, visible: bool):
        if self._act_preview is None:
            return
        blocked = self._act_preview.blockSignals(True)
        self._act_preview.setChecked(bool(visible))
        self._act_preview.blockSignals(blocked)

    # ── Polling ───────────────────────────────────────────────

    def schedule_initial_connect(self, delay_ms: int = 0) -> None:
        """Detect a running ETABS right after startup.

        Without this, the first silent auto-connect only happened on the
        first 10-second poll tick, so an already-open ETABS stayed
        undetected (and the preview empty) for up to 10 seconds.
        """
        QTimer.singleShot(delay_ms, self._poll_etabs_status)

    def _poll_etabs_status(self):
        """Called every 10 s by QTimer. Probes ETABS COM without blocking UI."""
        if self._poll_busy:
            return
        self._poll_busy = True
        try:
            if not self._conn.is_connected:
                # Not connected — try a silent auto-connect
                ok = self._conn.connect("ETABS")
                if ok:
                    self._update_conn_status()
                return
            # Already connected — refresh model path and detect if ETABS closed
            prev_path = self._conn.model_path
            still_alive = self._conn.refresh()
            if not still_alive:
                self._update_conn_status()
                self.statusBar().showMessage(
                    "ETABS connection lost — File → Connect to Software to reconnect"
                )
                app_log.warning("ETABS connection lost")
                return
            # Update status bar only when something changed
            if self._conn.model_path != prev_path:
                self._update_conn_status()
        finally:
            self._poll_busy = False

    # ── Command execution ───────────────────────────────────────────

    def _run_command(self, command_id: str):
        """Execute a registered command and display results."""
        if self._command_running:
            return
        cmd_class = REGISTRY.get(command_id)
        if not cmd_class:
            QMessageBox.critical(
                self, "Error", f"Unknown command: {command_id}"
            )
            return

        if getattr(cmd_class, 'requires_etabs', True) and not self._conn.is_connected:
            # Try a silent auto-connect before asking the user to connect manually
            if self._conn.connect("ETABS"):
                self._update_conn_status()

        if getattr(cmd_class, 'requires_etabs', True) and not self._conn.is_connected:
            QMessageBox.warning(
                self,
                "Not Connected",
                "Could not connect to ETABS automatically.\n\n"
                "Please open ETABS with a model loaded, then use\n"
                "File → Connect to Software.",
            )
            return

        # ── Dialog-based command (loads .ui file) ───────────────────
        # A deferred table selection must not fire while this command drives COM.
        frame_selection.flush_pending_selection()
        self._command_running = True
        self._poll_busy = True   # prevent COM re-entrancy from the 10s timer
        try:
            if cmd_class.dialog_class:
                with app_log.capture_output(cmd_class.label):
                    result = self._run_dialog_command(cmd_class)
                if result is None:
                    return  # user cancelled
            else:
                # ── Param-based fallback ────────────────────────────────
                cmd_params = cmd_class.parameters()
                user_params: dict[str, Any] = {}
                if cmd_params:
                    dlg = ParamDialog(cmd_class.label, cmd_params, self)
                    if dlg.exec() != dlg.DialogCode.Accepted:
                        return
                    user_params = dlg.get_values()

                self.statusBar().showMessage(f"Running {cmd_class.label}…")
                QApplication.processEvents()
                app_log.info(f"Running: {cmd_class.label}")

                try:
                    with BusyDialog(
                        cmd_class.label,
                        parent=self,
                        disable_widgets=[self._tabs, self.menuBar(), self._toolbar],
                    ) as dlg:
                        with app_log.capture_output(cmd_class.label):
                            result = dlg.run(lambda: cmd_class.execute(self._conn.etabs, user_params))
                except Exception as exc:
                    app_log.error(f"{cmd_class.label} failed: {exc}")
                    QMessageBox.critical(
                        self,
                        "Command Error",
                        f"{cmd_class.label} failed:\n\n{exc}",
                    )
                    self.statusBar().showMessage("Command failed")
                    return
                result.params = user_params
        finally:
            self._poll_busy = False
            self._command_running = False

        # Display result
        self._add_result_tab(result, cmd_class)
        pending_viewer = getattr(self, "_pending_viewer_tab", None)
        if pending_viewer is not None:
            if 0 <= pending_viewer < self._tabs.count():
                self._tabs.setCurrentIndex(pending_viewer)
                self._sync_poll_with_current_tab(pending_viewer)
            self._pending_viewer_tab = None
        self.statusBar().showMessage(
            f"{cmd_class.label} — {'OK' if result.ok else 'Issues found'}"
        )
        if result.ok:
            app_log.info(f"{cmd_class.label} — completed OK")
        else:
            app_log.warning(
                f"{cmd_class.label} — completed with issues: "
                + (result.summary or result.error or "see results tab")
            )

    def _run_dialog_command(self, cmd_class) -> CommandResult | None:
        """Instantiate and show a .ui-based dialog, return its result."""
        import importlib

        module_path, class_name = cmd_class.dialog_class.rsplit(".", 1)
        mod = importlib.import_module(module_path)
        dlg_cls = getattr(mod, class_name)

        dlg = dlg_cls(self._conn.etabs, parent=self)
        if hasattr(dlg, "set_existing_model"):
            dlg.set_existing_model(self._current_viewer_model())
        set_panel = getattr(dlg, "set_model_viewer_panel", None)
        if callable(set_panel):
            set_panel(getattr(self, "_model_viewer_panel", None))
        if dlg.exec() == dlg.DialogCode.Accepted:
            self.showNormal()
            self.raise_()
            self.activateWindow()

            # Dialogs that import a model hand it to the main-window viewer.
            viewer_model = getattr(dlg, "viewer_model", None)
            if viewer_model is not None:
                self._pending_viewer_tab = self._open_model_viewer_tab(viewer_model)

            # Some dialogs produce a secondary result (e.g. drift "Show Separate")
            result_y = getattr(dlg, "result_y", None)
            if result_y is not None:
                result_y.params = getattr(dlg, "report_params", {})
                self._add_result_tab(result_y, cmd_class)

            result = dlg.result
            if result is not None:
                result.params = getattr(dlg, "report_params", {})
            if result is None and self._tabs.count():
                self._tabs.setCurrentIndex(0)

            if getattr(dlg, "bring_etabs_to_front_after_accept", False):
                self._conn.activate_window()

            return result
        return None

    # ── Menu creation ───────────────────────────────────────────────

    def _create_menus(self):
        mb = self.menuBar()

        # ── File ────────────────────────────────────────────────────
        file_menu = mb.addMenu("&File")

        act_connect = file_menu.addAction(icon(CONNECT_ICON), "&Connect to Software\u2026")
        act_connect.setShortcut("Ctrl+Shift+C")
        act_connect.triggered.connect(self._show_connect)

        file_menu.addSeparator()

        act_quit = file_menu.addAction(icon(QUIT_ICON), "&Quit")
        act_quit.setShortcut(QKeySequence.StandardKey.Quit)
        act_quit.triggered.connect(self.close)

        # ── Dynamic menus from REGISTRY ─────────────────────────────
        # Menu order matches civilTools: Edit, Control, Assign, Define, Tools, Shear Wall
        menu_order = [
            "Edit", "Control", "Assign", "Define", "Tools", "Drawing", "Shear Wall", "Wind",
        ]
        menus: dict[str, Any] = {}
        nested: dict[str, Any] = {}

        def menu_for(path: str) -> Any:
            """Menu for *path*; ``"Tools/Listofer"`` creates a submenu."""
            if path in nested:
                return nested[path]
            if "/" in path:
                parent_path, name = path.rsplit("/", 1)
                sub = menu_for(parent_path).addMenu(f"&{name}")
                nested[path] = sub
                return sub
            m = mb.addMenu(f"&{path}")
            nested[path] = m
            menus[path] = m
            return m

        for menu_name in menu_order:
            menu_cmds = [
                (cid, cls) for cid, cls in REGISTRY.items()
                if cls.menu_path == menu_name
                or cls.menu_path.startswith(f"{menu_name}/")
            ]
            if not menu_cmds:
                continue
            for cmd_id, cmd_cls in menu_cmds:
                m = menu_for(cmd_cls.menu_path)
                cmd_icon = command_icon(cmd_id)
                act = m.addAction(cmd_icon, cmd_cls.label)
                if cmd_cls.tooltip:
                    act.setToolTip(cmd_cls.tooltip)
                act.triggered.connect(
                    lambda checked=False, cid=cmd_id: self._run_command(cid)
                )

        # ── Tools — extra entries ───────────────────────────────────
        tools_menu = menus.get("Tools")
        if tools_menu is None:
            tools_menu = mb.addMenu("&Tools")
        tools_menu.addSeparator()
        act_preview = tools_menu.addAction("ETABS Live &Preview")
        act_preview.setCheckable(True)
        preview_dock = getattr(self, "_preview_dock", None)
        is_hidden = getattr(preview_dock, "isHidden", None)
        act_preview.setChecked(not is_hidden() if callable(is_hidden) else True)
        act_preview.setToolTip(
            "Show the docked live view of the connected ETABS model window"
        )
        act_preview.toggled.connect(self._toggle_preview_dock)
        self._act_preview = act_preview

        tools_menu.addSeparator()
        act_report = tools_menu.addAction(icon(REPORT_ICON), "Generate &Report\u2026")
        act_report.setShortcut("Ctrl+R")
        act_report.triggered.connect(self._generate_report)

        tools_menu.addSeparator()
        act_webhook = tools_menu.addAction("\U0001f517  Configure &Webhook URL\u2026")
        act_webhook.setToolTip(
            "Set a Telegram or Discord webhook URL for sending logs.\n"
            "Leave blank to use the default e-mail method."
        )
        act_webhook.triggered.connect(self._configure_webhook)

        # ── Help ────────────────────────────────────────────────────
        help_menu = mb.addMenu("&Help")
        act_settings = help_menu.addAction("&Settings...")
        act_settings.setShortcut("Ctrl+,")
        act_settings.triggered.connect(self._show_app_settings)
        help_menu.addSeparator()
        if self.help_panel:
            act_help = help_menu.addAction(icon(HELP_ICON), "&Help Panel")
            act_help.setShortcut(QKeySequence.StandardKey.HelpContents)
            act_help.triggered.connect(lambda: self._show_help())
        help_menu.addSeparator()
        act_license = help_menu.addAction("&License / Activation…")
        act_license.triggered.connect(self._show_license_dialog)
        act_updates = help_menu.addAction("Check for &Updates…")
        act_updates.triggered.connect(self._check_updates_interactive)
        help_menu.addSeparator()
        act_about = help_menu.addAction(icon(HELP_ICON), "&About")
        act_about.triggered.connect(self._show_about)

    def _create_toolbar(self):
        tb = QToolBar("Commands")
        tb.setObjectName("CommandsToolbar")
        tb.setMovable(False)
        self.addToolBar(tb)
        self._toolbar = tb

        tb.setIconSize(tb.iconSize() * 1.2)  # slightly larger icons

        # Connect button
        act_conn = QAction(icon(CONNECT_ICON), "Connect", self)
        act_conn.setToolTip("Connect to ETABS (Ctrl+Shift+C)")
        act_conn.triggered.connect(self._show_connect)
        tb.addAction(act_conn)
        tb.addSeparator()

        # Key command buttons (subset — full list in menus)
        toolbar_cmds = [
            "settings", "earthquake_factor", "torsion", "drift",
            "joint_shear", "design_columns", "columns_control", "dynamic_scale", "live_load",
            "controls_input",
        ]
        for cmd_id in toolbar_cmds:
            cmd_cls = REGISTRY.get(cmd_id)
            if cmd_cls is None:
                continue
            cmd_icon = command_icon(cmd_id)
            act = QAction(cmd_icon, cmd_cls.label, self)
            act.setToolTip(cmd_cls.tooltip or cmd_cls.label)
            act.triggered.connect(
                lambda checked=False, cid=cmd_id: self._run_command(cid)
            )
            tb.addAction(act)
    # ── Webhook configuration ─────────────────────────────────────

    def _configure_webhook(self):
        """
        Let the user enter a Telegram or Discord webhook URL.
        Stored in Settings under the key ``webhook_url``.
        Examples
        --------
        Telegram : https://api.telegram.org/bot<TOKEN>/sendDocument?chat_id=<ID>
        Discord  : https://discord.com/api/webhooks/<id>/<token>
        """
        current = self._settings.get("webhook_url", "")
        text, ok = QInputDialog.getText(
            self,
            "Configure Webhook URL",
            "Enter Telegram or Discord webhook URL\n"
            "(leave blank to use the default e-mail action):",
            text=current,
        )
        if not ok:
            return
        self._settings.set("webhook_url", text.strip())
        if text.strip():
            app_log.info(f"Webhook URL configured: {text.strip()[:40]}…")
        else:
            app_log.info("Webhook URL cleared — will use e-mail for log sending")
    # ── Report ──────────────────────────────────────────────────────

    def _generate_report(self):
        if not self._conn.is_connected:
            QMessageBox.warning(
                self,
                "Not Connected",
                "Please connect to ETABS first.\n\n"
                "File → Connect to Software",
            )
            return

        from civiltools.gui.dialogs.report_dialog import ReportDialog

        dlg = ReportDialog(self._conn.etabs, settings=self._settings, parent=self)
        dlg.exec()

    # ── Help ────────────────────────────────────────────────────────

    def _show_help(self, context: str = ""):
        if self.help_panel:
            if context:
                self.help_panel.show_context(context)
            else:
                self.help_panel.show()
                self.help_panel.raise_()

    def _show_app_settings(self):
        from civiltools.gui.dialogs.app_settings_dialog import AppSettingsDialog

        dialog = AppSettingsDialog(self._settings, self)
        if dialog.exec():
            self._theme_switch.setChecked(self._settings.get("dark_theme", False))
            self._apply_theme(self._settings.get("dark_theme", False))

    def _refresh_title(self) -> None:
        """Show the license state in the window title."""
        title = f"{__app_name__} {__version__}"
        info = self._license_info
        if info:
            if info.is_licensed and info.is_trial:
                title += f" — Trial ({info.days_remaining}d remaining)"
            elif info.is_licensed:
                if info.kind == "company":
                    title += f" — Company ({info.seats} seats)"
                else:
                    title += " — Licensed"
        self.setWindowTitle(title)

    def _show_license_dialog(self) -> None:
        from civiltools.licensing.dialogs import ActivationDialog
        from civiltools.licensing.license_manager import LicenseManager

        manager = self._license_manager or LicenseManager()
        dialog = ActivationDialog(manager, parent=self)
        dialog.exec()
        self._license_manager = manager
        self._license_info = manager.get_info()
        self._refresh_title()
        if self._license_info.kind == "company":
            self._ensure_company_keeper()

    def _ensure_company_keeper(self) -> None:
        """Keep the concurrent seat alive while the app runs."""
        if (
            self._company_keeper is not None
            or self._license_manager is None
            or not self._license_info
            or self._license_info.kind != "company"
        ):
            return
        from civiltools.licensing.company_session import CompanySessionKeeper

        keeper = CompanySessionKeeper(self._license_manager, parent=self)
        self._company_keeper = keeper
        keeper.start()

    # ── Updates ─────────────────────────────────────────────────────
    def _ensure_update_controller(self):
        if self._update_controller is None:
            from civiltools.gui.dialogs.update_dialog import UpdateController

            self._update_controller = UpdateController(
                self._license_manager, parent=self
            )
        return self._update_controller

    def _check_updates_on_startup(self) -> None:
        from civiltools.updater.service import updates_base_url

        if not updates_base_url():
            return
        controller = self._ensure_update_controller()
        controller.check_finished.connect(self._on_startup_updates_checked)
        controller.check(use_cache=True)

    def _on_startup_updates_checked(self, result) -> None:
        from civiltools.updater.service import should_notify

        controller = self.sender()
        if controller is not None:
            try:
                controller.check_finished.disconnect(self._on_startup_updates_checked)
            except (RuntimeError, TypeError):
                pass
        if not should_notify(result):
            return
        self._show_update_dialog(result=result, check_now=False)

    def _check_updates_interactive(self) -> None:
        self._show_update_dialog(check_now=True)

    def _show_update_dialog(self, *, result=None, check_now: bool) -> None:
        from civiltools.gui.dialogs.update_dialog import (
            UpdateController,
            UpdateDialog,
        )

        controller = UpdateController(self._license_manager, parent=self)
        dialog = UpdateDialog(controller, parent=self, result=result)
        dialog.finished.connect(lambda _code: self._clear_update_dialog(dialog))
        self._update_dialog = dialog
        dialog.show()
        if check_now:
            dialog.start_check()

    def _clear_update_dialog(self, dialog) -> None:
        if self._update_dialog is dialog:
            self._update_dialog = None

    def _show_about(self):
        n_cmds = len(REGISTRY)
        QMessageBox.information(
            self,
            "About",
            f"<h3>{__app_name__} {__version__}</h3>"
            "<p>Standalone structural engineering application.</p>"
            f"<p><b>{n_cmds} commands</b> across 8 menus:</p>"
            "<ul>"
            "<li><b>Edit:</b> Project Settings, Frame Sections</li>"
            "<li><b>Control:</b> Torsion, Drift, Joint Shear, Columns, "
            "Deflection, Weakness, Stiffness, Story Forces, Diaphragm</li>"
            "<li><b>Assign:</b> Earthquake Factor, Beam J, Modifiers, Ev, Wall Load</li>"
            "<li><b>Define:</b> Load Combinations, Spectrum, Section Cuts, Explode Seismic</li>"
            "<li><b>Tools:</b> Match Property, Offset, Report</li>"
            "<li><b>Drawing:</b> Export Plans to DXF, Export Rebar Plans to DXF, "
            "Export Steel Frame Plan to DXF, Slab Rebar Plan, DWG to PDF</li>"
            "<li><b>Shear Wall:</b> 25% Stiffness File</li>"
            "</ul>"
            "<p><b>Stack:</b> Python 3.12+ · PySide6 (Qt 6) · etabs_api</p>"
            "<p>Standalone replacement for the FreeCAD-based civilTools "
            "workbench.</p>",
        )

    # ── Theme ───────────────────────────────────────────────────────

    def _apply_theme(self, dark: bool) -> None:
        app = QApplication.instance()
        if dark:
            app.setStyleSheet(_DARK_STYLESHEET)
        else:
            app.setStyleSheet("")
        self._settings.set("dark_theme", dark)

    def _restore_window_state(self) -> None:
        """Restore size, position, dock layout and maximized state."""
        from civiltools.gui.window_state import WINDOW_STATE_KEY, apply_window_state

        try:
            saved = self._settings.get(WINDOW_STATE_KEY)
            if saved:
                apply_window_state(self, saved)
        except Exception:
            pass

    def _save_window_state(self) -> None:
        """Persist the current window and widget layout before closing."""
        from civiltools.gui.window_state import WINDOW_STATE_KEY, capture_window_state

        try:
            self._settings.set(WINDOW_STATE_KEY, capture_window_state(self))
        except Exception:
            pass

    def closeEvent(self, event):  # noqa: N802
        self._save_window_state()
        self._poll_timer.stop()
        if self._company_keeper is not None:
            self._company_keeper.stop()
        super().closeEvent(event)
