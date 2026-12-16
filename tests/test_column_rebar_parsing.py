"""Tests for the pure column-listofer helpers."""

from __future__ import annotations

import pytest

from civiltools.building.column_rebar_parsing import (
    LONGITUDINAL,
    STIRRUP,
    annotation_kind,
    assign_column,
    clean_text,
    dedupe_annotations,
    match_blocks_to_leaders_multi,
    parse_column_titles,
    resolve_leader_arrow,
    spacing_of,
    verify_count,
)


# --------------------------------------------------------------------- texts
def test_clean_text_strips_underline_code():
    assert clean_text("%%UCOLUMN C1") == "COLUMN C1"
    assert clean_text("%%uCOLUMN C1") == "COLUMN C1"


def test_parse_column_titles_reads_titles_and_multipliers():
    texts = [
        ("%%UCOLUMN C1", 21.941, 26.002),
        ("(2 Columns)", 22.728, 25.602),
        ("%%UCOLUMN C2", 31.939, 26.002),
        ("(1 Columns)", 32.728, 25.602),
        ("80x80", 20.353, 34.235),
    ]
    columns = parse_column_titles(texts)

    assert [c.name for c in columns] == ["C1", "C2"]
    assert [c.count for c in columns] == [2, 1]


def test_parse_column_titles_keeps_first_of_two_multipliers():
    texts = [
        ("COLUMN C3", 41.939, 26.002),
        ("(3 Columns)", 42.728, 25.602),
        ("(5 Columns)", 42.9, 25.6),
    ]
    columns = parse_column_titles(texts)

    assert columns[0].count == 3
    assert columns[0].notes


def test_parse_column_titles_ignores_a_far_away_count():
    texts = [
        ("COLUMN C1", 0.0, 0.0),
        ("(4 Columns)", 50.0, 0.0),
    ]
    columns = parse_column_titles(texts)

    assert columns[0].count is None


def test_assign_column_uses_the_title_to_the_left():
    columns = parse_column_titles([
        ("COLUMN C1", 21.941, 26.002),
        ("COLUMN C2", 31.939, 26.002),
    ])

    assert assign_column(24.89, columns).name == "C1"
    assert assign_column(33.64, columns).name == "C2"
    # Between two titles, the block still belongs to the left one.
    assert assign_column(29.0, columns).name == "C1"
    assert assign_column(40.0, columns).name == "C2"


# --------------------------------------------------------------- annotations
def test_annotation_kind_splits_stirrups_from_bars():
    assert annotation_kind("16T20") == LONGITUDINAL
    assert annotation_kind("4T25") == LONGITUDINAL
    assert annotation_kind("T12@12") == STIRRUP
    assert annotation_kind("") == LONGITUDINAL


def test_annotation_kind_reads_the_tie_shape_without_a_spacing():
    # The drawing writes a tie as "3T10 TC10 L=700" - no '@' at all.
    assert annotation_kind("3T10", "TC10") == STIRRUP
    assert annotation_kind("T8", "TO400,600") == STIRRUP
    assert annotation_kind("T8", "tc150") == STIRRUP
    # TS and TGM are not main-bar shapes, so they belong to the shear group.
    assert annotation_kind("T22", "TGM,100,200,300") == STIRRUP
    assert annotation_kind("T20", "TS300,400") == STIRRUP
    # Only TI / TL / TU are main bars.
    assert annotation_kind("T20", "TI") == LONGITUDINAL
    assert annotation_kind("T20", "TL40") == LONGITUDINAL
    assert annotation_kind("T20", "TU30") == LONGITUDINAL


def test_annotation_kind_uses_size_and_length_for_u_shaped_bars():
    # "2x2T12 L=1660": T12 but long, so it is a main bar, not a stirrup.
    assert annotation_kind("2x2T12", "TU", length_cm=1660) == LONGITUDINAL
    assert annotation_kind("2x2T12", "TI", length_cm=1660) == LONGITUDINAL
    # A short T12 U bar is a shear bar; a long one or a T14 is main.
    assert annotation_kind("T12", "TU", length_cm=200) == STIRRUP
    assert annotation_kind("T12", "TU", length_cm=400) == LONGITUDINAL
    assert annotation_kind("T14", "TU", length_cm=200) == LONGITUDINAL
    # Without a length the old rule (TES/@/TC) stays in force.
    assert annotation_kind("T12", "TU") == LONGITUDINAL
    # 6T12@25(ADD): the '@' always marks a shear bar.
    assert annotation_kind("6T12@25(ADD)", "TU", length_cm=250) == STIRRUP


