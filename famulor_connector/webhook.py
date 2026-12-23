"""Verify Famulor webhook signatures (`X-Famulor-Signature: sha256=<hex>`)."""

from __future__ import annotations

import hashlib
import hmac
import re

SIGNATURE_HEADER = "X-Famulor-Signature"
_SIG_RE = re.compile(r"^sha256=([0-9a-fA-F]{64})$")


def compute_signature(secret: str | bytes, raw_body: bytes) -> str:
    key = secret.encode("utf-8") if isinstance(secret, str) else secret
    return "sha256=" + hmac.new(key, raw_body, hashlib.sha256).hexdigest()


def verify_signature(secret: str | bytes, raw_body: bytes, header_value: str | None) -> bool:
    """Return True only if `header_value` is a valid HMAC-SHA256 of the exact raw body.

    Uses a constant-time comparison. Never parse/re-serialize JSON before verifying.
    """
    if not secret or not isinstance(raw_body, (bytes, bytearray)) or not isinstance(header_value, str):
        return False
    match = _SIG_RE.fullmatch(header_value.strip())
    if match is None:
        return False
    expected = compute_signature(secret, bytes(raw_body))[len("sha256="):]
    return hmac.compare_digest(expected, match.group(1).lower())
