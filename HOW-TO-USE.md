# How to Use the OpenCode Mobile Relay Apps (Plain Language)

This note explains how to use two small Android apps that work with OpenCode's
remote browser. They are helpers for manual work only. They do not solve
CAPTCHAs or log in for you.

## What the apps do

- **CAPTCHA Relay** opens the remote browser's live screen in a full-screen
  view on your phone. You can tap and type on it to solve a CAPTCHA or login
  by hand.
- **Session Sync** is a small browser on your phone. It can copy your login
  cookies and saved site data to the remote browser, and copy them back.

## Which one to use

1. Try **Session Sync** first when a site blocks the AI or needs a login.
2. Use **CAPTCHA Relay** if the site cannot be synced, or if the login does
   not "stick" on the remote browser.
3. Always solve challenges yourself on your own accounts.

## Using Session Sync

1. Install `session-sync.apk` on your phone (allow unknown sources if asked).
2. On the phone's terminal, start the helper server:
   - Type: `~/.local/bin/session-sync start`
   - To stop later: `session-sync stop`
3. Open the Session Sync app.
4. Fill in:
   - Site URL: the website you want to use.
   - Relay server URL: `http://127.0.0.1:8787`
   - Relay token: copy it from the file
     `~/.config/opencode/secrets/session-sync.token`
5. Tap **Load**. The site opens in the app.
6. Log in like normal.
7. Tap **Sync now** to send your login to the remote browser.
8. **Auto sync** only sends updates in the background; it does not pull
   changes back. Use **Sync now** for a full two-way sync.

Helpful commands for the AI/agent:
- `session-sync status`
- `session-sync health`
- `session-sync apply-remote <site>`
- `session-sync remote-cookies <site>`
- `session-sync remote-storage <site>`

## Using CAPTCHA Relay

1. Install `captcha-relay.apk` on your phone.
2. Ask OpenCode for the live view link: run `kaggle-browser live`.
   You will get a URL and maybe a password. These change each session.
3. Open CAPTCHA Relay.
4. Paste the URL into "Live view URL".
5. Paste the password into "VNC password" (optional).
6. Tap **Connect**.
7. Use the remote browser on your phone to solve the CAPTCHA or login.
8. Tell the AI to continue.

## Quick tips

- The helper server only runs on this phone (localhost). The phone and the
  terminal must be on the same device.
- Keep the relay token private. Do not share it or put it in screenshots.
- If the remote browser stops responding, run `kaggle-browser sync` or
  restart it with `kaggle-browser start`.
- If the server is not reachable, start it with `session-sync start`.
- Cookies are copied as best as possible; some site settings may not transfer
  exactly.
- Auto-sync only pushes; use Sync now for a full sync.

## Files

- `dist/captcha-relay.apk`
- `dist/session-sync.apk`

Stay safe: use your own accounts only.
