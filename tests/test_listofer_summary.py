"""Tests for the POS summary used by the drawn listofer table."""

from __future__ import annotations

from types import SimpleNamespace

from civiltools.building import listofer_summary
from civiltools.building.listofer_checks import StirrupRow, UBarRow

PosItem = listofer_summary.PosItem
summarize_pos_items = listofer_summary.summarize_pos_items
pos_table_values = listofer_summary.pos_table_values
pos_items_from_u_rows = listofer_summary.pos_items_from_u_rows
pos_items_from_stirrup_rows = listofer_summary.pos_items_from_stirrup_rows
pos_items_from_rebar_data = listofer_summary.pos_items_from_rebar_data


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
        _item(pos="1", count=10, length_cm=340.0),
        _item(pos="1", count=5, length_cm=220.0),
    ]
    rows = summarize_pos_items(items)
    assert len(rows) == 2
    assert all(row.pos == "1" for row in rows)
    assert sorted(row.length_cm for row in rows) == [220.0, 340.0]
    assert all("disagree" in row.conflict for row in rows)
    assert all(row.count in (5, 10) for row in rows)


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
                         des1="16T20@20", des3="TL40", block_id=31)
    items = pos_items_from_rebar_data([rd])
    assert len(items) == 1
    item = items[0]
    assert (item.pos, item.count, item.diameter, item.spacing_cm,
            item.length_cm, item.shape, item.block_id) == (
        "2", 16, 20, 20.0, 400.0, "TL40", 31)


def test_rebar_data_uses_repeated_designation_when_count_is_missing():
    rd = SimpleNamespace(pos="62", count=None, diameter=12, length=1660.0,
                         des1="2x2T12", des3="TI", block_id=32)
    item = pos_items_from_rebar_data([rd])[0]
    assert item.count == 4
