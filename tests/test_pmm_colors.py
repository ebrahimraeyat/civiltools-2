"""Tests for the column P-M-M gradient colouring.

The original FreeCAD table (qt_models/columns_pmm_model.py::ColumnsPMMAll)
painted a blue→cyan→green→yellow→red gradient scaled from the smallest ratio
in the table to 1.0. The port had flattened that to two colours.
"""

from __future__ import annotations

import pandas as pd
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor

from civiltools.gui.table_models import (
    PMM_GRADIENT_LEGEND,
    ColumnsPMMModel,
    pmm_gradient_color,
)


def _frame(ratios, sections=None):
    n = len(ratios)
    return pd.DataFrame(
        {
            "Story": ["Story1"] * n,
            "Label": [f"C{i + 1}" for i in range(n)],
            "UniqueName": [f"u{i + 1}" for i in range(n)],
            "DesignSect": sections or [f"COL{i + 1}" for i in range(n)],
            "PMMRatio": ratios,
        }
    )


def _bg(model, row, col):
    return model.data(model.index(row, col), Qt.ItemDataRole.BackgroundRole)


class TestGradientEndpoints:
    @pytest.mark.parametrize(
        "t,expected",
        [
            (0.0, (0, 0, 255)),      # blue
            (0.25, (0, 255, 255)),   # cyan
            (0.5, (0, 255, 0)),      # green
            (0.75, (255, 255, 0)),   # yellow
            (1.0, (255, 0, 0)),      # red
        ],
    )
    def test_control_points(self, t, expected):
        color = pmm_gradient_color(t)
        assert (color.red(), color.green(), color.blue()) == expected

    def test_below_zero_clamps_to_blue(self):
        assert pmm_gradient_color(-0.5).getRgb()[:3] == (0, 0, 255)

    def test_above_one_clamps_to_red(self):
        assert pmm_gradient_color(2.0).getRgb()[:3] == (255, 0, 0)

    def test_midpoint_between_control_points_interpolates(self):
        # Halfway from green (0.5) to yellow (0.75): half red, full green.
        color = pmm_gradient_color(0.625)
        assert color.red() == pytest.approx(127, abs=2)
        assert color.green() == 255
        assert color.blue() == 0


class TestColumnsPMMModel:
    def test_lowest_ratio_is_blue(self):
        model = ColumnsPMMModel(_frame([0.2, 0.6, 1.0]))
        assert _bg(model, 0, 4).getRgb()[:3] == (0, 0, 255)

    def test_ratio_at_capacity_is_red(self):
        model = ColumnsPMMModel(_frame([0.2, 0.6, 1.0]))
        assert _bg(model, 2, 4).getRgb()[:3] == (255, 0, 0)

    def test_over_capacity_stays_saturated_red(self):
        model = ColumnsPMMModel(_frame([0.2, 0.6, 1.4]))
        assert _bg(model, 2, 4).getRgb()[:3] == (255, 0, 0)

    def test_middle_ratio_lands_in_the_middle_of_the_scale(self):
        # 0.6 sits halfway between 0.2 and 1.0 → normalised 0.5 → green.
        model = ColumnsPMMModel(_frame([0.2, 0.6, 1.0]))
        assert _bg(model, 1, 4).getRgb()[:3] == (0, 255, 0)

    def test_section_column_is_coloured_like_its_ratio(self):
        model = ColumnsPMMModel(_frame([0.2, 1.0]))
        section_col = list(model.df.columns).index("DesignSect")
        assert _bg(model, 1, section_col).getRgb()[:3] == _bg(model, 1, 4).getRgb()[:3]

    def test_other_columns_are_not_coloured(self):
        model = ColumnsPMMModel(_frame([0.2, 1.0]))
        assert _bg(model, 0, 0) is None  # Story

    def test_all_equal_ratios_do_not_divide_by_zero(self):
        model = ColumnsPMMModel(_frame([0.5, 0.5]))
        assert _bg(model, 0, 4) is not None

    def test_identical_ratios_below_capacity_are_blue(self):
        model = ColumnsPMMModel(_frame([0.5, 0.5]))
        assert _bg(model, 0, 4).getRgb()[:3] == (0, 0, 255)

    def test_identical_ratios_at_capacity_are_red(self):
        model = ColumnsPMMModel(_frame([1.0, 1.0]))
        assert _bg(model, 0, 4).getRgb()[:3] == (255, 0, 0)

    def test_non_numeric_ratio_is_not_coloured(self):
        model = ColumnsPMMModel(_frame([0.2, "n/a"]))
        assert _bg(model, 1, 4) is None

    def test_foreground_is_black_on_coloured_cells(self):
        model = ColumnsPMMModel(_frame([0.2, 1.0]))
        fg = model.data(model.index(0, 4), Qt.ItemDataRole.ForegroundRole)
        assert isinstance(fg, QColor)
        assert fg.getRgb()[:3] == (0, 0, 0)

    def test_ratio_displayed_with_three_decimals(self):
        model = ColumnsPMMModel(_frame([0.876]))
        assert model.data(model.index(0, 4)) == "0.876"

    def test_model_does_not_mutate_the_caller_frame(self):
        df = _frame([0.2, 1.0])
        ColumnsPMMModel(df)
        assert list(df["PMMRatio"]) == [0.2, 1.0]


class TestLegend:
    def test_legend_has_five_swatches_low_to_high(self):
        assert len(PMM_GRADIENT_LEGEND) == 5

    def test_legend_starts_blue_and_ends_red(self):
        assert PMM_GRADIENT_LEGEND[0][0] == "#0000ff"
        assert PMM_GRADIENT_LEGEND[-1][0] == "#ff0000"

    def test_every_swatch_is_a_valid_colour(self):
        for swatch, _label in PMM_GRADIENT_LEGEND:
            assert QColor(swatch).isValid()
