# OpenCode Mobile Relay

Two small Android helper apps plus a localhost relay server for using a phone
browser together with OpenCode's remote Chromium browser (Kaggle). They help
with manual login/session work. They do **not** bypass CAPTCHAs or automate
logins.

## Apps

- **CAPTCHA Relay** (`com.ridham.captchrelay`) — opens the remote browser's
  noVNC live view in a full-screen WebView so you can manually solve CAPTCHAs
  or log in on the remote browser. Permissions: INTERNET only.
- **Session Sync** (`com.ridham.sessionsync`) — a phone WebView browser plus
  a localhost relay that shares cookies and `localStorage` with the remote
  Chromium. No screen streaming. Permissions: INTERNET only.

## When to use which

1. Start with **Session Sync** for login/session blocks: log in on the phone,
   then sync cookies/storage to the remote browser.
2. Fall back to **CAPTCHA Relay** when a site cannot be synced, or when
   session/IP binding fails, or when the remote browser needs manual
   interaction.
3. You always solve challenges yourself on your own accounts. There is no
   CAPTCHA-solving automation.

## Session Sync setup

1. Install `dist/session-sync.apk` (enable "unknown sources" / use your file
   manager, or `adb install -r dist/session-sync.apk`).
2. Start the relay server:
   - `~/.local/bin/session-sync start`
   - Foreground: `session-sync server`
   - Stop: `session-sync stop`
   - Status/health: `session-sync status` / `session-sync health`
3. Server URL is `http://127.0.0.1:8787`.
4. Copy the token from `~/.config/opencode/secrets/session-sync.token`
   (mode 600) into the app's "Relay token" field. Do not share this token.
5. In the app, enter the site URL, relay server URL, and token, then tap
   **Load**. Log in normally.
6. Tap **Sync now** to push phone state to the relay and apply it to the
   remote browser. **Auto sync** only pushes periodically in the background.
7. Agent/server commands:
   - `session-sync sync <domain> [origin]` (bidirectional v2 merge)
   - `session-sync remote-to-phone <domain>` (alias)
   - `session-sync apply-remote <domain>` (deprecated, add-only)
   - `session-sync remote-cookies <domain>`
   - `session-sync remote-storage <domain>`
   - HTTP API on `http://127.0.0.1:8787` with
     `Authorization: Bearer <token>` (new primary: `POST /v2/sync`)

**v2 behavior:** "Sync now" runs a single atomic 3-way merge per domain
(primary + auth domains: accounts.google.com, google.com, gmail.com).
Cookies and localStorage are merged with per-source baselines (remote wins on
conflict); deletions propagate both ways; no `clear:true`. Auto-sync runs
every 10 seconds bidirectionally with debounce and transient OAuth-host
handling. localStorage is scoped to the exact origin.

## CAPTCHA Relay setup

1. Install `dist/captcha-relay.apk`.
2. Get the current live-view URL and optional VNC password from
   `kaggle-browser live` (these change per session).
3. Paste the live-view URL into "Live view URL" and the VNC password into
   "VNC password (optional)".
4. Tap **Connect**. The remote browser canvas opens in the WebView.
5. Solve the CAPTCHA/login manually.
6. Tell the AI to continue after it is solved.

The app also accepts URL/password via intent extras (`url`, `live_url`,
`liveViewUrl`, `password`, `vnc_password`, `vncPassword`) and the
`captchrelay://` deep link.

## Architecture

```
Phone app -> http://127.0.0.1:8787 (Node relay, same device)
         -> Kaggle/Playwright remote Chromium control API
```

- Session Sync shares cookies and `localStorage`, scoped by domain/origin.
- CAPTCHA Relay connects directly to the noVNC live-view URL (tunnel) in a
  WebView for manual interaction.
- The relay binds to `127.0.0.1` only.

## Limitations and security

- The relay is bound to localhost; phone and Termux host must be the same
  Android device. Multi-device use needs host/port changes and a security
  review.
- Keep the shared token secret (mode 600 file). Never commit or share it.
- Cookie attributes are best-effort: Android `CookieManager` exposes cookie
  strings, so HttpOnly/Secure/Max-Age/SameSite may not be preserved exactly.
- `localStorage` sync navigates the remote Chromium tab to the target origin,
  changing the remote page context.
- Remote sync depends on the Kaggle browser tunnel/control API; if tunnels
  drop, run `kaggle-browser sync` or restart the browser session.
- Auto-sync pushes only; full bidirectional sync requires "Sync now".
- No CAPTCHA solving or fabricated login automation is included.
- Use only your own accounts.

## Install notes

- APKs are in `dist/`. Enable installation from unknown sources in Android
  settings if required, or run `adb install -r dist/<app>.apk`.
- SHA-256:
  - `dist/captcha-relay.apk`:
    `76be6153ba0ff76b90def90343e511650b506486686b64ae641e81f3b5a0eec8`
  - `dist/session-sync.apk`:
    `66f80bc6d7681cba8c103356f3e9c4be775b1d12802efe0409111c92d932d07f`

## Troubleshooting

- **Server not reachable:** start it with `session-sync start`, then check
  `session-sync status` / `health`.
- **Remote tunnel down:** run `kaggle-browser sync`, or restart the browser
  session with `kaggle-browser start`.
- **Token mismatch:** copy the token exactly from the token file (no trailing
  newline) into the app.
- **CAPTCHA Relay not installed:** install the APK from `dist/`.
- **localStorage not syncing:** the remote tab must be able to navigate to
  the target origin.

## License

MIT (see `LICENSE`).
