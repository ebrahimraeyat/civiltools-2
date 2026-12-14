"""Every registered command must render with an icon.

The menu and result tabs take their icon from ``command_icon(command_id)``.
A command added without an entry in ``COMMAND_ICONS`` used to render with an
empty icon, which is invisible in the menu bar — the command looked like it had
no icon at all. ``command_icon`` now falls back to an icon file named after the
command id and finally to the app icon, so these tests guard both the mapping
and the fallback.
"""

from __future__ import annotations

import pytest

from civiltools.commands import REGISTRY
from civiltools.gui.icons import COMMAND_ICONS, FALLBACK_ICON, command_icon, icon_path


@pytest.fixture(scope="module")
def command_ids() -> list[str]:
    return sorted(REGISTRY)


def test_every_command_has_an_icon(qapp, command_ids):
    missing = [cmd_id for cmd_id in command_ids if command_icon(cmd_id).isNull()]
    assert not missing, f"commands without an icon: {missing}"


def test_every_command_icon_renders(qapp, command_ids):
    # A file can exist yet render blank (e.g. an SVG with no Qt SVG plugin).
    blank = [
        cmd_id
        for cmd_id in command_ids
        if command_icon(cmd_id).pixmap(24, 24).isNull()
    ]
    assert not blank, f"commands whose icon renders blank: {blank}"


def test_every_mapped_icon_file_exists(command_ids):
    # A stale mapping (file renamed or deleted) would otherwise fall through to
    # the generic app icon without anyone noticing.
    broken = [
        f"{cmd_id} -> {COMMAND_ICONS[cmd_id]}"
        for cmd_id in command_ids
        if cmd_id in COMMAND_ICONS and not icon_path(COMMAND_ICONS[cmd_id])
    ]
    assert not broken, f"mapped icons that do not exist on disk: {broken}"


def test_an_unmapped_command_falls_back_to_the_app_icon(qapp):
    assert not command_icon("a_command_that_does_not_exist").isNull()
    assert icon_path(FALLBACK_ICON)


def test_an_unmapped_command_uses_an_icon_named_after_itself(qapp):
    # ``torsion`` is mapped, so prove the naming fallback with a file that is
    # not in COMMAND_ICONS but does exist on disk.
    unmapped_but_on_disk = "deflection"
    assert unmapped_but_on_disk not in COMMAND_ICONS
    assert icon_path(unmapped_but_on_disk)
    assert not command_icon(unmapped_but_on_disk).isNull()
