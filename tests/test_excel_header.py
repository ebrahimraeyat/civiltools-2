"""Tests for the optional picture header added to Excel sheets."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from openpyxl import Workbook, load_workbook
from PIL import Image

from civiltools import excel_header
from civiltools.config import Settings

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _image(tmp_path: Path, name: str = "letterhead.jpg") -> Path:
    path = tmp_path / name
    Image.new("RGB", (200, 100), "white").save(path, format="JPEG", dpi=(100, 100))
    return path


def _workbook(path: Path) -> Workbook:
    wb = Workbook()
    ws = wb.active
    ws.title = "First"
    ws["A1"] = "hello"
    second = wb.create_sheet("Second")
    second["B2"] = "world"
    wb.save(path)
    return wb


def _parts(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def test_apply_excel_header_embeds_the_picture_on_every_sheet(tmp_path):
    target = tmp_path / "book.xlsx"
    _workbook(target)
    image = _image(tmp_path)

    assert excel_header.apply_excel_header(target, image) is True

    parts = _parts(target)
    assert parts["xl/media/excel_header.jpeg"] == image.read_bytes()
    assert "xl/drawings/vmlDrawing1.vml" in parts
    assert "xl/drawings/vmlDrawing2.vml" in parts
    assert "xl/worksheets/_rels/sheet1.xml.rels" in parts
    assert "xl/worksheets/_rels/sheet2.xml.rels" in parts
    content_types = parts["[Content_Types].xml"].decode("utf-8")
    assert 'Extension="vml"' in content_types
    assert 'Extension="jpeg"' in content_types

    for sheet in ("xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml"):
        root = ET.fromstring(parts[sheet])
        header = root.find(f"{{{MAIN_NS}}}headerFooter/{{{MAIN_NS}}}oddHeader")
        assert header is not None and header.text == "&C&G"
        legacy = root.find(f"{{{MAIN_NS}}}legacyDrawingHF")
        assert legacy is not None and legacy.attrib
    vml = parts["xl/drawings/vmlDrawing1.vml"].decode("utf-8")
    assert 'id="CH"' in vml
    assert "width:144.0pt" in vml and "height:72.0pt" in vml
    assert "letterhead" in vml

    loaded = load_workbook(target)
    assert loaded.sheetnames == ["First", "Second"]
    assert loaded["First"]["A1"].value == "hello"
    assert loaded["Second"]["B2"].value == "world"
    assert loaded["First"].oddHeader.center.text == "&G"


def test_apply_excel_header_is_idempotent(tmp_path):
    target = tmp_path / "book.xlsx"
    _workbook(target)
    image = _image(tmp_path)

    assert excel_header.apply_excel_header(target, image) is True
    assert excel_header.apply_excel_header(target, image) is True

    parts = _parts(target)
    vml_parts = [name for name in parts if name.endswith(".vml")]
    assert len(vml_parts) == 2
    assert parts["[Content_Types].xml"].decode("utf-8").count('Extension="vml"') == 1
    root = ET.fromstring(parts["xl/worksheets/sheet1.xml"])
    assert len(root.findall(f"{{{MAIN_NS}}}legacyDrawingHF")) == 1
    header = root.find(f"{{{MAIN_NS}}}headerFooter/{{{MAIN_NS}}}oddHeader")
    assert header.text == "&C&G"


def test_apply_excel_header_returns_false_when_disabled(tmp_path, monkeypatch):
    target = tmp_path / "book.xlsx"
    _workbook(target)
    monkeypatch.setattr(excel_header, "configured_header_image", lambda *a, **k: None)
    assert excel_header.apply_excel_header(target) is False
    assert "xl/drawings/vmlDrawing1.vml" not in _parts(target)


def test_save_workbook_skip_switch(tmp_path, monkeypatch):
    target = tmp_path / "book.xlsx"
    image = _image(tmp_path)
    monkeypatch.setattr(excel_header, "configured_header_image", lambda *a, **k: image)
    wb = Workbook()
    wb.active["A1"] = "x"
    excel_header.save_workbook(wb, target, header_image=False)
    assert "xl/drawings/vmlDrawing1.vml" not in _parts(target)


def test_save_workbook_uses_the_configured_image(tmp_path, monkeypatch):
    target = tmp_path / "book.xlsx"
    image = _image(tmp_path)
    monkeypatch.setattr(excel_header, "configured_header_image", lambda *a, **k: image)
    wb = Workbook()
    wb.active["A1"] = "x"
    excel_header.save_workbook(wb, target)
    assert "xl/drawings/vmlDrawing1.vml" in _parts(target)


def test_configured_header_image_respects_enabled_and_existing_file(tmp_path):
    image = _image(tmp_path)
    settings = Settings(path=tmp_path / "settings.json")

    assert excel_header.configured_header_image(settings) is None

    settings.update({
        "excel_header_enabled": True,
        "excel_header_image_path": str(image),
    })
    assert excel_header.configured_header_image(settings) == image

    settings.set("excel_header_enabled", False)
    assert excel_header.configured_header_image(settings) is None

    settings.update({
        "excel_header_enabled": True,
        "excel_header_image_path": str(tmp_path / "missing.jpg"),
    })
    assert excel_header.configured_header_image(settings) is None


def test_configured_header_image_reads_the_settings_json_directly(
    tmp_path, monkeypatch
):
    from civiltools import config

    image = _image(tmp_path)
    monkeypatch.setattr(config, "config_dir", lambda: tmp_path)
    (tmp_path / "settings.json").write_text(
        json.dumps(
            {
                "excel_header_enabled": True,
                "excel_header_image_path": str(image),
            }
        ),
        encoding="utf-8",
    )
    assert excel_header.configured_header_image() == image


def test_excel_header_settings_handles_missing_and_broken_files(tmp_path):
    from civiltools.config import excel_header_settings

    assert excel_header_settings(tmp_path / "missing.json") == (False, "")

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert excel_header_settings(broken) == (False, "")

    not_object = tmp_path / "list.json"
    not_object.write_text("[1, 2, 3]", encoding="utf-8")
    assert excel_header_settings(not_object) == (False, "")

    valid = tmp_path / "valid.json"
    valid.write_text(
        json.dumps(
            {
                "excel_header_enabled": True,
                "excel_header_image_path": "  C:/images/letter.jpg  ",
            }
        ),
        encoding="utf-8",
    )
    assert excel_header_settings(valid) == (True, "C:/images/letter.jpg")
