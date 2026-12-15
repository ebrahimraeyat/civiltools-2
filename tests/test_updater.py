"""Tests for the signed-manifest updater: versions, manifest, installer, service."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from civiltools.licensing.token import generate_keypair, sign_payload
from civiltools.updater import service
from civiltools.updater.installer import (
    InstallError,
    install_updates,
    read_current,
    rollback,
    safe_extract_zip,
    write_current,
)
from civiltools.updater.manifest import (
    ManifestError,
    PackageRelease,
    UpdateError,
    available_updates,
    fetch_manifest,
    parse_manifest,
)
from civiltools.updater.versions import is_newer, parse_version, version_key

PRIVATE, PUBLIC = generate_keypair()
OTHER_PRIVATE, OTHER_PUBLIC = generate_keypair()
BASE_URL = "https://updates.example.com"
RELEASED = "2026-12-16T00:00:00+00:00"


# ── helpers ──────────────────────────────────────────────────────────
def _zip_bytes(files: dict[str, bytes | str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buffer.getvalue()


def _release(
    name: str = "civiltools",
    version: str = "1.1.0",
    files: dict[str, bytes | str] | None = None,
) -> tuple[PackageRelease, bytes]:
    if files is None:
        files = {f"{name}/__init__.py": f'__version__ = "{version}"\n'.encode()}
    data = _zip_bytes(files)
    release = PackageRelease(
        name=name,
        version=version,
        url=f"{BASE_URL}/{name}-{version}.zip",
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
    )
    return release, data


def _manifest_payload(
    packages: dict[str, dict],
    *,
    released_at: str = RELEASED,
    min_runtime: str = "",
    notes: str = "Changes",
    app: str = "civiltools",
    channel: str = "stable",
) -> dict:
    payload: dict = {
        "v": 1,
        "app": app,
        "channel": channel,
        "released_at": released_at,
        "notes": notes,
        "packages": packages,
    }
    if min_runtime:
        payload["min_runtime"] = min_runtime
    return payload


def _signed(payload: dict, private: str = PRIVATE) -> dict:
    return sign_payload(payload, private)


def _package_entry(release: PackageRelease) -> dict:
    return {
        "version": release.version,
        "url": release.url,
        "sha256": release.sha256,
        "size": release.size,
    }


def _client(routes: dict[str, httpx.Response | bytes | Exception]) -> httpx.Client:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        route = routes.get(request.url.path)
        if route is None:
            return httpx.Response(404)
        if isinstance(route, Exception):
            raise route
        if isinstance(route, httpx.Response):
            return route
        return httpx.Response(200, content=route)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    client.requests = requests  # type: ignore[attr-defined]
    return client


class _Manager:
    def __init__(self, allowed: bool = True):
        self.allowed = allowed
        self.calls: list = []

    def updates_allowed(self, released_at=None):
        self.calls.append(released_at)
        return self.allowed


# ── versions ─────────────────────────────────────────────────────────
class TestVersions:
    def test_equal_with_trailing_zero(self):
        assert version_key("1.2") == version_key("1.2.0")

    def test_newer_patch_and_minor(self):
        assert is_newer("1.2.1", "1.2.0")
        assert is_newer("1.3", "1.2.9")
        assert not is_newer("1.2.0", "1.2")
        assert not is_newer("1.2", "1.2.1")

    def test_numeric_order_not_lexicographic(self):
        assert is_newer("1.10.0", "1.9.0")
        assert not is_newer("1.9.0", "1.10.0")

    def test_pre_release_sorts_before_final(self):
        assert is_newer("1.0.0", "1.0.0a1")
        assert not is_newer("1.0.0a1", "1.0.0")
        assert is_newer("1.0.0a2", "1.0.0a1")
        assert is_newer("1.0.0", "1.0.0-rc.1")

    def test_empty_or_invalid_current_counts_as_older(self):
        assert is_newer("1.0.0", "")
        assert is_newer("1.0.0", "not-a-version")

    def test_invalid_candidate_raises(self):
        with pytest.raises(ValueError):
            parse_version("abc")
        with pytest.raises(ValueError):
            parse_version("1.0.0-xyz")


# ── manifest ─────────────────────────────────────────────────────────
class TestManifest:
    def _release_and_manifest(self, **kwargs):
        release, _ = _release()
        payload = _manifest_payload({"civiltools": _package_entry(release)}, **kwargs)
        return release, _signed(payload)

    def test_parse_signed_manifest(self):
        release, signed = self._release_and_manifest(min_runtime="1.0.0", notes="Notes")
        parsed = parse_manifest(signed, PUBLIC)
        assert parsed.app == "civiltools"
        assert parsed.channel == "stable"
        assert parsed.min_runtime == "1.0.0"
        assert parsed.notes == "Notes"
        assert parsed.packages["civiltools"] == release
        assert parsed.raw == signed

    def test_tampered_manifest_is_rejected(self):
        _, signed = self._release_and_manifest()
        signed["packages"]["civiltools"]["url"] = "https://evil.example.com/x.zip"
        with pytest.raises(ManifestError):
            parse_manifest(signed, PUBLIC)

    def test_manifest_signed_with_other_key_is_rejected(self):
        _, signed = self._release_and_manifest()
        with pytest.raises(ManifestError):
            parse_manifest(signed, OTHER_PUBLIC)

    def test_unsigned_or_malformed_manifest_is_rejected(self):
        _, signed = self._release_and_manifest()
        unsigned = {key: value for key, value in signed.items() if key != "sig"}
        with pytest.raises(ManifestError):
            parse_manifest(unsigned, PUBLIC)
        with pytest.raises(ManifestError):
            parse_manifest("not a dict", PUBLIC)

    def test_wrong_app_or_channel_is_rejected(self):
        release, _ = _release()
        payload = _manifest_payload({"civiltools": _package_entry(release)})
        signed = _signed(payload)
        with pytest.raises(ManifestError):
            parse_manifest(signed, PUBLIC, expected_app="other")
        with pytest.raises(ManifestError):
            parse_manifest(signed, PUBLIC, expected_channel="beta")

    def test_invalid_package_fields_are_rejected(self):
        release, _ = _release()
        base = _package_entry(release)
        for override in (
            {"url": "ftp://example.com/x.zip"},
            {"sha256": "xyz"},
            {"size": -1},
            {"version": "../1.0"},
        ):
            payload = _manifest_payload({"civiltools": {**base, **override}})
            with pytest.raises(ManifestError):
                parse_manifest(_signed(payload), PUBLIC)
        payload = _manifest_payload({"civiltools": base})
        payload["packages"] = {}
        with pytest.raises(ManifestError):
            parse_manifest(_signed(payload), PUBLIC)

    def test_missing_released_at_is_rejected(self):
        release, _ = _release()
        payload = _manifest_payload({"civiltools": _package_entry(release)})
        payload["released_at"] = None
        with pytest.raises(ManifestError):
            parse_manifest(_signed(payload), PUBLIC)

    def test_fetch_manifest_uses_endpoint_and_verifies(self):
        release, signed = self._release_and_manifest()
        client = _client({"/updates/manifest.json": json.dumps(signed).encode()})
        manifest = fetch_manifest(BASE_URL, client=client, public_key=PUBLIC)
        assert manifest.packages["civiltools"].version == "1.1.0"
        request = client.requests[0]
        assert request.url.path == "/updates/manifest.json"
        assert request.url.params["app"] == "civiltools"
        assert request.url.params["channel"] == "stable"

    def test_fetch_manifest_errors(self):
        with pytest.raises(UpdateError):
            fetch_manifest("", public_key=PUBLIC)
        client = _client({"/updates/manifest.json": httpx.Response(500)})
        with pytest.raises(UpdateError):
            fetch_manifest(BASE_URL, client=client, public_key=PUBLIC)
        client = _client({"/updates/manifest.json": b"not json"})
        with pytest.raises(UpdateError):
            fetch_manifest(BASE_URL, client=client, public_key=PUBLIC)
        client = _client({"/updates/manifest.json": httpx.ConnectError("offline")})
        with pytest.raises(UpdateError):
            fetch_manifest(BASE_URL, client=client, public_key=PUBLIC)

    def test_available_updates_only_newer(self):
        old, _ = _release("civiltools", "1.0.0")
        same, _ = _release("etabs_api", "1.2")
        payload = _manifest_payload(
            {
                "civiltools": _package_entry(old),
                "etabs_api": _package_entry(same),
            }
        )
        manifest = parse_manifest(_signed(payload), PUBLIC)
        updates = available_updates(manifest, {"civiltools": "0.9", "etabs_api": "1.2.0"})
        assert set(updates) == {"civiltools"}


# ── installer ────────────────────────────────────────────────────────
class TestInstaller:
    def test_install_writes_current_and_extracts_package(self, tmp_path):
        release, data = _release()
        client = _client({"/civiltools-1.1.0.zip": data})
        installed = install_updates(
            {"civiltools": release}, data_dir=tmp_path, client=client
        )
        assert installed == ["civiltools"]
        assert read_current(tmp_path) == {"civiltools": "1.1.0"}
        pkg = tmp_path / "pkgs" / "civiltools" / "1.1.0" / "civiltools" / "__init__.py"
        assert pkg.is_file()
        assert '1.1.0' in pkg.read_text()
        # Temporary download/staging dirs are cleaned up.
        names = [p.name for p in (tmp_path / "pkgs").iterdir()]
        assert not any(name.startswith(".") for name in names)

    def test_install_keeps_previous_pointer_and_rolls_back(self, tmp_path):
        first, data1 = _release("civiltools", "1.0.0")
        second, data2 = _release("civiltools", "1.1.0")
        install_updates(
            {"civiltools": first},
            data_dir=tmp_path,
            client=_client({"/civiltools-1.0.0.zip": data1}),
        )
        install_updates(
            {"civiltools": second},
            data_dir=tmp_path,
            client=_client({"/civiltools-1.1.0.zip": data2}),
        )
        assert read_current(tmp_path) == {"civiltools": "1.1.0"}
        assert (tmp_path / "pkgs" / "current.json.prev").is_file()
        restored = rollback(tmp_path)
        assert restored == {"civiltools": "1.0.0"}
        assert read_current(tmp_path) == {"civiltools": "1.0.0"}

    def test_rollback_without_backup_fails(self, tmp_path):
        with pytest.raises(InstallError):
            rollback(tmp_path)

    def test_bad_sha256_leaves_current_version_untouched(self, tmp_path):
        write_current(tmp_path, {"civiltools": "1.0.0"})
        release, data = _release("civiltools", "1.1.0")
        bad = replace(release, sha256="0" * 64)
        client = _client({"/civiltools-1.1.0.zip": data})
        with pytest.raises(InstallError, match="checksum"):
            install_updates({"civiltools": bad}, data_dir=tmp_path, client=client)
        assert read_current(tmp_path) == {"civiltools": "1.0.0"}
        assert not (tmp_path / "pkgs" / "civiltools" / "1.1.0").exists()

    def test_bad_size_leaves_current_version_untouched(self, tmp_path):
        write_current(tmp_path, {"civiltools": "1.0.0"})
        release, data = _release("civiltools", "1.1.0")
        bad = replace(release, size=len(data) + 5)
        client = _client({"/civiltools-1.1.0.zip": data})
        with pytest.raises(InstallError, match="size"):
            install_updates({"civiltools": bad}, data_dir=tmp_path, client=client)
        assert read_current(tmp_path) == {"civiltools": "1.0.0"}

    def test_http_error_leaves_current_version_untouched(self, tmp_path):
        write_current(tmp_path, {"civiltools": "1.0.0"})
        release, _ = _release("civiltools", "1.1.0")
        client = _client({"/civiltools-1.1.0.zip": httpx.Response(404)})
        with pytest.raises(InstallError):
            install_updates({"civiltools": release}, data_dir=tmp_path, client=client)
        assert read_current(tmp_path) == {"civiltools": "1.0.0"}

    def test_second_package_failure_rolls_back_staging(self, tmp_path):
        write_current(tmp_path, {"civiltools": "1.0.0", "etabs_api": "1.2"})
        good, good_data = _release("civiltools", "1.1.0")
        bad, bad_data = _release("etabs_api", "1.3")
        bad = replace(bad, sha256="f" * 64)
        client = _client(
            {
                "/civiltools-1.1.0.zip": good_data,
                "/etabs_api-1.3.zip": bad_data,
            }
        )
        with pytest.raises(InstallError):
            install_updates(
                {"civiltools": good, "etabs_api": bad},
                data_dir=tmp_path,
                client=client,
            )
        assert read_current(tmp_path) == {"civiltools": "1.0.0", "etabs_api": "1.2"}
        assert not (tmp_path / "pkgs" / "civiltools" / "1.1.0").exists()
        assert not (tmp_path / "pkgs" / "etabs_api" / "1.3").exists()

    def test_both_packages_switch_together(self, tmp_path):
        first, data1 = _release("civiltools", "1.1.0")
        second, data2 = _release("etabs_api", "1.3")
        client = _client(
            {"/civiltools-1.1.0.zip": data1, "/etabs_api-1.3.zip": data2}
        )
        install_updates(
            {"civiltools": first, "etabs_api": second},
            data_dir=tmp_path,
            client=client,
        )
        assert read_current(tmp_path) == {"civiltools": "1.1.0", "etabs_api": "1.3"}

    def test_unknown_package_is_rejected(self, tmp_path):
        release, data = _release("civiltools", "1.1.0")
        unknown = replace(release, name="evil")
        with pytest.raises(InstallError, match="unknown"):
            install_updates(
                {"evil": unknown},
                data_dir=tmp_path,
                client=_client({"/civiltools-1.1.0.zip": data}),
            )

    def test_zip_slip_and_absolute_paths_are_rejected(self, tmp_path):
        evil = _zip_bytes({"civiltools/../../evil.py": b"x"})
        archive = tmp_path / "evil.zip"
        archive.write_bytes(evil)
        with pytest.raises(InstallError, match="\\.\\."):
            safe_extract_zip(archive, tmp_path / "out", "civiltools")
        absolute = _zip_bytes({"/civiltools/__init__.py": b"x"})
        archive.write_bytes(absolute)
        with pytest.raises(InstallError, match="absolute"):
            safe_extract_zip(archive, tmp_path / "out", "civiltools")

    def test_archive_with_wrong_root_or_no_init_is_rejected(self, tmp_path):
        wrong_root = _zip_bytes({"other/__init__.py": b"x"})
        archive = tmp_path / "wrong.zip"
        archive.write_bytes(wrong_root)
        with pytest.raises(InstallError, match="outside"):
            safe_extract_zip(archive, tmp_path / "out", "civiltools")
        no_init = _zip_bytes({"civiltools/module.py": b"x"})
        archive.write_bytes(no_init)
        with pytest.raises(InstallError, match="__init__"):
            safe_extract_zip(archive, tmp_path / "out", "civiltools")

    def test_symlink_entry_is_rejected(self, tmp_path):
        archive = tmp_path / "link.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            info = zipfile.ZipInfo("civiltools/link")
            info.external_attr = 0o120777 << 16
            zf.writestr(info, "target")
        with pytest.raises(InstallError, match="symlink"):
            safe_extract_zip(archive, tmp_path / "out", "civiltools")

    def test_existing_version_is_reused(self, tmp_path):
        release, data = _release("civiltools", "1.1.0")
        client = _client({"/civiltools-1.1.0.zip": data})
        install_updates({"civiltools": release}, data_dir=tmp_path, client=client)
        install_updates({"civiltools": release}, data_dir=tmp_path, client=client)
        assert read_current(tmp_path) == {"civiltools": "1.1.0"}


# ── service ──────────────────────────────────────────────────────────
class TestService:
    def _routes(self, release, signed):
        return _client(
            {
                "/updates/manifest.json": json.dumps(signed).encode(),
                f"/{release.name}-{release.version}.zip": None,
            }
        )

    def test_check_updates_compares_installed_versions(self, tmp_path):
        source, _ = _release("civiltools", "1.1.0")
        api, _ = _release("etabs_api", "1.3")
        payload = _manifest_payload(
            {
                "civiltools": _package_entry(source),
                "etabs_api": _package_entry(api),
            },
            min_runtime="1.0.0",
        )
        signed = _signed(payload)
        write_current(
            tmp_path, {"civiltools": "1.0.0", "etabs_api": "1.3", "runtime": "1.0.0"}
        )
        client = _client({"/updates/manifest.json": json.dumps(signed).encode()})
        result = service.check_updates(
            _Manager(True),
            data_dir=tmp_path,
            base_url=BASE_URL,
            client=client,
            public_key=PUBLIC,
        )
        assert set(result.updates) == {"civiltools"}
        assert result.allowed is True
        assert result.runtime_ok is True

    def test_updates_window_ended_marks_not_allowed(self, tmp_path):
        release, _ = _release("civiltools", "1.1.0")
        signed = _signed(_manifest_payload({"civiltools": _package_entry(release)}))
        write_current(tmp_path, {"civiltools": "1.0.0"})
        client = _client({"/updates/manifest.json": json.dumps(signed).encode()})
        manager = _Manager(False)
        result = service.check_updates(
            manager,
            data_dir=tmp_path,
            base_url=BASE_URL,
            client=client,
            public_key=PUBLIC,
        )
        assert result.updates
        assert result.allowed is False
        assert manager.calls

    def test_runtime_too_old_is_reported(self, tmp_path):
        release, _ = _release("civiltools", "1.1.0")
        signed = _signed(
            _manifest_payload(
                {"civiltools": _package_entry(release)}, min_runtime="2.0.0"
            )
        )
        write_current(tmp_path, {"civiltools": "1.0.0", "runtime": "1.0.0"})
        client = _client({"/updates/manifest.json": json.dumps(signed).encode()})
        result = service.check_updates(
            None,
            data_dir=tmp_path,
            base_url=BASE_URL,
            client=client,
            public_key=PUBLIC,
        )
        assert result.runtime_ok is False

    def test_startup_check_caches_for_24_hours(self, tmp_path):
        release, _ = _release("civiltools", "1.1.0")
        signed = _signed(_manifest_payload({"civiltools": _package_entry(release)}))
        write_current(tmp_path, {"civiltools": "1.0.0"})
        client = _client({"/updates/manifest.json": json.dumps(signed).encode()})
        now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        first = service.startup_check(
            _Manager(True),
            data_dir=tmp_path,
            base_url=BASE_URL,
            client=client,
            now=now,
            public_key=PUBLIC,
        )
        assert "civiltools" in first.updates
        assert (tmp_path / service.CHECK_CACHE_FILENAME).is_file()
        # Second call within the TTL must not hit the network at all.
        boom = httpx.Client(
            transport=httpx.MockTransport(
                lambda request: (_ for _ in ()).throw(AssertionError("network"))
            )
        )
        second = service.startup_check(
            _Manager(False),
            data_dir=tmp_path,
            base_url=BASE_URL,
            client=boom,
            now=now + timedelta(hours=1),
            public_key=PUBLIC,
        )
        assert "civiltools" in second.updates
        assert second.allowed is False
        # After the TTL the manifest is fetched again.
        third = service.startup_check(
            _Manager(True),
            data_dir=tmp_path,
            base_url=BASE_URL,
            client=client,
            now=now + timedelta(hours=25),
            public_key=PUBLIC,
        )
        assert "civiltools" in third.updates
        assert len(client.requests) == 2

    def test_tampered_cache_is_ignored(self, tmp_path):
        release, _ = _release("civiltools", "1.1.0")
        signed = _signed(_manifest_payload({"civiltools": _package_entry(release)}))
        now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        service.save_cached_manifest(signed, tmp_path, now=now)
        assert service.load_cached_manifest(tmp_path, now=now, public_key=PUBLIC)
        tampered = json.loads(json.dumps(signed))
        tampered["packages"]["civiltools"]["version"] = "9.9.9"
        service.save_cached_manifest(tampered, tmp_path, now=now)
        assert (
            service.load_cached_manifest(tmp_path, now=now, public_key=PUBLIC) is None
        )

    def test_startup_check_without_base_url_reports_clearly(self, tmp_path):
        with pytest.raises(UpdateError, match="UPDATE_BASE_URL"):
            service.startup_check(
                None, data_dir=tmp_path, base_url="", public_key=PUBLIC
            )

    def test_dismissed_update_is_not_notified_again(self, tmp_path):
        release, _ = _release("civiltools", "1.1.0")
        signed = _signed(_manifest_payload({"civiltools": _package_entry(release)}))
        write_current(tmp_path, {"civiltools": "1.0.0"})
        client = _client({"/updates/manifest.json": json.dumps(signed).encode()})
        result = service.check_updates(
            None,
            data_dir=tmp_path,
            base_url=BASE_URL,
            client=client,
            public_key=PUBLIC,
        )
        assert service.should_notify(result, tmp_path) is True
        service.save_dismissed(service.check_key(result), tmp_path)
        assert service.should_notify(result, tmp_path) is False
