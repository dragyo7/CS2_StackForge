# StackForge — Security Hardening Reference

**Repository:** `D:\CS2_StackForge`

---

## 1. Authentication, Session & RBAC Controls

- **Password Hashing:** `PBKDF2-HMAC-SHA256` (`260,000` iterations, unique 16-byte salt per account) via `auth_service.hash_password` / `verify_password`.
- **Sessions & Cookies:** `HttpOnly`, `SameSite=Lax`, `Secure` (over HTTPS / hosted mode) session cookies (`stackforge_session`) alongside CSRF double-submit header validation (`X-CSRF-Token`) on cookie-authenticated writes. Bearer tokens are stored as SHA-256 digests (`UserSession.token_hash`), never plaintext.
- **Role Normalization & Boundaries:** `OWNER`/`HOST` (`Host`), `ADMIN`/`MODERATOR` (`Moderator`), and `MEMBER` (`Member`). Mutations on players, matchmaking generation, credentials, trust watchlist actions, and demo validation enforce `require_admin`. Community membership is enforced across `X-Community-Id` switches.

---

## 2. Privacy & Data Exposure Boundaries

- **SteamID & Avatar Visibility (`PRIVATE`):** Redacted across `to_player_out`, `to_players_out_batch`, room rosters, search/compare responses, finalized lineups (`_to_finalized_out`), and public shared lineups (`get_shared_lineup`).
- **Host-Only Stats (`HOST_ONLY`) & Moderator Notes:** Hidden from `MEMBER` and unauthenticated share views; moderation notes and redacted team generation snapshots (`_redact_input_snapshot`) never leak internal SteamIDs or host notes.

---

## 3. Input Validation, SSRF & XSS Protections

- **Stored XSS & Unsafe Links:** Profile/report URLs undergo scheme validation (`http`/`https` only); React JSX escapes user strings natively without `dangerouslySetInnerHTML`.
- **Google Sheets SSRF Protection (`import_service.fetch_google_sheet_csv`):** Uses manual redirect inspection (`follow_redirects=False`, max 5 hops) validating `https://` and allowlisted Google hosts (`docs.google.com`, `*.googleusercontent.com`) per hop with a `5 MB` streaming byte cap (`MAX_IMPORT_BYTES`).
- **XML External Entity Prevention:** Steam profile XML parsing uses `defusedxml.ElementTree`.
- **Demo Upload Validation (`demo_service.py`):** Rejects path traversal filenames, non-CS2 (`HL2DEMO` / invalid magic) files, malformed `.bz2` archives, and oversized payloads/decompression bombs (`MAX_DEMO_BYTES`), isolating parsing in `ProcessPoolExecutor(max_workers=1)`.
- **Security Headers (`main.py` middleware):** Injects `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, and `X-Request-Id` on every response.

---

## 4. Rate Limiting & Reverse Proxy Trust

- **Trusted Proxy IP Extraction (`auth_service.extract_client_ip`):** Walks `X-Forwarded-For` right-to-left past CIDR ranges configured via `STACKFORGE_TRUSTED_PROXIES` (or Render private ranges when `RENDER=true`), ignoring spoofed leftmost headers from untrusted peers.
- **Per-Client / Per-Principal Throttling:** Applied to `/api/auth/signup`, `/api/auth/login`, `/api/community/invites`, `/api/community/invites/{code}/accept`, `/api/players/refresh-all`, `/api/players/{id}/refresh`, `/api/rooms/{id}/preflight`, `/api/rooms/{id}/generate`, `/api/rooms/{id}/regenerate`, `/api/community/elo/adjust`, `/api/trust/refresh-watched`, `/api/demos/analyze`, `/api/settings/credentials/{provider}`, and `/api/settings/credentials/{provider}/validate`.

---

## 5. Secrets & Container Execution

- **Secrets Vault:** API keys (`STEAM_API_KEY`, `FACEIT_API_KEY`, `LEETIFY_API_KEY`) never live in SQLite/PostgreSQL or frontend bundles. Windows uses DPAPI; Linux containers use environment variables or PBKDF2-derived Fernet AEAD (`STACKFORGE_VAULT_KEY`).
- **Non-Root Docker Execution:** Container builds switch to unprivileged `stackforge` (`uid=999`), verified with `docker run --rm --entrypoint id`.

## Local-mode network exposure

`LOCAL` mode's no-login convenience is granted only to loopback clients (`127.0.0.1`, `::1`). Any request from another device gets `401` with instructions to set `STACKFORGE_REQUIRE_AUTH=1` or `STACKFORGE_RUNTIME_MODE=HOSTED_FREE`. The Docker image sets `STACKFORGE_REQUIRE_AUTH=1` by default and stores SQLite plus demos under the `/app/data` volume.
