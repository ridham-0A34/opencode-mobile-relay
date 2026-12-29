# CAPTCHA Relay (Android)

Package: `com.ridham.captchrelay`

A minimal Android app that opens a remote browser noVNC live view in a
full-screen WebView so you can manually solve CAPTCHAs or log in. It does not
automate or bypass anything.

## Features

- Two fields: Live view URL (multiline) and VNC password (optional).
- Connect loads the URL in a full-screen WebView.
- Copy password button copies the VNC password to the clipboard.
- WebView: JavaScript, DOM storage, zoom, mixed content allowed.
- Back button navigates inside the WebView.
- Remembers last URL in SharedPreferences.
- Accepts URL/password via intent extras and `captchrelay://` deep link.
- Best-effort password injection into common noVNC password fields.
- Permissions: INTERNET only. minSdk 24, targetSdk 34.

## Build

See `build_apk.py` (runs on a Kaggle CPU kernel with Android SDK). The
resulting APK is `../dist/captcha-relay.apk`.

## Install

1. Install `../dist/captcha-relay.apk` (enable unknown sources if needed).
2. Launch CAPTCHA Relay.
3. Paste the current live view URL and optional VNC password.
4. Tap Connect and solve manually.
5. Tell the AI to continue.
