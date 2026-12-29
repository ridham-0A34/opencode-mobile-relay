import os, sys, shutil, subprocess, urllib.request, zipfile, base64, gzip, hashlib

WORK = "/kaggle/working/session-sync-build"
OUT_APK = "/kaggle/working/session-sync.apk"
SRC = os.path.join(WORK, "src")
RES = os.path.join(WORK, "res")
GEN = os.path.join(WORK, "gen")
CLASSES = os.path.join(WORK, "classes")
DEX = os.path.join(WORK, "dex")
SDK = "/kaggle/working/android-sdk"

def run(cmd, cwd=None, env=None, input_text=None, check=True):
    print("$ " + " ".join(str(x) for x in cmd), flush=True)
    r = subprocess.run(cmd, cwd=cwd, env=env, input=input_text, text=True,
                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if r.stdout:
        print(r.stdout, flush=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"command failed ({r.returncode}): {' '.join(str(x) for x in cmd)}")
    return r

def ensure_dir(p): os.makedirs(p, exist_ok=True)
def write(path, content):
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)

if os.path.exists(WORK): shutil.rmtree(WORK)
for p in (WORK,SRC,RES,GEN,CLASSES,DEX): ensure_dir(p)

manifest = '''<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="com.ridham.sessionsync"
    android:versionCode="31"
    android:versionName="3.1">

    <uses-sdk android:minSdkVersion="24" android:targetSdkVersion="34" />
    <uses-permission android:name="android.permission.INTERNET" />

    <application
        android:allowBackup="false"
        android:label="Session Sync"
        android:usesCleartextTraffic="true"
        android:theme="@android:style/Theme.Material.Light.NoActionBar">
        <activity
            android:name=".MainActivity"
            android:configChanges="orientation|screenSize|keyboardHidden"
            android:exported="true"
            android:windowSoftInputMode="adjustResize">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
'''

layout = '''<?xml version="1.0" encoding="utf-8"?>
<LinearLayout xmlns:android="http://schemas.android.com/apk/res/android"
    android:orientation="vertical"
    android:layout_width="match_parent"
    android:layout_height="match_parent"
    android:padding="8dp">

    <EditText
        android:id="@+id/url_field"
        android:layout_width="match_parent"
        android:layout_height="wrap_content"
        android:hint="Site URL"
        android:inputType="textUri"
        android:singleLine="true" />

    <TextView
        android:layout_width="match_parent"
        android:layout_height="wrap_content"
        android:text="Relay server URL"
        android:textSize="12sp" />

    <EditText
        android:id="@+id/server_field"
        android:layout_width="match_parent"
        android:layout_height="wrap_content"
        android:hint="http://127.0.0.1:8787"
        android:inputType="textUri"
        android:singleLine="true" />

    <TextView
        android:layout_width="match_parent"
        android:layout_height="wrap_content"
        android:text="Relay token (from Termux)"
        android:textSize="12sp" />

    <EditText
        android:id="@+id/token_field"
        android:layout_width="match_parent"
        android:layout_height="wrap_content"
        android:hint="Paste relay token"
        android:inputType="textPassword"
        android:singleLine="true" />

    <RadioGroup
        android:id="@+id/mode_group"
        android:layout_width="match_parent"
        android:layout_height="wrap_content"
        android:orientation="horizontal">
        <RadioButton
            android:id="@+id/mode_remote"
            android:layout_width="wrap_content"
            android:layout_height="wrap_content"
            android:text="Remote (same session)" />
        <RadioButton
            android:id="@+id/mode_local"
            android:layout_width="wrap_content"
            android:layout_height="wrap_content"
            android:text="Local (mirror cookies)" />
    </RadioGroup>

    <LinearLayout
        android:layout_width="match_parent"
        android:layout_height="wrap_content"
        android:orientation="horizontal">
        <CheckBox
            android:id="@+id/auto_sync"
            android:layout_width="wrap_content"
            android:layout_height="wrap_content"
            android:text="Auto sync" />
        <Button
            android:id="@+id/load_button"
            android:layout_width="0dp"
            android:layout_height="wrap_content"
            android:layout_weight="1"
            android:text="Load" />
        <Button
            android:id="@+id/sync_button"
            android:layout_width="0dp"
            android:layout_height="wrap_content"
            android:layout_weight="1"
            android:text="Sync now" />
    </LinearLayout>

    <LinearLayout
        android:id="@+id/remote_toolbar"
        android:layout_width="match_parent"
        android:layout_height="wrap_content"
        android:orientation="horizontal">
        <Button android:id="@+id/back_button" android:layout_width="0dp" android:layout_height="wrap_content" android:layout_weight="1" android:text="Back" />
        <Button android:id="@+id/forward_button" android:layout_width="0dp" android:layout_height="wrap_content" android:layout_weight="1" android:text="Forward" />
        <Button android:id="@+id/reload_button" android:layout_width="0dp" android:layout_height="wrap_content" android:layout_weight="1" android:text="Reload" />
        <Button android:id="@+id/tabs_button" android:layout_width="0dp" android:layout_height="wrap_content" android:layout_weight="1" android:text="Tabs" />
    </LinearLayout>

    <FrameLayout
        android:id="@+id/tabs_panel"
        android:layout_width="match_parent"
        android:layout_height="200dp"
        android:visibility="gone">
        <LinearLayout
            android:layout_width="match_parent"
            android:layout_height="match_parent"
            android:orientation="vertical">
            <Button android:id="@+id/tabs_close_button" android:layout_width="wrap_content" android:layout_height="wrap_content" android:text="Close" />
            <ScrollView android:layout_width="match_parent" android:layout_height="match_parent">
                <LinearLayout android:id="@+id/tabs_container" android:layout_width="match_parent" android:layout_height="wrap_content" android:orientation="vertical" />
            </ScrollView>
        </LinearLayout>
    </FrameLayout>

    <TextView
        android:id="@+id/status_text"
        android:layout_width="match_parent"
        android:layout_height="wrap_content"
        android:text="Ready"
        android:textSize="13sp"
        android:minLines="2"
        android:maxLines="4" />

    <WebView
        android:id="@+id/webview"
        android:layout_width="match_parent"
        android:layout_height="0dp"
        android:layout_weight="1" />
</LinearLayout>
'''

strings = '''<?xml version="1.0" encoding="utf-8"?>
<resources>
    <string name="app_name">Session Sync</string>
</resources>
'''

