"""Signed license tokens (Ed25519).

The license server signs a small JSON payload with its private key; the
desktop app verifies it with the public key embedded here. The private key
never ships with the app, so a license cannot be forged offline the way the
old HMAC serial (with ``_SECRET`` in the client source) could.

Payload fields used by :class:`civiltools.licensing.license_manager.LicenseManager`::

    {
      "v": 1,
      "kind": "personal" | "company",
      "license_id": "...",
      "licensee": "...",
      "device_id": "...",
      "seats": 1,
      "plan": "personal-1y",
      "issued_at": "2026-12-16T00:00:00+00:00",
      "expires_at": null,                 # null = perpetual
      "updates_until": "2027-12-16T00:00:00+00:00",
      "features": ["all"]
    }

The signature (``sig``) is base64 of the Ed25519 signature over the
canonical JSON (sorted keys, compact separators, UTF-8) of the payload
without ``sig``.
"""

from __future__ import annotations

import base64
import json
import os
from datetime import UTC, datetime
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

#: Production verification key (base64 raw 32 bytes). The matching private
#: key is set on the license server as ``LICENSE_SIGNING_KEY``.
DEFAULT_PUBLIC_KEY = "0K4S8K4ha145MFKBSYJKUhEdvRQetcexLINBLaXLddo="
#: Overrides :data:`DEFAULT_PUBLIC_KEY` (tests, development builds).
PUBLIC_KEY_ENV = "CIVILTOOLS_LICENSE_PUBLIC_KEY"
TOKEN_VERSION = 1


class TokenError(ValueError):
    """The token is malformed, has a bad signature, or an unknown version."""


def _decode_key_material(value: str | bytes) -> bytes:
    if isinstance(value, bytes):
        return value
    text = value.strip()
    try:
        return base64.b64decode(text, validate=True)
    except Exception:
        # Accept hex too so admins can paste keys from either tool.
        return bytes.fromhex(text)


def load_private_key(
    key: str | bytes | Ed25519PrivateKey,
) -> Ed25519PrivateKey:
    """Accept a raw 32-byte base64/hex seed or an already loaded key."""
    if isinstance(key, Ed25519PrivateKey):
        return key
    raw = _decode_key_material(key)
    try:
        return Ed25519PrivateKey.from_private_bytes(raw)
    except Exception as exc:
        raise TokenError("invalid Ed25519 private key") from exc


def load_public_key(
    key: str | bytes | Ed25519PublicKey | None = None,
) -> Ed25519PublicKey:
    """Accept a raw 32-byte base64/hex key or fall back to the embedded key."""
    if isinstance(key, Ed25519PublicKey):
        return key
    if key is None:
        key = os.environ.get(PUBLIC_KEY_ENV) or DEFAULT_PUBLIC_KEY
    raw = _decode_key_material(key)
    try:
        return Ed25519PublicKey.from_public_bytes(raw)
    except Exception as exc:
        raise TokenError("invalid Ed25519 public key") from exc


def generate_keypair() -> tuple[str, str]:
    """Create a new signing key pair; return ``(private_b64, public_b64)``."""
    private = Ed25519PrivateKey.generate()
    private_raw = private.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    public_raw = private.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )
    return (
        base64.b64encode(private_raw).decode("ascii"),
        base64.b64encode(public_raw).decode("ascii"),
    )


def canonical_bytes(payload: dict[str, Any]) -> bytes:
    """The exact byte sequence the signature covers."""
    unsigned = {key: value for key, value in payload.items() if key != "sig"}
    return json.dumps(
        unsigned,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def sign_payload(
    payload: dict[str, Any],
    private_key: str | bytes | Ed25519PrivateKey,
) -> dict[str, Any]:
    """Return a copy of *payload* with the ``sig`` field added."""
    key = load_private_key(private_key)
    unsigned = {name: value for name, value in payload.items() if name != "sig"}
    signature = base64.b64encode(key.sign(canonical_bytes(unsigned))).decode("ascii")
    return {**unsigned, "sig": signature}


def verify_payload(
    signed: Any,
    public_key: str | bytes | Ed25519PublicKey | None = None,
) -> dict[str, Any]:
    """Verify *signed* and return the payload without ``sig``.

    Raises :class:`TokenError` for anything malformed or tampered with.
    """
    if not isinstance(signed, dict):
        raise TokenError("license data must be an object")
    signature_text = signed.get("sig")
    if not isinstance(signature_text, str) or not signature_text:
        raise TokenError("license is not signed")
    try:
        signature = base64.b64decode(signature_text, validate=True)
    except Exception as exc:
        raise TokenError("license signature is malformed") from exc
    unsigned = {name: value for name, value in signed.items() if name != "sig"}
    try:
        load_public_key(public_key).verify(signature, canonical_bytes(unsigned))
    except InvalidSignature as exc:
        raise TokenError("license signature is invalid") from exc
    if unsigned.get("v", TOKEN_VERSION) != TOKEN_VERSION:
        raise TokenError(f"unsupported license version {unsigned.get('v')!r}")
    return unsigned


def parse_datetime(value: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp into an aware UTC datetime (or ``None``)."""
    if not value or not isinstance(value, str):
        return None
    try:
        parsed_value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed_value.tzinfo is None:
        return parsed_value.replace(tzinfo=UTC)
    return parsed_value.astimezone(UTC)


def updates_allowed(
    payload: dict[str, Any],
    released_at: datetime | str | None = None,
    now: datetime | None = None,
) -> bool:
    """Whether this license may install a release published at *released_at*.

    A license keeps working forever (unless ``expires_at`` passes); only
    updates after ``updates_until`` need a renewal. A missing
    ``updates_until`` means no update limit.
    """
    until = parse_datetime(payload.get("updates_until"))
    if until is None:
        return True
    moment = parse_datetime(released_at) if isinstance(released_at, str) else released_at
    if moment is None:
        moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment <= until
