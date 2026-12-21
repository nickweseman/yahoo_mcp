"""Scrypt bearer-token verification and ASGI auth middleware.

Compatible with @n24q02m/hull's `scrypt$<n>$<r>$<p>$<salt-hex>$<key-hex>` hash format
so the existing `yahoo-mcp:token-hash` Windows Credential Manager entry works unchanged.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

MAX_SCRYPT_MEM = 64 * 1024 * 1024  # 64 MiB (matches @n24q02m/hull)


@dataclass(frozen=True)
class ParsedScryptHash:
    n: int
    r: int
    p: int
    salt: bytes
    derived_key: bytes


def parse_scrypt_hash(token_hash: str) -> ParsedScryptHash:
    """Parse and validate a `scrypt$<n>$<r>$<p>$<salt-hex>$<key-hex>` hash."""
    if not isinstance(token_hash, str):
        raise ValueError("Token hash must be a string.")
    parts = token_hash.strip().split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        raise ValueError("Invalid token hash format; expected scrypt$<n>$<r>$<p>$<salt>$<key>.")
    try:
        n = int(parts[1])
        r = int(parts[2])
        p = int(parts[3])
        salt = bytes.fromhex(parts[4])
        derived_key = bytes.fromhex(parts[5])
    except ValueError as exc:
        raise ValueError("Malformed scrypt parameters or hex fields.") from exc

    if n < 1024 or (n & (n - 1)) != 0 or r < 1 or p < 1:
        raise ValueError("Invalid scrypt cost parameters.")
    if len(salt) < 8 or len(derived_key) < 16:
        raise ValueError("Scrypt salt or derived key is too short.")

    # Run one probe derivation at boot so invalid/over-budget hashes fail closed at startup.
    try:
        hashlib.scrypt(
            b"startup-probe",
            salt=salt,
            n=n,
            r=r,
            p=p,
            maxmem=MAX_SCRYPT_MEM,
            dklen=len(derived_key),
        )
    except ValueError as exc:
        raise ValueError(f"Scrypt parameters exceed safety limits: {exc}") from exc

    return ParsedScryptHash(n=n, r=r, p=p, salt=salt, derived_key=derived_key)


def verify_bearer_token(candidate: str, parsed: ParsedScryptHash) -> bool:
    """Constant-time verification of a bearer token against a parsed scrypt hash."""
    if not candidate:
        return False
    derived = hashlib.scrypt(
        candidate.encode("utf-8"),
        salt=parsed.salt,
        n=parsed.n,
        r=parsed.r,
        p=parsed.p,
        maxmem=MAX_SCRYPT_MEM,
        dklen=len(parsed.derived_key),
    )
    return hmac.compare_digest(derived, parsed.derived_key)


def parse_authorization_header(value: str | None) -> str | None:
    """Extract bearer token from an Authorization header (case-insensitive scheme)."""
    if not value:
        return None
    parts = value.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token if token else None


class BearerAuthMiddleware:
    """ASGI middleware enforcing scrypt bearer auth on all routes except GET /health.

    GET /health is permitted on loopback without a bearer token because the whole-host
    Cloudflare Access application gates `/` and `/health` externally (approved decision).
    """

    def __init__(self, app: Callable[..., Awaitable[Any]], token_hash: str) -> None:
        self.app = app
        self.parsed_hash = parse_scrypt_hash(token_hash)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()
        if method == "GET" and path == "/health":
            await self.app(scope, receive, send)
            return

        auth_header: str | None = None
        for key, val in scope.get("headers", []):
            if key.lower() == b"authorization":
                auth_header = val.decode("latin-1")
                break

        token = parse_authorization_header(auth_header)
        if token is None:
            await self._send_401(send, "missing or malformed Authorization header")
            return

        if not verify_bearer_token(token, self.parsed_hash):
            await self._send_401(send, "invalid token")
            return

        await self.app(scope, receive, send)

    @staticmethod
    async def _send_401(send: Any, detail: str) -> None:
        body = json.dumps({"error": "unauthorized", "detail": detail}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"www-authenticate", b"Bearer"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