java_code = r'''
package com.ridham.sessionsync;

import android.app.Activity;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.TextUtils;
import android.text.TextWatcher;
import android.text.Editable;
import android.view.View;
import android.webkit.CookieManager;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.CompoundButton;
import android.widget.EditText;
import android.widget.RadioGroup;
import android.widget.RadioButton;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

public class MainActivity extends Activity {
    private static final String PREFS = "session_sync_prefs";
    private static final String[] AUTH_DOMAINS = new String[]{"accounts.google.com","google.com","gmail.com"};

    private WebView webView;
    private EditText urlField, serverField, tokenField;
    private CheckBox autoSync;
    private TextView statusText;
    private Button loadButton, syncButton, reconnectButton;
    private Button backButton, forwardButton, reloadButton, tabsButton, tabsCloseButton;
    private View remoteToolbar, tabsPanel;
    private LinearLayout tabsContainer;
    private RadioGroup modeGroup;
    private RadioButton remoteRadio, localRadio;
    private Runnable passwordRetryRunnable = null;
    private int passwordTries = 0;

    private volatile boolean syncing = false;
    private volatile boolean suppressAuto = false;
    private volatile long lastSyncAt = 0L;
    private volatile long lastReloadAt = 0L;
    private volatile String appliedVersion = "0";
    private volatile String pendingPassword = null;
    private volatile String currentLiveUrl = null;
    private Handler handler = new Handler(Looper.getMainLooper());
    private Runnable periodicRunnable = null;
    private Runnable remotePollRunnable = null;

    private volatile JSONObject pendingPhoneApplyStorage = null;
    private volatile boolean pendingPhoneApply = false;

    private boolean isRemoteMode() {
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        return prefs.getBoolean("remote_mode", true);
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);

        urlField = findViewById(R.id.url_field);
        serverField = findViewById(R.id.server_field);
        tokenField = findViewById(R.id.token_field);
        autoSync = findViewById(R.id.auto_sync);
        statusText = findViewById(R.id.status_text);
        loadButton = findViewById(R.id.load_button);
        syncButton = findViewById(R.id.sync_button);
        webView = findViewById(R.id.webview);
        remoteToolbar = findViewById(R.id.remote_toolbar);
        tabsPanel = findViewById(R.id.tabs_panel);
        backButton = findViewById(R.id.back_button);
        forwardButton = findViewById(R.id.forward_button);
        reloadButton = findViewById(R.id.reload_button);
        tabsButton = findViewById(R.id.tabs_button);
        tabsCloseButton = findViewById(R.id.tabs_close_button);
        tabsContainer = findViewById(R.id.tabs_container);
        modeGroup = findViewById(R.id.mode_group);
        remoteRadio = findViewById(R.id.mode_remote);
        localRadio = findViewById(R.id.mode_local);

        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        urlField.setText(prefs.getString("url", "https://www.google.com"));
        serverField.setText(prefs.getString("server", "http://127.0.0.1:8787"));
        tokenField.setText(prefs.getString("token", ""));
        autoSync.setChecked(prefs.getBoolean("auto", false));
        boolean remote = prefs.getBoolean("remote_mode", true);
        if (remoteRadio != null) remoteRadio.setChecked(remote);
        if (localRadio != null) localRadio.setChecked(!remote);
        appliedVersion = prefs.getString("applied_version", "0");

        // mode toggle (added via layout? we'll add radio buttons programmatically if missing)
        // Use a simple CheckBox as mode toggle fallback
        // We'll repurpose autoSync? No. Add mode via a CheckBox "remote_mode"
        // Since layout may not have modeGroup, we create one dynamically.
        // For simplicity, mode is controlled by a CheckBox added to layout at runtime? 
        // Instead, read from prefs and expose via a button toggle.

        WebSettings s = webView.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setBuiltInZoomControls(true);
        s.setDisplayZoomControls(false);
        s.setSupportZoom(true);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        s.setMediaPlaybackRequiresUserGesture(false);

        CookieManager cm = CookieManager.getInstance();
        cm.setAcceptCookie(true);
        if (Build.VERSION.SDK_INT >= 21) {
            cm.setAcceptThirdPartyCookies(webView, true);
        }

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageFinished(WebView view, String url) {
                if (pendingPhoneApply && pendingPhoneApplyStorage != null) {
                    JSONObject obj = pendingPhoneApplyStorage;
                    pendingPhoneApplyStorage = null;
                    pendingPhoneApply = false;
                    applyLocalStorageToPhone(obj);
                }
                if (isRemoteMode() && pendingPassword != null && !pendingPassword.isEmpty()) {
                    schedulePasswordInjection();
                }
                status("Loaded: " + url);
                if (!isRemoteMode() && autoSync.isChecked() && !syncing && !suppressAuto) {
                    long now = System.currentTimeMillis();
                    if (now - lastSyncAt >= 3000) {
                        syncNow(false);
                    }
                }
            }
        });
        webView.setWebChromeClient(new WebChromeClient());

        loadButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (isRemoteMode()) {
                    pollRemoteSession();
                } else {
                    loadUrl();
                }
            }
        });
        syncButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) { syncNow(true); }
        });

        if (backButton != null) backButton.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { remoteAction("back"); }
        });
        if (forwardButton != null) forwardButton.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { remoteAction("forward"); }
        });
        if (reloadButton != null) reloadButton.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { remoteAction("reload"); }
        });
        if (tabsButton != null) tabsButton.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { openTabsPanel(); }
        });
        if (tabsCloseButton != null) tabsCloseButton.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { closeTabsPanel(); }
        });

        autoSync.setOnCheckedChangeListener(new CompoundButton.OnCheckedChangeListener() {
            @Override
            public void onCheckedChanged(CompoundButton buttonView, boolean isChecked) {
                savePrefs();
                if (isRemoteMode()) { stopPeriodic(); return; }
                if (isChecked) startPeriodic(); else stopPeriodic();
            }
        });

        TextWatcher prefsWatcher = new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            @Override public void onTextChanged(CharSequence s, int start, int before, int count) {}
            @Override public void afterTextChanged(Editable s) { savePrefs(); }
        };
        urlField.addTextChangedListener(prefsWatcher);
        serverField.addTextChangedListener(prefsWatcher);
        tokenField.addTextChangedListener(prefsWatcher);

        if (modeGroup != null) {
            modeGroup.setOnCheckedChangeListener(new RadioGroup.OnCheckedChangeListener() {
                @Override
                public void onCheckedChanged(RadioGroup group, int checkedId) {
                    boolean remote = (checkedId == R.id.mode_remote);
                    getSharedPreferences(PREFS, MODE_PRIVATE).edit().putBoolean("remote_mode", remote).apply();
                    applyModeVisibility(remote);
                    if (remote) { stopPeriodic(); startRemotePolling(); }
                    else { stopRemotePolling(); if (autoSync.isChecked()) startPeriodic(); }
                    status("Mode: " + (remote ? "Remote (same session)" : "Local (mirror cookies)"));
                }
            });
        }
        applyModeVisibility(isRemoteMode());

        if (isRemoteMode()) {
            startRemotePolling();
        } else {
            if (autoSync.isChecked()) startPeriodic();
        }
        status("Mode: " + (isRemoteMode() ? "Remote (same session)" : "Local (mirror cookies)"));
    }

    private void loadUrl() {
        String url = urlField.getText().toString().trim();
        if (TextUtils.isEmpty(url)) { toast("Enter URL"); return; }
        if (!url.startsWith("http://") && !url.startsWith("https://")) {
            url = "https://" + url;
            urlField.setText(url);
        }
        savePrefs();
        webView.loadUrl(url);
    }

    private String currentUrl() {
        String u = webView.getUrl();
        return u == null ? "" : u;
    }

    private String currentDomain() {
        try { return new URL(currentUrl()).getHost(); } catch (Exception e) { return ""; }
    }

    private String targetDomain() {
        String t = urlField.getText().toString().trim();
        if (!TextUtils.isEmpty(t)) {
            try {
                if (!t.startsWith("http://") && !t.startsWith("https://")) t = "https://" + t;
                return new URL(t).getHost();
            } catch (Exception e) {}
        }
        return currentDomain();
    }

    private String serverUrl() {
        String s = serverField.getText().toString().trim();
        if (s.endsWith("/")) s = s.substring(0, s.length() - 1);
        return s;
    }

    private String token() { return tokenField.getText().toString().trim(); }

    private void applyModeVisibility(boolean remote) {
        int localVis = remote ? View.GONE : View.VISIBLE;
        if (urlField != null) urlField.setVisibility(localVis);
        if (loadButton != null) loadButton.setVisibility(localVis);
        if (syncButton != null) syncButton.setVisibility(localVis);
        if (autoSync != null) autoSync.setVisibility(localVis);
        if (remoteToolbar != null) remoteToolbar.setVisibility(remote ? View.VISIBLE : View.GONE);
        if (tabsPanel != null && !remote) tabsPanel.setVisibility(View.GONE);
    }

    private void savePrefs() {
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        prefs.edit()
            .putString("url", urlField.getText().toString())
            .putString("server", serverField.getText().toString())
            .putString("token", tokenField.getText().toString())
            .putBoolean("auto", autoSync.isChecked())
            .putString("applied_version", appliedVersion)
            .apply();
    }

    @Override
    protected void onPause() {
        super.onPause();
        savePrefs();
        stopPeriodic();
        stopRemotePolling();
        stopTabsPolling();
        tabsOpen = false;
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (isRemoteMode()) startRemotePolling();
        else if (autoSync.isChecked()) startPeriodic();
    }

    // ---------- Remote mode polling ----------
    private void startRemotePolling() {
        stopRemotePolling();
        remotePollRunnable = new Runnable() {
            @Override
            public void run() {
                pollRemoteSession();
                handler.postDelayed(this, 10000);
            }
        };
        handler.post(remotePollRunnable);
    }

    private void stopRemotePolling() {
        if (remotePollRunnable != null) handler.removeCallbacks(remotePollRunnable);
        remotePollRunnable = null;
    }

    private void pollRemoteSession() {
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    String resp = httpGet(serverUrl() + "/v2/remote-session", token());
                    JSONObject r = new JSONObject(resp);
                    if (!r.optBoolean("ok", false)) {
                        status("Remote session unavailable");
                        return;
                    }
                    boolean cr = r.optBoolean("controlReachable", false);
                    String liveUrl = r.optString("liveUrl", "");
                    String vncPass = r.optString("vncPassword", "");
                    if (!cr || liveUrl.isEmpty()) {
                        status("Remote session unavailable — retrying...");
                        return;
                    }
                    if (vncPass != null && !vncPass.isEmpty()) {
                        pendingPassword = vncPass;
                    }
                    if (currentLiveUrl == null || !currentLiveUrl.equals(liveUrl)) {
                        currentLiveUrl = liveUrl;
                        final String url = liveUrl;
                        runOnUi(new Runnable() {
                            @Override
                            public void run() { webView.loadUrl(url); }
                        });
                    }
                    status("Remote session connected");
                } catch (Exception e) {
                    status("Remote session unavailable — retrying...");
                }
            }
        });
        t.start();
    }

    private void schedulePasswordInjection() {
        if (passwordRetryRunnable != null) handler.removeCallbacks(passwordRetryRunnable);
        passwordTries = 0;
        passwordRetryRunnable = new Runnable() {
            @Override
            public void run() {
                if (!isRemoteMode() || pendingPassword == null || pendingPassword.isEmpty()) return;
                if (passwordTries >= 10) return;
                passwordTries++;
                injectPassword(new ValueCallback<String>() {
                    @Override
                    public void onReceiveValue(String value) {
                        if (value != null && value.contains("true")) return;
                        if (passwordRetryRunnable != null) handler.postDelayed(passwordRetryRunnable, 700);
                    }
                });
            }
        };
        handler.postDelayed(passwordRetryRunnable, 300);
    }

    private void injectPassword(ValueCallback<String> cb) {
        if (pendingPassword == null || pendingPassword.isEmpty()) return;
        String js = "(function(){try{"
                + "var p=" + jsonString(pendingPassword) + ";"
                + "var sels=['#noVNC_password_input','#noVNC_credentials_dlg input[type=password]','input[type=password]','#noVNC_password','#password','input[name=password]','input[name=vncPassword]'];"
                + "var filled=false;"
                + "for(var i=0;i<sels.length;i++){var n=document.querySelectorAll(sels[i]);for(var j=0;j<n.length;j++){var el=n[j];var st=window.getComputedStyle(el);if(st.display==='none'||st.visibility==='hidden'||el.offsetParent===null)continue;el.focus();el.value=p;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new Event('change',{bubbles:true}));filled=true;if(i===0)break;}}"
                + "if(!filled)return false;"
                + "var btns=document.querySelectorAll('button,input[type=submit],input[type=button]');"
                + "for(var k=0;k<btns.length;k++){var b=btns[k];var bs=window.getComputedStyle(b);if(bs.display==='none'||bs.visibility==='hidden'||b.offsetParent===null)continue;var t=(b.textContent||b.value||'').trim().toLowerCase();if(t.indexOf('connect')>=0||t==='ok'||t==='send'||t==='authenticate'||t==='login'){b.click();return true;}}"
                + "return true;"
                + "}catch(e){return false;}})();";
        webView.evaluateJavascript(js, cb);
    }

    private static String jsonString(String s) {
        return "\"" + s.replace("\\", "\\\\")
                .replace("\"", "\\\"")
                .replace("\n", "\\n")
                .replace("\r", "\\r") + "\"";
    }

    // ---------- Local mode periodic ----------
    private void startPeriodic() {
        stopPeriodic();
        periodicRunnable = new Runnable() {
            @Override
            public void run() {
                if (autoSync.isChecked() && !syncing) {
                    syncNow(false);
                }
                handler.postDelayed(this, 10000);
            }
        };
        handler.postDelayed(periodicRunnable, 10000);
    }

    private void stopPeriodic() {
        if (periodicRunnable != null) handler.removeCallbacks(periodicRunnable);
        periodicRunnable = null;
    }

    private boolean isAuthDomain(String host) {
        if (host == null) return false;
        String h = host.toLowerCase();
        for (String d : AUTH_DOMAINS) {
            if (h.equals(d) || h.endsWith("." + d)) return true;
        }
        return false;
    }

    private String normalizeOrigin(String u) {
        if (TextUtils.isEmpty(u)) return null;
        try {
            URL url = new URL(u);
            String scheme = url.getProtocol().toLowerCase();
            String host = url.getHost().toLowerCase();
            int port = url.getPort();
            if (port != -1 && !((scheme.equals("https") && port == 443) || (scheme.equals("http") && port == 80))) {
                host = host + ":" + port;
            }
            return scheme + "://" + host;
        } catch (Exception e) {
            return null;
        }
    }

    private JSONArray collectPhoneCookies() {
        JSONArray arr = new JSONArray();
        java.util.Set<String> seen = new java.util.HashSet<String>();
        CookieManager cm = CookieManager.getInstance();
        cm.flush();
        List<String> domains = new ArrayList<String>();
        String td = targetDomain();
        if (!TextUtils.isEmpty(td)) domains.add(td);
        for (String d : AUTH_DOMAINS) if (!domains.contains(d)) domains.add(d);
        for (String d : domains) {
            for (String scheme : new String[]{"https","http"}) {
                try {
                    String cookieStr = cm.getCookie(scheme + "://" + d + "/");
                    if (cookieStr == null) continue;
                    for (String part : cookieStr.split(";")) {
                        part = part.trim();
                        if (part.isEmpty()) continue;
                        int eq = part.indexOf('=');
                        String name, value;
                        if (eq < 0) { name = part; value = ""; }
                        else { name = part.substring(0, eq).trim(); value = part.substring(eq + 1); }
                        if (name.isEmpty()) continue;
                        String key = name + "|" + d + "|/";
                        if (seen.contains(key)) continue;
                        seen.add(key);
                        try {
                            JSONObject o = new JSONObject();
                            o.put("name", name);
                            o.put("value", value);
                            o.put("domain", d);
                            o.put("path", "/");
                            o.put("secure", scheme.equals("https"));
                            o.put("httpOnly", false);
                            o.put("sameSite", "");
                            arr.put(o);
                        } catch (Exception ignored) {}
                    }
                } catch (Exception ignored) {}
            }
        }
        return arr;
    }

    private String readLocalStorageSync() {
        String cd = currentDomain();
        String td = targetDomain();
        if (TextUtils.isEmpty(cd) || !cd.equalsIgnoreCase(td)) return "{}";
        if (isAuthDomain(cd)) return "{}";
        final AtomicReference<String> ref = new AtomicReference<>("{}");
        final CountDownLatch latch = new CountDownLatch(1);
        runOnUi(new Runnable() {
            @Override
            public void run() {
                try {
                    webView.evaluateJavascript("(function(){try{return JSON.stringify(Object.assign({}, localStorage));}catch(e){return '{}';}})();", new ValueCallback<String>() {
                        @Override
                        public void onReceiveValue(String value) {
                            String raw = unwrapJsString(value);
                            if (raw == null || raw.trim().isEmpty() || raw.trim().equalsIgnoreCase("null")) raw = "{}";
                            try {
                                new JSONObject(raw);
                                ref.set(raw);
                            } catch (Exception e) {
                                ref.set("{}");
                            }
                            latch.countDown();
                        }
                    });
                } catch (Exception e) {
                    ref.set("{}");
                    latch.countDown();
                }
            }
        });
        try {
            if (!latch.await(5, TimeUnit.SECONDS)) return "{}";
        } catch (InterruptedException ignored) {
            return "{}";
        }
        String result = ref.get();
        if (result == null || result.trim().isEmpty() || result.trim().equalsIgnoreCase("null")) return "{}";
        try {
            new JSONObject(result);
            return result;
        } catch (Exception e) {
            return "{}";
        }
    }

    private String unwrapJsString(String value) {
        if (value == null) return null;
        String t = value.trim();
        if (t.equalsIgnoreCase("null")) return null;
        try {
            Object o = new org.json.JSONTokener(t).nextValue();
            if (o == null || o == org.json.JSONObject.NULL) return null;
            return String.valueOf(o);
        } catch (Exception e) {
            return t;
        }
    }

    private void syncNow(final boolean applyRemote) {
        if (syncing) return;
        syncing = true;
        lastSyncAt = System.currentTimeMillis();
        status("Syncing...");
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    String td = targetDomain();
                    JSONArray cookies = collectPhoneCookies();
                    String lsJson = readLocalStorageSync();
                    JSONObject lsParsed = new JSONObject(lsJson);

                    JSONObject localStorage = new JSONObject();
                    String curUrl = currentUrl();
                    String cd = currentDomain();
                    String origin = normalizeOrigin(curUrl);
                    if (origin != null && cd.equalsIgnoreCase(td) && !isAuthDomain(cd)) {
                        try { localStorage.put(origin, lsParsed); } catch (Exception ignored) {}
                    }

                    JSONObject phone = new JSONObject();
                    phone.put("cookies", cookies);
                    phone.put("localStorage", localStorage);

                    JSONObject body = new JSONObject();
                    body.put("mode", "local");
                    body.put("domain", td);
                    JSONArray authArr = new JSONArray();
                    for (String d : AUTH_DOMAINS) authArr.put(d);
                    body.put("authDomains", authArr);
                    if (origin != null) body.put("origin", origin); else body.put("origin", JSONObject.NULL);
                    body.put("phone", phone);
                    body.put("applyRemote", applyRemote);
                    body.put("appliedVersion", Integer.parseInt(appliedVersion));

                    String resp = httpPost(serverUrl() + "/v3/sync", token(), body);
                    JSONObject r = new JSONObject(resp);

                    JSONObject phoneApply = r.optJSONObject("phoneApply");
                    int newVersion = phoneApply != null ? phoneApply.optInt("version", -1) : -1;
                    if (phoneApply != null) {
                        JSONArray paCookies = phoneApply.optJSONArray("cookies");
                        JSONArray paDeleted = phoneApply.optJSONArray("deletedCookies");
                        boolean applySucceeded = applyCookiesToPhone(paCookies, paDeleted);
                        JSONObject paStorage = phoneApply.optJSONObject("storage");
                        if (paStorage != null) {
                            JSONArray names = paStorage.names();
                            if (names != null) {
                                for (int i = 0; i < names.length(); i++) {
                                    String o = names.getString(i);
                                    if (o.equals(origin)) {
                                        JSONObject spec = paStorage.optJSONObject(o);
                                        if (spec != null) {
                                            pendingPhoneApplyStorage = spec;
                                            pendingPhoneApply = true;
                                            if (!applyLocalStorageToPhone(spec)) applySucceeded = false;
                                        }
                                    }
                                }
                            }
                        }
                        boolean hasChanges = phoneApply.optBoolean("hasChanges", false);
                        if (hasChanges && origin != null && origin.equals(normalizeOrigin(currentUrl()))) {
                            long now = System.currentTimeMillis();
                            if (now - lastReloadAt > 5000) {
                                lastReloadAt = now;
                                suppressAuto = true;
                                runOnUi(new Runnable() {
                                    @Override
                                    public void run() { webView.reload(); }
                                });
                                handler.postDelayed(new Runnable() {
                                    @Override
                                    public void run() { suppressAuto = false; }
                                }, 3000);
                            }
                        }
                        if (newVersion >= 0 && applySucceeded) {
                            appliedVersion = Integer.toString(newVersion);
                            savePrefs();
                        } else if (newVersion >= 0) {
                            status("Synced: phone apply incomplete — will retry");
                        }
                    }

                    JSONObject remoteApply = r.optJSONObject("remoteApply");
                    int mergedCookies = r.optJSONObject("counts") != null ? r.optJSONObject("counts").optInt("mergedCookies") : 0;
                    int mergedStorage = r.optJSONObject("counts") != null ? r.optJSONObject("counts").optInt("mergedStorageKeys") : 0;
                    int conflicts = r.optInt("conflicts", 0);
                    int appliedC = remoteApply != null ? remoteApply.optInt("appliedCookies", 0) : 0;
                    int deletedC = remoteApply != null ? remoteApply.optInt("deletedCookies", 0) : 0;
                    int storageSet = remoteApply != null ? remoteApply.optInt("storageSet", 0) : 0;
                    int storageDel = remoteApply != null ? remoteApply.optInt("storageDeleted", 0) : 0;

                    final String msg = "Synced: merged " + mergedCookies + " cookies/" + mergedStorage + " storage; remote applied " + appliedC + "/" + deletedC + " cookies, " + storageSet + "/" + storageDel + " storage; conflicts " + conflicts + "; hasChanges=" + (phoneApply != null ? phoneApply.optBoolean("hasChanges", false) : false);
                    status(msg);
                } catch (Exception e) {
                    status("Sync failed: " + e.getMessage());
                } finally {
                    syncing = false;
                }
            }
        });
        t.start();
    }

    private boolean applyCookiesToPhone(final JSONArray cookies, final JSONArray deleted) {
        final CountDownLatch latch = new CountDownLatch(1);
        final AtomicReference<Boolean> okRef = new AtomicReference<>(Boolean.TRUE);
        runOnUi(new Runnable() {
            @Override
            public void run() {
                try {
                    CookieManager cm = CookieManager.getInstance();
                    if (cookies != null) {
                        for (int i = 0; i < cookies.length(); i++) {
                            try {
                                JSONObject c = cookies.getJSONObject(i);
                                String name = c.optString("name");
                                String value = c.optString("value");
                                if (name.isEmpty()) continue;
                                String domain = c.optString("domain");
                                boolean secure = c.optBoolean("secure");
                                String url = (secure ? "https://" : "http://") + (domain.isEmpty() ? currentDomain() : domain) + "/";
                                StringBuilder sb = new StringBuilder();
                                sb.append(name).append("=").append(value);
                                if (!domain.isEmpty()) sb.append("; Domain=").append(domain);
                                String path = c.optString("path", "/");
                                if (path.isEmpty()) path = "/";
                                sb.append("; Path=").append(path);
                                if (secure) sb.append("; Secure");
                                if (c.optBoolean("httpOnly")) sb.append("; HttpOnly");
                                double expires = c.optDouble("expires", -1);
                                if (expires > 0) {
                                    long now = System.currentTimeMillis() / 1000L;
                                    long maxAge = (long) expires - now;
                                    if (maxAge > 0) sb.append("; Max-Age=").append(maxAge);
                                }
                                String sameSite = c.optString("sameSite");
                                if (!sameSite.isEmpty() && !sameSite.equalsIgnoreCase("null")) sb.append("; SameSite=").append(sameSite);
                                cm.setCookie(url, sb.toString());
                            } catch (Exception e) { okRef.set(Boolean.FALSE); }
                        }
                    }
                    if (deleted != null) {
                        for (int i = 0; i < deleted.length(); i++) {
                            try {
                                JSONObject c = deleted.getJSONObject(i);
                                String name = c.optString("name");
                                if (name.isEmpty()) name = c.optString("key");
                                if (name.isEmpty()) continue;
                                String domain = c.optString("domain");
                                String path = c.optString("path", "/");
                                if (path.isEmpty()) path = "/";
                                boolean secure = c.optBoolean("secure", true);
                                String host = domain.isEmpty() ? currentDomain() : domain;
                                String url = (secure ? "https://" : "http://") + host + "/";
                                String expired = name + "=; Path=" + path + "; Max-Age=0; Expires=Thu, 01 Jan 1970 00:00:00 GMT";
                                cm.setCookie(url, expired);
                                if (!domain.isEmpty()) {
                                    cm.setCookie(url, name + "=; Domain=" + domain + "; Path=" + path + "; Max-Age=0; Expires=Thu, 01 Jan 1970 00:00:00 GMT");
                                }
                            } catch (Exception e) { okRef.set(Boolean.FALSE); }
                        }
                    }
                    try { cm.flush(); } catch (Exception e) { okRef.set(Boolean.FALSE); }
                } catch (Exception e) { okRef.set(Boolean.FALSE); }
                finally { latch.countDown(); }
            }
        });
        try {
            if (!latch.await(5, TimeUnit.SECONDS)) okRef.set(Boolean.FALSE);
        } catch (InterruptedException ignored) { okRef.set(Boolean.FALSE); }
        return okRef.get() != null && okRef.get();
    }

    private boolean applyLocalStorageToPhone(final JSONObject obj) {
        if (obj == null) return true;
        final CountDownLatch done = new CountDownLatch(1);
        final AtomicReference<Boolean> okRef = new AtomicReference<>(Boolean.TRUE);
        Runnable dispatch = new Runnable() {
            @Override
            public void run() { dispatchLocalStorageApply(obj, done, okRef); }
        };
        if (Looper.myLooper() == Looper.getMainLooper()) {
            dispatch.run();
            return true;
        }
        runOnUi(dispatch);
        try {
            if (!done.await(8, TimeUnit.SECONDS)) okRef.set(Boolean.FALSE);
        } catch (InterruptedException ignored) { okRef.set(Boolean.FALSE); }
        return okRef.get() != null && okRef.get();
    }

    private void dispatchLocalStorageApply(final JSONObject obj, final CountDownLatch done, final AtomicReference<Boolean> okRef) {
        try {
            if (webView == null) { okRef.set(Boolean.FALSE); done.countDown(); return; }
            List<String> scripts = new ArrayList<String>();
            List<String> keys = new ArrayList<String>();
            JSONObject set = obj.optJSONObject("set");
            JSONArray del = obj.optJSONArray("delete");
            if (set != null) {
                JSONArray sn = set.names();
                if (sn != null) {
                    for (int i = 0; i < sn.length(); i++) {
                        String key = sn.getString(i);
                        keys.add(JSONObject.quote(key) + "," + JSONObject.quote(set.optString(key)));
                    }
                }
            } else {
                JSONArray names = obj.names();
                if (names != null) {
                    for (int i = 0; i < names.length(); i++) {
                        String key = names.getString(i);
                        if (key.equals("set") || key.equals("delete")) continue;
                        keys.add(JSONObject.quote(key) + "," + JSONObject.quote(obj.optString(key)));
                    }
                }
            }
            for (String kv : keys) {
                scripts.add("(function(){try{localStorage.setItem(" + kv + ");return true;}catch(e){return false;}})()");
            }
            if (del != null) {
                for (int i = 0; i < del.length(); i++) {
                    String key = del.getString(i);
                    scripts.add("(function(){try{localStorage.removeItem(" + JSONObject.quote(key) + ");return true;}catch(e){return false;}})()");
                }
            }
            if (scripts.isEmpty()) { done.countDown(); return; }
            final AtomicInteger remaining = new AtomicInteger(scripts.size());
            for (String js : scripts) {
                try {
                    webView.evaluateJavascript(js, new ValueCallback<String>() {
                        @Override
                        public void onReceiveValue(String value) {
                            if (value == null || !"true".equals(value.trim())) okRef.set(Boolean.FALSE);
                            if (remaining.decrementAndGet() == 0) done.countDown();
                        }
                    });
                } catch (Exception e) {
                    okRef.set(Boolean.FALSE);
                    if (remaining.decrementAndGet() == 0) done.countDown();
                }
            }
        } catch (Exception e) {
            okRef.set(Boolean.FALSE);
            done.countDown();
        }
    }


    private volatile boolean tabsOpen = false;
    private Runnable tabsPollRunnable = null;

    private void remoteAction(final String action) {
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    JSONObject body = new JSONObject();
                    body.put("action", action);
                    String resp = httpPost(serverUrl() + "/v2/remote-action", token(), body);
                    JSONObject r = new JSONObject(resp);
                    String title = r.optString("title", "");
                    String host = r.optString("host", "");
                    status("Remote: " + action + " — " + title + " " + host);
                } catch (Exception e) {
                    status("Remote navigation failed — retrying");
                }
            }
        });
        t.start();
    }

    private void openTabsPanel() {
        runOnUi(new Runnable() {
            @Override
            public void run() {
                if (tabsPanel != null) tabsPanel.setVisibility(View.VISIBLE);
                tabsOpen = true;
                fetchTabs();
                startTabsPolling();
            }
        });
    }

    private void closeTabsPanel() {
        tabsOpen = false;
        stopTabsPolling();
        runOnUi(new Runnable() {
            @Override
            public void run() {
                if (tabsPanel != null) tabsPanel.setVisibility(View.GONE);
            }
        });
    }

    private void fetchTabs() {
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    String resp = httpGet(serverUrl() + "/v2/remote-tabs", token());
                    JSONObject r = new JSONObject(resp);
                    JSONArray tabs = r.optJSONArray("tabs");
                    final List<String[]> rows = new ArrayList<String[]>();
                    if (tabs != null) {
                        for (int i = 0; i < tabs.length(); i++) {
                            JSONObject tb = tabs.getJSONObject(i);
                            rows.add(new String[]{String.valueOf(tb.optInt("index")), tb.optString("title",""), tb.optString("host",""), tb.optBoolean("active",false) ? "[active]" : ""});
                        }
                    }
                    runOnUi(new Runnable() {
                        @Override
                        public void run() {
                            if (tabsContainer == null) return;
                            tabsContainer.removeAllViews();
                            if (rows.isEmpty()) {
                                TextView tv = new TextView(MainActivity.this);
                                tv.setText("No remote tabs");
                                tabsContainer.addView(tv);
                                return;
                            }
                            for (final String[] row : rows) {
                                LinearLayout ll = new LinearLayout(MainActivity.this);
                                ll.setOrientation(LinearLayout.HORIZONTAL);
                                TextView t1 = new TextView(MainActivity.this);
                                t1.setText(row[1] + " " + row[3]);
                                TextView t2 = new TextView(MainActivity.this);
                                t2.setText(row[2]);
                                ll.addView(t1);
                                ll.addView(t2);
                                ll.setOnClickListener(new View.OnClickListener() {
                                    @Override
                                    public void onClick(View v) {
                                        switchTab(Integer.parseInt(row[0]));
                                    }
                                });
                                tabsContainer.addView(ll);
                            }
                        }
                    });
                } catch (Exception e) {
                    status("Remote tabs unavailable");
                }
            }
        });
        t.start();
    }

    private void switchTab(final int index) {
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    JSONObject body = new JSONObject();
                    body.put("action", "switch");
                    body.put("index", index);
                    httpPost(serverUrl() + "/v2/remote-tabs", token(), body);
                    status("Switched tab");
                    closeTabsPanel();
                    fetchTabs();
                } catch (Exception e) {
                    status("Remote tabs unavailable");
                }
            }
        });
        t.start();
    }

    private void startTabsPolling() {
        stopTabsPolling();
        tabsPollRunnable = new Runnable() {
            @Override
            public void run() {
                if (tabsOpen) {
                    fetchTabs();
                    handler.postDelayed(this, 5000);
                }
            }
        };
        handler.postDelayed(tabsPollRunnable, 5000);
    }

    private void stopTabsPolling() {
        if (tabsPollRunnable != null) handler.removeCallbacks(tabsPollRunnable);
        tabsPollRunnable = null;
    }

    @Override
    public void onBackPressed() {
        if (tabsOpen) {
            closeTabsPanel();
            return;
        }
        if (isRemoteMode()) {
            remoteAction("back");
            return;
        }
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
            return;
        }
        super.onBackPressed();
    }

    private void status(final String s) {
        runOnUi(new Runnable() {
            @Override
            public void run() { statusText.setText(s); }
        });
    }

    private void toast(final String s) {
        runOnUi(new Runnable() {
            @Override
            public void run() { Toast.makeText(MainActivity.this, s, Toast.LENGTH_SHORT).show(); }
        });
    }

    private void runOnUi(Runnable r) {
        if (Looper.myLooper() == Looper.getMainLooper()) r.run();
        else handler.post(r);
    }

    private static String httpPost(String urlStr, String token, JSONObject body) throws Exception {
        URL url = new URL(urlStr);
        HttpURLConnection conn = (HttpURLConnection) url.openConnection();
        conn.setRequestMethod("POST");
        conn.setConnectTimeout(15000);
        conn.setReadTimeout(60000);
        conn.setDoOutput(true);
        conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
        if (!TextUtils.isEmpty(token)) conn.setRequestProperty("Authorization", "Bearer " + token);
        byte[] data = body.toString().getBytes("UTF-8");
        conn.getOutputStream().write(data);
        int code = conn.getResponseCode();
        InputStream is = (code >= 200 && code < 300) ? conn.getInputStream() : conn.getErrorStream();
        String resp = readStream(is);
        if (code < 200 || code >= 300) throw new Exception("HTTP " + code + ": " + resp);
        return resp;
    }

    private static String httpGet(String urlStr, String token) throws Exception {
        URL url = new URL(urlStr);
        HttpURLConnection conn = (HttpURLConnection) url.openConnection();
        conn.setRequestMethod("GET");
        conn.setConnectTimeout(15000);
        conn.setReadTimeout(60000);
        if (!TextUtils.isEmpty(token)) conn.setRequestProperty("Authorization", "Bearer " + token);
        int code = conn.getResponseCode();
        InputStream is = (code >= 200 && code < 300) ? conn.getInputStream() : conn.getErrorStream();
        String resp = readStream(is);
        if (code < 200 || code >= 300) throw new Exception("HTTP " + code + ": " + resp);
        return resp;
    }

    private static String readStream(InputStream is) throws Exception {
        if (is == null) return "";
        BufferedReader br = new BufferedReader(new InputStreamReader(is, "UTF-8"));
        StringBuilder sb = new StringBuilder();
        String line;
        while ((line = br.readLine()) != null) sb.append(line).append("\n");
        br.close();
        return sb.toString();
    }
}
'''

