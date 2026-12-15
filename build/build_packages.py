"""Build the updatable pure-Python packages and the signed update manifest.

Usage::

    conda activate civiltools
    python build/build_packages.py --base-url https://updates.example.com \\
        --key-file E:\\private\\civiltools_keypair.json

Output (default ``dist/packages``)::

    civiltools-<version>.zip
    etabs_api-<version>.zip
    updates/manifest.json      (signed with the Ed25519 license key)

Upload the zips to the update server root and ``updates/manifest.json`` to
``<base-url>/updates/manifest.json``. The private key is read from
``--key-file`` (a JSON object with a ``private``/``private_key`` field) or
the ``LICENSE_SIGNING_KEY`` environment variable; it is never bundled into
the app.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from civiltools.licensing.token import parse_datetime, sign_payload  # noqa: E402

PACKAGES = ("civiltools", "etabs_api")
EXCLUDE_DIRS = {"__pycache__", ".git", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".pyd"}
_VERSION_RE = re.compile(r"""^__version__\s*=\s*["']([^"']+)["']""", re.MULTILINE)
_ZIP_TIMESTAMP = (2020, 1, 1, 0, 0, 0)


def read_version(init_file: Path | str) -> str:
    """Read ``__version__`` without importing the package."""
    path = Path(init_file)
    if not path.is_file():
        raise ValueError(f"package init file not found: {path}")
    text = path.read_text("utf-8")
    match = _VERSION_RE.search(text)
    if not match:
        raise ValueError(f"no __version__ assignment in {init_file}")
    return match.group(1)


def package_source_dir(
    name: str,
    etabs_api_src: Path | str | None = None,
) -> Path:
    """Source directory of *name* (the directory that contains the package)."""
    if name == "civiltools":
        return SRC_DIR / "civiltools"
    if name == "etabs_api":
        if etabs_api_src is not None:
            path = Path(etabs_api_src)
            return path / "src" / "etabs_api" if (path / "src" / "etabs_api").is_dir() else path
        env = os.environ.get("ETABS_API_SRC") or os.environ.get("ETABS_API_PATH", "")
        if env:
            path = Path(env)
            return path / "src" / "etabs_api" if (path / "src" / "etabs_api").is_dir() else path
        return PROJECT_ROOT.parent / "etabs_api" / "src" / "etabs_api"
    raise ValueError(f"unknown package: {name!r}")


def _iter_package_files(source_dir: Path):
    for path in sorted(source_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(source_dir)
        if any(part in EXCLUDE_DIRS for part in rel.parts):
            continue
        if path.suffix.lower() in EXCLUDE_SUFFIXES:
            continue
        yield path, rel


def build_archive(
    source_dir: Path | str,
    package: str,
    version: str,
    output_dir: Path | str,
) -> dict[str, Any]:
    """Zip the package directory with ``<package>/`` as its archive root."""
    source = Path(source_dir)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    if not (source / "__init__.py").is_file():
        raise ValueError(f"{source} is not a Python package (no __init__.py)")
    archive = out / f"{package}-{version}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path, rel in _iter_package_files(source):
            info = zipfile.ZipInfo(
                f"{package}/{rel.as_posix()}",
                date_time=_ZIP_TIMESTAMP,
            )
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, path.read_bytes())
    data = archive.read_bytes()
    return {
        "version": version,
        "file": archive.name,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
    }


def build_manifest(
    packages: dict[str, dict[str, Any]],
    *,
    base_url: str,
    private_key: str,
    released_at: datetime | str | None = None,
    app: str = "civiltools",
    channel: str = "stable",
    min_runtime: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Create and sign the manifest payload."""
    if not base_url or not base_url.strip():
        raise ValueError("base_url is required so package URLs are absolute")
    if isinstance(released_at, str):
        moment = parse_datetime(released_at)
        if moment is None:
            raise ValueError(f"invalid released_at: {released_at!r}")
    elif released_at is None:
        moment = datetime.now(UTC)
    elif released_at.tzinfo is None:
        moment = released_at.replace(tzinfo=UTC)
    else:
        moment = released_at.astimezone(UTC)
    patch = {
        "v": 1,
        "app": app,
        "channel": channel,
        "released_at": moment.isoformat(),
        "notes": notes,
        "packages": {
            name: {
                "version": info["version"],
                "url": f"{base_url.rstrip('/')}/{info['file']}",
                "sha256": info["sha256"],
                "size": info["size"],
            }
            for name, info in packages.items()
        },
    }
    if min_runtime:
        patch["min_runtime"] = min_runtime
    return sign_payload(patch, private_key)


