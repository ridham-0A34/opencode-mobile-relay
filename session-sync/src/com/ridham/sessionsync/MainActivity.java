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
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

public class MainActivity extends Activity {
    private static final String PREFS = "session_sync_prefs";

    private WebView webView;
    private EditText urlField, serverField, tokenField;
    private CheckBox autoSync;
    private TextView statusText;
    private Button loadButton, syncButton;

    private volatile boolean syncing = false;
    private volatile boolean suppressAuto = false;
    private volatile org.json.JSONObject pendingRemoteLocalStorage = null;
    private volatile boolean pendingRemoteStorageApply = false;
    private Handler handler = new Handler(Looper.getMainLooper());
    private Runnable periodicRunnable = null;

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

        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        urlField.setText(prefs.getString("url", ""));
        serverField.setText(prefs.getString("server", "http://127.0.0.1:8787"));
        tokenField.setText(prefs.getString("token", ""));
        autoSync.setChecked(prefs.getBoolean("auto", false));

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
                if (pendingRemoteStorageApply && pendingRemoteLocalStorage != null) {
                    org.json.JSONObject obj = pendingRemoteLocalStorage;
                    pendingRemoteLocalStorage = null;
                    pendingRemoteStorageApply = false;
                    applyLocalStorageToPhone(obj);
                }
                status("Loaded: " + url);
                if (autoSync.isChecked() && !syncing && !suppressAuto) {
                    pushPhoneState(false);
                }
            }
        });
        webView.setWebChromeClient(new WebChromeClient());

        loadButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) { loadUrl(); }
        });
        syncButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) { pushPhoneState(true); }
        });
        autoSync.setOnCheckedChangeListener(new CompoundButton.OnCheckedChangeListener() {
            @Override
            public void onCheckedChanged(CompoundButton buttonView, boolean isChecked) {
                if (isChecked) startPeriodic(); else stopPeriodic();
                savePrefs();
            }
        });

        TextWatcher prefsWatcher = new TextWatcher() {
            @Override
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            @Override
            public void onTextChanged(CharSequence s, int start, int before, int count) {}
            @Override
            public void afterTextChanged(Editable s) { savePrefs(); }
        };
        urlField.addTextChangedListener(prefsWatcher);
        serverField.addTextChangedListener(prefsWatcher);
        tokenField.addTextChangedListener(prefsWatcher);

        if (autoSync.isChecked()) startPeriodic();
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

    private String serverUrl() {
        String s = serverField.getText().toString().trim();
        if (s.endsWith("/")) s = s.substring(0, s.length() - 1);
        return s;
    }

    private String token() { return tokenField.getText().toString().trim(); }

    private void savePrefs() {
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        prefs.edit()
            .putString("url", urlField.getText().toString())
            .putString("server", serverField.getText().toString())
            .putString("token", tokenField.getText().toString())
            .putBoolean("auto", autoSync.isChecked())
            .apply();
    }

    @Override
    protected void onPause() {
        super.onPause();
        savePrefs();
        stopPeriodic();
    }

    @Override
    protected void onResume() {
        super.onResume();
        TextWatcher prefsWatcher = new TextWatcher() {
            @Override
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            @Override
            public void onTextChanged(CharSequence s, int start, int before, int count) {}
            @Override
            public void afterTextChanged(Editable s) { savePrefs(); }
        };
        urlField.addTextChangedListener(prefsWatcher);
        serverField.addTextChangedListener(prefsWatcher);
        tokenField.addTextChangedListener(prefsWatcher);

        if (autoSync.isChecked()) startPeriodic();
    }

    private void startPeriodic() {
        stopPeriodic();
        periodicRunnable = new Runnable() {
            @Override
            public void run() {
                if (autoSync.isChecked() && !syncing) {
                    pushPhoneState(false);
                }
                handler.postDelayed(this, 30000);
            }
        };
        handler.postDelayed(periodicRunnable, 30000);
    }

    private void stopPeriodic() {
        if (periodicRunnable != null) handler.removeCallbacks(periodicRunnable);
        periodicRunnable = null;
    }

    private void pushPhoneState(final boolean applyRemote) {
        if (syncing) return;
        syncing = true;
        status("Syncing...");
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    String url = currentUrl();
                    String domain = currentDomain();
                    JSONArray cookies = readCookiesArray(url);
                    String lsJson = readLocalStorageSync();
                    JSONObject ls = new JSONObject(lsJson);

                    JSONObject body = new JSONObject();
                    body.put("domain", domain);
                    body.put("cookies", cookies);
                    body.put("localStorage", ls);

                    String resp = httpPost(serverUrl() + "/phone/push", token(), body);
                    JSONObject r = new JSONObject(resp);

                    if (applyRemote) {
                        JSONObject ab = new JSONObject();
                        ab.put("domain", domain);
                        httpPost(serverUrl() + "/remote/apply", token(), ab);
                    }

                    String remoteResp = httpGet(serverUrl() + "/remote/cookies?domain=" + URLEncoder.encode(domain, "UTF-8"), token());
                    JSONObject remote = new JSONObject(remoteResp);
                    JSONArray remoteCookies = remote.optJSONArray("cookies");
                    if (remoteCookies != null) applyCookiesToPhone(url, remoteCookies);

                    String storageResp = httpGet(serverUrl() + "/remote/storage?domain=" + URLEncoder.encode(domain, "UTF-8"), token());
                    JSONObject storageObj = new JSONObject(storageResp);
                    JSONObject remoteStorage = storageObj.optJSONObject("localStorage");
                    if (remoteStorage == null) remoteStorage = new JSONObject();

                    final int pushedCookies = r.optInt("cookieCount");
                    final int pushedStorage = r.optInt("storageKeys");
                    final int remoteCookieCount = (remoteCookies == null ? 0 : remoteCookies.length());
                    final int remoteStorageCount = storageObj.optInt("keys", remoteStorage.length());

                    final String msg = "Synced: pushed " + pushedCookies + " cookies/" + pushedStorage + " storage; remote " + remoteCookieCount + " cookies/" + remoteStorageCount + " storage";
                    status(msg);

                    if (applyRemote) {
                        if (remoteStorage.length() > 0) {
                            pendingRemoteLocalStorage = remoteStorage;
                            pendingRemoteStorageApply = true;
                        }
                        suppressAuto = true;
                        runOnUi(new Runnable() {
                            @Override
                            public void run() { webView.reload(); }
                        });
                        handler.postDelayed(new Runnable() {
                            @Override
                            public void run() { suppressAuto = false; }
                        }, 3000);
                    } else if (remoteStorage.length() > 0) {
                        applyLocalStorageToPhone(remoteStorage);
                    }
                } catch (Exception e) {
                    status("Sync failed: " + e.getMessage());
                } finally {
                    syncing = false;
                }
            }
        });
        t.start();
    }

    private JSONArray readCookiesArray(String url) {
        JSONArray arr = new JSONArray();
        CookieManager cm = CookieManager.getInstance();
        cm.flush();
        String cookieStr = cm.getCookie(url);
        if (cookieStr == null) return arr;
        String domain = currentDomain();
        for (String part : cookieStr.split(";")) {
            part = part.trim();
            if (part.isEmpty()) continue;
            int eq = part.indexOf('=');
            String name, value;
            if (eq < 0) { name = part; value = ""; }
            else { name = part.substring(0, eq).trim(); value = part.substring(eq + 1); }
            if (name.isEmpty()) continue;
            try {
                JSONObject o = new JSONObject();
                o.put("name", name);
                o.put("value", value);
                o.put("domain", domain);
                o.put("path", "/");
                arr.put(o);
            } catch (Exception ignored) {}
        }
        return arr;
    }

    private String readLocalStorageSync() {
        if (currentUrl().isEmpty()) return "{}";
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

    private void applyCookiesToPhone(final String url, final JSONArray cookies) {
        final CountDownLatch latch = new CountDownLatch(1);
        runOnUi(new Runnable() {
            @Override
            public void run() {
                try {
                    CookieManager cm = CookieManager.getInstance();
                    for (int i = 0; i < cookies.length(); i++) {
                        try {
                            JSONObject c = cookies.getJSONObject(i);
                            String name = c.optString("name");
                            String value = c.optString("value");
                            if (name.isEmpty()) continue;
                            StringBuilder sb = new StringBuilder();
                            sb.append(name).append("=").append(value);
                            String domain = c.optString("domain");
                            if (!domain.isEmpty()) sb.append("; Domain=").append(domain);
                            String path = c.optString("path", "/");
                            if (path.isEmpty()) path = "/";
                            sb.append("; Path=").append(path);
                            if (c.optBoolean("secure")) sb.append("; Secure");
                            if (c.optBoolean("httpOnly")) sb.append("; HttpOnly");
                            double expires = c.optDouble("expires", -1);
                            if (expires > 0) {
                                long now = System.currentTimeMillis() / 1000L;
                                long maxAge = (long) expires - now;
                                if (maxAge > 0) sb.append("; Max-Age=").append(maxAge);
                            }
                            String sameSite = c.optString("sameSite");
                            if (!sameSite.isEmpty()) sb.append("; SameSite=").append(sameSite);
                            cm.setCookie(url, sb.toString());
                        } catch (Exception ignored) {}
                    }
                    cm.flush();
                } catch (Exception ignored) {}
                latch.countDown();
            }
        });
        try { latch.await(5, TimeUnit.SECONDS); } catch (InterruptedException ignored) {}
    }

    private void applyLocalStorageToPhone(final JSONObject obj) {
        runOnUi(new Runnable() {
            @Override
            public void run() {
                try {
                    JSONArray names = obj.names();
                    if (names == null) return;
                    for (int i = 0; i < names.length(); i++) {
                        String key = names.getString(i);
                        String val = obj.optString(key);
                        String js = "localStorage.setItem(" + JSONObject.quote(key) + "," + JSONObject.quote(val) + ");";
                        webView.evaluateJavascript(js, null);
                    }
                } catch (Exception ignored) {}
            }
        });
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