write(os.path.join(WORK, "AndroidManifest.xml"), manifest)
write(os.path.join(RES, "layout", "activity_main.xml"), layout)
write(os.path.join(RES, "values", "strings.xml"), strings)
write(os.path.join(SRC, "com", "ridham", "sessionsync", "MainActivity.java"), java_code)

# SDK setup (reuse)
def download(url, dest):
    print(f"Downloading {url}", flush=True)
    urllib.request.urlretrieve(url, dest)

# Try to install JDK 8 for Android-compatible bytecode
try:
    subprocess.run(["apt-get","update"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["apt-get","install","-y","openjdk-8-jdk-headless"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
except Exception as e:
    print("apt jdk8 install error:", e, flush=True)

if not os.path.exists(os.path.join(SDK, "platforms", "android-34", "android.jar")):
    ensure_dir(SDK)
    clt_zip = os.path.join(WORK, "cmdline-tools.zip")
    urls = [
        "https://dl.google.com/android/repository/commandlinetools-linux-13114758_latest.zip",
        "https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip",
        "https://dl.google.com/android/repository/commandlinetools-linux-10406996_latest.zip",
    ]
    ok = False
    for u in urls:
        try:
            download(u, clt_zip)
            ok = True
            break
        except Exception as e:
            print(f"failed {u}: {e}", flush=True)
    if not ok:
        raise RuntimeError("Could not download command line tools")
    clt_dir = os.path.join(SDK, "cmdline-tools")
    ensure_dir(clt_dir)
    with zipfile.ZipFile(clt_zip) as z:
        z.extractall(clt_dir)
    extracted = os.path.join(clt_dir, "cmdline-tools")
    latest = os.path.join(clt_dir, "latest")
    if os.path.isdir(extracted) and not os.path.isdir(latest):
        os.rename(extracted, latest)
    elif os.path.isdir(extracted):
        os.makedirs(latest, exist_ok=True)
        for name in os.listdir(extracted):
            shutil.move(os.path.join(extracted, name), os.path.join(latest, name))
        os.rmdir(extracted)
    sdkmanager = os.path.join(latest, "bin", "sdkmanager")
    os.chmod(sdkmanager, 0o755)
    env = dict(os.environ)
    env["ANDROID_SDK_ROOT"] = SDK
    env["ANDROID_HOME"] = SDK
    run([sdkmanager, "--licenses"], env=env, input_text="y\n"*100)
    for pkg in ["platforms;android-34", "build-tools;34.0.0"]:
        try:
            run([sdkmanager, pkg], env=env)
        except Exception as e:
            print(f"install failed for {pkg}: {e}", flush=True)
            if pkg == "build-tools;34.0.0":
                run([sdkmanager, "build-tools;33.0.2"], env=env)
            else:
                raise

build_tools_candidates = []
bt_root = os.path.join(SDK, "build-tools")
for name in sorted(os.listdir(bt_root), reverse=True):
    build_tools_candidates.append(os.path.join(bt_root, name))
BUILD_TOOLS = None
for c in build_tools_candidates:
    if "34.0.0" in c:
        BUILD_TOOLS = c
        break
if BUILD_TOOLS is None:
    BUILD_TOOLS = build_tools_candidates[0]
PLATFORM = os.path.join(SDK, "platforms", "android-34")
ANDROID_JAR = os.path.join(PLATFORM, "android.jar")
print("BUILD_TOOLS", BUILD_TOOLS, flush=True)
print("ANDROID_JAR exists", os.path.exists(ANDROID_JAR), flush=True)

AAPT2 = os.path.join(BUILD_TOOLS, "aapt2")
D8 = os.path.join(BUILD_TOOLS, "d8")
APKSIGNER = os.path.join(BUILD_TOOLS, "apksigner")
ZIPALIGN = os.path.join(BUILD_TOOLS, "zipalign")
for p in (AAPT2, D8, APKSIGNER, ZIPALIGN):
    print("tool", p, os.path.exists(p), flush=True)

env = dict(os.environ)
env["ANDROID_SDK_ROOT"] = SDK
env["ANDROID_HOME"] = SDK
jdk8="/usr/lib/jvm/java-8-openjdk-amd64"
jdk11="/usr/lib/jvm/java-11-openjdk-amd64"
if os.path.exists(jdk8):
    env["JAVA_HOME"] = jdk8
elif os.path.exists(jdk11):
    env["JAVA_HOME"] = jdk11
else:
    env["JAVA_HOME"] = env.get("JAVA_HOME", "")

compiled_res = os.path.join(WORK, "compiled_res.zip")
run([AAPT2, "compile", "--dir", RES, "-o", compiled_res], env=env)

unaligned_apk = os.path.join(WORK, "unaligned.apk")
run([AAPT2, "link",
     "-I", ANDROID_JAR,
     "--manifest", os.path.join(WORK, "AndroidManifest.xml"),
     "-o", unaligned_apk,
     compiled_res,
     "--java", GEN], env=env)

java_files = []
for root, _, files in os.walk(SRC):
    for f in files:
        if f.endswith(".java"):
            java_files.append(os.path.join(root, f))
for root, _, files in os.walk(GEN):
    for f in files:
        if f.endswith(".java"):
            java_files.append(os.path.join(root, f))
print("java files:", java_files, flush=True)
javac = os.path.join(env["JAVA_HOME"],"bin","javac") if env.get("JAVA_HOME") else "javac"
run([javac, "-source", "8", "-target", "8", "-g:none", "-d", CLASSES, "-cp", ANDROID_JAR] + java_files, env=env)

# Debug inspect inner class
try:
    run(["javap", "-v", "-p", os.path.join(CLASSES, "com", "ridham", "sessionsync", "MainActivity$7.class")], env=env, check=False)
except Exception as e:
    print("javap failed:", e, flush=True)

# Identify malformed inner class
# Focused info for MainActivity$7
# Focused info for MainActivity$9
try:
    r = subprocess.run(["javap","-v","-p",os.path.join(CLASSES,"com","ridham","sessionsync","MainActivity$9.class")], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in (r.stdout or "").splitlines():
        if "val\$" in line or "class com.ridham" in line or "implements" in line:
            print("FOCUSED9:", line.strip(), flush=True)
except Exception as e:
    print("FOCUSED9 failed", e, flush=True)
try:
    r = subprocess.run(["javap","-v","-p",os.path.join(CLASSES,"com","ridham","sessionsync","MainActivity$7.class")], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in (r.stdout or "").splitlines():
        if "Classfile version" in line or "SourceFile:" in line or "minor version" in line or "major version" in line:
            print("FOCUSED7:", line, flush=True)
except Exception as e:
    print("FOCUSED7 failed", e, flush=True)
inner_dir = os.path.join(CLASSES, "com", "ridham", "sessionsync")
for name in sorted(os.listdir(inner_dir)):
    if name.startswith("MainActivity$") and name.endswith(".class"):
        path = os.path.join(inner_dir, name)
        try:
            run(["javap", "-p", path], env=env, check=False)
            print("JAVAP_OK", name, flush=True)
        except Exception as e:
            print("JAVAP_FAIL", name, str(e)[:200], flush=True)

class_files = []
for root, _, files in os.walk(CLASSES):
    for f in files:
        if f.endswith(".class"):
            class_files.append(os.path.join(root, f))
print("class files:", class_files, flush=True)
D8 = os.path.join(BUILD_TOOLS, "d8")
run([D8, "--min-api", "24", "--output", DEX] + class_files, env=env)

dex_path = os.path.join(DEX, "classes.dex")
assert os.path.exists(dex_path), "classes.dex not found"
run(["zip", "-j", unaligned_apk, dex_path], env=env)

aligned_apk = os.path.join(WORK, "aligned.apk")
run([ZIPALIGN, "-p", "4", unaligned_apk, aligned_apk], env=env)

ks = os.path.join(WORK, "debug.keystore")
if not os.path.exists(ks):
    run(["keytool", "-genkeypair", "-v",
         "-keystore", ks,
         "-storepass", "android",
         "-alias", "androiddebugkey",
         "-keypass", "android",
         "-keyalg", "RSA",
         "-keysize", "2048",
         "-validity", "10000",
         "-dname", "CN=Android Debug,O=Android,C=US"], env=env, input_text="android\n")

run([APKSIGNER, "sign",
     "--ks", ks,
     "--ks-pass", "pass:android",
     "--key-pass", "pass:android",
     "--out", OUT_APK,
     aligned_apk], env=env)

run([APKSIGNER, "verify", "-v", OUT_APK], env=env)
aapt = os.path.join(BUILD_TOOLS, "aapt")
if os.path.exists(aapt):
    run([aapt, "dump", "badging", OUT_APK], env=env)

size = os.path.getsize(OUT_APK)
sha = hashlib.sha256(open(OUT_APK, "rb").read()).hexdigest()
print(f"BUILD_OK size={size} sha256={sha}", flush=True)

data = open(OUT_APK, "rb").read()
gz = gzip.compress(data)
b64 = base64.b64encode(gz).decode("ascii")
print("@@FILE_BEGIN session-sync.apk gzip", flush=True)
for i in range(0, len(b64), 8192):
    print("@@FILE_CHUNK " + b64[i:i+8192], flush=True)
print("@@FILE_END", flush=True)
