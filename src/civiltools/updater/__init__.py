"""Fast updates for the pure-Python packages ``civiltools`` and ``etabs_api``.

The installed runtime (Python, Qt, numpy, OCC, ...) stays fixed; only these
two packages live under ``%LOCALAPPDATA%/civilTools/civilTools/pkgs`` and are
replaced by the in-app updater after downloading a signed manifest entry.
See :mod:`civiltools.updater.manifest`, :mod:`civiltools.updater.installer`
and :mod:`civiltools.updater.service`.
"""

from __future__ import annotations

from civiltools.updater.manifest import (
    Manifest,
    ManifestError,
    PackageRelease,
    UpdateError,
    available_updates,
    fetch_manifest,
    parse_manifest,
)
from civiltools.updater.service import (
    UpdateCheck,
    check_updates,
    startup_check,
    updates_base_url,
)
from civiltools.updater.versions import is_newer, version_key

__all__ = [
    "Manifest",
    "ManifestError",
    "PackageRelease",
    "UpdateCheck",
    "UpdateError",
    "available_updates",
    "check_updates",
    "fetch_manifest",
    "is_newer",
    "parse_manifest",
    "startup_check",
    "updates_base_url",
    "version_key",
]
