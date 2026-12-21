"""Comprehensive unit tests for dual auth (static scrypt bearer + OAuth 2.1)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from starlette.testclient import TestClient

from outlook_mcp.oauth import OAuthServer, StaticOAuthClient, _b64url_encode, _sha256_hex
from outlook_mcp.server import create_app
from tests.test_outlook_mcp import _FakeBridge, _make_scrypt_hash

TEST_PUBLIC_URL = "https://mail.example.com"
TEST_RESOURCE = f"{TEST_PUBLIC_URL}/mcp"
TEST_SIGNING_KEY = "unit-test-oauth-signing-key-at-least-32-chars-long-0123456789"


def _make_pkce_pair() -> tuple[str, str]:
    verifier = "test-pkce-code-verifier-with-sufficient-entropy-0123456789abcdef"
    challenge = _b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def _extract_csrf(html_body: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_body)
    assert match is not None, f"CSRF token not found in HTML: {html_body[:300]}"
    return match.group(1)


def _mcp_headers(token: str) -> dict[str, str]:
    return {
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {token}",
        "Host": "mail.example.com",
    }


def _complete_authorize_flow(
    client: TestClient,
    *,
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    scope: str | None = None,
    approve_scopes: list[str] | None = None,
    state: str = "state-123",
    resource: str | None = TEST_RESOURCE,
) -> str:
    params: dict[str, str] = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    if scope is not None:
        params["scope"] = scope
    if resource is not None:
        params["resource"] = resource

    r_get = client.get("/oauth/authorize", params=params, follow_redirects=False)
    assert r_get.status_code == 200
    csrf = _extract_csrf(r_get.text)

    selected = approve_scopes if approve_scopes is not None else ["mail:read", "mail:draft"]
    r_post = client.post(
        "/oauth/authorize",
        data={"csrf_token": csrf, "decision": "approve", "scope": selected},
        follow_redirects=False,
    )
    assert r_post.status_code == 302
    loc = urlparse(r_post.headers["location"])
    qs = parse_qs(loc.query)
    assert qs["state"] == [state]
    return qs["code"][0]


def test_discovery_metadata_and_www_authenticate(tmp_path: Path) -> None:
    raw_token = "static-bearer-token-unchanged"
    token_hash = _make_scrypt_hash(raw_token)
    oauth = OAuthServer(
        public_url=TEST_PUBLIC_URL,
        signing_key=TEST_SIGNING_KEY,
        store_path=tmp_path / "oauth_store.json",
    )
    app = create_app(
        token_hash=token_hash,
        bridge=_FakeBridge(frozenset({"acct1@yahoo.com"})),
        oauth_server=oauth,
    )

    with TestClient(app) as client:
        # Both RFC 9728 paths work and match canonical issuer/resource with zero outlook_mcp leakage
        for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            r = client.get(path)
            assert r.status_code == 200
            body = r.json()
            assert body["resource"] == TEST_RESOURCE
            assert body["authorization_servers"] == [TEST_PUBLIC_URL]
            assert body["scopes_supported"] == ["mail:read", "mail:draft"]
            assert "outlook_mcp" not in r.text

        r_as = client.get("/.well-known/oauth-authorization-server")
        assert r_as.status_code == 200
        as_meta = r_as.json()
        assert as_meta["issuer"] == TEST_PUBLIC_URL
        assert as_meta["authorization_endpoint"] == f"{TEST_PUBLIC_URL}/oauth/authorize"
        assert as_meta["token_endpoint"] == f"{TEST_PUBLIC_URL}/oauth/token"
        assert as_meta["registration_endpoint"] == f"{TEST_PUBLIC_URL}/oauth/register"
        assert as_meta["code_challenge_methods_supported"] == ["S256"]
        assert "outlook_mcp" not in r_as.text

        # Unauthenticated /mcp returns 401 with WWW-Authenticate including resource_metadata
        r_401 = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
        )
        assert r_401.status_code == 401
        assert r_401.headers["www-authenticate"] == (
            f'Bearer resource_metadata="{TEST_PUBLIC_URL}/.well-known/oauth-protected-resource"'
        )

        # Static bearer token still works identically for Claude/Muse
        r_list = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            headers=_mcp_headers(raw_token),
        )
        assert r_list.status_code == 200
        assert len(r_list.json()["result"]["tools"]) == 8


def test_full_dcr_pkce_flow_and_refresh_reuse_revocation(tmp_path: Path) -> None:
    store_path = tmp_path / "oauth_store.json"
    raw_token = "static-bearer-token-unchanged"
    oauth = OAuthServer(
        public_url=TEST_PUBLIC_URL,
        signing_key=TEST_SIGNING_KEY,
        store_path=store_path,
    )
    app = create_app(
        token_hash=_make_scrypt_hash(raw_token),
        bridge=_FakeBridge(frozenset({"acct1@yahoo.com"})),
        oauth_server=oauth,
    )

    with TestClient(app) as client:
        # 1. Dynamic Client Registration
        redirect_uri = "https://gemini.google.com/oauth/callback"
        r_reg = client.post(
            "/oauth/register",
            json={
                "client_name": "Gemini Web",
                "redirect_uris": [redirect_uri],
                "token_endpoint_auth_method": "none",
            },
        )
        assert r_reg.status_code == 201
        client_id = r_reg.json()["client_id"]

        # 2. Authorize (PKCE S256)
        verifier, challenge = _make_pkce_pair()
        code = _complete_authorize_flow(
            client,
            client_id=client_id,
            redirect_uri=redirect_uri,
            code_challenge=challenge,
        )

        # 3. Token exchange
        r_tok = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
                "resource": TEST_RESOURCE,
            },
        )
        assert r_tok.status_code == 200
        tok = r_tok.json()
        access_token = tok["access_token"]
        refresh_1 = tok["refresh_token"]
        assert tok["token_type"] == "Bearer"
        assert tok["scope"] == "mail:read mail:draft"

        # Auth code is single-use
        r_replay = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        )
        assert r_replay.status_code == 400
        assert r_replay.json()["error"] == "invalid_grant"

        # 4. Persisted store must NEVER contain plaintext refresh token
        raw_store = store_path.read_text(encoding="utf-8")
        assert refresh_1 not in raw_store
        assert _sha256_hex(refresh_1) in raw_store

        # 5. Call /mcp with OAuth access token -> succeeds for both read & draft
        r_acc = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "list_accounts", "arguments": {}},
            },
            headers=_mcp_headers(access_token),
        )
        assert r_acc.status_code == 200
        assert "acct1@yahoo.com" in r_acc.json()["result"]["content"][0]["text"]

        r_draft = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "create_draft",
                    "arguments": {
                        "account": "acct1@yahoo.com",
                        "to": "dest@example.com",
                        "subject": "Hi",
                        "body": "Draft body",
                    },
                },
            },
            headers=_mcp_headers(access_token),
        )
        assert r_draft.status_code == 200
        assert '"saved_to_drafts": true' in r_draft.json()["result"]["content"][0]["text"]

        # 6. Refresh token rotation
        r_ref = client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": refresh_1,
            },
        )
        assert r_ref.status_code == 200
        access_2 = r_ref.json()["access_token"]
        refresh_2 = r_ref.json()["refresh_token"]
        assert refresh_2 != refresh_1

        # 7. Reuse of old refresh_1 revokes the ENTIRE family!
        r_reuse = client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": refresh_1,
            },
        )
        assert r_reuse.status_code == 400
        assert r_reuse.json()["error"] == "invalid_grant"

        # Now BOTH refresh_2 and access_2 are rejected!
        r_ref2 = client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": refresh_2,
            },
        )
        assert r_ref2.status_code == 400

        r_revoked_mcp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            headers=_mcp_headers(access_2),
        )
        assert r_revoked_mcp.status_code == 401

        # Static bearer token is STILL unaffected after OAuth family revocation!
        r_static_ok = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 4, "method": "tools/list"},
            headers=_mcp_headers(raw_token),
        )
        assert r_static_ok.status_code == 200


def test_scope_enforcement_read_only_token_cannot_draft(tmp_path: Path) -> None:
    oauth = OAuthServer(
        public_url=TEST_PUBLIC_URL,
        signing_key=TEST_SIGNING_KEY,
        store_path=tmp_path / "oauth_store.json",
    )
    app = create_app(
        token_hash=_make_scrypt_hash("static-token"),
        bridge=_FakeBridge(frozenset({"acct1@yahoo.com"})),
        oauth_server=oauth,
    )

    with TestClient(app) as client:
        redirect_uri = "https://gemini.google.com/oauth/callback"
        client_id = client.post(
            "/oauth/register",
            json={"redirect_uris": [redirect_uri]},
        ).json()["client_id"]

        verifier, challenge = _make_pkce_pair()
        code = _complete_authorize_flow(
            client,
            client_id=client_id,
            redirect_uri=redirect_uri,
            code_challenge=challenge,
            scope="mail:read",
            approve_scopes=["mail:read"],
        )
        token = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        ).json()["access_token"]

        # mail:read tool succeeds
        r_read = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "list_accounts", "arguments": {}},
            },
            headers=_mcp_headers(token),
        )
        assert r_read.status_code == 200
        assert r_read.json()["result"].get("isError") is not True

        # mail:draft tool is refused server-side
        r_draft = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "create_draft",
                    "arguments": {
                        "account": "acct1@yahoo.com",
                        "to": "dest@example.com",
                        "subject": "Blocked",
                        "body": "Should fail",
                    },
                },
            },
            headers=_mcp_headers(token),
        )
        assert r_draft.status_code == 200
        res = r_draft.json()
        # MCP returns either JSON-RPC error or tool isError=True containing Insufficient scope
        payload_text = json.dumps(res)
        assert "Insufficient scope" in payload_text or "mail:draft" in payload_text


def test_expired_wrong_audience_and_rotated_key_rejected(tmp_path: Path) -> None:
    raw_static = "static-bearer-survives-key-rotation"
    oauth = OAuthServer(
        public_url=TEST_PUBLIC_URL,
        signing_key=TEST_SIGNING_KEY,
        store_path=tmp_path / "oauth_store.json",
    )
    app = create_app(
        token_hash=_make_scrypt_hash(raw_static),
        bridge=_FakeBridge(frozenset({"acct1@yahoo.com"})),
        oauth_server=oauth,
    )

    def _forge(payload: dict[str, Any], key: str = TEST_SIGNING_KEY) -> str:
        h = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
        p = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode())
        sig = hmac.new(key.encode(), f"{h}.{p}".encode("ascii"), hashlib.sha256).digest()
        return f"{h}.{p}.{_b64url_encode(sig)}"

    now = int(time.time())
    expired_token = _forge(
        {
            "iss": TEST_PUBLIC_URL,
            "sub": "nick",
            "aud": TEST_RESOURCE,
            "client_id": "c1",
            "scope": "mail:read",
            "fam": "f1",
            "jti": "j1",
            "iat": now - 7200,
            "exp": now - 10,
        }
    )
    wrong_aud_token = _forge(
        {
            "iss": TEST_PUBLIC_URL,
            "sub": "nick",
            "aud": "https://other.example.com/mcp",
            "client_id": "c1",
            "scope": "mail:read",
            "fam": "f1",
            "jti": "j2",
            "iat": now,
            "exp": now + 3600,
        }
    )
    wrong_key_token = _forge(
        {
            "iss": TEST_PUBLIC_URL,
            "sub": "nick",
            "aud": TEST_RESOURCE,
            "client_id": "c1",
            "scope": "mail:read",
            "fam": "f1",
            "jti": "j3",
            "iat": now,
            "exp": now + 3600,
        },
        key="a-completely-different-signing-key-after-rotation-0123456789",
    )

    with TestClient(app) as client:
        for bad_tok in (expired_token, wrong_aud_token, wrong_key_token):
            r = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                headers=_mcp_headers(bad_tok),
            )
            assert r.status_code == 401

        # Static bearer token still passes
        r_ok = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            headers=_mcp_headers(raw_static),
        )
        assert r_ok.status_code == 200


def test_static_client_fallback_and_dcr_limits(tmp_path: Path) -> None:
    static_secret = "static-client-secret-value"
    oauth = OAuthServer(
        public_url=TEST_PUBLIC_URL,
        signing_key=TEST_SIGNING_KEY,
        store_path=tmp_path / "oauth_store.json",
        static_client=StaticOAuthClient(
            client_id="gemini-static",
            client_secret_hash=_sha256_hex(static_secret),
            client_name="Gemini Static Client",
            redirect_uris=("https://gemini.google.com/oauth/callback",),
        ),
        dcr_max_clients=2,
        dcr_rate_limit_count=3,
    )
    app = create_app(
        token_hash=_make_scrypt_hash("static-token"),
        bridge=_FakeBridge(frozenset({"acct1@yahoo.com"})),
        oauth_server=oauth,
    )

    with TestClient(app) as client:
        # Static client works with HTTP Basic auth; wrong secret is rejected
        verifier, challenge = _make_pkce_pair()
        code = _complete_authorize_flow(
            client,
            client_id="gemini-static",
            redirect_uri="https://gemini.google.com/oauth/callback",
            code_challenge=challenge,
        )
        bad_basic = base64.b64encode(b"gemini-static:wrong-secret").decode("ascii")
        r_bad = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "https://gemini.google.com/oauth/callback",
                "code_verifier": verifier,
            },
            headers={"Authorization": f"Basic {bad_basic}"},
        )
        assert r_bad.status_code == 401

        good_basic = base64.b64encode(f"gemini-static:{static_secret}".encode()).decode("ascii")
        r_good = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "https://gemini.google.com/oauth/callback",
                "code_verifier": verifier,
            },
            headers={"Authorization": f"Basic {good_basic}"},
        )
        assert r_good.status_code == 200
        assert "access_token" in r_good.json()

        # DCR rejects unsafe redirect URIs
        r_unsafe = client.post("/oauth/register", json={"redirect_uris": ["javascript:alert(1)"]})
        assert r_unsafe.status_code == 400

        # DCR enforces client cap (max 2)
        assert client.post("/oauth/register", json={"redirect_uris": ["https://a.example/cb"]}).status_code == 201
        assert client.post("/oauth/register", json={"redirect_uris": ["https://b.example/cb"]}).status_code == 201
        assert client.post("/oauth/register", json={"redirect_uris": ["https://c.example/cb"]}).status_code == 429
