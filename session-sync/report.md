# Session Sync Prototype Report

## BUILD_STATUS
- Server: success
- App: success
- Remote integration: success

## APK_PATH
- /data/data/com.termux/files/usr/tmp/opencode/session-sync/session-sync.apk
- /data/data/com.termux/files/home/storage/downloads/session-sync.apk
- SIZE: 20981 bytes
- SHA256: 66f80bc6d7681cba8c103356f3e9c4be775b1d12802efe0409111c92d932d07f

## SERVER_START_COMMAND
- Start: `~/.local/bin/session-sync start` (or `session-sync server` for foreground)
- Stop: `session-sync stop`
- Status: `session-sync status`
- Agent sync calls:
  - `session-sync apply-remote <domain>`
  - `session-sync remote-cookies <domain>`
  - `session-sync remote-storage <domain>`
  - HTTP API on `http://127.0.0.1:8787` with `Authorization: Bearer <token>`
- Token file (mode 600): `~/.config/opencode/secrets/session-sync.token` (value not printed)

## WHAT_SYNCS
- Cookies: phone CookieManager cookie string is pushed as domain-scoped cookie objects; remote Chromium receives them through Playwright `context.addCookies()` and returns them through `context.cookies()`.
- localStorage: pushed as key/value JSON; remote read/write uses page `localStorage` via the existing `/evaluate` API after navigating the remote browser to the target origin; app writes values via JavaScript injection.
- Scope: domain/origin derived from the current WebView URL on the phone and from the requested `domain` parameter on the server; remote cookie filtering is domain-based; localStorage is origin-based.
- App sync modes: manual "Sync now" performs phone -> relay -> remote apply -> remote -> phone pull; auto-sync performs periodic/background phone push only.

## TEST_RESULTS
- `session-sync health` -> `ok: true`, service reachable, remote Kaggle session present.
- `curl ... /phone/push` with one cookie and one localStorage key -> `{"ok":true,"domain":"example.com","cookieCount":1,"storageKeys":1}`.
- `curl ... /phone/state?domain=example.com` -> `cookieCount:1`, `storageKeys:1`.
- `/data/data/com.termux/files/home/.local/bin/kaggle-browser call health` -> remote browser ready, URL `https://www.google.com/`.
- Node control API test: POST `/cookies` for `example.com` with `ss_test` -> `applied:1`; GET `/cookies?domain=example.com` -> `count:1`, name `ss_test`; cleanup with empty list + `clear:true` -> `applied:0`, `cleared:true`.
- Full integration test: push `phone_cookie` + `foo` for `example.com`; `POST /remote/apply` -> `appliedCookies:1`, `storageKeys:1`; GET `/remote/cookies` -> count `1`, name `phone_cookie`; GET `/remote/storage` -> keys `1`, key `foo`.
- APK validation: `unzip -t session-sync.apk` -> no errors; size and SHA256 recorded above.
- Remote browser kernel build/start: `kaggle-browser start` completed, control API reachable, `/cookies` endpoint available.

## BLOCKERS_AND_LIMITATIONS
- Server is intentionally bound to `127.0.0.1` only; the phone app can reach it because phone and Termux host are the same Android device. Remote or multi-device use requires changing `SESSION_SYNC_HOST`/port and app server URL, with appropriate network and security review.
- Shared token is stored mode 600 and is not printed by the agent; it must be copied into the app from `~/.config/opencode/secrets/session-sync.token` by the user.
- Cookie attributes are best-effort: Android `CookieManager` exposes cookie values as strings, so HttpOnly/Secure/Max-Age/SameSite flags are reconstructed and may not be preserved exactly.
- localStorage sync requires navigating the remote Chromium tab to the target origin, which changes the remote page context.
- Remote sync depends on the Kaggle browser tunnel and control API being reachable; if tunnels drop, run `kaggle-browser sync` or restart the browser session.
- The app's auto-sync performs push only; full bidirectional sync requires pressing "Sync now".
- No CAPTCHA solving or fabricated login automation is included; the user must log in or solve challenges manually on the phone or remote browser.

## EVIDENCE_PATHS
- /data/data/com.termux/files/usr/tmp/opencode/session-sync/report.md
- /data/data/com.termux/files/usr/tmp/opencode/session-sync/session-sync.apk
- /data/data/com.termux/files/home/storage/downloads/session-sync.apk
- /data/data/com.termux/files/home/.local/bin/session-sync
- /data/data/com.termux/files/home/.local/share/opencode-session-sync/session-sync-server.js
- /data/data/com.termux/files/home/.config/opencode/secrets/session-sync.token
- /data/data/com.termux/files/home/.local/share/opencode-kaggle-browser/kernel.py
- /data/data/com.termux/files/home/.local/share/opencode-kaggle-browser/kernel.py.bak.session-sync
- /data/data/com.termux/files/usr/tmp/opencode/session-sync/build_session_sync.py
