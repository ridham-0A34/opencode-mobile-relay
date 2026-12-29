import os, sys, shutil, subprocess, urllib.request, zipfile, base64, gzip, hashlib

# Install JDK 11 for Android-compatible bytecode
try:
    subprocess.run(["apt-get","update"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["apt-get","install","-y","openjdk-11-jdk-headless"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
except Exception as e:
    print("apt jdk install error:", e, flush=True)

WORK = "/kaggle/working/captcha-relay-build"
OUT_APK = "/kaggle/working/captcha-relay.apk"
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

def ensure_dir(p):
    os.makedirs(p, exist_ok=True)

def write(path, content):
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)

# Clean
if os.path.exists(WORK):
    shutil.rmtree(WORK)
ensure_dir(WORK)
ensure_dir(SRC)
ensure_dir(RES)
ensure_dir(GEN)
ensure_dir(CLASSES)
ensure_dir(DEX)

# Source files
manifest = '''<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="com.ridham.captchrelay">

    <uses-sdk android:minSdkVersion="24" android:targetSdkVersion="34" />
    <uses-permission android:name="android.permission.INTERNET" />

    <application
        android:allowBackup="false"
        android:label="CAPTCHA Relay"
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
            <intent-filter>
                <action android:name="android.intent.action.VIEW" />
                <category android:name="android.intent.category.DEFAULT" />
                <category android:name="android.intent.category.BROWSABLE" />
                <data android:scheme="captchrelay" />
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
        android:gravity="top|start"
        android:hint="Live view URL"
        android:inputType="textMultiLine|textUri"
        android:maxLines="4"
        android:minLines="2"
        android:scrollbars="vertical" />

    <EditText
        android:id="@+id/password_field"
        android:layout_width="match_parent"
        android:layout_height="wrap_content"
        android:hint="VNC password (optional)"
        android:inputType="textPassword"
        android:singleLine="true" />

    <LinearLayout
        android:layout_width="match_parent"
        android:layout_height="wrap_content"
        android:orientation="horizontal">

        <Button
            android:id="@+id/connect_button"
            android:layout_width="0dp"
            android:layout_height="wrap_content"
            android:layout_weight="1"
            android:text="Connect" />

        <Button
            android:id="@+id/copy_password_button"
            android:layout_width="0dp"
            android:layout_height="wrap_content"
            android:layout_weight="1"
            android:text="Copy password" />
    </LinearLayout>

    <WebView
        android:id="@+id/webview"
        android:layout_width="match_parent"
        android:layout_height="0dp"
        android:layout_weight="1" />
</LinearLayout>
'''

strings = '''<?xml version="1.0" encoding="utf-8"?>
<resources>
    <string name="app_name">CAPTCHA Relay</string>
</resources>
'''

java_code = r'''package com.ridham.captchrelay;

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
'''

write(os.path.join(WORK, "AndroidManifest.xml"), manifest)
write(os.path.join(RES, "layout", "activity_main.xml"), layout)
write(os.path.join(RES, "values", "strings.xml"), strings)
write(os.path.join(SRC, "com", "ridham", "captchrelay", "MainActivity.java"), java_code)

# SDK setup
def download(url, dest):
    print(f"Downloading {url}", flush=True)
    urllib.request.urlretrieve(url, dest)

if not os.path.exists(os.path.join(SDK, "platforms", "android-34", "android.jar")):
    ensure_dir(SDK)
    # command line tools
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
    # normalize to latest
    extracted = os.path.join(clt_dir, "cmdline-tools")
    latest = os.path.join(clt_dir, "latest")
    if os.path.isdir(extracted) and not os.path.isdir(latest):
        os.rename(extracted, latest)
    elif os.path.isdir(extracted):
        # merge
        for name in os.listdir(extracted):
            shutil.move(os.path.join(extracted, name), os.path.join(latest, name))
        os.rmdir(extracted)
    sdkmanager = os.path.join(latest, "bin", "sdkmanager")
    os.chmod(sdkmanager, 0o755)
    env = dict(os.environ)
    env["ANDROID_SDK_ROOT"] = SDK
    env["ANDROID_HOME"] = SDK
    # licenses
    run([sdkmanager, "--licenses"], env=env, input_text="y\n"*100)
    # install platform + build tools
    for pkg in ["platforms;android-34", "build-tools;34.0.0"]:
        try:
            run([sdkmanager, pkg], env=env)
        except Exception as e:
            print(f"install failed for {pkg}: {e}", flush=True)
            if pkg == "build-tools;34.0.0":
                run([sdkmanager, "build-tools;33.0.2"], env=env)
            else:
                raise

# locate tools
build_tools_candidates = []
bt_root = os.path.join(SDK, "build-tools")
for name in sorted(os.listdir(bt_root), reverse=True):
    build_tools_candidates.append(os.path.join(bt_root, name))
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
jdk11="/usr/lib/jvm/java-11-openjdk-amd64"
env["JAVA_HOME"] = jdk11 if os.path.exists(jdk11) else env.get("JAVA_HOME", "")

# Compile resources
compiled_res = os.path.join(WORK, "compiled_res.zip")
run([AAPT2, "compile", "--dir", RES, "-o", compiled_res], env=env)

# Link
unaligned_apk = os.path.join(WORK, "unaligned.apk")
run([AAPT2, "link",
     "-I", ANDROID_JAR,
     "--manifest", os.path.join(WORK, "AndroidManifest.xml"),
     "-o", unaligned_apk,
     compiled_res,
     "--java", GEN], env=env)

# Compile Java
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
run([os.path.join(env["JAVA_HOME"],"bin","javac") if env.get("JAVA_HOME") else "javac", "-source", "8", "-target", "8", "-d", CLASSES, "-cp", ANDROID_JAR] + java_files, env=env)

# Dex: d8 needs individual .class files, not a directory.
class_files = []
for root, _, files in os.walk(CLASSES):
    for f in files:
        if f.endswith(".class"):
            class_files.append(os.path.join(root, f))
print("class files:", class_files, flush=True)
run([D8, "--min-api", "24", "--output", DEX] + class_files, env=env)

# Add classes.dex
dex_path = os.path.join(DEX, "classes.dex")
assert os.path.exists(dex_path), "classes.dex not found"
# use zip to add
run(["zip", "-j", unaligned_apk, dex_path], env=env)

# Align
aligned_apk = os.path.join(WORK, "aligned.apk")
run([ZIPALIGN, "-p", "4", unaligned_apk, aligned_apk], env=env)

# Keystore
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

# Sign
run([APKSIGNER, "sign",
     "--ks", ks,
     "--ks-pass", "pass:android",
     "--key-pass", "pass:android",
     "--out", OUT_APK,
     aligned_apk], env=env)

# Verify
run([APKSIGNER, "verify", "-v", OUT_APK], env=env)
# aapt dump badging if available
aapt = os.path.join(BUILD_TOOLS, "aapt")
if os.path.exists(aapt):
    run([aapt, "dump", "badging", OUT_APK], env=env)

# Emit artifact
size = os.path.getsize(OUT_APK)
sha = hashlib.sha256(open(OUT_APK, "rb").read()).hexdigest()
print(f"BUILD_OK size={size} sha256={sha}", flush=True)

data = open(OUT_APK, "rb").read()
gz = gzip.compress(data)
b64 = base64.b64encode(gz).decode("ascii")
print("@@FILE_BEGIN captcha-relay.apk gzip", flush=True)
for i in range(0, len(b64), 8192):
    print("@@FILE_CHUNK " + b64[i:i+8192], flush=True)
print("@@FILE_END", flush=True)
