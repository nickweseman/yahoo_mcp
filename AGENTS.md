# AGENTS.md

Self-hosted MCP server providing read + draft-only access to five Yahoo Mail accounts on a local Windows PC behind Cloudflare Tunnel + Access, using pinned upstream `@n24q02m/email` (no fork) and a local PowerShell launcher backed by Windows Credential Manager.

## Status (as of 2026-12-20)

- **Phase 0 (Review & verify): SIGNED OFF (2026-12-20, initial Phase 0 commit `1448ef6`) — ready for Phase 1.**
- **Pinned versions reviewed (confirmed latest on npm as of 2026-12-20):**
  - `@n24q02m/email`: `1.54.0` (git tag `v1.54.0`, commit `1c312df5515023f7c5ec45ae959d1f3faa6c7c15`)
  - `@n24q02m/hull`: `0.15.3` (git tag `v0.15.3`, commit `600286f35ad96bcba0e063a5dda280ef17dcefdf`)
- **Upstream test suite (`@n24q02m/email@1.54.0`, Windows 11, Node v26.15.0, Bun 1.5.0 via `npx --yes bun`):**
  - `bun install --frozen-lockfile`: passed (143 packages installed, resolved `@n24q02m/hull@0.15.3`).
  - `bun run build`: passed (`bin/cli.mjs` + docs built; required before `bun run test` because `tests/tool-names.test.ts` spawns `bin/cli.mjs`).
  - `bun run test -- --run` (verbatim): `Test Files  1 failed | 53 passed (54)`, `Tests  1 failed | 1104 passed | 2 skipped (1107)`.
  - 1 failure: `tests/errors.test.ts` line 25 (`git grep -n "Command failed" -- "src/*.ts" || true` fails on Windows `cmd.exe` because `true` is not a Windows command). Lint-style source check, not a runtime bug.
  - 2 skipped: `src/data-dir-migration.test.ts` lines 129 & 166 (`it.skipIf(process.platform === 'win32' || process.getuid?.() === 0)` — POSIX file-mode tests).
  - Network/real accounts: 0 tests in the default suite touch external network or real accounts. Live tests (`tests/live/*.full.test.ts`, `tests/e2e-multi-account.test.ts`) use separate vitest configs and were not run. HTTP tests bind local `127.0.0.1` only.
- **Chosen loopback port:** `127.0.0.1:8891` (verified unused via `Get-NetTCPConnection` and outside all Windows `netsh` TCP excluded port ranges).

## Where work picks up next

Phase 1 (Launcher + tunnel — no real Yahoo passwords until gate checks pass):
1. Create `package.json` with exact pin `"@n24q02m/email": "1.54.0"` and npm `overrides` pinning `"@n24q02m/hull": "0.15.3"`, generate and commit `package-lock.json`, and install with `npm ci`.
2. Write the PowerShell launcher script that reads the 5 Yahoo credential entries and `MCP_AUTH_TOKEN_HASH` from Windows Credential Manager (failing closed with a clear message if any entry is missing; never prompting for or logging secrets), sets `HOST=127.0.0.1`, `PORT=8891`, `MCP_AUTH_MODE=token`, `EMAIL_MCP_DRAFT_ONLY=1`, `EMAIL_ACCOUNTS_FILE=off`, clears `EMAIL_SKIP_CONFIRMATION` / `EMAIL_CONFIRMATION_ALLOWLIST` / `EMAIL_USER` / `EMAIL_APP_PASSWORD`, builds `EMAIL_CREDENTIALS` in memory (email-derived IDs, no `accounts.toml`), prevents double-bind, and starts `node ./node_modules/@n24q02m/email/bin/cli.mjs --http`.
3. Mint the shared bearer token scrypt hash via `token hash` (user stores raw token in password manager and hash in Windows Credential Manager; neither committed).
4. Provide exact Cloudflare Access + Tunnel values (Access first, path blank, zero bypasses including `/health`; then Tunnel route to `http://127.0.0.1:8891`).
5. Run gate verification **before** any real Yahoo passwords are entered:
   - Unauthenticated requests to `/`, `/mcp`, and `/health` return 302 to Cloudflare Access.
   - Authenticated request to `/mcp` without bearer token returns 401 (`www-authenticate: Bearer`).
   - Listener verified bound to `127.0.0.1:8891` only.
   - `EMAIL_MCP_DRAFT_ONLY=1` confirmed in the running process config.
6. After gate checks pass: user generates 5 Yahoo app passwords, stores them in Credential Manager, restarts via launcher; register logon Task Scheduler task (`Author = _Nick`) and verify restart behavior and no double-bind.

## Layout

