"""Guard the frozen build against dialogs it cannot see.

PyInstaller finds imports by reading the code. A command's ``dialog_class`` is
a string that ``main_window`` resolves with ``importlib`` at click time, so
those modules are only bundled because ``build/build_pyinstaller.py`` collects
the whole ``civiltools.gui.dialogs`` package. A dialog placed anywhere else
would ship missing and fail only when the user clicked the menu item.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BUILD_SCRIPT_DIR = PROJECT_ROOT / "build"


COLLECTED_PACKAGES = ("civiltools.commands", "civiltools.gui.dialogs")


def test_every_command_dialog_lives_in_a_collected_package():
    from civiltools.commands import REGISTRY

    missing = [
        f"{cmd.command_id}: {cmd.dialog_class}"
        for cmd in REGISTRY.values()
        if cmd.dialog_class
        and not cmd.dialog_class.startswith(COLLECTED_PACKAGES)
    ]
    assert not missing, (
        "These commands point at a dialog outside the packages the build collects "
        f"({COLLECTED_PACKAGES}): {missing}"
    )


def test_build_script_collects_the_dialog_and_command_packages():
    """Read the build script's package list without importing PyInstaller."""
    source = (BUILD_SCRIPT_DIR / "build_pyinstaller.py").read_text(encoding="utf-8")

    assert '"civiltools.commands"' in source
    assert '"civiltools.gui.dialogs"' in source
    assert "collect_submodules" in source


def test_dialog_class_strings_resolve():
    """A typo in dialog_class would only surface on a click in the frozen app."""
    import importlib

    from civiltools.commands import REGISTRY

    broken = []
    for cmd in REGISTRY.values():
        if not cmd.dialog_class:
            continue
        module_path, class_name = cmd.dialog_class.rsplit(".", 1)
        try:
            module = importlib.import_module(module_path)
            getattr(module, class_name)
        except Exception as exc:  # noqa: BLE001 - the point is to report any failure
            broken.append(f"{cmd.command_id}: {cmd.dialog_class} -> {exc}")
    assert not broken, broken


def test_the_build_script_is_importable_without_running_a_build():
    """Importing it must not execute a build; it is checked from tests."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "build_pyinstaller_under_test", BUILD_SCRIPT_DIR / "build_pyinstaller.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)

    assert module.ENTRY_POINT.is_file()
    for source, _destination in module.DATA_DIRS:
        assert source.is_dir(), f"declared data directory is missing: {source}"
    for source, _destination in module.DATA_FILES:
        assert source.is_file(), f"declared data file is missing: {source}"
