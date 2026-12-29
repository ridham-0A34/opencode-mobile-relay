package com.ridham.captchrelay;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Bundle;
import android.text.TextUtils;
import android.view.View;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.Toast;

public class MainActivity extends Activity {
    private static final String PREFS = "captcha_relay_prefs";
    private static final String KEY_URL = "last_url";

    private EditText urlField;
    private EditText passwordField;
    private WebView webView;
    private String pendingPassword = "";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);

        urlField = findViewById(R.id.url_field);
        passwordField = findViewById(R.id.password_field);
        webView = findViewById(R.id.webview);
        Button connect = findViewById(R.id.connect_button);
        Button copy = findViewById(R.id.copy_password_button);

        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        String savedUrl = prefs.getString(KEY_URL, "");
        if (!TextUtils.isEmpty(savedUrl)) {
            urlField.setText(savedUrl);
        }

        handleIntent(getIntent());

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

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageFinished(WebView view, String url) {
                injectPassword();
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                return false;
            }
        });
        webView.setWebChromeClient(new WebChromeClient());

        connect.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                connect();
            }
        });
        copy.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                copyPassword();
            }
        });
    }

    private void handleIntent(Intent intent) {
        if (intent == null) {
            return;
        }
        String url = intent.getStringExtra("url");
        if (url == null) url = intent.getStringExtra("live_url");
        if (url == null) url = intent.getStringExtra("liveViewUrl");
        String password = intent.getStringExtra("password");
        if (password == null) password = intent.getStringExtra("vnc_password");
        if (password == null) password = intent.getStringExtra("vncPassword");

        Uri data = intent.getData();
        if (data != null) {
            if (url == null) url = data.getQueryParameter("url");
            if (password == null) password = data.getQueryParameter("password");
            if (password == null) password = data.getQueryParameter("vnc_password");
        }

        if (url != null) {
            urlField.setText(url);
        }
        if (password != null) {
            passwordField.setText(password);
        }
    }

    private void connect() {
        String url = urlField.getText().toString().trim();
        if (TextUtils.isEmpty(url)) {
            Toast.makeText(this, "Enter live view URL", Toast.LENGTH_SHORT).show();
            return;
        }
        if (!url.startsWith("http://") && !url.startsWith("https://")) {
            url = "https://" + url;
            urlField.setText(url);
        }
        pendingPassword = passwordField.getText().toString();
        getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString(KEY_URL, url).apply();
        webView.loadUrl(url);
    }

    private void copyPassword() {
        String p = passwordField.getText().toString();
        ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
        cm.setPrimaryClip(ClipData.newPlainText("VNC password", p));
        Toast.makeText(this, "Password copied", Toast.LENGTH_SHORT).show();
    }

    private void injectPassword() {
        if (pendingPassword == null || pendingPassword.isEmpty()) {
            return;
        }
        String js = "(function(){try{"
                + "var p=" + jsonString(pendingPassword) + ";"
                + "var sels=['input[type=password]','#noVNC_password','#password','input[name=password]','input[name=vncPassword]'];"
                + "for(var i=0;i<sels.length;i++){var n=document.querySelectorAll(sels[i]);for(var j=0;j<n.length;j++){n[j].value=p;n[j].dispatchEvent(new Event('input',{bubbles:true}));n[j].dispatchEvent(new Event('change',{bubbles:true}));}}"
                + "}catch(e){}})();";
        webView.evaluateJavascript(js, null);
    }

    private static String jsonString(String s) {
        return "\"" + s.replace("\\", "\\\\")
                .replace("\"", "\\\"")
                .replace("\n", "\\n")
                .replace("\r", "\\r") + "\"";
    }

    @Override
    public void onBackPressed() {
        if (webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }
}