def load_private_key(key_file: str | Path | None = None) -> str:
    """Read the Ed25519 private key from a JSON key file or the environment."""
    if key_file:
        data = json.loads(Path(key_file).read_text("utf-8"))
        if isinstance(data, str) and data.strip():
            return data.strip()
        if isinstance(data, dict):
            for field in ("private", "private_key", "LICENSE_SIGNING_KEY"):
                value = data.get(field)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        raise SystemExit(f"no private key field found in {key_file}")
    env_key = os.environ.get("LICENSE_SIGNING_KEY", "").strip()
    if not env_key:
        raise SystemExit(
            "no signing key: pass --key-file or set LICENSE_SIGNING_KEY"
        )
    return env_key


def build_packages(
    *,
    output_dir: Path | str,
    base_url: str,
    private_key: str,
    package_names: tuple[str, ...] = PACKAGES,
    etabs_api_src: Path | str | None = None,
    released_at: datetime | str | None = None,
    min_runtime: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Build archives and write ``updates/manifest.json``; return the manifest."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    built: dict[str, dict[str, Any]] = {}
    for name in package_names:
        source = package_source_dir(name, etabs_api_src)
        version = read_version(source / "__init__.py")
        built[name] = build_archive(source, name, version, out)
    manifest = build_manifest(
        built,
        base_url=base_url,
        private_key=private_key,
        released_at=released_at,
        min_runtime=min_runtime,
        notes=notes,
    )
    manifest_path = out / "updates" / "manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), "utf-8"
    )
    return manifest


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument(
        "--output",
        default=str(PROJECT_ROOT / "dist" / "packages"),
        help="output directory (default: dist/packages)",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("UPDATE_BASE_URL", ""),
        help="URL where the zips will be served (default: $UPDATE_BASE_URL)",
    )
    parser.add_argument("--key-file", default=None, help="JSON file with the private key")
    parser.add_argument("--etabs-api-src", default=None, help="etabs_api package directory")
    parser.add_argument("--released-at", default=None, help="ISO timestamp (default: now)")
    parser.add_argument("--min-runtime", default="", help="minimum runtime version")
    parser.add_argument("--notes", default="", help="release notes shown to users")
    parser.add_argument(
        "--package",
        action="append",
        choices=PACKAGES,
        dest="packages",
        help="package to include (repeatable; default: all)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if not args.base_url.strip():
        print("error: --base-url (or UPDATE_BASE_URL) is required", file=sys.stderr)
        return 2
    try:
        private_key = load_private_key(args.key_file)
    except SystemExit as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    packages = tuple(args.packages) if args.packages else PACKAGES
    manifest = build_packages(
        output_dir=args.output,
        base_url=args.base_url,
        private_key=private_key,
        package_names=packages,
        etabs_api_src=args.etabs_api_src,
        released_at=args.released_at,
        min_runtime=args.min_runtime,
        notes=args.notes,
    )
    print(f"Output: {Path(args.output)}")
    for name, info in manifest["packages"].items():
        print(f"  {name} {info['version']}  {info['size']} bytes  {info['sha256'][:12]}…")
    print(f"Manifest: {Path(args.output) / 'updates' / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
