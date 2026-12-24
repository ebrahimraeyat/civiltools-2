"""Optional picture header for every Excel sheet produced by civilTools.

The application setting ``excel_header_enabled`` turns the feature on and
``excel_header_image_path`` selects the image file.  Exports call
:func:`save_workbook` (or :func:`apply_excel_header` after writing an xlsx
file themselves); the image is embedded as Excel's own page-header picture
(``oddHeader`` = ``&C&G``) on every worksheet, so it appears behind the cells
when the sheet is printed or viewed in Page Layout, exactly like a company
letterhead, and never shifts or covers the table cells.

The module works on the saved ``.xlsx`` package (zip + XML), has no Qt, COM,
or Excel dependency, and can be tested without AutoCAD or Excel running.
"""

from __future__ import annotations

import os
import posixpath
import re
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

#: Settings keys read by :func:`configured_header_image`.
SETTING_ENABLED = "excel_header_enabled"
SETTING_IMAGE_PATH = "excel_header_image_path"

_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"

_VML_REL_TYPE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/vmlDrawing"
)
_IMAGE_REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"

_CONTENT_TYPES = {
    "vml": "application/vnd.openxmlformats-officedocument.vmlDrawing",
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
    "png": "image/png",
    "bmp": "image/bmp",
    "gif": "image/gif",
    "tif": "image/tiff",
    "tiff": "image/tiff",
}
_FORMAT_EXTENSION = {
    "JPEG": "jpeg",
    "JPG": "jpeg",
    "PNG": "png",
    "BMP": "bmp",
    "GIF": "gif",
    "TIFF": "tiff",
}

#: Worksheet child order from the OOXML schema; headerFooter and
#: legacyDrawingHF must be inserted at their proper position.
_WORKSHEET_ORDER = (
    "sheetPr", "dimension", "sheetViews", "sheetFormatPr", "cols", "sheetData",
    "sheetCalcPr", "sheetProtection", "protectedRanges", "scenarios", "autoFilter",
    "sortState", "dataConsolidate", "customSheetViews", "mergeCells", "phoneticPr",
    "conditionalFormatting", "dataValidations", "hyperlinks", "printOptions",
    "pageMargins", "pageSetup", "headerFooter", "rowBreaks", "colBreaks",
    "customProperties", "cellWatches", "ignoredErrors", "smartTags", "drawing",
    "legacyDrawing", "legacyDrawingHF", "picture", "oleObjects", "controls",
    "webPublishItems", "tableParts", "extLst",
)

_VML_TEMPLATE = """<xml xmlns:v="urn:schemas-microsoft-com:vml"
 xmlns:o="urn:schemas-microsoft-com:office:office"
 xmlns:x="urn:schemas-microsoft-com:office:excel">
 <o:shapelayout v:ext="edit">
  <o:idmap v:ext="edit" data="1"/>
 </o:shapelayout><v:shapetype id="_x0000_t75" coordsize="21600,21600" o:spt="75"
  o:preferrelative="t" path="m@4@5l@4@11@9@11@9@5xe" filled="f" stroked="f">
  <v:stroke joinstyle="miter"/>
  <v:formulas>
   <v:f eqn="if lineDrawn pixelLineWidth 0"/>
   <v:f eqn="sum @0 1 0"/>
   <v:f eqn="sum 0 0 @1"/>
   <v:f eqn="prod @2 1 2"/>
   <v:f eqn="prod @3 21600 pixelWidth"/>
   <v:f eqn="prod @3 21600 pixelHeight"/>
   <v:f eqn="sum @0 0 1"/>
   <v:f eqn="prod @6 1 2"/>
   <v:f eqn="prod @7 21600 pixelWidth"/>
   <v:f eqn="sum @8 21600 0"/>
   <v:f eqn="prod @7 21600 pixelHeight"/>
   <v:f eqn="sum @10 21600 0"/>
  </v:formulas>
  <v:path o:extrusionok="f" gradientshapeok="t" o:connecttype="rect"/>
  <o:lock v:ext="edit" aspectratio="t"/>
 </v:shapetype><v:shape id="CH" o:spid="_x0000_s1025" type="#_x0000_t75"
  style='position:absolute;margin-left:0;margin-top:0;width:{width:.1f}pt;height:{height:.1f}pt;
  z-index:1'>
  <v:imagedata o:relid="rId1" o:title="{title}"/>
  <o:lock v:ext="edit" rotation="t"/>
 </v:shape></xml>"""

