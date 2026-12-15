"""Tests for the stable runtime launcher and the package layout."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from civiltools_launcher import bootstrap


def _make_version_dir(root: Path, package: str, version: str, marker: str = "") -> Path:
    pkg_dir = root / "pkgs" / package / version / package
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text(
        f'__version__ = "{version}"\nMARKER = {marker!r}\n', encoding="utf-8"
    )
    return root / "pkgs" / package / version


class TestLayout:
    def test_packages_root_defaults_and_override(self, monkeypatch, tmp_path):
        monkeypatch.setenv(bootstrap.ENV_DATA_DIR, str(tmp_path))
        assert bootstrap.packages_root() == tmp_path / "pkgs"
        assert bootstrap.packages_root(tmp_path / "x") == tmp_path / "x" / "pkgs"

    def test_read_current_missing_or_malformed_is_empty(self, tmp_path):
        assert bootstrap.read_current(tmp_path) == {}
        root = tmp_path / "pkgs"
        root.mkdir()
        (root / "current.json").write_text("not json", encoding="utf-8")
        assert bootstrap.read_current(tmp_path) == {}
        (root / "current.json").write_text("[1, 2]", encoding="utf-8")
        assert bootstrap.read_current(tmp_path) == {}

    def test_read_current_ignores_runtime_key_and_matches_updater(self, tmp_path):
        from civiltools.updater.installer import read_current, write_current

        write_current(
            tmp_path,
            {"runtime": "1.0.0", "civiltools": "1.2.0", "etabs_api": "1.3"},
        )
        assert bootstrap.read_current(tmp_path) == {
            "civiltools": "1.2.0",
            "etabs_api": "1.3",
        }
        assert read_current(tmp_path) == {
            "runtime": "1.0.0",
            "civiltools": "1.2.0",
            "etabs_api": "1.3",
        }

    def test_resolve_package_paths_skips_missing_versions(self, tmp_path):
        _make_version_dir(tmp_path, "civiltools", "1.2.0")
        current = {"civiltools": "1.2.0", "etabs_api": "9.9.9"}
        paths = bootstrap.resolve_package_paths(tmp_path, current)
        assert set(paths) == {"civiltools"}
        assert paths["civiltools"] == tmp_path / "pkgs" / "civiltools" / "1.2.0"

    def test_configure_sys_path_puts_civiltools_before_etabs_api(self, tmp_path):
        civiltools_dir = _make_version_dir(tmp_path, "civiltools", "1.2.0")
        etabs_dir = _make_version_dir(tmp_path, "etabs_api", "1.3")
        (tmp_path / "pkgs" / "current.json").write_text(
            json.dumps({"civiltools": "1.2.0", "etabs_api": "1.3"}), encoding="utf-8"
        )
        saved = list(bootstrap.sys.path)
        try:
            paths = bootstrap.configure_sys_path(tmp_path)
            assert paths["civiltools"] == civiltools_dir
            assert paths["etabs_api"] == etabs_dir
            assert bootstrap.sys.path[0] == str(civiltools_dir)
            assert bootstrap.sys.path[1] == str(etabs_dir)
        finally:
            bootstrap.sys.path[:] = saved

    def test_configure_sys_path_fails_loudly_when_packages_missing(self, tmp_path):
        with pytest.raises(bootstrap.LauncherError) as excinfo:
            bootstrap.configure_sys_path(tmp_path)
        message = str(excinfo.value)
        assert "civiltools" in message
        assert "etabs_api" in message
        assert "pkgs" in message

    def test_configured_version_dir_shadows_installed_package(self, tmp_path):
        import importlib
        import sys

        version_dir = _make_version_dir(tmp_path, "civiltools", "9.9.9", marker="from-pkgs")
        _make_version_dir(tmp_path, "etabs_api", "1.3")
        saved_path = list(bootstrap.sys.path)
        saved_modules = {
            name: sys.modules.pop(name)
            for name in list(sys.modules)
            if name == "civiltools" or name.startswith("civiltools.")
        }
        try:
            (tmp_path / "pkgs" / "current.json").write_text(
                json.dumps({"civiltools": "9.9.9", "etabs_api": "1.3"}),
                encoding="utf-8",
            )
            bootstrap.configure_sys_path(tmp_path)
            module = importlib.import_module("civiltools")
            assert Path(module.__file__).resolve().is_relative_to(version_dir.resolve())
            assert module.__version__ == "9.9.9"
        finally:
            bootstrap.sys.path[:] = saved_path
            for name in list(sys.modules):
                if name == "civiltools" or name.startswith("civiltools."):
                    sys.modules.pop(name, None)
            sys.modules.update(saved_modules)

    def test_main_returns_2_when_packages_are_missing(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv(bootstrap.ENV_DATA_DIR, str(tmp_path))
        assert bootstrap.main([]) == 2
        assert "civilTools packages are not installed" in capsys.readouterr().err

    def test_main_imports_active_packages_and_runs_app(self, tmp_path, monkeypatch):
        monkeypatch.setenv(bootstrap.ENV_DATA_DIR, str(tmp_path))
        _make_version_dir(tmp_path, "civiltools", "9.9.9")
        _make_version_dir(tmp_path, "etabs_api", "1.3")
        (tmp_path / "pkgs" / "current.json").write_text(
            json.dumps({"civiltools": "9.9.9", "etabs_api": "1.3"}), encoding="utf-8"
        )
        import sys
        import types

        called: list[bool] = []
        fake_main = types.ModuleType("civiltools.__main__")
        fake_main.main = lambda: called.append(True)  # type: ignore[attr-defined]
        saved_path = list(bootstrap.sys.path)
        saved_modules = {
            name: sys.modules.pop(name)
            for name in list(sys.modules)
            if name == "civiltools" or name.startswith("civiltools.")
        }
        try:
            monkeypatch.setitem(sys.modules, "civiltools.__main__", fake_main)
            assert bootstrap.main([]) == 0
            assert called == [True]
        finally:
            bootstrap.sys.path[:] = saved_path
            sys.modules.pop("civiltools.__main__", None)
            sys.modules.update(saved_modules)


def _make_seed(seed: Path, versions: dict[str, str]) -> Path:
    seed.mkdir(parents=True, exist_ok=True)
    (seed / "current.json").write_text(
        json.dumps({"runtime": "1.0.0", **versions}), encoding="utf-8"
    )
    for package, version in versions.items():
        pkg_dir = seed / package / version / package
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "__init__.py").write_text(
            f'__version__ = "{version}"\n', encoding="utf-8"
        )
    return seed


class TestSeeding:
    def test_fresh_install_is_seeded_from_bundled_packages(self, tmp_path, monkeypatch):
        seed = _make_seed(
            tmp_path / "seed_pkgs", {"civiltools": "1.0.0", "etabs_api": "1.2"}
        )
        data_dir = tmp_path / "data"
        monkeypatch.setenv(bootstrap.ENV_SEED_DIR, str(seed))
        assert bootstrap.ensure_seeded(data_dir) is True
        assert bootstrap.read_current(data_dir) == {
            "civiltools": "1.0.0",
            "etabs_api": "1.2",
        }
        assert (
            data_dir / "pkgs" / "civiltools" / "1.0.0" / "civiltools" / "__init__.py"
        ).is_file()
        assert bootstrap.ensure_seeded(data_dir) is False

    def test_seeded_packages_are_importable(self, tmp_path, monkeypatch):
        seed = _make_seed(
            tmp_path / "seed_pkgs", {"civiltools": "1.0.0", "etabs_api": "1.2"}
        )
        data_dir = tmp_path / "data"
        monkeypatch.setenv(bootstrap.ENV_SEED_DIR, str(seed))
        saved = list(bootstrap.sys.path)
        try:
            paths = bootstrap.configure_sys_path(data_dir)
            assert paths["civiltools"] == data_dir / "pkgs" / "civiltools" / "1.0.0"
            assert bootstrap.sys.path[0] == str(paths["civiltools"])
        finally:
            bootstrap.sys.path[:] = saved

    def test_existing_current_pointer_is_not_overwritten(self, tmp_path):
        seed = _make_seed(
            tmp_path / "seed_pkgs", {"civiltools": "1.0.0", "etabs_api": "1.2"}
        )
        data_dir = tmp_path / "data"
        write = data_dir / "pkgs"
        write.mkdir(parents=True)
        (write / "current.json").write_text(
            json.dumps({"civiltools": "0.9.0", "etabs_api": "1.1"}), encoding="utf-8"
        )
        assert bootstrap.ensure_seeded(data_dir, seed_root=seed) is False
        assert bootstrap.read_current(data_dir) == {
            "civiltools": "0.9.0",
            "etabs_api": "1.1",
        }
        assert not (data_dir / "pkgs" / "civiltools" / "1.0.0").exists()

    def test_missing_seed_or_incomplete_package(self, tmp_path):
        assert bootstrap.ensure_seeded(tmp_path / "data", tmp_path / "nope") is False
        seed = tmp_path / "broken"
        seed.mkdir()
        (seed / "current.json").write_text(
            json.dumps({"civiltools": "1.0.0"}), encoding="utf-8"
        )
        with pytest.raises(bootstrap.LauncherError, match="incomplete"):
            bootstrap.ensure_seeded(tmp_path / "data", seed_root=seed)
