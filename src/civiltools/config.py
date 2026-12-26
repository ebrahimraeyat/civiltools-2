"""
Application-wide configuration and paths.

Uses ``platformdirs`` so data files go to the correct OS-specific
locations (AppData on Windows, ~/.config on Linux).
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from platformdirs import user_config_dir, user_data_dir

APP_NAME = "civilTools"
APP_AUTHOR = "civilTools"


def data_dir() -> Path:
    """Persistent data directory (licenses, cached results)."""
    p = Path(user_data_dir(APP_NAME, APP_AUTHOR))
    p.mkdir(parents=True, exist_ok=True)
    return p


def config_dir() -> Path:
    """Configuration directory (settings JSON)."""
    p = Path(user_config_dir(APP_NAME, APP_AUTHOR))
    p.mkdir(parents=True, exist_ok=True)
    return p


def resources_dir() -> Path:
    """Bundled resources (icons, fonts, templates).

    Works both in development (source tree) and in frozen builds.
    """
    import sys

    if getattr(sys, "frozen", False):
        # PyInstaller / Nuitka frozen bundle
        return Path(sys._MEIPASS) / "resources"  # type: ignore[attr-defined]
    # Development: relative to project root
    return Path(__file__).resolve().parent.parent.parent / "resources"


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

_SETTINGS_FILE = "settings.json"
SETTINGS_SCHEMA_VERSION = 1
MIN_REPORT_WORKERS = 1
MAX_REPORT_WORKERS = 16
SLAB_REBAR_BAR_SIZES = (
    "phi8",
    "phi10",
    "phi12",
    "phi14",
    "phi16",
    "phi18",
    "phi20",
    "phi22",
    "phi25",
)


def default_slab_rebar_drawing_values() -> dict:
    """Return a complete set of slab-rebar drawing parameters."""
    return {
        "layers": ["A"],
        "separate_layers": False,
        "top": True,
        "bottom": True,
        "apply_min_reinforcement": True,
        "min_fc": 30.0,
        "min_fy": 340.0,
        "min_bw": 12.0,
        "min_d": 27.0,
        "cover": 25.0,
        "continuous_top": 127.0,
        "continuous_bottom": 113.0,
        "region_threshold": 0.0,
        "min_area_threshold": 0.0,
        "extend_length": 0.0,
        "min_bar_length": 0.0,
        "allowed_bar_sizes": ["phi8", "phi10", "phi12"],
        "bar_priority": [
            "phi8",
            "phi10",
            "phi12",
            "phi14",
            "phi16",
            "phi18",
            "phi20",
            "phi22",
            "phi25",
        ],
        "single_size_only": True,
        "max_bars_per_region": 4,
        "auto_hook_at_boundary": True,
        "automatic_hook_length": True,
        "hook_length": 200.0,
        "support_zone": 300.0,
        "write_dxf": True,
        "write_summary": False,
        "open_output": True,
    }


def default_drawing_preferences() -> dict:
    """Return application-wide drawing defaults."""
    return {
        "active_slab_rebar_set": "Default",
        "slab_rebar_sets": [
            {"name": "Default", "values": default_slab_rebar_drawing_values()}
        ],
    }


def _default_report_sections() -> list[dict]:
    from civiltools.report.report_config import DEFAULT_SECTION_ORDER, SECTION_NAMES

    return [
        {
            "key": key,
            "title_en": SECTION_NAMES.get(key, {}).get("en", key),
            "title_fa": SECTION_NAMES.get(key, {}).get("fa", key),
            "included": True,
            "read_from_etabs": False,
        }
        for key in DEFAULT_SECTION_ORDER
    ]


def _default_settings() -> dict:
    return {
        "settings_schema_version": SETTINGS_SCHEMA_VERSION,
        "language": "fa",
        "theme": "fusion",
        "dark_theme": False,
        "show_busy_dialog": False,
        "confirm_delete_walls": True,
        "excel_header_enabled": False,
        "excel_header_image_path": "",
        "last_etabs_path": "",
        "report_format": "docx",
        "font_name": "B Nazanin",
        "recent_files": [],
        "webhook_url": "",
        "report": {
            "language": "en",
            "workers": min(4, os.cpu_count() or 4),
            "include_table_of_contents": True,
            "fallback_to_etabs_if_missing": True,
            "sections": _default_report_sections(),
            "company_name": "",
            "company_name_en": "",
            "company_name_fa": "",
            "company_logo_path": "",
            "engineer": "",
            "engineer_en": "",
            "engineer_fa": "",
            "custom_project_fields": [],
        },
        "drawing": default_drawing_preferences(),
    }


def default_report_preferences() -> dict:
    """Return a fresh copy of the application-wide report defaults."""
    return copy.deepcopy(_default_settings()["report"])


def _normalize_custom_field_entry(raw_field, index: int) -> dict[str, str] | None:
    if isinstance(raw_field, str):
        text = raw_field.strip()
        if not text:
            return None
        return {"key": text, "title_en": text, "title_fa": text}
    if not isinstance(raw_field, dict):
        return None

    title_en = str(raw_field.get("title_en", raw_field.get("en", "")) or "").strip()
    title_fa = str(raw_field.get("title_fa", raw_field.get("fa", "")) or "").strip()
    key = str(raw_field.get("key") or "").strip()

    if not title_en and title_fa:
        title_en = title_fa
    if not title_fa and title_en:
        title_fa = title_en
    if not title_en and not title_fa:
        return None
    if not key:
        key = title_en or title_fa or f"custom_field_{index + 1}"

    return {
        "key": key,
        "title_en": title_en,
        "title_fa": title_fa,
    }


def _normalize_report(raw_report) -> dict:
    defaults = _default_settings()["report"]
    report = copy.deepcopy(raw_report) if isinstance(raw_report, dict) else {}
    normalized = {**defaults, **{key: value for key, value in report.items() if key != "sections"}}

    try:
        workers = int(normalized["workers"])
    except (TypeError, ValueError):
        workers = defaults["workers"]
    normalized["workers"] = max(MIN_REPORT_WORKERS, min(MAX_REPORT_WORKERS, workers))
    if normalized.get("language") not in {"en", "fa", "both"}:
        normalized["language"] = defaults["language"]
    normalized["include_table_of_contents"] = bool(normalized["include_table_of_contents"])
    normalized["fallback_to_etabs_if_missing"] = bool(
        normalized["fallback_to_etabs_if_missing"]
    )
    company_name_legacy = str(normalized.get("company_name") or "")
    company_name_en = str(normalized.get("company_name_en") or "")
    company_name_fa = str(normalized.get("company_name_fa") or "")
    if not company_name_en and company_name_legacy:
        company_name_en = company_name_legacy
    if not company_name_fa and company_name_legacy:
        company_name_fa = company_name_legacy
    normalized["company_name_en"] = company_name_en
    normalized["company_name_fa"] = company_name_fa
    normalized["company_name"] = company_name_en or company_name_fa

    normalized["company_logo_path"] = str(normalized.get("company_logo_path") or "")
    engineer_legacy = str(normalized.get("engineer") or "")
    engineer_en = str(normalized.get("engineer_en") or "")
    engineer_fa = str(normalized.get("engineer_fa") or "")
    if not engineer_en and engineer_legacy:
        engineer_en = engineer_legacy
    if not engineer_fa and engineer_legacy:
        engineer_fa = engineer_legacy
    normalized["engineer_en"] = engineer_en
    normalized["engineer_fa"] = engineer_fa
    normalized["engineer"] = engineer_en or engineer_fa

    raw_custom_fields = normalized.get("custom_project_fields", [])
    custom_fields: list[dict[str, str]] = []
    seen_custom_keys: set[str] = set()
    if isinstance(raw_custom_fields, list):
        for index, raw_field in enumerate(raw_custom_fields):
            entry = _normalize_custom_field_entry(raw_field, index)
            if not entry:
                continue
            key = entry["key"]
            if key in seen_custom_keys:
                continue
            seen_custom_keys.add(key)
            custom_fields.append(entry)
    normalized["custom_project_fields"] = custom_fields

    default_sections = {section["key"]: section for section in defaults["sections"]}
    sections = []
    seen = set()
    raw_sections = report.get("sections", [])
    if isinstance(raw_sections, list):
        for raw_section in raw_sections:
            if not isinstance(raw_section, dict):
                continue
            key = raw_section.get("key")
            if not isinstance(key, str) or not key or key in seen:
                continue
            fallback = default_sections.get(
                key,
                {
                    "key": key,
                    "title_en": key,
                    "title_fa": key,
                    "included": True,
                    "read_from_etabs": False,
                },
            )
            sections.append(
                {
                    "key": key,
                    "title_en": str(raw_section.get("title_en") or fallback["title_en"]),
                    "title_fa": str(raw_section.get("title_fa") or fallback["title_fa"]),
                    "included": bool(raw_section.get("included", fallback["included"])),
                    "read_from_etabs": bool(
                        raw_section.get("read_from_etabs", fallback["read_from_etabs"])
                    ),
                }
            )
            seen.add(key)

    sections.extend(
        copy.deepcopy(section)
        for key, section in default_sections.items()
        if key not in seen
    )
    normalized["sections"] = sections
    return normalized


def _normalize_slab_rebar_values(raw_values) -> dict:
    defaults = default_slab_rebar_drawing_values()
    raw = raw_values if isinstance(raw_values, dict) else {}
    normalized = copy.deepcopy(defaults)

    boolean_keys = (
        "separate_layers",
        "top",
        "bottom",
        "apply_min_reinforcement",
        "single_size_only",
        "auto_hook_at_boundary",
        "automatic_hook_length",
        "write_dxf",
        "write_summary",
        "open_output",
    )
    for key in boolean_keys:
        if key in raw:
            normalized[key] = bool(raw[key])

    numeric_keys = (
        "min_fc",
        "min_fy",
        "min_bw",
        "min_d",
        "cover",
        "continuous_top",
        "continuous_bottom",
        "region_threshold",
        "min_area_threshold",
        "extend_length",
        "min_bar_length",
        "hook_length",
        "support_zone",
    )
    for key in numeric_keys:
        try:
            normalized[key] = float(raw.get(key, defaults[key]))
        except (TypeError, ValueError):
            normalized[key] = defaults[key]

    try:
        normalized["max_bars_per_region"] = int(
            raw.get("max_bars_per_region", defaults["max_bars_per_region"])
        )
    except (TypeError, ValueError):
        normalized["max_bars_per_region"] = defaults["max_bars_per_region"]

    layers = raw.get("layers", defaults["layers"])
    normalized["layers"] = (
        [layer for layer in ("A", "B", "Other") if layer in layers]
        if isinstance(layers, list)
        else defaults["layers"]
    )

    priority = raw.get("bar_priority", defaults["bar_priority"])
    if not isinstance(priority, list):
        priority = defaults["bar_priority"]
    normalized["bar_priority"] = [
        size for size in priority if size in SLAB_REBAR_BAR_SIZES
    ]
    normalized["bar_priority"].extend(
        size for size in SLAB_REBAR_BAR_SIZES if size not in normalized["bar_priority"]
    )

    allowed = raw.get("allowed_bar_sizes", defaults["allowed_bar_sizes"])
    normalized["allowed_bar_sizes"] = (
        [size for size in normalized["bar_priority"] if size in allowed]
        if isinstance(allowed, list)
        else defaults["allowed_bar_sizes"]
    )
    return normalized


def _normalize_drawing(raw_drawing) -> dict:
    raw = raw_drawing if isinstance(raw_drawing, dict) else {}
    normalized_sets = []
    seen_names = set()
    raw_sets = raw.get("slab_rebar_sets", [])
    if isinstance(raw_sets, list):
        for raw_set in raw_sets:
            if not isinstance(raw_set, dict):
                continue
            name = str(raw_set.get("name") or "").strip()
            name_key = name.casefold()
            if not name or name_key in seen_names:
                continue
            seen_names.add(name_key)
            normalized_sets.append(
                {
                    "name": name,
                    "values": _normalize_slab_rebar_values(raw_set.get("values")),
                }
            )

    if not normalized_sets and "slab_rebar_sets" not in raw:
        normalized_sets = default_drawing_preferences()["slab_rebar_sets"]

    names = {drawing_set["name"] for drawing_set in normalized_sets}
    active = str(raw.get("active_slab_rebar_set") or "").strip()
    if active not in names:
        active = normalized_sets[0]["name"] if normalized_sets else ""
    return {
        "active_slab_rebar_set": active,
        "slab_rebar_sets": normalized_sets,
    }


def _normalize_settings(raw_data) -> dict:
    defaults = _default_settings()
    raw = copy.deepcopy(raw_data) if isinstance(raw_data, dict) else {}
    normalized = {**defaults, **raw}
    normalized["show_busy_dialog"] = bool(normalized.get("show_busy_dialog", False))
    normalized["confirm_delete_walls"] = bool(
        normalized.get("confirm_delete_walls", True)
    )
    normalized["excel_header_enabled"] = bool(
        normalized.get("excel_header_enabled", False)
    )
    normalized["excel_header_image_path"] = str(
        normalized.get("excel_header_image_path") or ""
    )
    normalized["report"] = _normalize_report(raw.get("report"))
    normalized["drawing"] = _normalize_drawing(raw.get("drawing"))
    normalized["settings_schema_version"] = SETTINGS_SCHEMA_VERSION
    return normalized


class Settings:
    """Simple JSON-backed settings store."""

    def __init__(self, path: Path | str | None = None):
        self._path = Path(path) if path is not None else config_dir() / _SETTINGS_FILE
        self._data: dict = {}
        self.load()

    def load(self):
        raw_data = {}
        if self._path.exists():
            try:
                raw_data = json.loads(self._path.read_text("utf-8"))
            except (json.JSONDecodeError, OSError):
                raw_data = {}
        self._data = _normalize_settings(raw_data)
        if self._data != raw_data:
            self.save()

    def save(self):
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), "utf-8")

    def get(self, key: str, default=None):
        return self._data.get(key, default)

    def set(self, key: str, value):
        self.update({key: value})

    def update(self, values: dict) -> None:
        """Update multiple settings and persist them in one write."""
        self._data.update(copy.deepcopy(values))
        self._data = _normalize_settings(self._data)
        self.save()

    def __getitem__(self, key):
        return self._data[key]

    def __setitem__(self, key, value):
        self.set(key, value)


def excel_header_settings(path: Path | str | None = None) -> tuple[bool, str]:
    """Read the Excel header option straight from the settings JSON.

    Unlike :class:`Settings`, this does not normalize the whole settings
    document, which imports the report and ETABS command stack.  A standalone
    script run outside the app's Python environment may not be able to import
    that stack, and the Excel header option must still be readable there.
    Missing or unreadable settings files fall back to the disabled default.
    """
    settings_path = Path(path) if path is not None else config_dir() / _SETTINGS_FILE
    try:
        raw = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, ""
    if not isinstance(raw, dict):
        return False, ""
    return (
        bool(raw.get("excel_header_enabled", False)),
        str(raw.get("excel_header_image_path") or "").strip(),
    )