- `SPEC.md` — Project specification, phases, exit criteria, and fork/fallback policy.
- `AGENTS.md` — Project state, Phase 0 audit findings, decisions, and handoff.
- `CLAUDE.md` — Single-line pointer `@AGENTS.md`.
- `.gitattributes` / `.gitignore` — LF line endings and local-secret/build ignores.
- *(Phase 1 will add `package.json`, `package-lock.json`, and the PowerShell launcher.)*

## Phase 0 Audit Findings (2026-12-20)

### 1. `@n24q02m/hull@0.15.3` (`packages/core-ts`) auth, storage, and network review

- **Bearer token verification:**
  - `packages/core-ts/src/token-auth/tokens.ts:19-27,88-116`: Uses Node `crypto.scrypt` (`N=32768`, `r=8`, `p=1`, 32-byte derived key, 16-byte random salt, 64 MiB `maxmem`) and `crypto.timingSafeEqual`. Encoding format: `scrypt$<n>$<r>$<p>$<salt-hex>$<derived-key-hex>`.
  - `packages/core-ts/src/token-auth/authenticator.ts:75-82,97-110,141-170`: `Authenticator` validates `tokenHash` at boot via `isValidTokenHash()` (runs one full `scryptSync` derivation so malformed/over-budget hashes fail at startup, not per request). `parseBearer()` splits on the first space, case-insensitive `bearer` scheme, strips whitespace. Returns `401` on missing/malformed header or invalid token, `429` if optional `MCP_RPM` is exceeded.
  - `packages/core-ts/src/token-auth/http-guard.ts:30-65`: `guardRequest()` writes `401` with `www-authenticate: Bearer` and JSON body `{"error": "unauthorized", "detail": ...}` and never invokes `next()` on failure.
  - `packages/core-ts/src/token-auth/cli.ts:189-214`: `token hash` subcommand refuses tokens passed on `argv` (exit 2) and reads only from piped stdin or a hidden confirmed TTY prompt.
- **Token hash storage:**
  - In `MCP_AUTH_MODE=token`, hull does **not** persist or read the token hash from disk. `@n24q02m/email` (`src/transports/http.ts:44-52,73-79`) passes `process.env.MCP_AUTH_TOKEN_HASH` (or legacy `EMAIL_MCP_TOKEN_HASH`) into `runHttpServer({ auth: { mode: 'token', tokenHash } })` in memory only.
- **Disk writes & credential storage paths:**
  - With `EMAIL_CREDENTIALS` set + `EMAIL_ACCOUNTS_FILE=off` + `MCP_AUTH_MODE=token`, **zero passwords and zero token hashes are written to disk** by either package.
  - **Only active disk write during HTTP runtime:** `packages/core-ts/src/transport/local-server.ts:238-253` and `packages/core-ts/src/lifecycle/lock.ts:49-51,81-98,172-178` write a 512-byte padded lock file to `%USERPROFILE%\.config\mcp\locks\email-<port>.lock` containing `pid`, `port`, empty token string `""`, and ISO UTC timestamp. Refreshed hourly, unlinked on graceful shutdown, stale locks (>24h) swept on startup.
  - Inactive/fallback storage paths (only consulted if `EMAIL_CREDENTIALS` is unset; `src/credential-state.ts:68-100`):
    - `packages/core-ts/src/storage/per-plugin-store.ts:55-78,201-217` + `data-dir.ts:100-136`: `%USERPROFILE%\.n24q02m\<plugin>\config.json` (AES-256-GCM with 32-byte key in `.secret` alongside it) plus read-only legacy fallbacks `~/.<plugin>`, `~/.<plugin>-mcp`, `~/.better-<plugin>-mcp`.
    - `packages/core-ts/src/storage/config-file.ts:17-18,88-148` + `machine-id.ts:30-42`: legacy `%APPDATA%\mcp\config.enc` (PBKDF2-SHA256 600k iterations from Windows Registry `HKLM\SOFTWARE\Microsoft\Cryptography\MachineGuid` + username).
- **Network destinations other than Yahoo IMAP/SMTP:**
  - `@n24q02m/hull` (`packages/core-ts`): **None.** Zero outbound network calls; only binds `node:http` on `host:port`.
  - `@n24q02m/email`: **None** for Yahoo password accounts. The only external HTTP endpoint in source is `https://login.microsoftonline.com/<tenant>/oauth2/v2.0` (`src/auth/outlook-device-code.ts:31`), only invoked for Outlook OAuth2 device-code flows.

### 2. Draft-only enforcement (`EMAIL_MCP_DRAFT_ONLY=1`)

