"""Scrypt bearer-token verification and ASGI auth middleware.

Compatible with @n24q02m/hull's `scrypt$<n>$<r>$<p>$<salt-hex>$<key-hex>` hash format
so the existing `yahoo-mcp:token-hash` Windows Credential Manager entry works unchanged.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Awaitable, Callable

if TYPE_CHECKING:
    from outlook_mcp.oauth import OAuthServer

ALL_MAIL_SCOPES: frozenset[str] = frozenset({"mail:read", "mail:draft"})


@dataclass(frozen=True)
class AuthPrincipal:
    kind: str  # "static_bearer" | "oauth"
    scopes: frozenset[str]
    client_id: str | None = None


_CURRENT_PRINCIPAL: ContextVar[AuthPrincipal | None] = ContextVar("yahoo_mcp_principal", default=None)


def get_current_principal() -> AuthPrincipal | None:
    return _CURRENT_PRINCIPAL.get()


def require_scope(scope: str) -> None:
    """Enforce server-side OAuth/bearer scope on every MCP tool call (fail-closed)."""
    from mcp.server.mcpserver.exceptions import ToolError

    principal = _CURRENT_PRINCIPAL.get()
    if principal is None:
        raise ToolError("Unauthenticated request.")
    if scope not in principal.scopes:
        raise ToolError(f"Insufficient scope: this token does not have '{scope}'.")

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
    """ASGI middleware enforcing dual auth: static scrypt bearer token OR OAuth 2.1 access token.

    - `GET /health` is permitted on loopback without auth (gated externally by Cloudflare Access PIN).
    - When `oauth_server` is configured, OAuth discovery/register/authorize/token routes are passed
      through to Starlette (externally: `/oauth/authorize` stays behind Cloudflare Access PIN;
      `/.well-known/oauth-*`, `/oauth/token`, and `/oauth/register` use Cloudflare Access bypass).
    - All other routes (including `/mcp`) require either the existing static scrypt bearer token
      (unchanged for Claude/Meta) or a valid audience-bound OAuth 2.1 JWT access token.
    """

    _OAUTH_PASSTHROUGH_ROUTES: frozenset[tuple[str, str]] = frozenset(
        {
            ("GET", "/.well-known/oauth-protected-resource"),
            ("GET", "/.well-known/oauth-protected-resource/mcp"),
            ("GET", "/.well-known/oauth-authorization-server"),
            ("POST", "/oauth/register"),
            ("GET", "/oauth/authorize"),
            ("POST", "/oauth/authorize"),
            ("POST", "/oauth/token"),
        }
    )

    def __init__(
        self,
        app: Callable[..., Awaitable[Any]],
        token_hash: str,
        oauth_server: OAuthServer | None = None,
    ) -> None:
        self.app = app
        self.parsed_hash = parse_scrypt_hash(token_hash)
        self.oauth_server = oauth_server

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()
        if method == "GET" and path == "/health":
            await self.app(scope, receive, send)
            return

        if self.oauth_server is not None and (method, path) in self._OAUTH_PASSTHROUGH_ROUTES:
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

        principal: AuthPrincipal | None = None
        if self.oauth_server is not None and token.count(".") == 2:
            verified = self.oauth_server.verify_access_token(token)
            if verified is not None:
                principal = AuthPrincipal(
                    kind="oauth",
                    scopes=verified.scopes,
                    client_id=verified.client_id,
                )

        if principal is None and verify_bearer_token(token, self.parsed_hash):
            principal = AuthPrincipal(
                kind="static_bearer",
                scopes=ALL_MAIL_SCOPES,
                client_id=None,
            )

        if principal is None:
            await self._send_401(send, "invalid token")
            return

        ctx_token = _CURRENT_PRINCIPAL.set(principal)
        try:
            await self.app(scope, receive, send)
        finally:
            _CURRENT_PRINCIPAL.reset(ctx_token)

    def _www_authenticate_value(self) -> bytes:
        if self.oauth_server is not None:
            return f'Bearer resource_metadata="{self.oauth_server.resource_metadata_url}"'.encode("ascii")
        return b"Bearer"

    async def _send_401(self, send: Any, detail: str) -> None:
        body = json.dumps({"error": "unauthorized", "detail": detail}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"www-authenticate", self._www_authenticate_value()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