_RELS_TEMPLATE = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Relationships xmlns="{ns}">'
    '<Relationship Id="rId1" Type="{rel_type}" Target="{target}"/>'
    "</Relationships>"
)


def configured_header_image(settings: Any = None) -> Path | None:
    """Return the configured header image path when the option is on.

    *settings* defaults to reading the application settings JSON directly via
    :func:`civiltools.config.excel_header_settings` (no report/ETABS imports,
    so standalone scripts read it in any Python environment).  Returns
    ``None`` when the option is disabled, the path is empty, or the file does
    not exist.
    """
    if settings is None:
        try:
            from civiltools.config import excel_header_settings

            enabled, raw = excel_header_settings()
        except Exception:
            return None
        if not enabled or not raw:
            return None
    else:
        try:
            if not settings.get(SETTING_ENABLED, False):
                return None
            raw = str(settings.get(SETTING_IMAGE_PATH, "") or "").strip()
        except Exception:
            return None
        if not raw:
            return None
    path = Path(raw).expanduser()
    try:
        return path if path.is_file() else None
    except OSError:
        return None


def _image_payload(image_path: Path) -> tuple[bytes, str, float, float, str]:
    """Read image bytes, normalized extension, header size in points, title."""
    from PIL import Image

    with Image.open(image_path) as image:
        fmt = str(image.format or "").upper()
        width_px, height_px = image.size
        dpi = image.info.get("dpi") or (96.0, 96.0)
    extension = _FORMAT_EXTENSION.get(fmt)
    if not extension:
        extension = image_path.suffix.lower().lstrip(".")
        if extension == "jpg":
            extension = "jpeg"
    if isinstance(dpi, (int, float)):
        dpi_x = dpi_y = float(dpi)
    else:
        dpi_x = float(dpi[0]) if dpi and dpi[0] else 96.0
        dpi_y = float(dpi[1]) if len(dpi) > 1 and dpi[1] else dpi_x
    width_pt = width_px * 72.0 / dpi_x
    height_pt = height_px * 72.0 / dpi_y
    return image_path.read_bytes(), extension, width_pt, height_pt, image_path.stem


def _ensure_content_type(content_types: str, extension: str) -> str:
    if re.search(
        rf'<Default\b[^>]*\bExtension="{re.escape(extension)}"',
        content_types,
        re.IGNORECASE,
    ):
        return content_types
    content_type = _CONTENT_TYPES.get(extension.lower(), "application/octet-stream")
    default = f'<Default Extension="{extension}" ContentType="{content_type}"/>'
    return content_types.replace("</Types>", default + "</Types>")


def _add_relationship(rels_text: str | None, rel_type: str, target: str) -> tuple[str, str]:
    """Add a relationship, or reuse an existing one with the same type+target."""
    if rels_text and rel_type in rels_text:
        for match in re.finditer(r"<Relationship\b[^>]*/>", rels_text):
            element = match.group(0)
            if rel_type in element and f'Target="{target}"' in element:
                rel_id = re.search(r'\bId="([^"]+)"', element)
                if rel_id:
                    return rels_text, rel_id.group(1)
    existing_ids = set(re.findall(r'\bId="([^"]+)"', rels_text or ""))
    number = 1
    while f"rId{number}" in existing_ids:
        number += 1
    rel_id = f"rId{number}"
    relationship = (
        f'<Relationship Id="{rel_id}" Type="{rel_type}" Target="{target}"/>'
    )
    if rels_text:
        return rels_text.replace("</Relationships>", relationship + "</Relationships>"), rel_id
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<Relationships xmlns="{_PKG_REL_NS}">{relationship}</Relationships>'
    ), rel_id


