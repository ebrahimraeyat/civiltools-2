"""Tests for build/build_runtime.py — seed staging and the PyInstaller command."""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

from civiltools_launcher import bootstrap


def _load_build_pyinstaller():
    path = Path(__file__).resolve().parents[1] / "build" / "build_pyinstaller.py"
    spec = importlib.util.spec_from_file_location("build_pyinstaller", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _load_build_runtime():
    path = Path(__file__).resolve().parents[1] / "build" / "build_runtime.py"
    spec = importlib.util.spec_from_file_location("build_runtime", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class TestBuildRuntime:
    def test_stage_seed_packages_layout_and_pointer(self, tmp_path, monkeypatch):
        build_runtime = _load_build_runtime()
        fake_root = tmp_path / "src"
        for name, version in (("civiltools", "1.2.0"), ("etabs_api", "1.3")):
            package = fake_root / name
            package.mkdir(parents=True)
            (package / "__init__.py").write_text(f'__version__ = "{version}"\n')
            (package / "mod.py").write_text("x = 1\n")
            cache = package / "__pycache__"
            cache.mkdir()
            (cache / "mod.cpython-312.pyc").write_bytes(b"pyc")
        monkeypatch.setattr(
            build_runtime.build_packages,
            "package_source_dir",
            lambda name, etabs_api_src=None: fake_root / name,
        )
        seed = tmp_path / "seed_pkgs"
        versions = build_runtime.stage_seed_packages(seed, runtime_version="1.0.0")
        assert versions == {"civiltools": "1.2.0", "etabs_api": "1.3"}
        assert json.loads((seed / "current.json").read_text("utf-8")) == {
            "runtime": "1.0.0",
            "civiltools": "1.2.0",
            "etabs_api": "1.3",
        }
        assert (seed / "civiltools" / "1.2.0" / "civiltools" / "__init__.py").is_file()
        assert (seed / "etabs_api" / "1.3" / "etabs_api" / "mod.py").is_file()
        assert not any(seed.rglob("__pycache__"))
        assert not any(seed.rglob("*.pyc"))

        # The launcher can seed a fresh data directory from this folder.
        data_dir = tmp_path / "data"
        assert bootstrap.ensure_seeded(data_dir, seed_root=seed) is True
        assert bootstrap.read_current(data_dir) == {
            "civiltools": "1.2.0",
            "etabs_api": "1.3",
        }

    def test_stage_seed_rejects_non_package_source(self, tmp_path, monkeypatch):
        build_runtime = _load_build_runtime()
        empty = tmp_path / "empty"
        empty.mkdir()
        monkeypatch.setattr(
            build_runtime.build_packages,
            "package_source_dir",
            lambda name, etabs_api_src=None: empty,
        )
        with pytest.raises(ValueError, match="not a Python package"):
            build_runtime.stage_seed_packages(tmp_path / "seed")

    def test_build_command_excludes_packages_and_bundles_seed(self, tmp_path):
        build_runtime = _load_build_runtime()
        seed = tmp_path / "seed"
        cmd = build_runtime.build_command(seed)
        seed_arg = f"{seed}{os.pathsep}seed_pkgs"
        assert seed_arg in cmd
        assert "--exclude-module" in cmd
        assert cmd[cmd.index("--exclude-module") + 1] in build_runtime.EXCLUDES
        excl = [
            cmd[index + 1]
            for index, item in enumerate(cmd)
            if item == "--exclude-module"
        ]
        assert "civiltools" in excl
        assert "etabs_api" in excl
        assert "--collect-all" not in cmd
        assert cmd[-1].endswith("civiltools_launcher\\__main__.py") or cmd[-1].endswith(
            "civiltools_launcher/__main__.py"
        )
        assert "--paths" in cmd
        assert str(build_runtime.SRC_DIR) in cmd

    def test_runtime_version_is_read_from_launcher(self):
        build_runtime = _load_build_runtime()
        assert build_runtime.RUNTIME_VERSION

    def test_hidden_imports_cover_seeded_package_dependencies(self):
        """Packages loaded from seed_pkgs must find their deps in the runtime.

        PyInstaller only analyses the launcher; civiltools and etabs_api are
        copied as source, so every third-party module they import must be an
        explicit hidden import (missing httpx broke the installed app startup).
        """
        build_runtime = _load_build_runtime()
        build_pyinstaller = _load_build_pyinstaller()
        required = _installed_third_party_imports()
        for label, hidden in (
            ("build_runtime", build_runtime.RUNTIME_HIDDEN_IMPORTS),
            ("build_pyinstaller", build_pyinstaller.HIDDEN_IMPORTS),
        ):
            missing = sorted(
                name
                for name in required
                if not any(
                    item == name or item.startswith(name + ".")
                    for item in hidden
                )
            )
            assert not missing, f"{label} hidden imports missing: {missing}"


def _installed_third_party_imports() -> set[str]:
    """Top-level third-party modules imported by civiltools and etabs_api."""
    project_root = Path(__file__).resolve().parents[1]
    roots = [project_root / "src" / "civiltools"]
    spec = importlib.util.find_spec("etabs_api")
    if spec is not None and spec.origin:
        roots.append(Path(spec.origin).parent)
    own = {"civiltools", "civiltools_launcher", "etabs_api", "__future__"}
    names: set[str] = set()
    for root in roots:
        for path in root.rglob("*.py"):
            try:
                tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules = [alias.name.split(".")[0] for alias in node.names]
                elif (
                    isinstance(node, ast.ImportFrom)
                    and node.module
                    and node.level == 0
                ):
                    modules = [node.module.split(".")[0]]
                else:
                    continue
                for name in modules:
                    if name in own or name in sys.stdlib_module_names:
                        continue
                    try:
                        installed = importlib.util.find_spec(name) is not None
                    except (ImportError, ValueError):
                        installed = False
                    if installed:
                        names.add(name)
    return names


class TestInstaller:
    def test_installer_targets_runtime_folder_and_per_user_install(self):
        build_runtime = _load_build_runtime()
        root = Path(__file__).resolve().parents[1]
        iss = (root / "build" / "installer.iss").read_text(encoding="utf-8")
        assert r"#define SourceDir      \"..\\dist\\runtime\\civiltools\"" in iss or (
            'SourceDir      "..\\dist\\runtime\\civiltools"' in iss
        )
        assert "DefaultDirName={localappdata}\\Programs\\{#AppName}" in iss
        assert "PrivilegesRequired=lowest" in iss
        assert "autopf" not in iss

        spec = importlib.util.spec_from_file_location(
            "build_installer", root / "build" / "build_installer.py"
        )
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        assert module.PORTABLE_DIR == root / "dist" / "runtime" / "civiltools"
        assert build_runtime.DIST_DIR == root / "dist" / "runtime"
