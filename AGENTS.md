# AGENTS.md

Self-hosted MCP server providing read + draft-only access to seven Yahoo Mail accounts on a local Windows PC behind Cloudflare Tunnel + Access, using pinned upstream `@n24q02m/email` (no fork) and a local PowerShell launcher backed by Windows Credential Manager.

## Status (as of 2026-12-20)

- **Phase 0 (Review & verify): SIGNED OFF (2026-12-20, commits `1448ef6`, `de08949`).** Pinned `@n24q02m/email@1.54.0` + `@n24q02m/hull@0.15.3`, port `127.0.0.1:8891`, upstream suite `1104 passed | 1 failed (Windows cmd.exe lint check) | 2 skipped (POSIX)`.
- **Phase 1 (Launcher + tunnel): Steps 1–5 COMPLETE; Step 6 PAUSED on Yahoo App Password blocker.**
  - **Done:** `package.json` + `package-lock.json` pinned & `npm ci` verified (`@n24q02m/email@1.54.0`, `@n24q02m/hull@0.15.3 overridden`); `start-yahoo-mcp.ps1` built & fail-closed verified for **7 Yahoo accounts** (2 Gmail accounts excluded by decision); `yahoo-mcp:token-hash` stored in Windows Credential Manager; Cloudflare Access (whole-host Nick-only PIN + `/mcp` AI bypass) and Tunnel route to `127.0.0.1:8891` configured on the custom domain; **all Step 5 gate checks passed** (including valid bearer `tools/list` + live `EMAIL_MCP_DRAFT_ONLY=1` schema verification, and 7-slot `-GateTest` re-verification). `-GateTest` server stopped and port `127.0.0.1:8891` is clear.
  - **Blocked (Step 6):** Yahoo Account Security page on the first tested account shows **no** "External connections" / "Create app password" section despite 2-step verification being ON (authenticator + passkey present). Paused for credential-path decision before entering real credentials or registering the logon Task Scheduler task.

## Where work picks up next

