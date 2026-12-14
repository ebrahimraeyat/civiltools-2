"""Tests for the pure drawing-check rules (U-shaped bars first).

The numbers come from the real foundation drawing, so they pin the convention:
``31T20@20`` under a 601 cm dimension is 31 bars, and a U mark drawn with the
drawing factor equals ``L=``.
"""

from __future__ import annotations

from civiltools.building import listofer_checks

COUNT_TOL_BARS = listofer_checks.COUNT_TOL_BARS
SEVERITY_ERROR = listofer_checks.SEVERITY_ERROR
SEVERITY_WARNING = listofer_checks.SEVERITY_WARNING
Mark = listofer_checks.Mark
UBarRow = listofer_checks.UBarRow
check_u_shape = listofer_checks.check_u_shape
check_u_shapes = listofer_checks.check_u_shapes
fmt = listofer_checks.fmt
issues_table = listofer_checks.issues_table
pair_marks_with_blocks = listofer_checks.pair_marks_with_blocks
parse_bar_designation = listofer_checks.parse_bar_designation
u_shape_expected_count = listofer_checks.u_shape_expected_count


def close(actual: float, expected: float, tol: float = 1e-6) -> bool:
    return abs(actual - expected) <= tol


# ------------------------------------------------------------------ parsing
def test_designation_with_count_and_spacing():
    d = parse_bar_designation("31T20@20")
    assert (d.count, d.diameter, d.spacing) == (31, 20, 20.0)


def test_designation_without_count():
    d = parse_bar_designation("T20@20")
    assert (d.count, d.diameter, d.spacing) == (None, 20, 20.0)


def test_designation_without_spacing():
    d = parse_bar_designation("24T20")
    assert (d.count, d.diameter, d.spacing) == (24, 20, None)


def test_designation_empty():
    d = parse_bar_designation("")
    assert (d.count, d.diameter, d.spacing) == (None, None, None)


# -------------------------------------------------------------------- count
def test_expected_count_from_dimension():
    # 601 / 20 + 1 = 31.05: the drawing's own legend says 31T20@20.
    assert close(u_shape_expected_count(601.0, 20.0), 31.05)
    assert close(u_shape_expected_count(880.76, 20.0), 45.038)


def test_expected_count_needs_both_numbers():
    assert u_shape_expected_count(None, 20.0) is None
    assert u_shape_expected_count(430.0, None) is None
    assert u_shape_expected_count(430.0, 0.0) is None


# ------------------------------------------------------------------- checks
def _row(**kwargs) -> UBarRow:
    base = dict(pos="5", count=24, stated_count=24, diameter=20, spacing_cm=20.0,
                length_cm=290.0, drawn_cm=288.0, dim_cm=430.0)
    base.update(kwargs)
    return UBarRow(**base)


def test_a_consistent_row_has_no_issue():
    assert check_u_shape(_row(count=22, stated_count=22)) == []
    assert check_u_shape(_row(count=23, stated_count=23)) == []


def test_count_disagreeing_with_the_dimension_is_an_error():
    # 24 bars at 20 cm need 460 cm, the dimension says 430.
    issues = check_u_shape(_row())
    assert [i.check for i in issues] == ["count"]
    assert issues[0].severity == SEVERITY_ERROR
    assert "430" in issues[0].message and "22.5" in issues[0].message
    assert issues[0].pos == "5"


def test_count_within_one_bar_is_tolerated():
    # The last bar may sit half a spacing inside the element.
    assert check_u_shape(_row(count=22, stated_count=22, dim_cm=430.0)) == []
    assert check_u_shape(_row(count=23, stated_count=23, dim_cm=430.0)) == []


def test_count_and_n_disagreeing():
    issues = check_u_shape(_row(count=15, stated_count=24, dim_cm=430.0))
    checks = sorted(i.check for i in issues)
    assert checks == ["attribute", "count"]
    attr = next(i for i in issues if i.check == "attribute")
    assert "n=15" in attr.message and "24" in attr.message


def test_count_is_checked_against_the_written_text():
    # ``n`` may be wrong while the text and the dimension agree: only the
    # attribute is the finding then, not a count error as well.
    issues = check_u_shape(_row(count=5, stated_count=15, dim_cm=290.0))
    assert [i.check for i in issues] == ["attribute"]