def _insert_ordered(parent: ET.Element, child: ET.Element) -> None:
    tag = child.tag.split("}", 1)[-1]
    try:
        child_index = _WORKSHEET_ORDER.index(tag)
    except ValueError:
        parent.append(child)
        return
    for position, existing in enumerate(list(parent)):
        name = existing.tag.split("}", 1)[-1]
        if name in _WORKSHEET_ORDER and _WORKSHEET_ORDER.index(name) > child_index:
            parent.insert(position, child)
            return
    parent.append(child)


def _header_with_picture(text: str | None) -> str:
    value = text or ""
    if "&G" in value:
        return value
    if "&C" in value:
        return value.replace("&C", "&C&G", 1)
    return value + "&C&G"


def _vml_relationship_target(rels_text: str | None, rel_id: str | None) -> str | None:
    if not rels_text or not rel_id:
        return None
    for match in re.finditer(r"<Relationship\b[^>]*/>", rels_text):
        element = match.group(0)
        if f'Id="{rel_id}"' in element and _VML_REL_TYPE in element:
            target = re.search(r'Target="([^"]+)"', element)
            if target:
                return target.group(1)
    return None


def _update_worksheet_xml(
    xml_bytes: bytes,
    rel_id: str,
) -> bytes:
    ET.register_namespace("", _MAIN_NS)
    ET.register_namespace("r", _REL_NS)
    root = ET.fromstring(xml_bytes)
    header_footer = root.find(f"{{{_MAIN_NS}}}headerFooter")
    if header_footer is None:
        header_footer = ET.Element(f"{{{_MAIN_NS}}}headerFooter")
        _insert_ordered(root, header_footer)
    odd_header = header_footer.find(f"{{{_MAIN_NS}}}oddHeader")
    if odd_header is None:
        odd_header = ET.Element(f"{{{_MAIN_NS}}}oddHeader")
        header_footer.insert(0, odd_header)
    odd_header.text = _header_with_picture(odd_header.text)

    legacy = root.find(f"{{{_MAIN_NS}}}legacyDrawingHF")
    if legacy is None:
        legacy = ET.Element(f"{{{_MAIN_NS}}}legacyDrawingHF")
        _insert_ordered(root, legacy)
    legacy.set(f"{{{_REL_NS}}}id", rel_id)
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)


def _existing_vml_target(
    worksheet_xml: bytes, worksheet_rels: str | None
) -> tuple[str | None, str | None, str | None]:
    """Return ``(rel_id, target, vml_part_name)`` for an existing header picture."""
    try:
        root = ET.fromstring(worksheet_xml)
    except ET.ParseError:
        return None, None, None
    legacy = root.find(f"{{{_MAIN_NS}}}legacyDrawingHF")
    if legacy is None:
        return None, None, None
    rel_id = legacy.get(f"{{{_REL_NS}}}id")
    target = _vml_relationship_target(worksheet_rels, rel_id)
    if not target or not target.startswith("../drawings/"):
        return None, None, None
    vml_part = "xl/" + target[len("../"):]
    return rel_id, target, vml_part


def _vml_part_name(index: int) -> str:
    return f"xl/drawings/vmlDrawing{index}.vml"


def _normalize_media_extension(extension: str) -> str:
    return "jpeg" if extension == "jpg" else extension


