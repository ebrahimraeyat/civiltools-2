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
StirrupRow = listofer_checks.StirrupRow
UBarRow = listofer_checks.UBarRow
check_to_stirrup = listofer_checks.check_to_stirrup
check_to_stirrups = listofer_checks.check_to_stirrups
check_u_shape = listofer_checks.check_u_shape
check_u_shapes = listofer_checks.check_u_shapes
cluster_strokes = listofer_checks.cluster_strokes
fmt = listofer_checks.fmt
issues_table = listofer_checks.issues_table
pair_marks_with_blocks = listofer_checks.pair_marks_with_blocks
parse_bar_designation = listofer_checks.parse_bar_designation
stirrup_hook_cm = listofer_checks.stirrup_hook_cm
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


def test_designation_repeated_group_multiplies_the_count():
    # 2x2T12 = two groups of two T12 = 4 bars.
    d = parse_bar_designation("2x2T12")
    assert (d.count, d.diameter, d.spacing, d.repeat) == (2, 12, None, 2)
    assert d.total_count == 4


def test_designation_repeated_group_with_spacing():
    # 4x12T12@20 = four groups of 12 bars, T12 at 20 cm.
    d = parse_bar_designation("4x12T12@20")
    assert (d.count, d.diameter, d.spacing, d.repeat) == (12, 12, 20.0, 4)
    assert d.total_count == 48


def test_designation_ignores_parenthesized_notes():
    assert parse_bar_designation("3T20(T)").total_count == 3
    assert parse_bar_designation("14T32(B)") == parse_bar_designation("14T32")
    d = parse_bar_designation("6T12@25(ADD)")
    assert (d.count, d.diameter, d.spacing) == (6, 12, 25.0)
    # lowercase t, unicode multiplication sign and %%c diameter symbol
    d = parse_bar_designation("2×2t12")
    assert (d.total_count, d.diameter) == (4, 12)
    assert parse_bar_designation("%%c20").diameter == 20


def test_designation_repeat_without_group_count():
    d = parse_bar_designation("2xT12")
    assert d.count is None and d.diameter == 12 and d.repeat == 2
    assert d.total_count is None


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


def test_repeated_group_uses_per_group_count_against_the_dimension():
    # 4x12T12@20: 48 bars in total, one drawn group is 12 bars, so a 220 cm
    # dimension at 20 cm spacing (220/20 + 1 = 12) is consistent.
    row = _row(count=48, stated_count=48, repeat=4, spacing_cm=20.0,
               dim_cm=220.0)
    assert check_u_shape(row) == []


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


# ------------------------------------------------------------------ stirrups
def _stirrup_row(**kwargs) -> StirrupRow:
    # The sheet's legend row: 74T12@12.5 over a 910 cm dimension, L=460.
    base = dict(pos="1", count=74, stated_count=74, diameter=12, spacing_cm=12.5,
                length_cm=460.0, drawn_cm=135.0, legs_cm=(135.0, 85.0), dim_cm=910.0)
    base.update(kwargs)
    return StirrupRow(**base)


def test_stirrup_hook_is_the_rest_of_the_perimeter():
    # 2 * (135 + 85) = 440, the 20 cm left over is two 10 cm hooks.
    assert close(stirrup_hook_cm(460.0, (135.0, 85.0)), 10.0)
    assert close(stirrup_hook_cm(545.0, (127.0, 135.0)), 10.5)
    assert stirrup_hook_cm(None, (135.0, 85.0)) is None
    assert stirrup_hook_cm(460.0, (135.0,)) is None


def test_a_consistent_stirrup_row_has_no_issue():
    assert check_to_stirrup(_stirrup_row()) == []


def test_stirrup_count_disagreeing_with_the_dimension():
    issues = check_to_stirrup(_stirrup_row(count=74, stated_count=74, dim_cm=621.0))
    assert [i.check for i in issues] == ["count"]
    assert issues[0].severity == SEVERITY_ERROR
    assert issues[0].kind == "TO"
    assert "50.68" in issues[0].message


def test_stirrup_attribute_count_must_agree_with_DES1():
    issues = check_to_stirrup(_stirrup_row(count=51, stated_count=74))
    assert [i.check for i in issues] == ["attribute"]


def test_stirrup_L_shorter_than_the_closed_perimeter():
    # 2 * (135 + 85) = 440 cannot close inside L=430.
    issues = check_to_stirrup(_stirrup_row(length_cm=430.0))
    assert [i.check for i in issues] == ["length"]
    assert "shorter than" in issues[0].message and "440" in issues[0].message


def test_drawn_stirrup_strokes_must_match_the_first_leg():
    issues = check_to_stirrup(_stirrup_row(drawn_cm=120.0))
    assert [i.check for i in issues] == ["length"]
    assert "TO states a leg of 135" in issues[0].message


def test_drawn_stirrup_stroke_tolerance():
    assert check_to_stirrup(_stirrup_row(drawn_cm=134.0)) == []
    assert check_to_stirrup(_stirrup_row(drawn_cm=138.0)) == []
    assert [i.check for i in check_to_stirrup(_stirrup_row(drawn_cm=139.0))] == ["length"]


def test_stirrup_without_dimension_is_only_a_note():
    issues = check_to_stirrup(_stirrup_row(dim_cm=None))
    assert [i.check for i in issues] == ["geometry"]
    assert issues[0].severity == SEVERITY_WARNING


def test_stirrup_without_legs_is_only_a_note():
    issues = check_to_stirrup(_stirrup_row(legs_cm=()))
    assert [i.check for i in issues] == ["shape"]
    assert issues[0].severity == SEVERITY_WARNING


def test_stirrup_without_L_is_only_a_note():
    issues = check_to_stirrup(_stirrup_row(length_cm=None))
    assert [i.check for i in issues] == ["length"]
    assert issues[0].severity == SEVERITY_WARNING


def test_stirrup_block_without_drawn_strokes():
    issues = check_to_stirrup(_stirrup_row(drawn_cm=None))
    assert [i.check for i in issues] == ["collection"]
    assert issues[0].severity == SEVERITY_WARNING


def test_check_to_stirrups_over_many_rows():
    rows = [_stirrup_row(), _stirrup_row(count=74, stated_count=74, dim_cm=621.0),
            _stirrup_row()]
    assert [i.check for i in check_to_stirrups(rows)] == ["count"]


def test_cluster_strokes_groups_one_stirrups_bundle():
    # Four vertical strokes 7.5 cm apart, all 1.35 units long (TO135,85),
    # plus a second bundle 10 units away and a horizontal bundle below.
    vert = [((301.12 + 0.075 * k, 5.23, 301.12 + 0.075 * k, 6.58), 1.35)
            for k in range(4)]
    other = [((311.53 + 0.075 * k, 5.23, 311.53 + 0.075 * k, 6.58), 1.35)
             for k in range(4)]
    horiz = [((309.58, 7.26 + 0.075 * k, 310.93, 7.26 + 0.075 * k), 1.35)
             for k in range(4)]
    groups = cluster_strokes(vert + other + horiz)
    assert sorted(sorted(g) for g in groups) == [
        [0, 1, 2, 3], [4, 5, 6, 7], [8, 9, 10, 11]]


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
