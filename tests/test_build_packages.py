"""Tests for build/build_packages.py — archives and the signed manifest."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from civiltools.licensing.token import generate_keypair
from civiltools.updater.installer import install_updates, read_current, write_current
from civiltools.updater.manifest import parse_manifest

PRIVATE, PUBLIC = generate_keypair()
BASE_URL = "https://updates.example.com"


def _client(routes: dict[str, bytes]):
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        route = routes.get(request.url.path)
        if route is None:
            return httpx.Response(404)
        return httpx.Response(200, content=route)

    return httpx.Client(transport=httpx.MockTransport(handler))


def _load_build_packages():
    path = Path(__file__).resolve().parents[1] / "build" / "build_packages.py"
    spec = importlib.util.spec_from_file_location("build_packages", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class TestBuildPackages:
    def test_build_archive_layout_and_excludes(self, tmp_path):
        build_packages = _load_build_packages()
        source = tmp_path / "civiltools"
        source.mkdir()
        (source / "__init__.py").write_text('__version__ = "1.2.0"\n')
        (source / "mod.py").write_text("x = 1\n")
        cache = source / "__pycache__"
        cache.mkdir()
        (cache / "mod.cpython-312.pyc").write_bytes(b"pyc")
        info = build_packages.build_archive(source, "civiltools", "1.2.0", tmp_path / "out")
        archive = tmp_path / "out" / info["file"]
        assert archive.is_file()
        assert info["size"] == archive.stat().st_size
        assert info["sha256"] == hashlib.sha256(archive.read_bytes()).hexdigest()
        with zipfile.ZipFile(archive) as zf:
            names = sorted(zf.namelist())
        assert names == ["civiltools/__init__.py", "civiltools/mod.py"]

    def test_build_packages_signs_manifest_that_parses(self, tmp_path, monkeypatch):
        build_packages = _load_build_packages()
        fake_root = tmp_path / "src"
        for name, version in (("civiltools", "1.2.0"), ("etabs_api", "1.3.0")):
            package = fake_root / name
            package.mkdir(parents=True)
            (package / "__init__.py").write_text(f'__version__ = "{version}"\n')
        monkeypatch.setattr(
            build_packages,
            "package_source_dir",
            lambda name, etabs_api_src=None: fake_root / name,
        )
        out = tmp_path / "dist"
        signed = build_packages.build_packages(
            output_dir=out,
            base_url="https://updates.example.com/",
            private_key=PRIVATE,
            released_at=datetime(2026, 12, 16, tzinfo=UTC),
            min_runtime="1.0.0",
            notes="Release notes",
        )
        manifest_path = out / "updates" / "manifest.json"
        assert json.loads(manifest_path.read_text("utf-8")) == signed
        parsed = parse_manifest(signed, PUBLIC)
        assert parsed.notes == "Release notes"
        assert parsed.min_runtime == "1.0.0"
        assert parsed.packages["civiltools"].version == "1.2.0"
        assert parsed.packages["etabs_api"].version == "1.3.0"
        assert parsed.packages["civiltools"].url == (
            "https://updates.example.com/civiltools-1.2.0.zip"
        )
        # The produced archive can be installed by the client installer.
        write_current(tmp_path / "data", {"civiltools": "1.0.0", "etabs_api": "1.2"})
        archive = (out / "civiltools-1.2.0.zip").read_bytes()
        client = _client({"/civiltools-1.2.0.zip": archive})
        install_updates(
            {"civiltools": parsed.packages["civiltools"]},
            data_dir=tmp_path / "data",
            client=client,
        )
        assert read_current(tmp_path / "data") == {
            "civiltools": "1.2.0",
            "etabs_api": "1.2",
        }

    def test_read_version_and_unknown_package(self, tmp_path):
        build_packages = _load_build_packages()
        init = tmp_path / "__init__.py"
        init.write_text('"""doc"""\n__version__ = "1.2"\n')
        assert build_packages.read_version(init) == "1.2"
        with pytest.raises(ValueError):
            build_packages.read_version(tmp_path / "missing.py")
        with pytest.raises(ValueError):
            build_packages.package_source_dir("unknown")

    def test_cli_requires_base_url(self):
        build_packages = _load_build_packages()
        assert build_packages.main(["--base-url", ""]) == 2