def test_spacing_of_reads_the_at_value():
    assert spacing_of("T12@12") == "12"
    assert spacing_of("T12@10") == "10"
    assert spacing_of("16T20") == ""


def test_dedupe_annotations_drops_the_twin_block():
    entries = [
        {"column": "C1", "pos": "5", "des1": "T12@12", "des2": "L=90",
         "des3": "TC10", "n": 60, "x": 23.84, "y": 33.15},
        {"column": "C1", "pos": "5", "des1": "T12@12", "des2": "L=90",
         "des3": "TC10", "n": 60, "x": 24.04, "y": 33.15},
        {"column": "C1", "pos": "6", "des1": "T12@12", "des2": "L=300",
         "des3": "TO70,70", "n": 30, "x": 23.64, "y": 33.15},
    ]

    kept, dropped = dedupe_annotations(entries)

    assert len(kept) == 2
    assert len(dropped) == 1
    assert kept[0]["pos"] == "5"
    assert kept[1]["pos"] == "6"


def test_dedupe_annotations_keeps_distinct_annotations():
    entries = [
        {"column": "C1", "pos": "20", "des1": "16T20", "des2": "L=650",
         "des3": "TI", "n": 32, "x": 24.89, "y": 35.70},
        {"column": "C1", "pos": "18", "des1": "4T25", "des2": "L=650",
         "des3": "TI", "n": 8, "x": 25.64, "y": 35.70},
    ]

    kept, dropped = dedupe_annotations(entries)

    assert len(kept) == 2
    assert dropped == []


# ------------------------------------------------------------------- counts
@pytest.mark.parametrize(
    ("n", "per_column", "columns", "expected"),
    [
        (32, 16, 2, None),      # C1: 16 bars x 2 columns
        (20, 20, 1, None),      # C2: 20 bars x 1 column
        (60, 20, 3, None),      # C3: 20 bars x 3 columns
        (80, 20, 4, None),      # C7: 20 bars x 4 columns
    ],
)
def test_verify_count_accepts_the_drawings_multiplier(n, per_column, columns, expected):
    assert verify_count(n, per_column, columns) == expected


def test_verify_count_reports_a_real_disagreement():
    message = verify_count(30, 16, 2)

    assert message is not None
    assert "32" in message


def test_verify_count_skips_stirrups_and_missing_n():
    assert verify_count(30, None, 2) is None
    assert verify_count(None, 16, 2) is not None


# ------------------------------------------------------------------ leaders
BAR = (
    [(24.34, 27.152), (24.34, 40.152)],
    (24.34, 27.152, 24.34, 40.152),
)


def test_resolve_leader_arrow_trusts_the_curve_not_the_block():
    # The annotation block sits closer to the arrow end, so "nearest end to the
    # block" would get this wrong; the drawn bar settles it.
    leader = [(24.34, 35.402), (25.64, 35.402), (26.19, 35.402)]

    arrow, tail = resolve_leader_arrow(leader, [BAR], tol=2.0)

    assert arrow == (24.34, 35.402)
    assert tail == (26.19, 35.402)


def test_resolve_leader_arrow_falls_back_to_the_first_vertex():
    arrow, tail = resolve_leader_arrow(
        [(10.0, 10.0), (11.0, 10.0)], [], tol=2.0)

    assert arrow == (10.0, 10.0)
    assert tail == (11.0, 10.0)


def test_two_blocks_share_one_leader():
    leader = {
        "pts": [(24.34, 35.402), (25.64, 35.402), (26.19, 35.402)],
        "arrow": (24.34, 35.402),
        "tail": (26.19, 35.402),
    }
    blocks = [(24.89, 35.702), (25.64, 35.702)]

    matched = match_blocks_to_leaders_multi(blocks, [leader], tol_abs=2.0)

    assert set(matched) == {0, 1}
    assert matched[0][3] == (24.34, 35.402)
    assert matched[1][3] == (24.34, 35.402)


def test_block_far_from_every_leader_is_left_alone():
    leader = {
        "pts": [(24.34, 35.402), (26.19, 35.402)],
        "arrow": (24.34, 35.402),
        "tail": (26.19, 35.402),
    }

    matched = match_blocks_to_leaders_multi(
        [(23.64, 33.152)], [leader], tol_abs=1.0)

    assert matched == {}
