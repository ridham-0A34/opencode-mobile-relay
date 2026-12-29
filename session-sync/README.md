# Session Sync (Android + localhost relay)

Package: `com.ridham.sessionsync`

A phone WebView browser plus a localhost Node relay that shares cookies and
`localStorage` with OpenCode's remote Chromium. No screen streaming.

## Parts

- `session-sync-server.js` — Node relay server (binds `127.0.0.1:8787`).
- `session-sync` — command-line helper for start/stop/status/health/sync.
- Android app source in `src/`, `res/`, `AndroidManifest.xml`.
- `build_session_sync.py` — builds the APK on a Kaggle CPU kernel.
- `../dist/session-sync.apk` — built APK.

## Server

- Start: `~/.local/bin/session-sync start`
- Foreground: `session-sync server`
- Stop: `session-sync stop`
- Status/health: `session-sync status` / `session-sync health`
- Agent calls: `apply-remote`, `remote-cookies`, `remote-storage`

## App

Enter site URL, relay server URL (`http://127.0.0.1:8787`), and the token
from `~/.config/opencode/secrets/session-sync.token`. Tap Load, log in, then
Sync now. Auto sync pushes only.

## Limitations

See the root `README.md` for cookie best-effort, origin navigation, localhost
binding, and tunnel reachability notes.
