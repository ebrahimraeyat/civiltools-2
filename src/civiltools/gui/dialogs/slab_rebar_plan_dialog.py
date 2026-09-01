"""Slab Rebar Plan Dialog — read ETABS data, preview, and export DXF."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pandas as pd
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from civiltools.commands.base import CommandResult
from civiltools.config import Settings, default_drawing_preferences
from civiltools.gui.busy_dialog import BusyDialog
from civiltools.gui.helpers import set_dialog_icon

log = logging.getLogger(__name__)


class SlabRebarPlanDialog(QDialog):
    """Dialog for slab rebar plan generation with cache, preview, and DXF export."""

    def __init__(self, etabs: Any = None, parent=None, settings: Settings | None = None):
        super().__init__(parent)
        self._etabs = etabs
        self._settings = settings or Settings()
        self._result: CommandResult | None = None

        # State
        self._cache_data: pd.DataFrame | None = None
        self._cache_time: float = 0.0
        self._read_count: int = 0
        self._summary_df: pd.DataFrame | None = None
        self._excel_path: str | None = None
        self.report_params: dict[str, Any] = {}

        self.setWindowTitle("Slab Rebar Plan")
        self.setMinimumSize(900, 700)
        self.resize(1100, 850)
        set_dialog_icon(self, "rebars.svg")

        self._build_ui()
        self._connect_signals()
        self._load_drawing_sets()

    # ── UI Construction ─────────────────────────────────────────────────────

    def _build_ui(self):
        """Build the dialog layout."""
        main_layout = QVBoxLayout(self)

        # ── Tab widget for organizing sections ─────────────────────────────
        tabs = QTabWidget()

        # TAB 1: Read & Filter
        read_filter_w = self._build_read_filter_tab()
        tabs.addTab(read_filter_w, "Read & Filter")

        # TAB 2: Strategy & Settings
        strategy_w = self._build_strategy_tab()
        tabs.addTab(strategy_w, "Strategy & Settings")

        # TAB 3: Preview
        preview_w = self._build_preview_tab()
        tabs.addTab(preview_w, "Preview")

        # TAB 4: Summary Table
        summary_w = self._build_summary_tab()
        self._summary_tab_index = tabs.addTab(summary_w, "Summary Table")
        self._tabs = tabs

        main_layout.addWidget(tabs, 1)

        # ── Bottom buttons ──────────────────────────────────────────────────
        btn_layout = QHBoxLayout()
        self.btn_export = QPushButton("Run && Export")
        self.btn_export.setToolTip(
            "Run the optimizer and write the outputs selected in Strategy & Settings"
        )
        self.btn_export.setEnabled(False)
        btn_layout.addWidget(self.btn_export)
        self.btn_summary_only = QPushButton("Summary Table Only")
        self.btn_summary_only.setToolTip(
            "Run the optimizer and write only the Excel station summary table"
        )
        self.btn_summary_only.setEnabled(False)
        btn_layout.addWidget(self.btn_summary_only)
        btn_layout.addStretch()
        self.btn_close = QPushButton("Close")
        btn_layout.addWidget(self.btn_close)
        main_layout.addLayout(btn_layout)

    def _build_read_filter_tab(self) -> QWidget:
        """Build Read & Filter tab."""
        w = QWidget()
        layout = QVBoxLayout(w)

        # Read section
        read_group = QGroupBox("ETABS Data Source")
        read_lay = QHBoxLayout(read_group)
        self.btn_read = QPushButton("Read from ETABS")
        self.btn_read.setToolTip("Load slab rebar data into cache (once per session)")
        read_lay.addWidget(self.btn_read)
        self.btn_refresh = QPushButton("Refresh")
        self.btn_refresh.setEnabled(False)
        self.btn_refresh.setToolTip("Re-read from ETABS (clear cache and reload)")
        read_lay.addWidget(self.btn_refresh)
        self.lbl_cache_info = QLabel("Cache: not loaded")
        read_lay.addWidget(self.lbl_cache_info)
        read_lay.addStretch()
        layout.addWidget(read_group)

        # Story filter
        story_group = QGroupBox("Story Selection")
        story_lay = QVBoxLayout(story_group)
        self.story_list = QListWidget()
        self.story_list.setMaximumHeight(150)
        story_lay.addWidget(self.story_list)
        layout.addWidget(story_group)

        # Layer & side filter
        filter_group = QGroupBox("Layer & Side Filters")
        filter_lay = QHBoxLayout(filter_group)

        # Layers
        self.chk_layer_a = QCheckBox("Layer A")
        self.chk_layer_a.setChecked(True)
        filter_lay.addWidget(self.chk_layer_a)

        self.chk_layer_b = QCheckBox("Layer B")
        filter_lay.addWidget(self.chk_layer_b)

        self.chk_layer_other = QCheckBox("Layer Other")
        filter_lay.addWidget(self.chk_layer_other)

        filter_lay.addSpacing(20)

        self.chk_separate_layers = QCheckBox("Separate Layers (one plan per layer)")
        self.chk_separate_layers.setToolTip("When ON: generate separate DXF plans per layer")
        filter_lay.addWidget(self.chk_separate_layers)
        filter_lay.addStretch()

        layout.addWidget(filter_group)

        # Top/Bottom
        side_group = QGroupBox("Rebar Location")
        side_lay = QHBoxLayout(side_group)
        self.chk_top = QCheckBox("Top Rebar")
        self.chk_top.setChecked(True)
        side_lay.addWidget(self.chk_top)
        self.chk_bottom = QCheckBox("Bottom Rebar")
        self.chk_bottom.setChecked(True)
        side_lay.addWidget(self.chk_bottom)
        side_lay.addStretch()
        layout.addWidget(side_group)

        layout.addStretch()
        return w

    def _build_strategy_tab(self) -> QWidget:
        """Build Strategy & Settings tab as two side-by-side columns."""
        w = QWidget()
        outer = QVBoxLayout(w)
        columns = QHBoxLayout()
        left = QVBoxLayout()
        right = QVBoxLayout()
        columns.addLayout(left, 1)
        columns.addLayout(right, 1)

        set_group = QGroupBox("Drawing Set")
        set_layout = QHBoxLayout(set_group)
        set_layout.addWidget(QLabel("Slab rebar set:"))
        self.combo_drawing_set = QComboBox()
        self.combo_drawing_set.setToolTip(
            "Apply a named slab-rebar drawing set from the application settings."
        )
        set_layout.addWidget(self.combo_drawing_set, 1)
        self.btn_manage_drawing_sets = QPushButton("Manage Sets")
        self.btn_manage_drawing_sets.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView)
        )
        self.btn_manage_drawing_sets.setToolTip("Open Settings > Drawing > Slab")
        set_layout.addWidget(self.btn_manage_drawing_sets)
        outer.addWidget(set_group)
        outer.addLayout(columns, 1)

        def _dspin(lo: float, hi: float, val: float, tip: str = "") -> QDoubleSpinBox:
            spin = QDoubleSpinBox()
            spin.setRange(lo, hi)
            spin.setValue(val)
            if tip:
                spin.setToolTip(tip)
            return spin

        # Section properties (also feed the Mabhas 9 §9-11-5-1 minimum check)
        self.grp_min_rebar = QGroupBox("Section && Minimum Reinforcement")
        min_rebar_lay = QVBoxLayout(self.grp_min_rebar)

        self.chk_apply_min = QCheckBox("Apply minimum reinforcement check (Mabhas 9 §9-11-5-1)")
        self.chk_apply_min.setChecked(True)
        min_rebar_lay.addWidget(self.chk_apply_min)

        self.chk_min_rebar_manual = QCheckBox("Manual fc / fy / bw / d")
        self.chk_min_rebar_manual.setChecked(True)
        self.chk_min_rebar_manual.setEnabled(False)
        self.chk_min_rebar_manual.setToolTip(
            "Automatic calculation from section properties is not implemented yet."
        )
        min_rebar_lay.addWidget(self.chk_min_rebar_manual)

        min_form = QFormLayout()
        self.spin_min_fc = _dspin(10, 80, 30)
        self.spin_min_fy = _dspin(200, 600, 340)
        self.spin_min_bw = _dspin(1, 200, 12)
        self.spin_min_d = _dspin(
            1, 200, 27, "Also used as the effective depth d for rebar detailing."
        )
        self.spin_cover = _dspin(0, 200, 25)
        min_form.addRow("Concrete f'c (MPa):", self.spin_min_fc)
        min_form.addRow("Rebar fy (MPa):", self.spin_min_fy)
        min_form.addRow("Web Width bw (cm):", self.spin_min_bw)
        min_form.addRow("Effective Depth d (cm):", self.spin_min_d)
        min_form.addRow("Cover (mm):", self.spin_cover)
        min_rebar_lay.addLayout(min_form)

        left.addWidget(self.grp_min_rebar)

        # Optimizer parameters
        opt_group = QGroupBox("Optimizer Parameters")
        opt_form = QFormLayout(opt_group)
        self.spin_cont_top = _dspin(
            0, 100000, 125,
            "Area of the continuous top rebar already running along the whole strip. "
            "The optimizer only designs the extra rebar needed above this area.",
        )
        self.spin_cont_bot = _dspin(
            0, 100000, 113,
            "Area of the continuous bottom rebar already running along the whole strip. "
            "The optimizer only designs the extra rebar needed above this area.",
        )
        self.spin_region_thr = _dspin(
            0, 100000, 0,
            "Extra demand above the continuous rebar must exceed this area before an "
            "extra-rebar region is started. 0 = start wherever demand exceeds the "
            "continuous rebar.",
        )
        self.spin_min_area = _dspin(
            0, 100000, 0,
            "Regions whose peak extra demand is below this area are dropped from the "
            "drawing. 0 = keep every region.",
        )
        self.spin_extend = _dspin(
            0, 10000, 0,
            "Length added to each end of a region for development/anchorage before the "
            "bar length is rounded.",
        )
        self.spin_min_bar = _dspin(
            0, 10000, 0,
            "Shortest bar piece allowed. Shorter regions are stretched to this length; "
            "if they still cannot reach it they are removed.",
        )
        opt_form.addRow("Continuous Rebar Top (mm\u00b2):", self.spin_cont_top)
        opt_form.addRow("Continuous Rebar Bottom (mm\u00b2):", self.spin_cont_bot)
        opt_form.addRow("Region Threshold (mm\u00b2):", self.spin_region_thr)
        opt_form.addRow("Min Area Threshold (mm\u00b2):", self.spin_min_area)
        opt_form.addRow("Extend Length (mm):", self.spin_extend)
        opt_form.addRow("Min Bar Length (mm):", self.spin_min_bar)

        left.addWidget(opt_group)

        # ── Output options ──────────────────────────────────────────────────
        out_group = QGroupBox("Output")
        out_lay = QVBoxLayout(out_group)
        self.chk_write_dxf = QCheckBox("Write DXF plan(s)")
        self.chk_write_dxf.setChecked(True)
        out_lay.addWidget(self.chk_write_dxf)
        self.chk_write_summary = QCheckBox("Write station summary table (Excel)")
        self.chk_write_summary.setChecked(False)
        self.chk_write_summary.setToolTip(
            "Station-by-station comparison of ETABS demand, 1.33\u00d7 demand, "
            "continuous rebar and the rebar actually drawn."
        )
        out_lay.addWidget(self.chk_write_summary)
        self.chk_open_output = QCheckBox("Open generated files when finished")
        self.chk_open_output.setChecked(True)
        out_lay.addWidget(self.chk_open_output)

        left.addWidget(out_group)
        left.addStretch()

        # ── Bar sizes & priority ────────────────────────────────────────────
        bars_group = QGroupBox("Bar Sizes && Priority")
        bars_lay = QVBoxLayout(bars_group)
        lbl_bars = QLabel(
            "Check the sizes to use. Drag or use the buttons to reorder priority "
            "(top = most preferred). Fewer sizes = less 12 m bar waste."
        )
        lbl_bars.setWordWrap(True)
        bars_lay.addWidget(lbl_bars)

        # Catalog of available bar sizes (name -> nominal diameter in mm)
        self._bar_catalog = {
            "phi8": 8, "phi10": 10, "phi12": 12, "phi14": 14, "phi16": 16,
            "phi18": 18, "phi20": 20, "phi22": 22, "phi25": 25,
        }
        # Default priority order (preferred first) and default selection
        default_priority = [
            "phi12", "phi10", "phi14", "phi16", "phi18", "phi8", "phi20", "phi22", "phi25",
        ]
        default_checked = {"phi10", "phi12"}

        self.bar_list = QListWidget()
        self.bar_list.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.bar_list.setMaximumHeight(180)
        for name in default_priority:
            diam = self._bar_catalog[name]
            item = QListWidgetItem(f"\u03a6{diam}")
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if name in default_checked else Qt.CheckState.Unchecked
            )
            self.bar_list.addItem(item)
        bars_lay.addWidget(self.bar_list)

        bar_btn_row = QHBoxLayout()
        self.btn_bar_up = QPushButton("\u2191 Move Up")
        self.btn_bar_down = QPushButton("\u2193 Move Down")
        bar_btn_row.addWidget(self.btn_bar_up)
        bar_btn_row.addWidget(self.btn_bar_down)
        bar_btn_row.addStretch()
        bars_lay.addLayout(bar_btn_row)

        self.chk_single_size = QCheckBox("Single size per region (no mixed diameters)")
        self.chk_single_size.setToolTip(
            "Use e.g. 3\u03a612 instead of 2\u03a68+1\u03a612 within one region."
        )
        self.chk_single_size.setChecked(True)
        bars_lay.addWidget(self.chk_single_size)

        bars_form = QFormLayout()
        self.spin_max_bars = QSpinBox()
        self.spin_max_bars.setRange(1, 10)
        self.spin_max_bars.setValue(4)
        bars_form.addRow("Max bars per region:", self.spin_max_bars)
        bars_lay.addLayout(bars_form)

        right.addWidget(bars_group)

        # ── 90° hooks & detailing ───────────────────────────────────────────
        hook_group = QGroupBox("90\u00b0 Hooks && Detailing")
        hook_lay = QVBoxLayout(hook_group)

        self.chk_auto_hook = QCheckBox("Auto hooks at slab edges && openings")
        self.chk_auto_hook.setChecked(True)
        self.chk_auto_hook.setToolTip(
            "Detect bar ends that fall outside the slab boundary or inside an opening "
            "and bend them 90\u00b0 into the slab (Straight / L-shape / U-shape)."
        )
        hook_lay.addWidget(self.chk_auto_hook)

        self.chk_hook_auto_len = QCheckBox("Hook length = 12 \u00d7 max bar diameter")
        self.chk_hook_auto_len.setChecked(True)
        hook_lay.addWidget(self.chk_hook_auto_len)

        hook_form = QFormLayout()
        self.spin_hook_len = _dspin(0, 1000, 200)
        self.spin_hook_len.setEnabled(False)
        self.spin_support_zone = _dspin(
            0, 5000, 300,
            "Fallback zone at strip ends used for hook assignment when no slab "
            "boundary geometry is available.",
        )
        hook_form.addRow("Manual Hook Length (mm):", self.spin_hook_len)
        hook_form.addRow("Support Zone (mm):", self.spin_support_zone)
        hook_lay.addLayout(hook_form)

        right.addWidget(hook_group)
        right.addStretch()

        return w

    def _build_preview_tab(self) -> QWidget:
        """Build Preview tab."""
        w = QWidget()
        layout = QVBoxLayout(w)

        # Preview mode selector
        prev_mode_lay = QHBoxLayout()
        prev_mode_lay.addWidget(QLabel("Preview Mode:"))
        self.combo_prev_mode = QComboBox()
        self.combo_prev_mode.addItems(["Fast (cached data)", "Accurate (optimizer output)"])
        prev_mode_lay.addWidget(self.combo_prev_mode)
        self.btn_refresh_preview = QPushButton("Refresh Preview")
        self.btn_refresh_preview.setEnabled(False)
        prev_mode_lay.addWidget(self.btn_refresh_preview)
        prev_mode_lay.addStretch()
        layout.addLayout(prev_mode_lay)

        # Preview table
        self.table_preview = QTableWidget()
        self.table_preview.setColumnCount(7)
        self.table_preview.setHorizontalHeaderLabels([
            "Story", "Strip", "Layer", "Side", "Regions", "Total Area (mm²)", "Notes"
        ])
        layout.addWidget(self.table_preview)

        return w

    def _build_summary_tab(self) -> QWidget:
        """Build the station summary table tab."""
        w = QWidget()
        layout = QVBoxLayout(w)

        info_lay = QHBoxLayout()
        self.lbl_summary_info = QLabel("No summary table generated yet.")
        info_lay.addWidget(self.lbl_summary_info)
        info_lay.addStretch()
        self.btn_open_summary = QPushButton("Open in Excel")
        self.btn_open_summary.setEnabled(False)
        info_lay.addWidget(self.btn_open_summary)
        layout.addLayout(info_lay)

        self.table_summary = QTableWidget()
        layout.addWidget(self.table_summary)
        return w

    def _connect_signals(self):
        """Wire up signal slots."""
        self.btn_read.clicked.connect(self._on_read)
        self.btn_refresh.clicked.connect(self._on_refresh)
        self.btn_refresh_preview.clicked.connect(self._on_refresh_preview)
        self.btn_export.clicked.connect(self._on_export)
        self.btn_summary_only.clicked.connect(self._on_summary_only)
        self.btn_open_summary.clicked.connect(self._on_open_summary)
        self.btn_close.clicked.connect(self._on_close)
        self.btn_bar_up.clicked.connect(lambda: self._move_bar(-1))
        self.btn_bar_down.clicked.connect(lambda: self._move_bar(1))
        self.chk_hook_auto_len.toggled.connect(
            lambda checked: self.spin_hook_len.setEnabled(not checked)
        )
        self.combo_drawing_set.currentIndexChanged.connect(
            self._apply_selected_drawing_set
        )
        self.btn_manage_drawing_sets.clicked.connect(self._manage_drawing_sets)

    # ── Bar selection helpers ───────────────────────────────────────────────

    def _load_drawing_sets(self, selected_name: str = "") -> None:
        drawing = self._settings.get("drawing") or default_drawing_preferences()
        drawing_sets = drawing.get("slab_rebar_sets", [])
        active_name = selected_name or drawing.get("active_slab_rebar_set", "")
        self.combo_drawing_set.blockSignals(True)
        self.combo_drawing_set.clear()
        selected_index = -1
        for index, drawing_set in enumerate(drawing_sets):
            self.combo_drawing_set.addItem(drawing_set["name"], drawing_set)
            if drawing_set["name"] == active_name:
                selected_index = index
        if drawing_sets:
            self.combo_drawing_set.setCurrentIndex(max(selected_index, 0))
        self.combo_drawing_set.blockSignals(False)
        self._apply_selected_drawing_set(persist=False)

    def _apply_selected_drawing_set(self, _index: int = -1, persist: bool = True) -> None:
        drawing_set = self.combo_drawing_set.currentData()
        if not isinstance(drawing_set, dict):
            return
        values = drawing_set.get("values", {})
        selected_layers = set(values.get("layers", []))
        self.chk_layer_a.setChecked("A" in selected_layers)
        self.chk_layer_b.setChecked("B" in selected_layers)
        self.chk_layer_other.setChecked("Other" in selected_layers)
        self.chk_separate_layers.setChecked(bool(values.get("separate_layers", False)))
        self.chk_top.setChecked(bool(values.get("top", True)))
        self.chk_bottom.setChecked(bool(values.get("bottom", True)))
        self.chk_apply_min.setChecked(bool(values.get("apply_min_reinforcement", True)))
        self.spin_min_fc.setValue(float(values.get("min_fc", 30.0)))
        self.spin_min_fy.setValue(float(values.get("min_fy", 340.0)))
        self.spin_min_bw.setValue(float(values.get("min_bw", 12.0)))
        self.spin_min_d.setValue(float(values.get("min_d", 27.0)))
        self.spin_cover.setValue(float(values.get("cover", 25.0)))
        self.spin_cont_top.setValue(float(values.get("continuous_top", 125.0)))
        self.spin_cont_bot.setValue(float(values.get("continuous_bottom", 113.0)))
        self.spin_region_thr.setValue(float(values.get("region_threshold", 0.0)))
        self.spin_min_area.setValue(float(values.get("min_area_threshold", 0.0)))
        self.spin_extend.setValue(float(values.get("extend_length", 0.0)))
        self.spin_min_bar.setValue(float(values.get("min_bar_length", 0.0)))
        self._apply_bar_set(
            values.get("bar_priority", []), values.get("allowed_bar_sizes", [])
        )
        self.chk_single_size.setChecked(bool(values.get("single_size_only", True)))
        self.spin_max_bars.setValue(int(values.get("max_bars_per_region", 4)))
        self.chk_auto_hook.setChecked(bool(values.get("auto_hook_at_boundary", True)))
        self.chk_hook_auto_len.setChecked(bool(values.get("automatic_hook_length", True)))
        self.spin_hook_len.setValue(float(values.get("hook_length", 200.0)))
        self.spin_support_zone.setValue(float(values.get("support_zone", 300.0)))
        self.chk_write_dxf.setChecked(bool(values.get("write_dxf", True)))
        self.chk_write_summary.setChecked(bool(values.get("write_summary", False)))
        self.chk_open_output.setChecked(bool(values.get("open_output", True)))

        if persist:
            drawing = self._settings.get("drawing") or default_drawing_preferences()
            drawing["active_slab_rebar_set"] = drawing_set["name"]
            self._settings.set("drawing", drawing)

    def _apply_bar_set(self, priority: list[str], allowed: list[str]) -> None:
        existing = {
            self.bar_list.item(index).data(Qt.ItemDataRole.UserRole): self.bar_list.takeItem(index)
            for index in range(self.bar_list.count() - 1, -1, -1)
        }
        ordered = [size for size in priority if size in existing]
        ordered.extend(size for size in existing if size not in ordered)
        for size in ordered:
            item = existing[size]
            item.setCheckState(
                Qt.CheckState.Checked if size in allowed else Qt.CheckState.Unchecked
            )
            self.bar_list.addItem(item)

    def _manage_drawing_sets(self) -> None:
        from civiltools.gui.dialogs.app_settings_dialog import AppSettingsDialog

        dialog = AppSettingsDialog(self._settings, self)
        dialog._tabs.setCurrentIndex(dialog._drawing_tab_index)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._load_drawing_sets(self.combo_drawing_set.currentText())

    def _move_bar(self, direction: int):
        """Move the selected bar-size row up (-1) or down (+1) to change priority."""
        row = self.bar_list.currentRow()
        if row < 0:
            return
        new_row = row + direction
        if new_row < 0 or new_row >= self.bar_list.count():
            return
        item = self.bar_list.takeItem(row)
        self.bar_list.insertItem(new_row, item)
        self.bar_list.setCurrentRow(new_row)

    def _get_bar_selection(self) -> tuple[list[str], list[str]]:
        """Return (allowed_sizes, priority_order) from the bar list.

        priority_order is the full top-to-bottom order; allowed_sizes is the
        subset that is checked. Both use internal names like 'phi12'.
        """
        priority: list[str] = []
        allowed: list[str] = []
        for i in range(self.bar_list.count()):
            item = self.bar_list.item(i)
            name = item.data(Qt.ItemDataRole.UserRole)
            priority.append(name)
            if item.checkState() == Qt.CheckState.Checked:
                allowed.append(name)
        return allowed, priority

    # ── Slots ───────────────────────────────────────────────────────────────

    def _on_read(self):
        """Read slab rebar data from ETABS into cache."""
        if self._etabs is None or not getattr(self._etabs, "success", False):
            QMessageBox.warning(self, "ETABS", "Not connected to ETABS.")
            return

        def read_task():
            from civiltools.building.slab_rebar_service import SlabRebarService
            service = SlabRebarService(self._etabs)
            return service.read_slab_rebars()

        # Message boxes stay outside the `with` so the spinner is gone first.
        with BusyDialog(
            "Reading ETABS Data\u2026", "Fetching slab rebar design results\u2026", parent=self
        ) as dlg:
            try:
                self._cache_data = dlg.run(read_task)
            except Exception as e:
                error = str(e)
            else:
                error = None

        if error is not None:
            QMessageBox.critical(self, "Read Error", error)
            return

        self._read_count += 1
        import time
        self._cache_time = time.time()
        self._update_cache_info()
        self._populate_story_list()
        self.btn_refresh.setEnabled(True)
        self.btn_refresh_preview.setEnabled(True)
        self.btn_export.setEnabled(True)
        self.btn_summary_only.setEnabled(True)
        QMessageBox.information(self, "Success", f"Loaded {len(self._cache_data)} rebar rows.")

    def _on_refresh(self):
        """Refresh cache from ETABS."""
        self._cache_data = None
        self._on_read()

    def _on_refresh_preview(self):
        """Refresh the preview table."""
        if self._cache_data is None or self._cache_data.empty:
            QMessageBox.warning(self, "Preview", "No cached data. Read from ETABS first.")
            return
        self._populate_preview_table()

    def _on_export(self):
        """Run the optimizer and write the outputs selected in Strategy & Settings."""
        if not (self.chk_write_dxf.isChecked() or self.chk_write_summary.isChecked()):
            QMessageBox.warning(
                self, "Output", "Select at least one output (DXF plan or summary table)."
            )
            return
        self._run_export(
            write_dxf=self.chk_write_dxf.isChecked(),
            write_summary=self.chk_write_summary.isChecked(),
        )

    def _on_summary_only(self):
        """Run the optimizer and write only the Excel station summary table."""
        self._run_export(write_dxf=False, write_summary=True)

    def _run_export(self, write_dxf: bool, write_summary: bool):
        """Filter the cache, run the optimizer and write DXF / Excel outputs."""
        if self._cache_data is None or self._cache_data.empty:
            QMessageBox.warning(self, "Export", "No data to export. Read from ETABS first.")
            return

        # Get selected stories from checkable list
        selected_stories = []
        for i in range(self.story_list.count()):
            item = self.story_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                selected_stories.append(item.text())

        if not selected_stories:
            QMessageBox.warning(self, "Export", "No stories selected.")
            return

        # Filter cache by selected stories
        filtered_data = self._cache_data[self._cache_data["Story"].isin(selected_stories)]

        if self.chk_apply_min.isChecked():
            from civiltools.building.slab_rebar_service import SlabRebarService
            filtered_data = SlabRebarService.apply_minimum_reinforcement(
                filtered_data,
                fc=self.spin_min_fc.value(),
                fy=self.spin_min_fy.value(),
                bw=self.spin_min_bw.value(),
                d=self.spin_min_d.value(),
            )

        # Resolve bar size selection and priority
        allowed_sizes, bar_priority = self._get_bar_selection()
        if not allowed_sizes:
            QMessageBox.warning(
                self, "Export", "Select at least one bar size in Strategy & Settings."
            )
            return

        # Ask user for output path (default to the folder of the open ETABS model)
        try:
            default_folder = Path(self._etabs.get_filepath())
        except Exception:
            default_folder = Path.home() / "Documents"

        if write_dxf:
            caption = "Export Slab Rebar Plan to DXF"
            filt = "DXF Files (*.dxf);;All Files (*)"
            suffix = ".dxf"
        else:
            caption, filt, suffix = (
                "Save Slab Rebar Summary Table",
                "Excel Files (*.xlsx);;All Files (*)",
                ".xlsx",
            )
        path, _ = QFileDialog.getSaveFileName(
            self, caption, str(default_folder / f"slab_rebar_plan{suffix}"), filt
        )
        if not path:
            return
        # The exporter derives both the .dxf and the _summary.xlsx name from this stem.
        base_path = Path(path).with_suffix(".dxf")

        optimizer_params = self._build_optimizer_params(allowed_sizes, bar_priority)

        def export_task():
            from civiltools.dxf.slab_rebar_export import run_slab_rebar_export
            return run_slab_rebar_export(
                etabs=self._etabs,
                data=filtered_data,
                output_file=base_path,
                layers=self._selected_layers(),
                separate_layers=self.chk_separate_layers.isChecked(),
                top=self.chk_top.isChecked(),
                bottom=self.chk_bottom.isChecked(),
                optimizer_params=optimizer_params,
                write_dxf=write_dxf,
                write_summary=write_summary,
                open_output=self.chk_open_output.isChecked(),
            )

        status = (
            "Generating DXF with optimized rebar layout\u2026"
            if write_dxf
            else "Building station summary table\u2026"
        )
        with BusyDialog("Running Slab Rebar Optimizer…", status, parent=self) as dlg:
            try:
                export_result = dlg.run(export_task)
            except Exception as e:
                error = str(e)
            else:
                error = None

        if error is not None:
            QMessageBox.critical(self, "Export Error", error)
            return

        self._summary_df = export_result.summary
        self._excel_path = export_result.excel_path
        self._populate_summary_table()
        self._build_result(export_result, optimizer_params)
        QMessageBox.information(self, "Run Complete", export_result.text)

    def _on_open_summary(self):
        """Open the generated Excel summary table."""
        if not self._excel_path:
            return
        from civiltools.dxf.slab_rebar_export import open_path
        open_path(self._excel_path)

    def _on_close(self):
        """Accept when a result is available so the main window shows a tab."""
        if self._result is not None:
            self.accept()
        else:
            self.reject()

    # ── Helpers ─────────────────────────────────────────────────────────────

    def _selected_layers(self) -> list[str]:
        """Return the checked rebar layer names."""
        return [
            name
            for name, chk in (
                ("A", self.chk_layer_a),
                ("B", self.chk_layer_b),
                ("Other", self.chk_layer_other),
            )
            if chk.isChecked()
        ]

    def _build_optimizer_params(
        self, allowed_sizes: list[str], bar_priority: list[str]
    ) -> dict[str, Any]:
        """Collect optimizer/hook settings from the Strategy & Settings tab."""
        from civiltools.building.slab_rebar_service import build_optimizer_params

        hook_length = None if self.chk_hook_auto_len.isChecked() else self.spin_hook_len.value()
        return build_optimizer_params(
            continuous_rebar_top=self.spin_cont_top.value(),
            continuous_rebar_bot=self.spin_cont_bot.value(),
            region_threshold=self.spin_region_thr.value(),
            min_area_threshold=self.spin_min_area.value(),
            extend_length=self.spin_extend.value(),
            min_bar_length=self.spin_min_bar.value(),
            max_bars_per_point=self.spin_max_bars.value(),
            allowed_bar_sizes=allowed_sizes,
            bar_priority=bar_priority,
            single_size_only=self.chk_single_size.isChecked(),
            auto_hook_at_boundary=self.chk_auto_hook.isChecked(),
            hook_length=hook_length,
            cover=self.spin_cover.value(),
            d_effective=self.spin_min_d.value() * 10.0,  # cm -> mm
            support_zone=self.spin_support_zone.value(),
        )

    def _build_result(self, export_result: Any, optimizer_params: dict[str, Any]):
        """Store a CommandResult so the main window can show the summary as a tab."""
        summary = export_result.summary
        if summary is None or summary.empty:
            self._result = None
            return
        self.report_params = optimizer_params
        self._result = CommandResult(
            title="Slab Rebar Summary",
            dataframe=summary,
            summary=export_result.text,
            ok=True,
        )

    def _populate_summary_table(self):
        """Fill the Summary Table tab from the generated dataframe."""
        df = self._summary_df
        if df is None or df.empty:
            self.table_summary.clear()
            self.table_summary.setRowCount(0)
            self.table_summary.setColumnCount(0)
            self.lbl_summary_info.setText("No summary table generated yet.")
            self.btn_open_summary.setEnabled(False)
            return

        self.table_summary.setColumnCount(len(df.columns))
        self.table_summary.setHorizontalHeaderLabels([str(c) for c in df.columns])
        self.table_summary.setRowCount(len(df))
        for row_idx, (_, row) in enumerate(df.iterrows()):
            for col_idx, value in enumerate(row):
                text = f"{value:,.2f}" if isinstance(value, float) else str(value)
                self.table_summary.setItem(row_idx, col_idx, QTableWidgetItem(text))
        self.table_summary.resizeColumnsToContents()

        info = f"{len(df)} stations"
        if self._excel_path:
            info += f" — {Path(self._excel_path).name}"
        self.lbl_summary_info.setText(info)
        self.btn_open_summary.setEnabled(bool(self._excel_path))
        if getattr(self, "_summary_tab_index", None) is not None:
            self._tabs.setCurrentIndex(self._summary_tab_index)

    def _update_cache_info(self):
        """Update cache info label."""
        if self._cache_data is None or self._cache_data.empty:
            self.lbl_cache_info.setText("Cache: not loaded")
        else:
            self.lbl_cache_info.setText(
                f"Cache: {len(self._cache_data)} rows, "
                f"read count: {self._read_count}"
            )

    def _populate_story_list(self):
        """Populate checkable story list from cache."""
        if self._cache_data is None or self._cache_data.empty:
            return

        self.story_list.clear()
        stories = sorted(self._cache_data["Story"].unique())
        for story in stories:
            item = QListWidgetItem(story)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.story_list.addItem(item)

    def _populate_preview_table(self):
        """Populate preview table with grouped data."""
        if self._cache_data is None or self._cache_data.empty:
            return

        # Group by story, strip, layer, side and summarize
        # Column name from etabs_api is 'Face' (values: 'TOP', 'BOT')
        face_col = "Face" if "Face" in self._cache_data.columns else "TopBot"
        groups = self._cache_data.groupby(["Story", "StripObject", "Layer", face_col]).agg({
            "Area": ["count", "sum"]
        }).reset_index()
        groups.columns = ["Story", "StripObject", "Layer", "Face", "Regions", "TotalArea"]

        self.table_preview.setRowCount(len(groups))
        for row_idx, row in groups.iterrows():
            self.table_preview.setItem(row_idx, 0, QTableWidgetItem(str(row["Story"])))
            self.table_preview.setItem(row_idx, 1, QTableWidgetItem(str(row["StripObject"])))
            self.table_preview.setItem(row_idx, 2, QTableWidgetItem(str(row["Layer"])))
            self.table_preview.setItem(row_idx, 3, QTableWidgetItem(str(row["Face"])))
            self.table_preview.setItem(row_idx, 4, QTableWidgetItem(str(int(row["Regions"]))))
            self.table_preview.setItem(row_idx, 5, QTableWidgetItem(f"{row['TotalArea']:,.0f}"))
            self.table_preview.setItem(row_idx, 6, QTableWidgetItem(""))

    @property
    def result(self) -> CommandResult | None:
        return self._result
