"""Tests for the standalone per-Kk-rectangle listofer script."""
from __future__ import annotations

from openpyxl import Workbook

import floor_listofer as fl
from civiltools.building import listofer_summary


def test_summarize_region_collects_counts_lengths_and_weight():
    rows = [
        listofer_summary.PosSummaryRow(
            pos="1", count=10, diameter=12, length_cm=100.0, shape="TI"
        ),
        listofer_summary.PosSummaryRow(
            pos="2", count=5, diameter=20, length_cm=200.0, shape="TL40"
        ),
        listofer_summary.PosSummaryRow(
            pos="3", count=4, diameter=12, length_cm=50.0, shape="TI"
        ),
    ]
    region = fl.Region("A", 2, fl.KkRectangle("h1", 0.0, 0.0, 10.0, 10.0))
    summary = fl.summarize_region(region, 7, rows)

    assert (summary.floor, summary.block) == (2, "A")
    assert summary.block_count == 7
    assert summary.pos_count == 3
    assert summary.bar_count == 19
    assert summary.length_m == {12: 12.0, 20: 10.0}
    w12 = listofer_summary.unit_weight_kg_per_m(12)
    w20 = listofer_summary.unit_weight_kg_per_m(20)
    assert summary.weight_kg == {
        12: round(12.0 * w12, 2),
        20: round(10.0 * w20, 2),
    }
    assert summary.grand_weight_kg == round(
        round(12.0 * w12, 2) + round(10.0 * w20, 2), 2
    )


def test_summary_sheet_has_one_row_per_region_and_total_row():
    summaries = [
        fl.RegionSummary(
            floor=-1,
            block="ALL",
            block_count=3,
            pos_count=2,
            bar_count=10,
            length_m={12: 10.0, 20: 20.0},
            weight_kg={12: 8.88, 20: 49.38},
            grand_weight_kg=58.26,
        ),
        fl.RegionSummary(
            floor=0,
            block="A",
            block_count=2,
            pos_count=1,
            bar_count=5,
            length_m={12: 5.0, 20: 0.0},
            weight_kg={12: 4.44, 20: 0.0},
            grand_weight_kg=4.44,
        ),
    ]
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    fl._write_summary_sheet(ws, summaries, [12, 20])

    assert [ws.cell(row=1, column=c).value for c in range(1, 12)] == [
        "Floor", "Block", "Rebar Blocks", "POS", "Total Bars",
        "T12 (m)", "T20 (m)", "T12 (kg)", "T20 (kg)",
        "TOTAL LENGTH (m)", "TOTAL WEIGHT (Kg)",
    ]
    assert [ws.cell(row=2, column=c).value for c in range(1, 12)] == [
        -1, "ALL", 3, 2, 10, 10.0, 20.0, 8.88, 49.38, 30.0, 58.26,
    ]
    assert [ws.cell(row=3, column=c).value for c in range(1, 12)] == [
        0, "A", 2, 1, 5, 5.0, 0.0, 4.44, 0.0, 5.0, 4.44,
    ]
    assert ws.cell(row=4, column=1).value == "TOTAL"
    assert ws.cell(row=4, column=2).value == "2 regions"
    assert [ws.cell(row=4, column=c).value for c in range(3, 12)] == [
        5, 3, 15, 15.0, 20.0, 13.32, 49.38, 35.0, 62.7,
    ]
