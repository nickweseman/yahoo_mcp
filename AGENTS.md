# AGENTS.md

Self-hosted MCP server providing strictly read + draft-only access to Nick's Yahoo Mail accounts on a local Windows PC behind Cloudflare Tunnel + Access, implemented as a small owned Python server (`outlook_mcp`, `mcp==2.4.0` + `pywin32==312`) talking to Classic Outlook via COM so Classic Outlook handles Yahoo OAuth2 sign-in and token refresh.

## Status (as of 2026-12-21)

- **Phase 0 (Review & verify): SIGNED OFF (2026-12-20, commits `1448ef6`, `de08949`).**
- **Phase 1 (Classic Outlook COM MCP server + launcher + tunnel + Task Scheduler): SIGNED OFF (2026-12-20, commits `936d2ec`, `0e41f65`) — ready for Phase 2.**
  - **Pivoted from `@n24q02m/email` IMAP to owned Python Classic Outlook COM server (`outlook_mcp`)** after Yahoo withheld App Passwords across all tested accounts/devices (mobile, desktop Edge, old/new, 2FA/non-2FA) and blocks self-service `mail-r`/`mail-w` OAuth2 scopes. Superseded Node `package.json` / `package-lock.json` removed after live replacement verification.
  - **Unit tests:** `7 passed` (`.\.venv\Scripts\python.exe -m pytest -v`).
  - **Live verification (2 Yahoo accounts in Phase 1):** Cloudflare Access (whole-host PIN + `/mcp` AI bypass) + Tunnel to `127.0.0.1:8891` + scrypt bearer auth (`yahoo-mcp:token-hash`) + Classic Outlook COM (`tools/list`, `list_accounts` allowlist isolation, `search_messages` `<untrusted_email_content>` wrapping, and `create_draft` on both accounts synced to Yahoo webmail's `Draft` folder) all verified **PASS**.
  - **Task Scheduler:** `YahooMailMCP` registered (`Author = _Nick`, `LogonType = Interactive`, `RunLevel = Limited`, `MultipleInstancesPolicy = StopExisting`, restart-on-failure enabled, windowless `.venv\Scripts\pythonw.exe -m outlook_mcp.server`). Updated 2026-12-21 so re-running `YahooMailMCP` in Task Scheduler stops the old instance and starts a fresh one (picking up `data/allowed_accounts.txt` edits — verified live across back-to-back reruns with 4 allowlisted accounts, fresh PID, and `GET /health` 200).

## Where work picks up next

**Phase 2 (Live verification & expanding accounts 3–7 when ready):**
1. As Nick adds Yahoo accounts 3–7 into Classic Outlook (via Yahoo OAuth2) and appends their addresses to git-ignored `data/allowed_accounts.txt` (then restarts the `YahooMailMCP` task), verify all added accounts appear in `list_accounts` with `drafts_folder: "Draft"` and no non-Yahoo accounts leak.
2. Verify per-account `read_message`, cross-account `search_messages`, `set_message_flags` (reversible read/flag), `create_reply_draft`, and `create_forward_draft` (confirming drafts land in the right Yahoo account's `Draft` folder and nothing is sent).
3. Verify untrusted-content handling on a real message containing instruction-like text.
4. Verify phone/cellular PIN flow on the custom domain and logged-out PC `502` behavior after PIN.

## Layout

- `SPEC.md` — Project specification, approved decisions (including 2026-12-20 Classic Outlook COM pivot), architecture, and phase exit criteria.
- `AGENTS.md` — Project state, verification results, decisions, and handoff.
- `CLAUDE.md` — Single-line pointer `@AGENTS.md`.
- `.gitattributes` / `.gitignore` — LF line endings; ignores `.venv/`, `data/`, `__pycache__/`, `node_modules/`, `.env*`, logs.
- `requirements.txt` — Exact pinned Python dependencies (`mcp==2.4.0`, `pywin32==312`, `pytest==9.2.0`), installed in git-ignored `.venv/`.
- `outlook_mcp/` — Owned read + draft-only Python MCP server:
  - `outlook_mcp/auth.py` — `scrypt$<n>$<r>$<p>$<salt>$<key>` bearer verifier (compatible with `yahoo-mcp:token-hash`) + ASGI `BearerAuthMiddleware` (`/health` allowed on loopback; `/mcp` requires valid bearer).
  - `outlook_mcp/allowlist.py` — Fail-closed loader for git-ignored `data/allowed_accounts.txt`.
  - `outlook_mcp/security.py` — Strips invisible/bidi Unicode format chars, neutralizes `<untrusted_email_content>` breakout tags, wraps email payloads with security warning.
  - `outlook_mcp/com_bridge.py` — Dedicated STA COM worker thread (`pythoncom.CoInitialize()`) with 30s timeout; implements only `list_accounts`, `list_folders`, `search_messages`, `read_message`, `set_message_flags`, `create_draft`, `create_reply_draft`, `create_forward_draft` (`Send()`, `Delete()`, and user `Move()` do not exist).
  - `outlook_mcp/win_runtime.py` — Win32 `CredReadW` + `CreateMutexW`/`WaitForSingleObject` (`Local\yahoo-mcp-server-8891`, waits up to 5s for a stopping instance to release the mutex) so `pythonw.exe` runs windowless with no PowerShell/Terminal popup and restarts cleanly.
  - `outlook_mcp/server.py` — `MCPServer` (`mcp==2.4.0`) Streamable HTTP app on `127.0.0.1:8891/mcp` + `GET /health` + `BearerAuthMiddleware` (routes windowless logs to git-ignored `data/server.log`).
- `tests/test_outlook_mcp.py` — Automated pytest suite covering scrypt auth, allowlist fail-closed/isolation, untrusted-content sanitization, HTTP auth gates, and draft-only tool surface.
- `start-yahoo-mcp.ps1` — Windows PowerShell 5.1 launcher for interactive/manual console runs.
- `install-task.ps1` — Registers the `YahooMailMCP` AtLogOn Task Scheduler task (`Author = _Nick`, `LogonType = Interactive`, `RunLevel = Limited`, `MultipleInstancesPolicy = StopExisting`, restart-on-failure) launching `.venv\Scripts\pythonw.exe -m outlook_mcp.server` windowless.

## Phase 1 Configuration & Verification Results (2026-12-20)

### 1. Local Secrets & Config (never committed)

- **Windows Credential Manager (Generic Credential):**
  - `yahoo-mcp:token-hash` — User name: `token-hash`, Password: `scrypt$...` hash (raw bearer token in Nick's password manager only; never in repo/chat).
- **Git-ignored allowlist file:**
  - `data/allowed_accounts.txt` — One Yahoo email address per line (`#` comments ignored). Currently contains 2 Yahoo accounts for Phase 1; add accounts 3–7 later and restart `YahooMailMCP`.
- **Yahoo credentials:** None stored by this project. Classic Outlook holds Yahoo OAuth2 tokens (`tp_yahoo_imap_Oauth2`) natively.

### 2. Cloudflare Access + Tunnel (live on the custom domain)

- Whole-host Self-hosted Access app (path blank, Nick-only policy, One-time PIN only, Instant Auth ON, 1-month session, Cloudflare One Client auth OFF) — gates `/` and `/health`.
- Second Self-hosted Access app scoped to path `/mcp` with existing AI bypass policy — lets MCP clients reach `/mcp` directly; server bearer token is the `/mcp` gate.
- `home-pc` Tunnel published-application route to `http://127.0.0.1:8891` (path blank, HTTP Host Header empty).

### 3. Gate, Live COM, and Task Scheduler Verification (all PASS, 2026-12-20)

- **Unit tests:** `6 passed in 2.36s` (`.\.venv\Scripts\python.exe -m pytest -v`).
- **Fail-closed launcher check:** Exits `1` when `data/allowed_accounts.txt` or `yahoo-mcp:token-hash` is missing/malformed; zero prompts, zero secrets logged.
- **Listener address:** `127.0.0.1:8891` only (`Listen`); no `0.0.0.0` or `::` binding.
- **Local `GET /health`:** `200 {"status":"ok","server":"yahoo-outlook-mcp","mode":"draft-only"}`.
- **Unauthenticated `GET /` (custom domain):** `HTTP 302` → Cloudflare Access login.
- **Unauthenticated `GET /health` (custom domain):** `HTTP 302` → Cloudflare Access login.
- **Unauthenticated `POST /mcp` (no bearer, custom domain):** `HTTP 401`, `www-authenticate: Bearer`, `missing or malformed Authorization header`.
- **`POST /mcp` (wrong bearer, custom domain):** `HTTP 401`, `www-authenticate: Bearer`, `invalid token`.
- **`POST /mcp` (valid bearer, custom domain — run locally by Nick):**
  - `tools/list`: returned exact 8 read/draft-only tools (`list_accounts`, `list_folders`, `search_messages`, `read_message`, `set_message_flags`, `create_draft`, `create_reply_draft`, `create_forward_draft`).
  - `list_accounts`: returned only the 2 allowlisted Yahoo accounts (`drafts_folder: "Draft"`); non-Yahoo Outlook account excluded.
  - `search_messages`: succeeded via Classic Outlook COM, wrapped in `<untrusted_email_content>` with security warning.
  - `create_draft`: succeeded on both allowlisted Yahoo accounts (`saved_to_drafts: true`, `sent: false`, `drafts_folder: "Draft"`); Nick confirmed both drafts appeared in Yahoo webmail's Drafts.
- **Task Scheduler (`YahooMailMCP`):**
  - Principal verified: `LogonType = Interactive`, `RunLevel = Limited`, `Author = _Nick`, `State = Running`.
  - Double-bind prevention: second `start-yahoo-mcp.ps1` launch exited `0` without double-bind.
  - Restart test: stopped task + listener PID, restarted via `Start-ScheduledTask` → fresh PID listening on `127.0.0.1:8891`, `GET /health` returned `200 ok`.

### 4. Known Gotchas & Operational Notes

- **Classic Outlook must be open in the signed-in Windows session:** COM requires an interactive desktop session (`LogonType = Interactive`, `RunLevel = Limited`). Locked screen is fine; signed-out PC returns `502` after Access PIN (expected).
- **Modal Outlook dialogs:** If Classic Outlook blocks on a modal dialog, COM calls time out cleanly after `30s` (`YAHOO_MCP_COM_TIMEOUT_SECONDS`) rather than hanging the HTTP server forever.
- **Draft sync latency:** Classic Outlook uploads newly saved IMAP drafts on its Send/Receive cycle (or immediately on **Send / Receive → Update Folder**).
- **Office license dependency:** Classic Outlook currently uses a work-provided Microsoft 365 license; swapping to a personal license later requires no code changes.
- **Remaining unverified items (for Phase 2):** `create_reply_draft`, `create_forward_draft`, `set_message_flags`, accounts 3–7, phone/cellular PIN check, and logged-out `502` check.

## Rules (do not regress)

- Never add send, move, archive, delete, trash, or attachment-save-to-disk tools to `outlook_mcp`.
- Always bind `HOST=127.0.0.1` on port `8891` and enforce scrypt bearer auth on `/mcp`.
- Always enforce the fail-closed mailbox allowlist (`data/allowed_accounts.txt`) so non-Yahoo accounts in Classic Outlook are never exposed.
- Always wrap email content returned by `search_messages` and `read_message` in `<untrusted_email_content>`.
- Never commit emails, personal names, bearer tokens, token hashes, `data/allowed_accounts.txt`, or the custom domain to the repo.
- Never expose `/` or `/health` without whole-host Cloudflare Access (Nick-only PIN) in front, and never expose `/mcp` without bearer-token auth.
- Keep Task Scheduler task `YahooMailMCP` at `Author = _Nick`, `LogonType = Interactive`, `RunLevel = Limited`.

## Environment

- OS: Windows 11, PowerShell 5.1 (`&&` unsupported; use `;` and `$LASTEXITCODE`).
- Python: `3.12.10` (`C:\programs\Python\Python312\python.exe`), project venv at `.venv\Scripts\python.exe` (`mcp==2.4.0`, `pywin32==312`, `pytest==9.2.0`).
- Node.js: `v26.15.0` (`C:\Program Files\nodejs\node.exe`), npm `11.21.3`.
- Classic Outlook: Microsoft 365 desktop (Win32 COM) with Yahoo OAuth2 (`tp_yahoo_imap_Oauth2`).
- GitHub CLI (`gh`): not installed; use `git` directly against `https://github.com/nickweseman/yahoo_mcp.git`.

## Decided: do not raise again

- Sending mail from agents — declined 2026-12-20 — drafts only; user reviews and sends.
- Move/archive/delete/organize tools — declined 2026-12-20 — omitted from server by design.
- Yahoo App Passwords / `@n24q02m/email` IMAP path — declined/blocked 2026-12-20 — Yahoo withheld App Passwords across all tested accounts/devices (mobile, desktop Edge, old/new, 2FA/non-2FA).
- Yahoo OAuth2 fork of `@n24q02m/email` — declined 2026-12-20 — `developer.yahoo.com` restricts `mail-r`/`mail-w` scopes to corporate/commercial partners (`invalid_scope` for personal apps).
- Mailspring built-in MCP — declined 2026-12-20 — requires Yahoo App Passwords (no Yahoo OAuth2) and mid-level tier exposes archive/move/trash.
- Forking `Robvred/outlook-mcp` — declined 2026-12-20 — small owned Python server is cleaner, natively serves Streamable HTTP + scrypt bearer auth, and omits destructive code paths entirely.
- Gmail accounts (linked in Yahoo Mail UI) — declined 2026-12-20 — excluded for now; revisit only if Nick asks.
- Public/unauthenticated exposure of `/` or `/health`, or exposing `/mcp` without bearer-token auth — declined 2026-12-20 — whole-host Access covers `/` and `/health`; `/mcp` uses AI bypass + mandatory bearer token.
- Cloudflare Access service tokens — declined 2026-12-20 — dashboard secret display broken; replaced by `/mcp` AI bypass + bearer token.

## History

- 2026-12-20: Phase 0 upstream review (`@n24q02m/email@1.54.0`, `@n24q02m/hull@0.15.3`, port `127.0.0.1:8891`) completed and signed off (commits `1448ef6`, `de08949`).
- 2026-12-20: Initial Phase 1 Steps 1–5 completed with `@n24q02m/email` (`35cea00`), then blocked at Step 6 when Yahoo withheld App Passwords across all tested accounts/devices.
- 2026-12-20: Classic Outlook Yahoo OAuth2 + multi-account + Yahoo `Draft` sync verified live; pivoted to owned Python Classic Outlook COM MCP server (`outlook_mcp`), verified all unit/gate/live COM/draft/windowless Task Scheduler checks with 2 Yahoo accounts, removed superseded Node files, and signed off Phase 1 (commits `936d2ec`, `0e41f65`).
