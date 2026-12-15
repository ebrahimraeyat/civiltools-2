"""Version parsing and comparison for updatable packages.

Handles the versions used by civilTools and etabs_api: ``1.2``, ``1.2.0``,
``1.0.0a1`` (the project's alpha style) and ``1.0.0-alpha.1``. Pre-release
versions sort before the matching final release, and trailing zeros are
ignored (``1.2`` equals ``1.2.0``).
"""

from __future__ import annotations

import re

_VERSION_RE = re.compile(r"^[vV]?(\d+(?:\.\d+)*)(.*)$")
_SUFFIX_RE = re.compile(
    r"^[.\-_ ]?(alpha|a|beta|b|rc|c|pre|dev|post|final)?[.\-_ ]?(\d*)$",
    re.IGNORECASE,
)
_PRE_RANK = {
    "dev": -4,
    "alpha": -3,
    "a": -3,
    "beta": -2,
    "b": -2,
    "rc": -1,
    "c": -1,
    "pre": -1,
    "": 0,
    "final": 0,
    "post": 1,
}


def parse_version(version: str) -> tuple[tuple[int, ...], int, int]:
    """Split *version* into a comparable key."""
    text = str(version).strip()
    match = _VERSION_RE.match(text)
    if not match:
        raise ValueError(f"invalid version: {version!r}")
    release = tuple(int(part) for part in match.group(1).split("."))
    rest = match.group(2).strip()
    pre_rank = 0
    pre_num = 0
    if rest:
        suffix = _SUFFIX_RE.match(rest)
        if not suffix:
            raise ValueError(f"invalid version: {version!r}")
        label = (suffix.group(1) or "").lower()
        pre_rank = _PRE_RANK[label]
        pre_num = int(suffix.group(2) or 0)
    return release, pre_rank, pre_num


def version_key(version: str) -> tuple[tuple[int, ...], int, int]:
    """Return a tuple that orders versions the way people expect."""
    release, pre_rank, pre_num = parse_version(version)
    if len(release) < 4:
        release = release + (0,) * (4 - len(release))
    return release, pre_rank, pre_num


def is_newer(candidate: str, current: str) -> bool:
    """Whether *candidate* is strictly newer than *current*.

    An empty or unparseable *current* counts as older, so a fresh install
    with no recorded version still receives the manifest version.
    """
    if not str(current).strip():
        return True
    try:
        return version_key(candidate) > version_key(current)
    except ValueError:
        return True