def apply_excel_header(
    path: str | Path,
    image_path: str | Path | None = None,
    *,
    enabled: bool | None = None,
) -> bool:
    """Embed a picture in the print header of every worksheet of *path*.

    *image_path* ``None`` uses the application setting; pass ``False`` to
    disable the injection.  *enabled* ``False`` also disables it.  Returns
    ``True`` when the image was applied, ``False`` when disabled / no image
    is configured.
    """
    if enabled is False or image_path is False or image_path == "":
        return False
    if image_path is None:
        resolved = configured_header_image()
    else:
        resolved = Path(image_path).expanduser()
        if not resolved.is_file():
            raise FileNotFoundError(f"Excel header image not found: {resolved}")
    if resolved is None:
        return False
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"Excel workbook not found: {target}")

    payload, extension, width_pt, height_pt, title = _image_payload(resolved)
    extension = _normalize_media_extension(extension)
    media_name = f"excel_header.{extension}"
    media_part = f"xl/media/{media_name}"

    with zipfile.ZipFile(target, "r") as source:
        entries = {info.filename: source.read(info.filename) for info in source.infolist()}
        infos = {info.filename: info for info in source.infolist()}

    if "[Content_Types].xml" not in entries:
        raise ValueError(f"Not an .xlsx workbook (missing [Content_Types].xml): {target}")

    updates: dict[str, bytes] = {}
    new_parts: dict[str, bytes] = {}
    content_types = entries["[Content_Types].xml"].decode("utf-8")
    content_types = _ensure_content_type(content_types, extension)
    content_types = _ensure_content_type(content_types, "vml")
    updates["[Content_Types].xml"] = content_types.encode("utf-8")
    new_parts[media_part] = payload

    worksheet_names = [
        name
        for name in entries
        if re.match(r"xl/worksheets/[^/]+\.xml$", name)
    ]
    if not worksheet_names:
        raise ValueError(f"Workbook has no worksheets: {target}")

    existing_vml_numbers = [
        int(match.group(1))
        for name in entries
        for match in [re.match(r"xl/drawings/vmlDrawing(\d+)\.vml$", name)]
        if match
    ]
    next_vml_number = max(existing_vml_numbers, default=0) + 1

    image_title = xml_escape(title, {'"': "&quot;"})
    for worksheet_name in sorted(worksheet_names):
        base = posixpath.basename(worksheet_name)
        rels_name = f"xl/worksheets/_rels/{base}.rels"
        rels_text = entries.get(rels_name, b"").decode("utf-8") or None
        sheet_xml = entries[worksheet_name]
        rel_id, vml_target, vml_part = _existing_vml_target(sheet_xml, rels_text)
        if not vml_part:
            vml_part = _vml_part_name(next_vml_number)
            next_vml_number += 1
            vml_target = "../drawings/" + posixpath.basename(vml_part)
            rels_text, rel_id = _add_relationship(rels_text, _VML_REL_TYPE, vml_target)
            if rels_name in entries:
                updates[rels_name] = rels_text.encode("utf-8")
            else:
                new_parts[rels_name] = rels_text.encode("utf-8")
        updates[worksheet_name] = _update_worksheet_xml(sheet_xml, rel_id)

        new_parts[vml_part] = _VML_TEMPLATE.format(
            width=width_pt, height=height_pt, title=image_title
        ).encode("utf-8")
        vml_rels_part = (
            f"xl/drawings/_rels/{posixpath.basename(vml_part)}.rels"
        )
        new_parts[vml_rels_part] = _RELS_TEMPLATE.format(
            ns=_PKG_REL_NS,
            rel_type=_IMAGE_REL_TYPE,
            target=f"../media/{media_name}",
        ).encode("utf-8")

    # Rebuild the zip: keep existing order/attributes, replacing modified parts.
    temp_path = target.with_name(target.name + ".header.tmp")
    try:
        with zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED) as output:
            for name, info in infos.items():
                data = updates.get(name, new_parts.get(name, entries[name]))
                output.writestr(info, data)
            for name, data in new_parts.items():
                if name not in infos:
                    output.writestr(name, data)
        os.replace(temp_path, target)
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
    return True


def save_workbook(
    workbook: Any,
    path: str | Path,
    *,
    header_image: str | Path | bool | None = None,
    enabled: bool | None = None,
) -> Path:
    """Save an openpyxl/pandas workbook, then add the optional sheet header.

    Pass ``header_image=path`` to force an image for this save, ``False`` to
    skip it, or leave it ``None`` to use the application setting.
    """
    target = Path(path)
    workbook.save(str(target))
    if header_image is not False:
        apply_excel_header(target, header_image, enabled=enabled)
    return target
