# Yahoo Mail MCP — SPEC

Give Muse (and Nick's other agents) read + draft access to all seven of Nick's Yahoo Mail accounts through one MCP server running on Nick's PC, exposed at a custom domain behind Cloudflare Tunnel + Access. No fork of upstream.

Project conventions (master branch, hosting, Access pattern, public-repo safety, phase workflow) live in the template AGENTS.md Nick supplies. This spec covers only project-specific requirements.

## Decision record (2026-12-20)

- Upstream: `@n24q02m/email` (generic IMAP/SMTP MCP, multi-account native, Yahoo auto-discovery, HTTP mode with bearer token). Chosen over Yahoo-specific servers because all of those are single-account and Nick has seven Yahoo accounts.
- **No fork.** Pinned install + committed lockfile + a small launcher Nick owns. Fork only if draft-only proves too permissive (see Fork trigger).
- Draft-only mode is the safety model: `EMAIL_MCP_DRAFT_ONLY=1`. Verified in upstream source 2026-12-20 (`src/tools/helpers/draft-only.ts`): send/reply/forward are diverted to the account's Drafts folder; move/archive/trash/setup_reset are removed from the advertised tool surface and refused if called. Search, read, flag changes, and draft creation still work.
- Accepted residual risk in draft-only: a prompt-injected agent can create junk drafts and flip read/flag state. Reversible, nothing leaves the account. Nick reviews and sends drafts himself.

## Approved decisions

- **2026-12-20 — Account IDs via `EMAIL_CREDENTIALS` (no `accounts.toml`):** Custom account labels in upstream `@n24q02m/email@1.54.0` require an on-disk `accounts.toml`/`accounts.enc` file. Approved using `EMAIL_CREDENTIALS` in memory with email-derived IDs (`<local>_yahoo_com` / full email address) so Yahoo app passwords never touch disk.
- **2026-12-20 — `/health` local bearer bypass accepted:** `@n24q02m/hull@0.15.3` serves `GET /health` before bearer-token auth on loopback. Accepted because the whole-host Cloudflare Access application gates `/` and `/health` externally; `/health` must be included in Phase 1 unauthenticated 302 gate verification.
- **2026-12-20 — Auth model updated to whole-host PIN Access + `/mcp` AI bypass + bearer token:** Cloudflare service tokens are not used (dashboard secret display broken). Final model (matching Monarch MCP): Cloudflare Access Nick-only One-time PIN application on the whole host (path blank, covering `/` and `/health`), plus a second Access application scoped to path `/mcp` with the existing AI bypass policy so MCP clients can reach the server directly with the shared bearer token (`MCP_AUTH_MODE=token`, `scrypt` hash) as the `/mcp` gate.
- **2026-12-20 — Account scope finalized at 7 Yahoo accounts (Gmail excluded):** Seven Yahoo Mail accounts are in scope (`yahoo-mcp:account-1` through `yahoo-mcp:account-7`, all required, fail closed if any is missing or malformed). Nick's two Gmail accounts (linked in the Yahoo Mail UI) are excluded because Yahoo IMAP cannot see linked accounts and Gmail app passwords are out of scope for now; revisit only if Nick asks.

## Architecture

- Server runs on Nick's PC (credential locality), binds `127.0.0.1` only, HTTP transport, `MCP_AUTH_MODE=token` (shared bearer token, hash in config — never the raw token in a committed file).
- Cloudflare Tunnel published-application route from the custom domain to the loopback port, behind two Cloudflare Access applications (same pattern as Monarch MCP): (1) whole-host Self-hosted app (path blank, Nick only, One-time PIN, 1-month session) covering `/` and `/health`; (2) `/mcp`-scoped app with the existing AI bypass policy so MCP clients reach `/mcp` directly, gated by the server's shared bearer token (`MCP_AUTH_MODE=token`).
- Launcher (PowerShell, Nick-owned, in this repo): reads the seven Yahoo app passwords from Windows Credential Manager, builds `EMAIL_CREDENTIALS` in memory, sets `EMAIL_MCP_DRAFT_ONLY=1`, `MCP_AUTH_MODE=token`, loopback bind, confirmation allowlist OFF, starts the pinned server. Passwords never touch disk, repo, logs, or chat.
- Autostart at logon via Task Scheduler, same pattern as Nick's other PC apps. Logged-out PC = custom domain 502 after PIN; that is expected, never an unauthenticated fallback.

## Pins and upgrades

- Pin `@n24q02m/email` to an exact version (1.54.0 at spec time; confirm latest reviewed version in Phase 0).
- Pin `@n24q02m/hull` to exact 0.15.3 via npm `overrides` (upstream declares `^0.15.3`; the range must not float).
- Commit the generated `package-lock.json`; installs use `npm ci`. The reviewed dependency tree is the running tree — no transitive float.
- Upgrades are deliberate: read changelog/diff for both packages, re-run Phase 0 checks on the new versions, bump pins + lockfile in one commit, record in AGENTS.md. Never auto-update.

## Phase 0 — Review and verify (no tunnel, no real passwords)

Stop for Nick sign-off at end of phase. Nothing exposed, no Yahoo credentials entered anywhere.

1. Clone upstream at the pinned version; `bun install --frozen-lockfile`; run the full test suite in an isolated environment; report pass/fail counts verbatim. (Neither prior review ran this.)
2. Read `@n24q02m/hull` 0.15.3 auth and storage code end to end: bearer token verification, token hash storage, credential storage paths, what it writes to disk and where, network calls other than Yahoo IMAP/SMTP. Report findings with file/line references. This setup's security depends on hull; it is unreviewed until this step.
3. Verify draft-only enforcement in the pinned build: refused actions absent from tool list and refused when called directly; send/reply/forward land in Drafts (synthetic/local test mailbox or upstream tests — no real account yet).
4. Confirm Yahoo provider settings upstream auto-discovers (IMAP/SMTP host/port/TLS) match Yahoo's published settings; note Yahoo app-password requirement (2-step verification on, per-account app password).
5. Confirm exact env/config surface for: five accounts, account labels, token auth, loopback bind, port choice (pick a free loopback port, record it), draft-only, allowlist off.
6. Record all findings, exact versions, and port in AGENTS.md. Flag anything that changes the architecture before Phase 1.

Exit: test results reported, hull review written up with no unresolved blocker, Nick signs off.

## Phase 1 — Launcher + tunnel (still no real passwords until gate checks pass)

1. Repo: launcher script, `package.json` with exact pins + hull override, committed `package-lock.json`, `.gitignore` covering any local config/state. No hostnames, emails, tokens, or passwords in repo (write "the custom domain").
2. Launcher reads seven app passwords from Windows Credential Manager entries Nick creates (names recorded in AGENTS.md, values never). Fails closed with a clear message if any entry is missing — never prompts for or logs a password.
3. Nick creates Cloudflare Access applications (whole-host Nick-only PIN + `/mcp` AI bypass) + tunnel route to `http://127.0.0.1:8891`. Order: Access first, then route.
4. Gate verification BEFORE real passwords are entered: unauthenticated `/` and `/health` return 302 to Access; unauthenticated `/mcp` without bearer returns 401 from server (not 302); `/mcp` with wrong bearer returns 401; `/mcp` with correct bearer returns `tools/list` in `-GateTest` mode; server listening on loopback `127.0.0.1:8891` only; `EMAIL_MCP_DRAFT_ONLY=1` confirmed in the running process config.
5. Only after gate checks pass: Nick generates seven Yahoo app passwords, stores them in Credential Manager, restarts via launcher.
6. Task Scheduler autostart at logon; verify restart behavior and that a second launch doesn't double-bind.

Exit: gate checks documented, server up behind Access + token, Nick sign-off.

## Phase 2 — Live verification with real accounts

1. List accounts: all seven present with correct labels, no credentials exposed in output.
2. Per account: search + read a known message; confirm correct mailbox, no cross-account bleed.
3. Cross-account search returns results attributed to the right accounts.
4. Draft test: compose a reply via MCP, confirm it lands in that account's Drafts and nothing was sent; Nick deletes the test draft himself.
5. Refusal tests live: move/archive/trash/send attempts are refused or diverted exactly as draft-only promises.
6. Untrusted-content check: read a message containing instruction-like text; confirm how the server wraps/presents it; record behavior in AGENTS.md.
7. Phone/cellular PIN test on the custom domain; PC test; logged-out/restart behavior noted.

Exit: all seven accounts verified read + draft, refusals verified live, AGENTS.md handoff complete, Nick sign-off.

## Fork trigger (only reason to fork)

Fork upstream only if Nick decides draft-only is too much access — specifically wanting to block draft creation, flag changes, or config actions. Expected change is small (~20 lines in upstream's draft-only helper: extend the refused-actions table). If triggered: fork at the pinned version, keep pins/lockfile discipline, document divergence in AGENTS.md, re-run Phase 0 checks on the fork.

## Fallback (named, not planned)

`nikolausm/imap-mcp-server`: multi-account with real read-only/allowlist modes, but stdio-only (no tunnel path without building HTTP) and credential encryption is AES-256-CBC with the key beside the ciphertext. Use only if Phase 0 hull review finds a blocker with no workaround.

## Declined / out of scope

- Sending mail from agents (drafts only; Nick sends).
- Move/archive/delete/organize tools.
- Yahoo-specific single-account servers.
- Forking upstream preemptively.
- Storing app passwords in env files, accounts files, or repo config.
- Public/unauthenticated exposure of any route, including health/status.
- Auto-updates of either package.
- Gmail accounts (linked in Yahoo Mail UI; IMAP cannot see linked accounts and Gmail app passwords are excluded for now — revisit only if Nick asks).
