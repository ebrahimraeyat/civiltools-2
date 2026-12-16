"""Tests for the POS summary used by the drawn listofer table."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from civiltools.building import listofer_summary
from civiltools.building.listofer_checks import StirrupRow, UBarRow

PosItem = listofer_summary.PosItem
summarize_pos_items = listofer_summary.summarize_pos_items
pos_table_values = listofer_summary.pos_table_values
pos_items_from_u_rows = listofer_summary.pos_items_from_u_rows
pos_items_from_stirrup_rows = listofer_summary.pos_items_from_stirrup_rows
pos_items_from_rebar_data = listofer_summary.pos_items_from_rebar_data
pos_summary_headers = listofer_summary.pos_summary_headers
pos_summary_row_values = listofer_summary.pos_summary_row_values
pos_summary_totals = listofer_summary.pos_summary_totals
unit_weight_kg_per_m = listofer_summary.unit_weight_kg_per_m


def _item(**kwargs) -> PosItem:
    base = dict(pos="1", count=10, diameter=20, spacing_cm=20.0,
                length_cm=340.0, shape="TU30", block_id=1)
    base.update(kwargs)
    return PosItem(**base)


def test_identical_bars_of_one_pos_are_summed_into_one_row():
    items = [
        _item(count=45, block_id=1),
        _item(count=20, block_id=2),
        _item(count=12, block_id=3),
    ]
    rows = summarize_pos_items(items)
    assert len(rows) == 1
    row = rows[0]
    assert row.pos == "1"
    assert row.count == 77
    assert row.merged == 3
    assert row.conflict == ""
    assert (row.diameter, row.spacing_cm, row.length_cm, row.shape) == (
        20, 20.0, 340.0, "TU30")


def test_different_positions_stay_separate_and_sort_numerically():
    items = [
        _item(pos="10", count=5, shape="TO135,85", length_cm=460.0),
        _item(pos="2", count=7, shape="TO135,85", length_cm=460.0),
    ]
    rows = summarize_pos_items(items)
    assert [row.pos for row in rows] == ["2", "10"]
    assert [row.count for row in rows] == [7, 5]


def test_disagreeing_bars_in_one_pos_are_not_merged():
    items = [
        _item(pos="1", count=10, length_cm=340.0, block_id=1, block_xy=(1.0, 2.0)),
        _item(pos="1", count=5, length_cm=220.0, block_id=2, block_xy=(3.0, 4.0)),
    ]
    rows = summarize_pos_items(items)
    assert len(rows) == 2
    assert all(row.pos == "1" for row in rows)
    assert sorted(row.length_cm for row in rows) == [220.0, 340.0]
    assert all("disagree" in row.conflict for row in rows)
    assert all(row.count in (5, 10) for row in rows)
    # both conflicting annotations are kept so they can be circled in the drawing
    assert all(len(row.conflict_members) == 2 for row in rows)
    assert {m.block_id for row in rows for m in row.conflict_members} == {1, 2}


def test_items_without_pos_fall_back_to_specification_grouping():
    items = [
        _item(pos="", count=4, block_id=1),
        _item(pos="", count=6, block_id=2),
        _item(pos="", count=3, length_cm=460.0, shape="TO135,85", block_id=3),
    ]
    rows = summarize_pos_items(items)
    assert len(rows) == 2
    first = next(row for row in rows if row.length_cm == 340.0)
    assert first.count == 10 and first.pos == ""


def test_missing_count_does_not_turn_into_a_total():
    items = [_item(count=10), _item(count=None)]
    rows = summarize_pos_items(items)
    assert len(rows) == 1
    assert rows[0].count is None
    assert "no count" in rows[0].conflict


def test_table_values_show_bar_and_length():
    rows = summarize_pos_items([
        _item(pos="5", count=74, diameter=12, spacing_cm=12.5,
              length_cm=460.0, shape="TO135,85"),
        _item(pos="3", count=28, diameter=12, spacing_cm=12.5,
              length_cm=660.0, shape="TO235,85"),
    ])
    values = pos_table_values(rows)
    assert values == [
        ["3", "TO235,85", "T12@12.5", "660", "28"],
        ["5", "TO135,85", "T12@12.5", "460", "74"],
    ]


def _image_rows():
    """The sample listofer table: Pos, Spec., Shape, Len., No., T12, T20."""
    return summarize_pos_items([
        PosItem(pos="1", count=1380, diameter=12, length_cm=70.0, shape="TU50,10"),
        PosItem(pos="2", count=434, diameter=12, length_cm=220.0, shape="TO50,50"),
        PosItem(pos="3", count=24, diameter=20, length_cm=280.0, shape="TL30"),
        PosItem(pos="4", count=48, diameter=20, length_cm=400.0, shape="TI"),
        PosItem(pos="5", count=48, diameter=20, length_cm=600.0, shape="TI"),
        PosItem(pos="6", count=24, diameter=20, length_cm=335.0, shape="TL30"),
    ])


def test_listofer_format_headers_and_row_values():
    rows = _image_rows()
    assert pos_summary_headers([12, 20]) == [
        "Pos", "Spec.", "Description", "Shape", "Len.", "No.", "Bend",
        "T12", "T20",
    ]
    values = pos_summary_row_values(rows, [12, 20])
    assert values[0] == [
        "1", "T12", "1380T12 L=70", "TU50,10", "0.70", "1380", "50/10",
        "966.00", "",
    ]
    assert values[1][4] == "2.20"
    assert values[1][7:] == ["954.80", ""]
    assert values[2][1] == "T20"
    assert values[2][2] == "24T20 L=280"
    assert values[3][6] == "0"       # TI has no bend
    assert values[3][8] == "192.00"


def test_listofer_format_totals_match_the_sample_table():
    totals = pos_summary_totals(_image_rows())
    assert totals.diameters == [12, 20]
    assert totals.length_m[12] == pytest.approx(1920.8)
    assert totals.length_m[20] == pytest.approx(627.6)
    weight12 = 1920.8 * unit_weight_kg_per_m(12)
    weight20 = 627.6 * unit_weight_kg_per_m(20)
    assert totals.weight_kg[12] == pytest.approx(weight12, abs=0.01)
    assert totals.weight_kg[20] == pytest.approx(weight20, abs=0.01)
    assert totals.grand_weight_kg == pytest.approx(weight12 + weight20, abs=0.02)
    assert totals.percent[12] == pytest.approx(52.4, abs=0.1)
    assert totals.percent[20] == pytest.approx(47.6, abs=0.1)


def test_u_rows_convert_and_skip_rows_without_a_block():
    rows = [
        UBarRow(pos="2", count=24, stated_count=24, diameter=20,
                spacing_cm=20.0, length_cm=290.0, shape_code="TU",
                shape_text="TU30", block_xy=(1.0, 2.0), block_id=11),
        UBarRow(pos="", count=None, block_xy=None),
        UBarRow(pos="1", count=5, stated_count=15, length_cm=290.0,
                shape_code="TU", block_xy=(3.0, 4.0), block_id=12),
    ]
    items = pos_items_from_u_rows(rows)
    assert len(items) == 2
    assert items[0].count == 24 and items[0].shape == "TU30"
    assert items[0].block_id == 11 and items[0].pos == "2"
    # the written count (DES1) wins over a disagreeing n attribute
    assert items[1].count == 15 and items[1].block_id == 12


def test_stirrup_rows_convert_with_legs_in_the_shape_text():
    rows = [
        StirrupRow(pos="3", count=28, stated_count=28, diameter=12,
                   spacing_cm=12.5, length_cm=660.0, legs_cm=(235.0, 85.0),
                   block_xy=(1.0, 2.0), block_id=21),
    ]
    items = pos_items_from_stirrup_rows(rows)
    assert len(items) == 1
    assert items[0].shape == "TO235,85"
    assert items[0].count == 28


def test_rebar_data_convert_to_pos_items():
    rd = SimpleNamespace(pos="2", count=16, diameter=20, length=400.0,
                         des1="16T20@20", des3="TL40", block_id=31,
                         block_xy=(1.5, 2.5))
    items = pos_items_from_rebar_data([rd])
    assert len(items) == 1
    item = items[0]
    assert (item.pos, item.count, item.diameter, item.spacing_cm,
            item.length_cm, item.shape, item.block_id, item.block_xy) == (
        "2", 16, 20, 20.0, 400.0, "TL40", 31, (1.5, 2.5))


def test_rebar_data_uses_repeated_designation_when_count_is_missing():
    rd = SimpleNamespace(pos="62", count=None, diameter=12, length=1660.0,
                         des1="2x2T12", des3="TI", block_id=32)
    item = pos_items_from_rebar_data([rd])[0]
    assert item.count == 4


def test_pos_shape_row_carries_pos_and_shape_for_drawing():
    from civiltools.building.longitudinal_rebar_from_dwg import LongitudinalRebarFromDwg

    row = listofer_summary.PosSummaryRow(
        pos="12", count=4, diameter=20, length_cm=400.0, shape="TO400,600")
    shape_rd = LongitudinalRebarFromDwg._pos_shape_row(row)
    assert shape_rd.pos == "12"
    assert shape_rd.shape_code == "TO"
    assert shape_rd.length == 400.0
    attrs = LongitudinalRebarFromDwg._shape_attr_values(shape_rd)
    assert attrs["L1"] == "400"
    assert attrs["L2"] == "600"