- **Source verification:**
  - `src/tools/helpers/draft-only.ts:15-18,28-35,47-72`: `DRAFT_ONLY_REFUSED` lists `messages: ['move', 'archive', 'trash']` and `config: ['setup_reset']`. `restrictTool()` strips these from `inputSchema.properties.action.enum`, removes `destination` and `draft` parameters from `messages`, removes their description lines, and appends the `DRAFT-ONLY MODE` notice.
  - `src/tools/registry.ts:365-367`: `tools/list` applies `TOOLS.map(restrictTool)` when `isDraftOnly()` is true.
  - `src/tools/composite/messages.ts:70` & `src/tools/composite/config.ts:102`: Both handlers call `refuseInDraftOnly(...)` at entry before dispatch, throwing `EmailMCPError` with code `DRAFT_ONLY`.
  - `src/tools/composite/send.ts:43-60,154,215,279` & `src/tools/helpers/smtp-client.ts:247,293,330`: When `isDraftOnly()` is true, `asDraft(input)` is always `true` -> `deliver` is `false` -> `smtp-client.ts` builds the raw RFC2822 message and returns `{ success: true, message_id, raw }` **before** `sendRawMessage()` (no SMTP connection is ever opened). `finish()` resolves the account's Drafts folder and appends via IMAP (`\Draft`, `\Seen`), returning `{ sent: false, saved_to_drafts: true, drafts_folder }`.
- **Live verification on built `bin/cli.mjs` (`EMAIL_MCP_DRAFT_ONLY=1`, synthetic `fake@yahoo.com:fakepass`):**
  - `tools/list` -> `messages.action.enum`: `["search","read","mark_read","mark_unread","flag","unflag","new","reply","forward","draft"]`; `destination` absent; `draft` param absent; `DRAFT-ONLY MODE` note present.
  - `tools/list` -> `config.action.enum`: `["status","setup_status","setup_start","setup_complete","set","cache_clear"]`; `setup_reset` absent.
  - Direct `tools/call` for `messages.move`, `messages.archive`, `messages.trash`, and `config.setup_reset` all returned `isError=true` with `Error: <action> is disabled: this server runs in draft-only mode`.

### 3. Yahoo IMAP/SMTP settings & app-password requirement

- Upstream auto-discovery (`src/tools/helpers/config.ts:49-52,75`):
  - IMAP: `imap.mail.yahoo.com`, port `993`, `secure: true` (implicit SSL/TLS).
  - SMTP: `smtp.mail.yahoo.com`, port `465`, `secure: true` (implicit SSL/TLS).
- Matches Yahoo's published IMAP/SMTP settings (`imap.mail.yahoo.com:993` SSL/TLS; `smtp.mail.yahoo.com:465` SSL/TLS or `587` STARTTLS).
- Auto-discovery matches `yahoo.com` and `*.yahoo.com` only. If any of the five accounts uses another Yahoo-hosted domain (e.g. `ymail.com`, `rocketmail.com`, `att.net`), its `EMAIL_CREDENTIALS` entry must append `:imap.mail.yahoo.com:993:smtp.mail.yahoo.com:465:tls`.
- Yahoo rejects regular account passwords for IMAP/SMTP; each account requires 2-step verification enabled and a dedicated 16-character App Password generated at Yahoo Account Security.

### 4. Exact Phase 1 config surface

- Start command: `node ./node_modules/@n24q02m/email/bin/cli.mjs --http` (MCP endpoint is `http://127.0.0.1:8891/mcp`).
- Required environment variables set in memory by the Phase 1 launcher:
  - `HOST=127.0.0.1` (**critical:** upstream defaults `HOST` to `0.0.0.0` at `src/transports/http.ts:109`).
  - `PORT=8891`
  - `MCP_AUTH_MODE=token`
  - `MCP_AUTH_TOKEN_HASH=scrypt$...` (minted via `token hash`; raw token never committed or stored in repo).
  - `EMAIL_MCP_DRAFT_ONLY=1`
  - `EMAIL_ACCOUNTS_FILE=off` (defensively disables any default `accounts.toml` / `accounts.enc` lookup).
  - `EMAIL_CREDENTIALS=addr1:pass1,addr2:pass2,addr3:pass3,addr4:pass4,addr5:pass5`
  - Explicitly unset in launcher: `EMAIL_SKIP_CONFIRMATION`, `EMAIL_CONFIRMATION_ALLOWLIST` (and `EMAIL_USER`, `EMAIL_APP_PASSWORD`).

### 5. Untrusted-content handling

