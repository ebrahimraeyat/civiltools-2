"""Registration of the fast listofer command in civilTools."""

from __future__ import annotations

import importlib

from civiltools.commands import REGISTRY
from civiltools.gui.icons import COMMAND_ICONS


def test_fast_listofer_command_is_registered_as_autocad_only():
    cmd = REGISTRY["fast_listofer"]
    assert cmd.requires_etabs is False
    assert cmd.command_id == "fast_listofer"
    assert cmd.dialog_class.endswith("FastListoferDialog")
    assert "fast_listofer" in COMMAND_ICONS


def test_fast_listofer_dialog_class_is_importable():
    module_path, class_name = REGISTRY["fast_listofer"].dialog_class.rsplit(".", 1)
    cls = getattr(importlib.import_module(module_path), class_name)
    assert cls.__name__ == "FastListoferDialog"
