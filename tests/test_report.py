"""
Tests for the report module.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
import io

import pandas as pd
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Inches

from civiltools.report.data_extractor import ReportData
from civiltools.report.docx_report import (
    _add_image,
    _build_earthquake_formula_rows,
    _latex_to_inline_text,
    _section_columns_100_30,
    create_docx_report,
)
from civiltools.report.latex_str import (
    earthquake_c_with_values,
    earthquake_formula,
    full_earthquake_calculation,
)
from civiltools.report.report_config import ReportConfig
from civiltools.report.report_generator import ReportGenerator
from civiltools.report.strings import S, get_all_strings, get_string


class TestStrings:
    def test_get_persian(self):
        assert get_string("DEAD", "fa") == "بار مرده"

    def test_get_english(self):
        assert get_string("DEAD", "en") == "Dead Load"

    def test_unknown_key(self):
        assert get_string("NONEXISTENT") == "NONEXISTENT"

    def test_accessor(self):
        assert S.EX["fa"] == "بار زلزله در جهت X"
        assert S.EX["en"] == "Earthquake Load in X Direction"

    def test_all_strings(self):
        all_fa = get_all_strings("fa")
        assert isinstance(all_fa, dict)
        assert len(all_fa) > 50


class TestReportConfig:
    def test_defaults(self):
        config = ReportConfig()
        assert config.language == "fa"
        assert config.output_format == "docx"
        assert config.is_rtl

    def test_active_sections(self):
        config = ReportConfig(disabled_sections=["drift"])
        assert "drift" not in config.active_sections
        assert "project_info" in config.active_sections

    def test_serialization(self):
        config = ReportConfig(language="en", output_format="pdf")
        d = config.to_dict()
        restored = ReportConfig.from_dict(d)
        assert restored.language == "en"
        assert restored.output_format == "pdf"

    def test_serialization_round_trips_project_and_company_fields(self):
        config = ReportConfig(
            client_name="Acme Corp",
            client_name_en="Acme Corp",
            client_name_fa="اکمه",
            project_number="P-123",
            project_name_override="Tower A",
            project_name_override_en="Tower A",
            project_name_override_fa="برج آ",
            custom_project_field_values={"Contract No.": "C-9"},
            custom_project_field_labels={
                "Contract No.": {"en": "Contract No.", "fa": "شماره قرارداد"}
            },
            company_name="Acme Engineering",
            company_name_en="Acme Engineering",
            company_name_fa="مهندسی اکمه",
            company_logo_path="G:/logo.png",
            engineer="Jane Doe",
            engineer_en="Jane Doe",
            engineer_fa="جین دو",
        )
        restored = ReportConfig.from_dict(config.to_dict())
        assert restored.client_name == "Acme Corp"
        assert restored.client_name_en == "Acme Corp"
        assert restored.client_name_fa == "اکمه"
        assert restored.project_number == "P-123"
        assert restored.project_name_override == "Tower A"
        assert restored.project_name_override_en == "Tower A"
        assert restored.project_name_override_fa == "برج آ"
        assert restored.custom_project_field_values == {"Contract No.": "C-9"}
        assert restored.custom_project_field_labels == {
            "Contract No.": {"en": "Contract No.", "fa": "شماره قرارداد"}
        }
        assert restored.company_name == "Acme Engineering"
        assert restored.company_name_en == "Acme Engineering"
        assert restored.company_name_fa == "مهندسی اکمه"
        assert restored.company_logo_path == "G:/logo.png"
        assert restored.engineer == "Jane Doe"
        assert restored.engineer_en == "Jane Doe"
        assert restored.engineer_fa == "جین دو"

    def test_save_load(self):
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            path = Path(f.name)
        config = ReportConfig(language="both")
        config.save(path)
        loaded = ReportConfig.load(path)
        assert loaded.language == "both"
        path.unlink()


class TestReportGenerator:
    def test_generates_docx_only(self, monkeypatch, tmp_path):
        data = ReportData(project_name="Test Building")
        written_paths = []

        monkeypatch.setattr(
            "civiltools.report.report_generator.extract_report_data",
            lambda *args, **kwargs: data,
        )

        def write_docx(report_data, config, output_path):
            written_paths.append((report_data, config, output_path))
            Path(output_path).write_bytes(b"docx")

        monkeypatch.setattr(
            "civiltools.report.docx_report.create_docx_report",
            write_docx,
        )

        generator = ReportGenerator(
            etabs=object(),
            config=ReportConfig(output_format="docx"),
            output_dir=tmp_path,
        )
        docx_path, pdf_path = generator.generate()

        assert Path(docx_path) == tmp_path / "Test_Building_report.docx"
        assert pdf_path == ""
        assert written_paths == [(data, generator.config, Path(docx_path))]


def test_100_30_section_contains_clause_text_and_result():
    data = ReportData(
        columns_100_30_data=pd.DataFrame({"UniqueName": ["C1"], "Result": [False]})
    )
    doc = Document()

    _section_columns_100_30(doc, data, "en")

    text = "\n".join(paragraph.text for paragraph in doc.paragraphs)
    assert "Clause 4-1-3" in text
    assert "100%-30%" in text
    assert "1 column(s) require" in text


def test_custom_english_title_replaces_only_section_h1(tmp_path):
    output = tmp_path / "custom-title.docx"
    data = ReportData(
        project_name="Test",
        columns_100_30_data=pd.DataFrame({"UniqueName": ["C1"], "Result": [False]}),
    )
    config = ReportConfig(
        language="en",
        section_order=["columns_100_30"],
        include_table_of_contents=False,
        section_titles={
            "columns_100_30": {
                "en": "Custom Orthogonal Seismic Check",
                "fa": "کنترل سفارشی زلزله",
            }
        },
    )

    create_docx_report(data, config, output)

    document = Document(output)
    headings = [
        paragraph.text
        for paragraph in document.paragraphs
        if paragraph.style.name == "Heading 1"
    ]
    body = "\n".join(paragraph.text for paragraph in document.paragraphs)
    assert headings == ["Custom Orthogonal Seismic Check"]
    assert "Clause 4-1-3" in body


def test_custom_persian_title_is_used_for_section_h1(tmp_path):
    output = tmp_path / "custom-title-fa.docx"
    data = ReportData(
        project_name="Test",
        columns_100_30_data=pd.DataFrame({"UniqueName": ["C1"], "Result": [True]}),
    )
    config = ReportConfig(
        language="fa",
        section_order=["columns_100_30"],
        include_table_of_contents=False,
        section_titles={
            "columns_100_30": {
                "en": "Custom Orthogonal Seismic Check",
                "fa": "کنترل سفارشی زلزله",
            }
        },
    )

    create_docx_report(data, config, output)

    document = Document(output)
    headings = [
        paragraph.text
        for paragraph in document.paragraphs
        if paragraph.style.name == "Heading 1"
    ]
    assert headings == ["کنترل سفارشی زلزله"]
    heading = next(
        paragraph for paragraph in document.paragraphs if paragraph.style.name == "Heading 1"
    )
    assert "w:bidi" in heading._p.xml


def test_title_page_embeds_3d_model_image_when_present(tmp_path):
    output = tmp_path / "with-3d-image.docx"
    # Minimal valid 1x1 PNG so python-docx accepts it as a real image.
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    data = ReportData(
        project_name="Test",
        model_3d_image=png_bytes,
    )
    config = ReportConfig(section_order=[], include_table_of_contents=False)

    create_docx_report(data, config, output)

    document = Document(output)
    assert len(document.inline_shapes) == 1


def test_title_page_has_no_image_when_3d_render_unavailable(tmp_path):
    output = tmp_path / "without-3d-image.docx"
    data = ReportData(project_name="Test", model_3d_image=None)
    config = ReportConfig(section_order=[], include_table_of_contents=False)

    create_docx_report(data, config, output)

    document = Document(output)
    assert len(document.inline_shapes) == 0


def test_report_uses_a4_page_size_by_default(tmp_path):
    output = tmp_path / "a4-default.docx"
    data = ReportData(project_name="Test")
    config = ReportConfig(section_order=[], include_table_of_contents=False)

    create_docx_report(data, config, output)

    document = Document(output)
    section = document.sections[0]
    assert abs(section.page_width - Cm(21.0)) <= 400
    assert abs(section.page_height - Cm(29.7)) <= 400


def test_story_plan_image_width_fits_printable_page_area(tmp_path):
    output = tmp_path / "story-plan-fits-a4.docx"
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    data = ReportData(
        project_name="Test",
        stories=["Story1"],
        story_plan_images={"Story1": png_bytes},
    )
    config = ReportConfig(
        section_order=["story_plans"],
        include_table_of_contents=False,
        page_size="A4",
    )

    create_docx_report(data, config, output)

    document = Document(output)
    assert len(document.inline_shapes) == 1
    shape_width = document.inline_shapes[0].width
    section = document.sections[0]
    printable_width = section.page_width - section.left_margin - section.right_margin
    assert shape_width <= printable_width


def test_add_image_respects_max_height_with_safety_margin():
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    doc = Document()

    _add_image(
        doc,
        png_bytes,
        width_inches=10.0,
        max_height_inches=2.0,
        safety_margin_inches=0.25,
    )

    shape = doc.inline_shapes[0]
    assert shape.height <= Inches(1.75)


def test_story_plan_image_height_fits_printable_page_area(tmp_path):
    output = tmp_path / "story-plan-height-fits-a4.docx"

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(2.0, 20.0))
    ax.plot([0, 1], [0, 1])
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", dpi=100)
    plt.close(fig)
    buffer.seek(0)

    data = ReportData(
        project_name="Test",
        stories=["Story1"],
        story_plan_images={"Story1": buffer.read()},
    )
    config = ReportConfig(
        section_order=["story_plans"],
        include_table_of_contents=False,
        page_size="A4",
    )

    create_docx_report(data, config, output)

    document = Document(output)
    shape = document.inline_shapes[0]
    section = document.sections[0]
    printable_height = section.page_height - section.top_margin - section.bottom_margin
    assert shape.height <= printable_height


def test_story_plan_images_are_center_aligned(tmp_path):
    output = tmp_path / "story-plan-centered.docx"
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    data = ReportData(
        project_name="Test",
        stories=["Story1"],
        story_plan_images={"Story1": png_bytes},
    )
    config = ReportConfig(section_order=["story_plans"], include_table_of_contents=False)

    create_docx_report(data, config, output)

    document = Document(output)
    drawing_paragraphs = [p for p in document.paragraphs if "w:drawing" in p._p.xml]
    assert drawing_paragraphs
    assert drawing_paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.CENTER


def test_area_load_section_skips_load_set_tables(tmp_path):
    output = tmp_path / "area-load-no-table.docx"
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    data = ReportData(
        stories=["Story1"],
        area_load_images={"Story1": png_bytes},
        area_data={
            "Story1": [
                {
                    "unique_name": "A1",
                    "label": "A1",
                    "vertices": [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)],
                    "load_set": "Load Set 1",
                }
            ]
        },
    )
    config = ReportConfig(section_order=["area_loads"], include_table_of_contents=False)

    create_docx_report(data, config, output)

    document = Document(output)
    assert len(document.tables) == 0


def test_earthquake_formula_uses_empirical_period_value_for_t_emp_row():
    params = {
        "A": 0.3,
        "I": 1.0,
        "Rx": 7.0,
        "Tx": 1.2500,
        "Tx_exp": 1.0000,
        "Tx_an": 1.6000,
        "Tx_design": 1.2500,
        "B1x": 2.5,
        "Nx": 1.0,
        "Bx": 2.5,
        "Kx": 1.0,
        "Cx": 0.1071,
        "alpha": 0.07,
        "beta": 0.75,
        "H": 10.0,
        "soil_type": "III",
        "T0": 0.15,
        "Ts": 0.70,
        "S": 1.75,
        "S0": 1.75,
        "risk_level": 3,
    }

    rows = _build_earthquake_formula_rows(params, "x")
    empirical_row = rows[0]

    assert empirical_row[0] == "Empirical period T_emp"
    assert "1.0000" in empirical_row[2]
    assert "1.2500" not in empirical_row[2]


def test_design_period_formula_keeps_max_and_min_operators():
    rendered = _latex_to_inline_text(
        r"T = \max(0.5858,\;\min(1.0710,\;1.25 \times 0.5858))"
    )

    assert rendered == "T = max(0.5858, min(1.0710, 1.25 × 0.5858))"


def test_project_and_company_info_tables_render_expected_values(tmp_path):
    output = tmp_path / "project-company-info.docx"
    data = ReportData(
        project_name="Tower A",
        client_name="Acme Corp",
        project_number="P-123",
        custom_project_fields={"Contract No.": "C-9"},
        company_name="Acme Engineering",
        engineer="Jane Doe",
    )
    config = ReportConfig(section_order=[], include_table_of_contents=False)

    create_docx_report(data, config, output)

    document = Document(output)
    cell_texts = [
        [cell.text for cell in row.cells] for table in document.tables for row in table.rows
    ]
    assert [get_string("CLIENT_NAME", "fa"), "Acme Corp"] in cell_texts
    assert [get_string("PROJECT_NAME", "fa"), "Tower A"] in cell_texts
    assert [get_string("PROJECT_NUMBER", "fa"), "P-123"] in cell_texts
    assert ["Contract No.", "C-9"] in cell_texts
    assert [get_string("COMPANY_NAME", "fa"), "Acme Engineering"] in cell_texts
    assert [get_string("ENGINEER", "fa"), "Jane Doe"] in cell_texts


def test_custom_project_field_label_follows_report_language(tmp_path):
    output_fa = tmp_path / "project-field-fa.docx"
    output_en = tmp_path / "project-field-en.docx"
    data = ReportData(
        project_name="Tower A",
        custom_project_fields={"contract_no": "C-9"},
        custom_project_field_labels={
            "contract_no": {"en": "Contract No.", "fa": "شماره قرارداد"}
        },
    )

    create_docx_report(
        data,
        ReportConfig(language="fa", section_order=[], include_table_of_contents=False),
        output_fa,
    )
    create_docx_report(
        data,
        ReportConfig(language="en", section_order=[], include_table_of_contents=False),
        output_en,
    )

    fa_doc = Document(output_fa)
    en_doc = Document(output_en)
    fa_cells = [[cell.text for cell in row.cells] for table in fa_doc.tables for row in table.rows]
    en_cells = [[cell.text for cell in row.cells] for table in en_doc.tables for row in table.rows]
    assert ["شماره قرارداد", "C-9"] in fa_cells
    assert ["Contract No.", "C-9"] in en_cells


def test_fixed_metadata_values_follow_report_language(tmp_path):
    output_fa = tmp_path / "fixed-meta-fa.docx"
    output_en = tmp_path / "fixed-meta-en.docx"

    data_fa = ReportData(project_name="fallback")
    data_en = ReportData(project_name="fallback")
    config_fa = ReportConfig(
        language="fa",
        section_order=[],
        include_table_of_contents=False,
        client_name_en="Client EN",
        client_name_fa="کارفرما FA",
        project_name_override_en="Project EN",
        project_name_override_fa="پروژه FA",
        project_number="P-123",
        company_name_en="Company EN",
        company_name_fa="شرکت FA",
        engineer_en="Engineer EN",
        engineer_fa="مهندس FA",
    )
    config_en = ReportConfig(
        language="en",
        section_order=[],
        include_table_of_contents=False,
        client_name_en="Client EN",
        client_name_fa="کارفرما FA",
        project_name_override_en="Project EN",
        project_name_override_fa="پروژه FA",
        project_number="P-123",
        company_name_en="Company EN",
        company_name_fa="شرکت FA",
        engineer_en="Engineer EN",
        engineer_fa="مهندس FA",
    )

    from civiltools.report.data_extractor import _extract_report_metadata

    _extract_report_metadata(config_fa, data_fa)
    _extract_report_metadata(config_en, data_en)
    create_docx_report(data_fa, config_fa, output_fa)
    create_docx_report(data_en, config_en, output_en)

    fa_doc = Document(output_fa)
    en_doc = Document(output_en)
    fa_cells = [[cell.text for cell in row.cells] for table in fa_doc.tables for row in table.rows]
    en_cells = [[cell.text for cell in row.cells] for table in en_doc.tables for row in table.rows]

    assert [get_string("CLIENT_NAME", "fa"), "کارفرما FA"] in fa_cells
    assert [get_string("PROJECT_NAME", "fa"), "پروژه FA"] in fa_cells
    assert [get_string("COMPANY_NAME", "fa"), "شرکت FA"] in fa_cells
    assert [get_string("ENGINEER", "fa"), "مهندس FA"] in fa_cells

    assert [get_string("CLIENT_NAME", "en"), "Client EN"] in en_cells
    assert [get_string("PROJECT_NAME", "en"), "Project EN"] in en_cells
    assert [get_string("COMPANY_NAME", "en"), "Company EN"] in en_cells
    assert [get_string("ENGINEER", "en"), "Engineer EN"] in en_cells


def test_project_and_company_info_tables_skipped_when_empty(tmp_path):
    output = tmp_path / "project-company-info-empty.docx"
    data = ReportData()
    config = ReportConfig(section_order=[], include_table_of_contents=False)

    create_docx_report(data, config, output)

    document = Document(output)
    assert len(document.tables) == 0


def test_company_logo_renders_below_company_table(tmp_path):
    output = tmp_path / "company-logo.docx"
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    data = ReportData(project_name="Tower A", company_logo_image=png_bytes)
    config = ReportConfig(section_order=[], include_table_of_contents=False)

    create_docx_report(data, config, output)

    document = Document(output)
    assert len(document.inline_shapes) == 1
    company_table = document.tables[-1]
    assert get_string("COMPANY_LOGO", "fa") not in {
        cell.text for row in company_table.rows for cell in row.cells
    }
    assert "w:drawing" not in company_table._element.xml
    assert any("w:drawing" in paragraph._p.xml for paragraph in document.paragraphs)


def test_running_header_populated_with_company_and_engineer(tmp_path):
    output = tmp_path / "running-header.docx"
    data = ReportData(
        project_name="Tower A",
        company_name="Acme Engineering",
        engineer="Jane Doe",
    )
    config = ReportConfig(section_order=[], include_table_of_contents=False)

    create_docx_report(data, config, output)

    document = Document(output)
    section = document.sections[0]
    assert section.different_first_page_header_footer is True
    header_text = section.header._element.xml
    assert "Acme Engineering" in header_text
    assert "Jane Doe" in header_text


def test_running_header_untouched_when_no_company_info(tmp_path):
    output = tmp_path / "running-header-empty.docx"
    data = ReportData(project_name="Tower A")
    config = ReportConfig(section_order=[], include_table_of_contents=False)

    create_docx_report(data, config, output)

    document = Document(output)
    section = document.sections[0]
    assert not section.header.tables


class TestLatexStr:
    def test_generic_formula(self):
        assert "C" in earthquake_formula
        assert "\\frac" in earthquake_formula

    def test_c_with_values(self):
        result = earthquake_c_with_values(0.3, 2.5, 1.0, 7.0, 0.1071)
        assert "0.3" in result
        assert "7.0" in result

    def test_full_calculation(self):
        params = {
            "A": 0.3, "I": 1.0, "Rx": 7.0, "Ry": 7.0,
            "Tx": 0.5, "Tx_an": 0.6, "Tx_design": 0.5,
            "B1x": 2.5, "Nx": 1.0, "Bx": 2.5, "Kx": 1.0, "Cx": 0.1071,
            "alpha": 0.07, "beta": 0.75, "H": 10.0,
            "soil_type": "III", "T0": 0.15, "Ts": 0.70,
            "S": 1.75, "S0": 1.75, "risk_level": 3,
        }
        steps = full_earthquake_calculation(params, "x")
        assert len(steps) == 10
        assert all(isinstance(s, tuple) and len(s) == 2 for s in steps)
