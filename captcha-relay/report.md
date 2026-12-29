# CAPTCHA Relay APK Build Report

## 1. BUILD_STATUS
success

## 2. APK_PATH, SIZE, SHA256
- APK_PATH: /data/data/com.termux/files/usr/tmp/opencode/captcha-relay-app/captcha-relay.apk
- APK_PATH (downloads copy): /data/data/com.termux/files/home/storage/downloads/captcha-relay.apk
- SIZE: 16885 bytes
- SHA256: 76be6153ba0ff76b90def90343e511650b506486686b64ae641e81f3b5a0eec8

## 3. APP_FEATURES
- Single Activity Android app, package com.ridham.captchrelay, app label CAPTCHA Relay.
- Two text fields: Live view URL (multiline) and VNC password (optional).
- Connect button loads the supplied URL in a fullscreen WebView.
- Copy password button copies the VNC password to the clipboard.
- WebView settings: JavaScript enabled, DOM storage enabled, database enabled, built-in zoom controls enabled, zoom supported, mixed content always allowed, wide viewport/overview mode enabled.
- Back button navigates within the WebView when possible.
- Remembers last URL in SharedPreferences.
- Accepts URL/password via intent extras: url, live_url, liveViewUrl, password, vnc_password, vncPassword.
- Accepts URL/password via captchrelay deep-link query parameters: url, password, vnc_password.
- Best-effort JavaScript injection of the supplied password into common noVNC password fields after page load.
- Permissions: INTERNET only.
- minSdk: 24; targetSdk: 34.
- No analytics, no embedded secrets, no CAPTCHA automation.

## 4. INSTALL_STEPS
1. Copy captcha-relay.apk to the phone if it is not already there.
2. Enable installation from unknown sources/file manager if required by the Android version.
3. Open the APK with the file manager or run: adb install -r captcha-relay.apk
4. Launch CAPTCHA Relay.
5. Paste the current live view URL into Live view URL.
6. Optionally paste the VNC password into VNC password.
7. Tap Connect.
8. Use the remote browser canvas in the WebView; solve the CAPTCHA manually.
9. Tell the AI to continue after the CAPTCHA is solved.

## 5. BLOCKERS
None. Build completed successfully and APK verified.

## 6. EVIDENCE_PATHS
- /data/data/com.termux/files/usr/tmp/opencode/captcha-relay-app/captcha-relay.apk
- /data/data/com.termux/files/home/storage/downloads/captcha-relay.apk
- /data/data/com.termux/files/usr/tmp/opencode/captcha-relay-app/AndroidManifest.xml
- /data/data/com.termux/files/usr/tmp/opencode/captcha-relay-app/src/com/ridham/captchrelay/MainActivity.java
- /data/data/com.termux/files/usr/tmp/opencode/captcha-relay-app/res/layout/activity_main.xml
- /data/data/com.termux/files/usr/tmp/opencode/captcha-relay-app/res/values/strings.xml
- /data/data/com.termux/files/usr/tmp/opencode/captcha-relay-app/build_apk.py
- /data/data/com.termux/files/usr/tmp/opencode/captcha-relay-app/report.md
- Kaggle kernel log evidence: captcha-relay-build (Kaggle), apksigner verify output: Verifies; v2 true, v3 true.
- aapt dump badging output: package com.ridham.captchrelay, sdkVersion 24, targetSdkVersion 34, permission android.permission.INTERNET.