def test_drawn_length_must_match_L():
    issues = check_u_shape(_row(count=22, stated_count=22, drawn_cm=338.0))
    assert [i.check for i in issues] == ["length"]
    assert "L=290" in issues[0].message and "338" in issues[0].message


def test_small_length_difference_is_tolerance():
    # The drawn mark is consistently L - 2 cm because of the mark's rounding.
    assert check_u_shape(_row(count=22, stated_count=22, drawn_cm=288.0)) == []
    assert check_u_shape(_row(count=22, stated_count=22, drawn_cm=291.5)) == []


def test_length_tolerance_follows_the_bar_length():
    row = _row(count=22, stated_count=22, length_cm=1500.0, drawn_cm=1512.0)
    assert check_u_shape(row) == []
    row = _row(count=22, stated_count=22, length_cm=1500.0, drawn_cm=1520.0)
    assert [i.check for i in check_u_shape(row)] == ["length"]


def test_missing_dimension_is_only_a_note():
    issues = check_u_shape(_row(count=24, stated_count=24, dim_cm=None))
    assert [i.check for i in issues] == ["geometry"]
    assert issues[0].severity == SEVERITY_WARNING


def test_missing_spacing_is_only_a_note():
    issues = check_u_shape(_row(spacing_cm=None))
    assert [i.check for i in issues] == ["count"]
    assert issues[0].severity == SEVERITY_WARNING


def test_missing_L_is_only_a_note():
    issues = check_u_shape(_row(count=22, stated_count=22, length_cm=None))
    assert [i.check for i in issues] == ["length"]
    assert issues[0].severity == SEVERITY_WARNING


def test_block_without_a_drawn_mark():
    issues = check_u_shape(_row(count=22, stated_count=22, drawn_cm=None))
    assert [i.check for i in issues] == ["collection"]
    assert issues[0].severity == SEVERITY_WARNING


def test_check_over_many_rows():
    rows = [_row(count=22, stated_count=22), _row(), _row(count=22, stated_count=22)]
    issues = check_u_shapes(rows)
    assert [i.check for i in issues] == ["count"]


def test_tolerance_is_one_bar():
    assert COUNT_TOL_BARS == 1.0


# ------------------------------------------------------------------ pairing
def test_mark_takes_the_block_on_its_own_row():
    marks = [Mark(cx=31.67, cy=467.9), Mark(cx=42.27, cy=467.9)]
    blocks = [(32.18, 467.9), (42.89, 467.9), (35.02, 475.07)]
    assert pair_marks_with_blocks(marks, blocks, row_tol=4.0) == [(0, 0), (1, 1)]


def test_mark_only_pairs_with_a_block_close_in_y():
    marks = [Mark(cx=31.67, cy=467.9)]
    blocks = [(31.7, 480.0)]
    assert pair_marks_with_blocks(marks, blocks, row_tol=4.0) == [(0, None)]


def test_two_marks_cannot_take_the_same_block():
    marks = [Mark(cx=31.6, cy=467.9), Mark(cx=33.0, cy=467.9)]
    blocks = [(32.18, 467.9)]
    pairs = pair_marks_with_blocks(marks, blocks, row_tol=4.0)
    assert [bi for _mi, bi in pairs] == [0, None]


def test_block_far_along_the_row_is_not_paired():
    # A crowded sheet stacks foundations 4 units apart; a mark must not chain
    # to a block two foundations away just because the row is long.
    marks = [Mark(cx=3517.01, cy=1206.30)]
    blocks = [(3508.86, 1201.58), (3517.01, 1206.44)]
    assert pair_marks_with_blocks(marks, blocks, row_tol=4.0) == [(0, 1)]


# ------------------------------------------------------------------- report
def test_fmt_drops_float_noise():
    assert fmt(430.0000000001) == "430"
    assert fmt(22.5) == "22.5"
    assert fmt(None) == "?"


def test_issues_table_has_a_header():
    rows = issues_table(check_u_shape(_row()))
    assert rows[0] == ["POS", "Kind", "Check", "Severity", "Message"]
    assert rows[1][0] == "5" and rows[1][1] == "TU"
