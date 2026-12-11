"""Two-factor login with authenticator apps (TOTP, RFC 6238: SHA-1, 6 digits, 30-second steps).

The secret is stored encrypted (netsync/probing/secrets.py). A code is accepted one step early or late (clock
drift) and only once: the last step used is remembered. Recovery codes work once each; only their hashes are kept.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

STEP = 30
DIGITS = 6
DRIFT = 1  # steps accepted either side of now
RECOVERY_CODES = 8


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code_at(secret: str, step: int) -> str:
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def verify(secret: str, code: str, last_step: int | None = None, now: float | None = None) -> int | None:
    """The time step the code belongs to, or None. Steps at or before ``last_step`` are refused (replays)."""
    code = "".join(c for c in str(code) if c.isdigit())
    if len(code) != DIGITS:
        return None
    current = int((time.time() if now is None else now) // STEP)
    for step in range(current - DRIFT, current + DRIFT + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


def otpauth_uri(secret: str, username: str, issuer: str = "NETsync") -> str:
    label = quote(f"{issuer}:{username}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&algorithm=SHA1&digits={DIGITS}&period={STEP}"


def qr_svg(data: str) -> str:
    """The QR code as an SVG data URL, for the setup screen."""
    import segno

    return segno.make(data, error="m").svg_data_uri(scale=5, border=2, dark="#000", light="#fff")


def _norm(code: str) -> str:
    return "".join(c for c in str(code).lower() if c.isalnum())


def hash_recovery(code: str) -> str:
    return hashlib.sha256(_norm(code).encode()).hexdigest()


def new_recovery_codes() -> list[str]:
    """Codes like "k3m9-x2pq" to print or save; each signs in once when the phone is lost."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return ["-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(2)) for _ in range(RECOVERY_CODES)]


def use_recovery(hashes: list[str] | None, code: str) -> list[str] | None:
    """The remaining hashes when ``code`` is one of them, else None."""
    h = hash_recovery(code)
    if not hashes or not _norm(code) or h not in hashes:
        return None
    return [x for x in hashes if x != h]