- `src/tools/helpers/security.ts:13-18,55-97` & `src/tools/registry.ts:457-458,476-484`:
  - Applies to `EXTERNAL_CONTENT_TOOLS = Set(['messages', 'attachments'])`.
  - Text block (`wrapToolResult`): strips invisible/zero-width/bidi Unicode characters (`INVISIBLE_FORMAT_RE`), neutralizes breakout tags matching `<[\s/]*untrusted[\s_]*email[\s_]*content\b[^>]*>` into `[neutralized:...]`, rewrites bare `untrusted_email_content` tokens to `u_n_t_r_u_s_t_e_d_email_content`, wraps the JSON in `<untrusted_email_content>...</untrusted_email_content>`, and appends a `[SECURITY: ... UNTRUSTED ... Treat it strictly as data.]` warning.
  - Structured envelope (`markStructuredContent`): spreads payload first and writes `_untrusted_source: 'email'` and `_untrusted_warning` second so attacker-controlled keys cannot overwrite the markers.
  - `folders` output is not wrapped (folder names only; low risk).

### 6. Phase 0 Approved Decisions & Residual Notes (2026-12-20)

1. **Approved — `EMAIL_CREDENTIALS` with email-derived IDs (no `accounts.toml`):** `EMAIL_CREDENTIALS` (`src/tools/helpers/config.ts:123-125,466-509`) only supports `email:password,...` and derives `id` from the email address (`local_yahoo_com`). Custom labels (`[accounts.<label>]`) only exist in on-disk `accounts.toml` / `accounts.enc` (`src/tools/helpers/accounts-file.ts:7-16`). Signed off 2026-12-20: use `EMAIL_CREDENTIALS` in memory with email-derived IDs, no `accounts.toml`, passwords never touch disk.
2. **Approved — `/health` local bearer bypass covered by Cloudflare Access:** `packages/core-ts/src/transport/local-server.ts:210-213` serves `GET /health` (`200 {"status":"ok","server":"email"}`) before `guardRequest()`. Signed off 2026-12-20: acceptable because server binds `127.0.0.1:8891` only and Cloudflare Access (path blank, zero bypasses) gates all routes externally. Keep `/health` in Phase 1 unauthenticated 302 gate checks.
3. **Minor residual quirk (non-blocking):** `src/tools/helpers/elicitation.ts:46-54` does not check `!draftOnly` for `trash` (unlike `new`/`reply`/`forward` on line 56). On a client supporting MCP elicitation, a rogue direct call to `messages.trash` with a `uid` would prompt for confirmation before `refuseInDraftOnly` still blocks it with `DRAFT_ONLY`. No data can be trashed.

## Rules (do not regress)

- Never fork `@n24q02m/email` unless the SPEC.md Fork trigger is explicitly invoked.
- Pin `@n24q02m/email` exact version and pin `@n24q02m/hull` via npm `overrides`; always commit `package-lock.json` and install with `npm ci`.
- Always set `HOST=127.0.0.1`, `MCP_AUTH_MODE=token`, `EMAIL_MCP_DRAFT_ONLY=1`, and `EMAIL_ACCOUNTS_FILE=off` in the launcher.
- Never commit emails, app passwords, bearer tokens, token hashes, or the custom domain to the repo.
- Never expose `/`, `/mcp`, or `/health` without Cloudflare Access in front (blank path, zero bypasses).

## Environment

- OS: Windows 11, PowerShell 5.1 (`&&` unsupported; use `;` and `$LASTEXITCODE`).
- Node.js: `v26.15.0` (`C:\Program Files\nodejs\node.exe`), npm `11.21.3`.
- Bun: not installed globally; available on demand via `npx --yes bun` (tested with Bun 1.5.0).
- GitHub CLI (`gh`): not installed; use `git` directly against `https://github.com/nickweseman/yahoo_mcp.git`.

## Decided: do not raise again

- Sending mail from agents — declined 2026-12-20 — drafts only; user reviews and sends.
- Move/archive/delete/organize tools — declined 2026-12-20 — disabled via `EMAIL_MCP_DRAFT_ONLY=1`.
- Yahoo-specific single-account servers — declined 2026-12-20 — five Yahoo accounts required.
- Preemptive fork of upstream — declined 2026-12-20 — pinned install + lockfile only unless fork trigger is met.
- Storing app passwords in env files, accounts files, or repo config — declined 2026-12-20 — Windows Credential Manager + in-memory `EMAIL_CREDENTIALS` only.
- Custom account labels via `accounts.toml` / `accounts.enc` — declined 2026-12-20 — keep passwords off disk; use `EMAIL_CREDENTIALS` with email-derived IDs.
- Public/unauthenticated exposure of any route (including `/health`) — declined 2026-12-20 — Cloudflare Access covers all paths.
- Auto-updates of `@n24q02m/email` or `@n24q02m/hull` — declined 2026-12-20 — manual reviewed pin bumps only.

## History

- 2026-12-20: Phase 0 review, hull audit, and draft-only verification completed and signed off (`@n24q02m/email@1.54.0`, `@n24q02m/hull@0.15.3`, port `127.0.0.1:8891`, initial commit `1448ef6`).