1. **Resolve Step 6 credential blocker (user check + decision first — no code changes until decided):**
   - Test Yahoo Account Security (`https://login.yahoo.com/account/security`) on a **trusted desktop Edge session** (non-InPrivate, ad/tracker blockers paused for `yahoo.com`, cookies preserved) across **2–3 of the 7 Yahoo accounts** (and optionally the Yahoo Mail mobile app's Account Security screen) to determine whether the missing "External connections" section is browser-trust withholding or account-wide.
   - **If app passwords are obtainable:** Nick stores the 7 Yahoo app passwords in Windows Credential Manager (`yahoo-mcp:account-1` through `yahoo-mcp:account-7`, User name = Yahoo email, Password = 16-char Yahoo App Password), then resume Phase 1 Step 6:
     1. Start `start-yahoo-mcp.ps1` (normal mode, no `-GateTest`) and confirm all 7 accounts load cleanly on `127.0.0.1:8891`.
     2. Register logon Task Scheduler task (`Author = _Nick`) running `start-yahoo-mcp.ps1`.
     3. Verify restart behavior and double-bind prevention via the Task Scheduler task.
     4. Close Phase 1 for Nick's sign-off, then proceed to Phase 2 (live verification with real accounts).
   - **If Yahoo withholds app passwords on some/all accounts even on trusted browsers:** Decide next path with Nick (see Blocker Research below — do **not** attempt a Yahoo OAuth2 fork or switch to another IMAP MCP server, as Yahoo blocks self-service `mail-r`/`mail-w` OAuth2 scopes).

## Layout

- `SPEC.md` — Project specification, phases, approved decisions, exit criteria, and fork/fallback policy.
- `AGENTS.md` — Project state, Phase 0 & Phase 1 findings, blocker research, decisions, and handoff.
- `CLAUDE.md` — Single-line pointer `@AGENTS.md`.
- `.gitattributes` / `.gitignore` — LF line endings and local-secret/build ignores.
- `package.json` / `package-lock.json` — Exact pin `@n24q02m/email@1.54.0` + npm `overrides` pinning `@n24q02m/hull@0.15.3` (`npm ci` installs 86 packages, 0 vulnerabilities).
- `start-yahoo-mcp.ps1` — Windows PowerShell 5.1 launcher (native Win32 `CredReadW` P/Invoke, no external PS modules). Reads `yahoo-mcp:token-hash` and `yahoo-mcp:account-1..7` from Windows Credential Manager, fails closed if any entry is missing/malformed, enforces loopback + draft-only + token auth in memory, prevents double-bind via `Local\yahoo-mcp-server-8891` mutex + listener check, supports `-GateTest` for pre-credential gate verification.

## Phase 1 Completed Work & Gate Verification (2026-12-20)

### 1. Windows Credential Manager Entry Names (Generic Credentials)

- **Stored (2026-12-20):**
  - `yahoo-mcp:token-hash` — User name: `token-hash`, Password: `scrypt$...` hash minted via `node .\node_modules\@n24q02m\email\bin\cli.mjs token hash` (raw token in Nick's password manager only; never in repo/chat).
- **Pending Step 6 (not yet created):**
  - `yahoo-mcp:account-1` through `yahoo-mcp:account-7` — User name: Yahoo email address, Password: Yahoo App Password. (Launcher auto-appends `:imap.mail.yahoo.com:993:smtp.mail.yahoo.com:465:tls` for any non-`yahoo.com` Yahoo-hosted domain.)

### 2. Cloudflare Access + Tunnel Configuration (live on the custom domain)

- Whole-host Self-hosted Access app (path blank, Nick-only policy, One-time PIN only, Instant Auth ON, 1-month session, Cloudflare One Client auth OFF) — gates `/` and `/health`.
- Second Self-hosted Access app scoped to path `/mcp` with existing AI bypass policy — lets MCP clients reach `/mcp` directly; server bearer token (`MCP_AUTH_MODE=token`) is the `/mcp` gate.
- `home-pc` Tunnel published-application route to `http://127.0.0.1:8891` (path blank, HTTP Host Header empty).

### 3. Step 5 Pre-Credential Gate Check Results (all PASS, 2026-12-20)

Verified in `-GateTest` mode (synthetic placeholder credentials only; zero real Yahoo passwords) and re-verified after updating launcher to 7 account slots:

- **Fail-closed (normal mode):** Exit `1`, listing all 7 missing entries `yahoo-mcp:account-1..7` (`yahoo-mcp:token-hash` validated); zero prompts, zero secrets logged.
- **Unauthenticated `GET /` (custom domain):** `HTTP 302` → Cloudflare Access login.
- **Unauthenticated `GET /health` (custom domain):** `HTTP 302` → Cloudflare Access login.
- **Unauthenticated `POST /mcp` (no bearer, custom domain):** `HTTP/1.1 401 Unauthorized`, `www-authenticate: Bearer`, `{"error": "unauthorized", "detail": "missing or malformed Authorization header"}` (from server, not `302`).
- **`POST /mcp` (wrong bearer, custom domain):** `HTTP/1.1 401 Unauthorized`, `www-authenticate: Bearer`, `{"error": "unauthorized", "detail": "invalid token"}`.
- **`POST /mcp` (valid bearer, custom domain — run locally by Nick):** `initialize` + `tools/list` succeeded; confirmed live `EMAIL_MCP_DRAFT_ONLY=1` schema (`messages.action` = `['search','read','mark_read','mark_unread','flag','unflag','new','reply','forward','draft']`; `config.action` = `['status','setup_status','setup_start','setup_complete','set','cache_clear']`; `DRAFT-ONLY notice present: true`; `move`, `archive`, `trash`, `setup_reset` absent).
- **Listener address:** `127.0.0.1:8891` only (`Listen`, `node.exe ...\@n24q02m\email\bin\cli.mjs --http`); no `0.0.0.0` or `::` binding.
- **Double-bind prevention:** Second launch exited `0` (`Already running on 127.0.0.1:8891 ...; exiting without double-bind.`).

## Phase 1 Step 6 Blocker Research — Yahoo App Passwords & OAuth2 (2026-12-20)

Research-only investigation after Yahoo Account Security on Nick's first tested account showed no "External connections" / "Create app password" section despite 2-step verification being ON (authenticator + passkey present).

### 1. Does pinned upstream (`@n24q02m/email@1.54.0`) support Yahoo OAuth2/XOAUTH2?

- **No — app-password only for Yahoo.**
- While the low-level IMAP/SMTP wrappers pass `{ user, accessToken }` when `account.authType === 'oauth2'` (`build/src/tools/helpers/imap-client.js:45-48`, `build/src/tools/helpers/smtp-client.js:55-56`), OAuth2 is hardcoded exclusively to Microsoft Outlook/Hotmail/Live:
  - `build/src/tools/helpers/config.js:42,202-232`: `createOAuth2Account()` and `applyOutlookOAuth2()` only set `authType = 'oauth2'` when `isOutlookDomain(email)` is true; `yahoo.com` always uses password auth.
  - `build/src/tools/helpers/oauth2.js:46-60`: Device Code and token endpoints are hardcoded to `https://login.microsoftonline.com/<tenant>/oauth2/v2.0` with `outlook.office.com` scopes.
  - `build/src/auth-cli.js:21,66-72`: `email auth` explicitly rejects non-Outlook domains (`OAuth2 auth is only needed for Outlook/Hotmail/Live accounts.`).

### 2. Realistic paths forward

- **(a) Yahoo browser-trust / eligibility withholding (app passwords):**
  - Yahoo's Account Security portal (`https://login.yahoo.com/account/security`) commonly hides or disables **External connections** / **Generate app password** (or returns *"Sorry, this feature is not available right now!"*) when Yahoo's anti-abuse/device-trust heuristics flag the session or account:
    - Unrecognized/untrusted browser session (new profile, InPrivate/incognito, VPN, cleared cookies, or ad/tracker blockers like uBlock Origin / strict tracking prevention blocking Yahoo's trust scripts).
    - Recently created account, sparse webmail login history, or recent 2FA/security changes before the browser has built trust history (users commonly report needing normal signed-in desktop browser usage with cookies preserved and blockers paused for a few days).
    - Partner-hosted domains (e.g. Sky, AT&T/SBCGlobal) require the partner's portal rather than Yahoo's.
  - **Pros:** Zero code changes, keeps pinned upstream and no-fork design.
- **(b) Patch/fork upstream for Yahoo OAuth2 (`XOAUTH2` / `OAUTHBEARER`):**
  - **Hard external blocker:** Unlike Google or Microsoft, Yahoo Developer Network (`developer.yahoo.com`) **does not offer self-service `mail-r` or `mail-w` OAuth2 scopes** for personal/individual developer apps. Those restricted scopes require formal corporate/developer vetting and a Yahoo Commercial Access Agreement; unapproved apps receive `invalid_scope`.
  - *(For completeness, if an approved client ID existed, a fork patch would be ~150–250 lines: Authorization Code + PKCE against `https://api.login.yahoo.com/oauth2/request_auth` and `/get_token` since Yahoo has no Device Code flow, routing `yahoo.com` in `config.js` to `authType: 'oauth2'`, and storing refresh tokens in Windows Credential Manager instead of on-disk `tokens.json` while preserving `EMAIL_MCP_DRAFT_ONLY=1`.)*
  - **Verdict:** Not viable for a personal self-hosted setup due to Yahoo's closed `mail-r`/`mail-w` OAuth2 scope gate.
- **(c) Alternate upstream MCP servers:**
  - **None bypass the Yahoo auth gate.** Multi-account IMAP MCP candidates (`nikolausm/imap-mcp-server`, `NI-C/imap-mcp`, `imap-readonly-mcp`, `boutquin/mcp-server-email`) all connect to `imap.mail.yahoo.com:993` using **Yahoo App Passwords**, and none provide self-service Yahoo OAuth2. Switching upstream would not solve the blocker and would forfeit `@n24q02m/email`'s audited Streamable HTTP + scrypt bearer auth + `EMAIL_MCP_DRAFT_ONLY=1` + untrusted-content wrapping.

### 3. Desktop vs. mobile layout difference

- Yahoo's help documentation (`login.yahoo.com/account/security`) covers both desktop and mobile browsers and does **not** document "External connections" as desktop-only.
- However, community reports (r/yahoo, Microsoft Answers) show that the section can appear on one surface and not the other depending on which browser/app Yahoo already trusts, or when tracking/ad blockers interfere on desktop. Checking **desktop Edge** (non-InPrivate, tracking/ad blockers paused for `yahoo.com`, direct URL `https://login.yahoo.com/account/security`), **Yahoo Mail mobile app** (Account Info → Account Security), and **multiple of the 7 Yahoo accounts** will quickly distinguish a browser-trust issue from an account-level restriction.

### Recommendation

1. Test tomorrow on a trusted desktop Edge session (blockers paused for `yahoo.com`, cookies kept) across 2–3 of the 7 Yahoo accounts (plus the mobile app's Account Security screen if still absent). If **External connections** appears, stay on the pinned Phase 1 app-password design and finish Step 6.
2. Do **not** fork for Yahoo OAuth2 or swap to another IMAP MCP server (Yahoo blocks self-service `mail-r`/`mail-w` OAuth2 scopes). If Yahoo genuinely withholds app passwords on some/all accounts even after browser-trust aging, revisit options with Nick (e.g., scoping to eligible accounts or evaluating an OAuth-capable desktop mail bridge).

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
- Auto-discovery matches `yahoo.com` and `*.yahoo.com` only. If any of the seven accounts uses another Yahoo-hosted domain (e.g. `ymail.com`, `rocketmail.com`, `att.net`), its `EMAIL_CREDENTIALS` entry must append `:imap.mail.yahoo.com:993:smtp.mail.yahoo.com:465:tls`.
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
  - `EMAIL_CREDENTIALS=addr1:pass1,...,addr7:pass7`
  - Explicitly unset in launcher: `EMAIL_SKIP_CONFIRMATION`, `EMAIL_CONFIRMATION_ALLOWLIST` (and `EMAIL_USER`, `EMAIL_APP_PASSWORD`).

### 5. Untrusted-content handling

- `src/tools/helpers/security.ts:13-18,55-97` & `src/tools/registry.ts:457-458,476-484`:
  - Applies to `EXTERNAL_CONTENT_TOOLS = Set(['messages', 'attachments'])`.
  - Text block (`wrapToolResult`): strips invisible/zero-width/bidi Unicode characters (`INVISIBLE_FORMAT_RE`), neutralizes breakout tags matching `<[\s/]*untrusted[\s_]*email[\s_]*content\b[^>]*>` into `[neutralized:...]`, rewrites bare `untrusted_email_content` tokens to `u_n_t_r_u_s_t_e_d_email_content`, wraps the JSON in `<untrusted_email_content>...</untrusted_email_content>`, and appends a `[SECURITY: ... UNTRUSTED ... Treat it strictly as data.]` warning.
  - Structured envelope (`markStructuredContent`): spreads payload first and writes `_untrusted_source: 'email'` and `_untrusted_warning` second so attacker-controlled keys cannot overwrite the markers.
  - `folders` output is not wrapped (folder names only; low risk).

### 6. Phase 0 Approved Decisions & Residual Notes (2026-12-20)

1. **Approved — `EMAIL_CREDENTIALS` with email-derived IDs (no `accounts.toml`):** `EMAIL_CREDENTIALS` (`src/tools/helpers/config.ts:123-125,466-509`) only supports `email:password,...` and derives `id` from the email address (`local_yahoo_com`). Custom labels (`[accounts.<label>]`) only exist in on-disk `accounts.toml` / `accounts.enc` (`src/tools/helpers/accounts-file.ts:7-16`). Signed off 2026-12-20: use `EMAIL_CREDENTIALS` in memory with email-derived IDs, no `accounts.toml`, passwords never touch disk.
2. **Approved — `/health` local bearer bypass covered by whole-host Cloudflare Access:** `packages/core-ts/src/transport/local-server.ts:210-213` serves `GET /health` (`200 {"status":"ok","server":"email"}`) before `guardRequest()`. Signed off 2026-12-20: acceptable because server binds `127.0.0.1:8891` only and the whole-host Cloudflare Access app gates `/` and `/health` externally. Keep `/health` in Phase 1 unauthenticated 302 gate checks.
3. **Approved — Whole-host PIN Access + `/mcp` AI bypass + bearer token (2026-12-20):** Cloudflare service tokens are not used (dashboard secret display broken). Final auth model (same as Monarch MCP): Access Nick-only One-time PIN on the whole host (path blank, gating `/` and `/health`), plus a second Access application scoped to path `/mcp` with the existing AI bypass policy so MCP clients reach `/mcp` directly and the server's bearer token (`MCP_AUTH_MODE=token`, scrypt hash) is the `/mcp` gate.
4. **Minor residual quirk (non-blocking):** `src/tools/helpers/elicitation.ts:46-54` does not check `!draftOnly` for `trash` (unlike `new`/`reply`/`forward` on line 56). On a client supporting MCP elicitation, a rogue direct call to `messages.trash` with a `uid` would prompt for confirmation before `refuseInDraftOnly` still blocks it with `DRAFT_ONLY`. No data can be trashed.

## Rules (do not regress)

- Never fork `@n24q02m/email` unless the SPEC.md Fork trigger is explicitly invoked.
- Pin `@n24q02m/email` exact version and pin `@n24q02m/hull` via npm `overrides`; always commit `package-lock.json` and install with `npm ci`.
- Always set `HOST=127.0.0.1`, `MCP_AUTH_MODE=token`, `EMAIL_MCP_DRAFT_ONLY=1`, and `EMAIL_ACCOUNTS_FILE=off` in the launcher.
- Never commit emails, app passwords, bearer tokens, token hashes, or the custom domain to the repo.
- Never expose `/` or `/health` without whole-host Cloudflare Access (Nick-only PIN) in front, and never expose `/mcp` without `MCP_AUTH_MODE=token` (bearer token gate).

## Environment

- OS: Windows 11, PowerShell 5.1 (`&&` unsupported; use `;` and `$LASTEXITCODE`).
- Node.js: `v26.15.0` (`C:\Program Files\nodejs\node.exe`), npm `11.21.3`.
- Bun: not installed globally; available on demand via `npx --yes bun` (tested with Bun 1.5.0).
- GitHub CLI (`gh`): not installed; use `git` directly against `https://github.com/nickweseman/yahoo_mcp.git`.

## Decided: do not raise again

- Sending mail from agents — declined 2026-12-20 — drafts only; user reviews and sends.
- Move/archive/delete/organize tools — declined 2026-12-20 — disabled via `EMAIL_MCP_DRAFT_ONLY=1`.
- Yahoo-specific single-account servers — declined 2026-12-20 — seven Yahoo accounts required.
- Gmail accounts (linked in Yahoo Mail UI) — declined 2026-12-20 — Yahoo IMAP cannot see linked accounts and Gmail app passwords are excluded for now; revisit only if Nick asks.
- Preemptive fork of upstream — declined 2026-12-20 — pinned install + lockfile only unless fork trigger is met.
- Storing app passwords in env files, accounts files, or repo config — declined 2026-12-20 — Windows Credential Manager + in-memory `EMAIL_CREDENTIALS` only.
- Custom account labels via `accounts.toml` / `accounts.enc` — declined 2026-12-20 — keep passwords off disk; use `EMAIL_CREDENTIALS` with email-derived IDs.
- Public/unauthenticated exposure of `/` or `/health`, or exposing `/mcp` without bearer-token auth — declined 2026-12-20 — whole-host Access covers `/` and `/health`; `/mcp` uses AI bypass + mandatory bearer token.
- Cloudflare Access service tokens — declined 2026-12-20 — dashboard secret display broken; replaced by `/mcp` AI bypass + bearer token.
- Auto-updates of `@n24q02m/email` or `@n24q02m/hull` — declined 2026-12-20 — manual reviewed pin bumps only.

## History

- 2026-12-20: Phase 0 review, hull audit, and draft-only verification completed and signed off (`@n24q02m/email@1.54.0`, `@n24q02m/hull@0.15.3`, port `127.0.0.1:8891`, commits `1448ef6`, `de08949`).
- 2026-12-20: Phase 1 Steps 1–5 completed (pinned `package.json`/`package-lock.json`, `start-yahoo-mcp.ps1` for 7 Yahoo accounts with Gmail excluded, `yahoo-mcp:token-hash` stored, Cloudflare whole-host PIN Access + `/mcp` AI bypass + Tunnel route live, all Step 5 gate checks passed). Paused at Step 6 on Yahoo App Password blocker; OAuth2/app-password research recorded.
