"""Kaggle live browser kernel.

Runs a headed Chromium on Xvfb with:
  - a bearer-token protected HTTP control API (Playwright) for the agent
  - x11vnc + noVNC for human live view / take-control
  - two cloudflared quick tunnels (live view + control API)

Prints machine-readable markers to stdout:
  LIVE_VIEW_URL=...
  VNC_PASSWORD=...
  CONTROL_URL=...
  CONTROL_TOKEN=...
  READY=1
"""

import asyncio
import base64
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time

os.environ["DISPLAY"] = ":99"
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "/root/.cache/ms-playwright")

DISPLAY = ":99"
SCREEN = "1440x900x24"
VNC_PORT = 5900
NOVNC_PORT = 6080
API_PORT = 8765
API_HOST = "127.0.0.1"
WORK = "/kaggle/working"
PROFILE_DIR = os.path.join(WORK, "chrome-profile")
LOG_DIR = "/tmp/kaggle-browser-logs"
os.makedirs(LOG_DIR, exist_ok=True)
os.makedirs(WORK, exist_ok=True)

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
TUNNEL_RE = re.compile(r"https://[a-z0-9-]+\.(?:serveousercontent\.com|serveo\.net)")


def log(*args):
    print(*args, flush=True)


def run(cmd, timeout=None):
    if isinstance(cmd, list):
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)


def ensure_system_tools():
    # Keep this minimal: only x11vnc + the four shared libs Playwright's headed
    # Chromium needs. Installing the distro novnc/websockify packages drags in a
    # lot of dependencies and costs ~45s per fresh kernel; noVNC is a 0.4s
    # tarball download and websockify is a tiny pip package.
    packages = [
        "x11vnc",
        "libxcomposite1",
        "libatk1.0-0t64",
        "libatk-bridge2.0-0t64",
        "libatspi2.0-0t64",
    ]
    log("[setup] installing apt packages (x11vnc + chromium libs)")
    r = run(
        "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends "
        + " ".join(packages),
        timeout=240,
    )
    if r.returncode != 0:
        log("[setup] apt lists stale; updating then retrying")
        r = run(
            "DEBIAN_FRONTEND=noninteractive apt-get update -qq && "
            "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends "
            + " ".join(packages),
            timeout=300,
        )
        if r.returncode != 0:
            log("[setup] apt install warning:", (r.stderr or r.stdout or "")[-1200:])

    if not os.path.exists("/usr/share/novnc/vnc.html"):
        log("[setup] downloading noVNC")
        r = run(
            "rm -rf /tmp/noVNC-1.6.0 /usr/share/novnc && "
            "curl -sfL https://github.com/novnc/noVNC/archive/refs/tags/v1.6.0.tar.gz "
            "| tar xz -C /tmp && ln -s /tmp/noVNC-1.6.0 /usr/share/novnc",
            timeout=120,
        )
        if r.returncode != 0:
            raise RuntimeError("failed to install noVNC: " + (r.stderr or "")[-400:])


def ensure_playwright():
    try:
        import playwright  # noqa: F401
        have_pw = True
    except Exception:
        have_pw = False
    need_ws = not bool(shutil.which("websockify"))
    if not have_pw or need_ws:
        log("[setup] installing playwright + websockify")
        pkgs = []
        if not have_pw:
            pkgs.append("playwright")
        if need_ws:
            pkgs.append("websockify")
        r = run("pip install -q " + " ".join(pkgs), timeout=300)
        if r.returncode != 0:
            raise RuntimeError("pip install failed: " + (r.stderr or r.stdout or "")[-500:])
    log("[setup] ensuring chromium is installed")
    r = run("python3 -m playwright install chromium", timeout=600)
    if r.returncode != 0:
        log("[setup] chromium install warning:", (r.stderr or r.stdout or "")[-1000:])


class Tunnel:
    """Public HTTPS tunnel via Serveo (SSH remote forward) with restart support."""

    def __init__(self, name, local_port):
        self.name = name
        self.local_port = local_port
        self.url = None
        self.proc = None
        self.logf = None
        self.last_lines = []
        self.lock = threading.Lock()
        self._ready = threading.Event()
        self._reader = None

    def alive(self):
        return self.proc is not None and self.proc.poll() is None and bool(self.url)

    def stop(self):
        self.url = None
        self._ready.clear()
        old = self.proc
        self.proc = None
        if old is not None:
            try:
                if old.poll() is None:
                    old.terminate()
                    try:
                        old.wait(timeout=3)
                    except Exception:
                        old.kill()
            except Exception:
                pass
        try:
            if self.logf:
                self.logf.close()
        except Exception:
            pass
        self.logf = None

    def start(self, timeout=60):
        self.stop()
        logf = open(os.path.join(LOG_DIR, f"tunnel-{self.name}.log"), "a")
        self.logf = logf
        logf.write(f"\n--- start {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        logf.flush()
        cmd = [
            "ssh",
            "-T",
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "-o", "LogLevel=ERROR",
            "-o", "ConnectTimeout=15",
            "-o", "TCPKeepAlive=yes",
            "-o", "ServerAliveInterval=10",
            "-o", "ServerAliveCountMax=2",
            "-o", "ExitOnForwardFailure=yes",
            "-R", f"80:127.0.0.1:{self.local_port}",
            "serveo.net",
        ]
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        self.proc = proc
        self.url = None
        self._ready.clear()

        def reader():
            try:
                for line in proc.stdout:
                    clean = ANSI_RE.sub("", line).strip()
                    if clean:
                        with self.lock:
                            self.last_lines.append(clean)
                            self.last_lines = self.last_lines[-60:]
                        try:
                            logf.write(clean + "\n")
                            logf.flush()
                        except Exception:
                            pass
                        m = TUNNEL_RE.search(clean)
                        if m and self.proc is proc and not self._ready.is_set():
                            # Ignore the bare serveo.net marketing URL if present.
                            if m.group(0).rstrip("/") != "https://serveo.net":
                                self.url = m.group(0)
                                self._ready.set()
            except Exception:
                pass

        self._reader = threading.Thread(target=reader, daemon=True)
        self._reader.start()
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._ready.wait(0.5):
                return self.url
            if proc.poll() is not None:
                time.sleep(0.3)
                break
        with self.lock:
            tail = "\n".join(self.last_lines[-15:])
        self.stop()
        raise RuntimeError(f"serveo tunnel {self.name} did not produce URL\n{tail}")


def emit_session_markers(live_tunnel, api_tunnel, vnc_password, control_token):
    live_url = live_tunnel.url.rstrip("/") + "/vnc.html?autoconnect=true&resize=scale"
    log(f"LIVE_VIEW_URL={live_url}")
    log(f"VNC_PASSWORD={vnc_password}")
    log(f"CONTROL_URL={api_tunnel.url.rstrip('/')}")
    log(f"CONTROL_TOKEN={control_token}")
    log("READY=1")
    log(f"SESSION_UPDATE={int(time.time())}")


def tunnel_http_code(url, timeout=12):
    try:
        r = run(["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", "-m", str(timeout), url], timeout=timeout + 5)
        return (r.stdout or "").strip()[-3:]
    except Exception:
        return "000"


async def supervise_tunnels(live_tunnel, api_tunnel, vnc_password, control_token):
    """Keep both Serveo tunnels alive; emit fresh markers when URLs change.

    Serveo sessions can be dropped after a while. When either SSH process exits,
    or the public endpoint stops responding, restart just that tunnel and emit
    updated connection markers so the host can refresh its saved session.
    """
    last_probe = 0.0
    while True:
        await asyncio.sleep(8)
        changed = False
        needs_restart = []
        for name, tunnel in (("live", live_tunnel), ("api", api_tunnel)):
            if not tunnel.alive():
                needs_restart.append((name, tunnel, "process exited"))
        # Periodic end-to-end probe from inside the kernel (both tunnels down
        # at once are usually a Serveo-side session drop).
        now = time.time()
        if not needs_restart and now - last_probe > 45:
            last_probe = now
            checks = await asyncio.gather(
                asyncio.to_thread(tunnel_http_code, live_tunnel.url + "/vnc.html"),
                asyncio.to_thread(tunnel_http_code, api_tunnel.url + "/health"),
            )
            live_code, api_code = checks
            if live_code not in ("200", "301", "302"):
                needs_restart.append(("live", live_tunnel, f"probe HTTP {live_code}"))
            if api_code not in ("200", "401"):
                needs_restart.append(("api", api_tunnel, f"probe HTTP {api_code}"))

        if not needs_restart:
            continue

        for name, tunnel, reason in needs_restart:
            log(f"[tunnel] {name} unhealthy ({reason}); reconnecting")
            tunnel.stop()
            for attempt in range(1, 4):
                try:
                    url = await asyncio.to_thread(tunnel.start, 45)
                    log(f"[tunnel] {name} reconnected: {url}")
                    changed = True
                    break
                except Exception as e:
                    log(f"[tunnel] {name} reconnect attempt {attempt} failed: {str(e)[:200]}")
                    await asyncio.sleep(min(5 * attempt, 15))
        if changed:
            emit_session_markers(live_tunnel, api_tunnel, vnc_password, control_token)


def start_process(cmd, name, env=None):
    logf = open(os.path.join(LOG_DIR, f"{name}.log"), "w")
    proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, env=env)
    return proc


def wait_for_port(port, timeout=15):
    import socket

    deadline = time.time() + timeout
    while time.time() < deadline:
        s = socket.socket()
        s.settimeout(0.5)
        try:
            s.connect(("127.0.0.1", port))
            s.close()
            return True
        except Exception:
            s.close()
            time.sleep(0.2)
    return False


def start_vnc(password):
    xvfb = start_process(
        ["Xvfb", DISPLAY, "-screen", "0", SCREEN, "-ac", "-nolisten", "tcp"],
        "xvfb",
    )
    # Wait for X socket.
    for _ in range(100):
        if os.path.exists("/tmp/.X11-unix/X99"):
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("Xvfb failed to start")

    x11vnc = start_process(
        [
            "x11vnc",
            "-display",
            DISPLAY,
            "-forever",
            "-shared",
            "-passwd",
            password,
            "-rfbport",
            str(VNC_PORT),
            "-localhost",
            "-quiet",
        ],
        "x11vnc",
    )
    if not wait_for_port(VNC_PORT, 20):
        tail = ""
        try:
            tail = open(os.path.join(LOG_DIR, "x11vnc.log")).read()[-800:]
        except Exception:
            pass
        raise RuntimeError("x11vnc failed to start:\n" + tail)

    websockify = start_process(
        ["websockify", "--web", "/usr/share/novnc", str(NOVNC_PORT), f"127.0.0.1:{VNC_PORT}"],
        "websockify",
    )
    if not wait_for_port(NOVNC_PORT, 20):
        tail = ""
        try:
            tail = open(os.path.join(LOG_DIR, "websockify.log")).read()[-800:]
        except Exception:
            pass
        raise RuntimeError("websockify/noVNC failed to start:\n" + tail)
    return [xvfb, x11vnc, websockify]


async def launch_browser():
    from playwright.async_api import async_playwright

    pw = await async_playwright().start()
    args = [
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--start-maximized",
        "--window-size=1440,900",
        "--window-position=0,0",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-blink-features=AutomationControlled",
    ]
    try:
        context = await pw.chromium.launch_persistent_context(
            PROFILE_DIR,
            headless=False,
            args=args,
            viewport=None,
            locale="en-US",
            accept_downloads=True,
        )
    except Exception as e:
        log("[setup] first chromium launch failed; installing system deps and retrying:", str(e)[:400])
        r = await asyncio.to_thread(run, "python3 -m playwright install-deps chromium", 600)
        if r.returncode != 0:
            log("[setup] install-deps warning:", (r.stderr or r.stdout or "")[-800:])
        context = await pw.chromium.launch_persistent_context(
            PROFILE_DIR,
            headless=False,
            args=args,
            viewport=None,
            locale="en-US",
            accept_downloads=True,
        )
    page = context.pages[0] if context.pages else await context.new_page()
    try:
        await page.goto("https://www.google.com", wait_until="domcontentloaded", timeout=30000)
    except Exception as e:
        log("[setup] initial page warning:", str(e)[:200])
    return pw, context, page


def build_app(context, active_page_ref, token):
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse

    app = FastAPI()

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next):
        if request.headers.get("authorization") != f"Bearer {token}":
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)

    def page():
        return active_page_ref["page"]

    def current_info():
        p = page()
        return {"url": p.url, "title": ""}

    async def resolve(request: Request, data):
        p = page()
        if data.get("ref"):
            ref = str(data["ref"]).strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]+", ref):
                raise ValueError("invalid ref")
            return p.locator(f'[data-agent-ref="{ref}"]').first
        if data.get("selector"):
            return p.locator(str(data["selector"])).first
        if data.get("text"):
            return p.get_by_text(str(data["text"]), exact=bool(data.get("exact", False))).first
        raise ValueError("one of ref, selector, or text is required")

    @app.get("/health")
    async def health():
        p = page()
        return {
            "ok": True,
            "url": p.url,
            "title": await p.title(),
            "ready": True,
            "time": int(time.time()),
        }

    @app.post("/navigate")
    async def navigate(request: Request):
        data = await request.json()
        url = str(data.get("url", "")).strip()
        if not url:
            return JSONResponse({"error": "url is required"}, status_code=400)
        if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
            if url.startswith("about:") or url.startswith("data:"):
                pass
            elif re.match(r"^[\w.-]+\.[a-zA-Z]{2,}(/.*)?$", url):
                url = "https://" + url
            else:
                url = "https://www.google.com/search?q=" + __import__("urllib.parse").parse.quote(url)
        p = page()
        try:
            await p.goto(url, wait_until="domcontentloaded", timeout=45000)
            try:
                await p.wait_for_load_state("load", timeout=8000)
            except Exception:
                pass
            return {"url": p.url, "title": await p.title()}
        except Exception as e:
            return JSONResponse({"error": str(e)[:600]}, status_code=500)

    @app.post("/back")
    async def back(request: Request):
        p = page()
        await p.go_back(wait_until="domcontentloaded", timeout=30000)
        return {"url": p.url, "title": await p.title()}

    @app.post("/forward")
    async def forward(request: Request):
        p = page()
        await p.go_forward(wait_until="domcontentloaded", timeout=30000)
        return {"url": p.url, "title": await p.title()}

    @app.post("/reload")
    async def reload_page(request: Request):
        p = page()
        await p.reload(wait_until="domcontentloaded", timeout=30000)
        return {"url": p.url, "title": await p.title()}

    @app.get("/snapshot")
    async def snapshot():
        p = page()
        js = r"""
        () => {
          document.querySelectorAll('[data-agent-ref]').forEach(e => e.removeAttribute('data-agent-ref'));
          const selector = 'a[href],button,input,textarea,select,summary,[role="button"],[role="link"],[role="textbox"],[role="checkbox"],[role="radio"],[role="combobox"],[role="menuitem"],[role="tab"],[contenteditable="true"],[tabindex]:not([tabindex="-1"])';
          const nodes = Array.from(document.querySelectorAll(selector));
          const elements = [];
          let n = 0;
          function visible(el) {
            const r = el.getBoundingClientRect();
            const cs = getComputedStyle(el);
            if (r.width <= 0 || r.height <= 0) return false;
            if (cs.visibility === 'hidden' || cs.display === 'none' || cs.opacity === '0') return false;
            return true;
          }
          function clean(s) { return String(s || '').replace(/\s+/g, ' ').trim(); }
          for (const el of nodes) {
            if (elements.length >= 180) break;
            if (!visible(el)) continue;
            const tag = el.tagName.toLowerCase();
            if (tag === 'input' && el.type === 'hidden') continue;
            const ref = 'e' + (++n);
            el.setAttribute('data-agent-ref', ref);
            const type = tag === 'input' ? (el.getAttribute('type') || 'text').toLowerCase() : '';
            let name = clean(
              el.getAttribute('aria-label') || el.getAttribute('placeholder') ||
              el.getAttribute('title') || el.getAttribute('alt') ||
              (tag === 'input' && ['submit', 'button', 'reset'].includes(type) ? el.value : '') ||
              el.innerText || el.value || el.getAttribute('name') || el.id || ''
            ).slice(0, 140);
            const rect = el.getBoundingClientRect();
            const item = {
              ref, tag, role: el.getAttribute('role') || '',
              name, type,
              in_view: rect.bottom > 0 && rect.top < window.innerHeight,
            };
            if (tag === 'a') item.href = clean(el.getAttribute('href')).slice(0, 240);
            if (tag === 'input' || tag === 'textarea' || tag === 'select') {
              if (type !== 'password') item.value = clean(el.value).slice(0, 160);
              if (type === 'checkbox' || type === 'radio') item.checked = !!el.checked;
              if (tag === 'select') item.options = Array.from(el.options).slice(0, 30).map(o => clean(o.textContent).slice(0, 80));
              if (el.disabled) item.disabled = true;
            }
            if (el.getAttribute('aria-expanded') !== null) item.expanded = el.getAttribute('aria-expanded');
            elements.push(item);
          }
          const text = clean(document.body ? document.body.innerText : '').slice(0, 12000);
          return {
            url: location.href,
            title: document.title,
            viewport: { width: window.innerWidth, height: window.innerHeight },
            scroll: { x: Math.round(window.scrollX), y: Math.round(window.scrollY) },
            elements,
            text,
            truncated_elements: nodes.length > elements.length,
          };
        }
        """
        try:
            data = await p.evaluate(js)
            return data
        except Exception as e:
            return JSONResponse({"error": str(e)[:600]}, status_code=500)

    @app.post("/click")
    async def click(request: Request):
        data = await request.json()
        try:
            loc = await resolve(request, data)
            await loc.click(
                button=str(data.get("button") or "left"),
                click_count=2 if data.get("double") else 1,
                timeout=int(data.get("timeout_ms") or 12000),
            )
            await page().wait_for_timeout(350)
            p = page()
            return {"ok": True, "url": p.url, "title": await p.title()}
        except Exception as e:
            return JSONResponse({"error": str(e)[:600]}, status_code=500)

    @app.post("/fill")
    async def fill(request: Request):
        data = await request.json()
        try:
            loc = await resolve(request, data)
            text = str(data.get("text", ""))
            tag = await loc.evaluate("el => el.tagName.toLowerCase()")
            if tag == "select":
                await loc.select_option(str(text))
            else:
                await loc.fill(text, timeout=int(data.get("timeout_ms") or 12000))
            return {"ok": True, "filled": text, "tag": tag}
        except Exception as e:
            return JSONResponse({"error": str(e)[:600]}, status_code=500)

    @app.post("/type")
    async def type_text(request: Request):
        data = await request.json()
        try:
            await page().keyboard.type(str(data.get("text", "")), delay=int(data.get("delay_ms") or 10))
            return {"ok": True}
        except Exception as e:
            return JSONResponse({"error": str(e)[:600]}, status_code=500)

    @app.post("/press")
    async def press_key(request: Request):
        data = await request.json()
        try:
            key = str(data.get("key") or "")
            if not key:
                return JSONResponse({"error": "key is required"}, status_code=400)
            if data.get("modifiers"):
                mods = [str(m) for m in data["modifiers"]]
                for m in mods:
                    await page().keyboard.down(m)
                await page().keyboard.press(key)
                for m in reversed(mods):
                    await page().keyboard.up(m)
            else:
                await page().keyboard.press(key)
            await page().wait_for_timeout(150)
            return {"ok": True}
        except Exception as e:
            return JSONResponse({"error": str(e)[:600]}, status_code=500)

    @app.post("/scroll")
    async def scroll(request: Request):
        data = await request.json()
        try:
            dx = int(data.get("dx") or 0)
            dy = int(data.get("dy") or 600)
            await page().mouse.wheel(dx, dy)
            await page().wait_for_timeout(200)
            return {"ok": True}
        except Exception as e:
            return JSONResponse({"error": str(e)[:600]}, status_code=500)

    @app.post("/select")
    async def select_option(request: Request):
        data = await request.json()
        try:
            loc = await resolve(request, data)
            values = data.get("values")
            if values is None:
                values = [str(data.get("value", ""))]
            if not isinstance(values, list):
                values = [values]
            await loc.select_option([str(v) for v in values], timeout=12000)
            return {"ok": True, "selected": values}
        except Exception as e:
            return JSONResponse({"error": str(e)[:600]}, status_code=500)

    @app.post("/wait")
    async def wait_page(request: Request):
        data = await request.json()
        ms = max(0, min(int(data.get("ms") or 1000), 10000))
        await page().wait_for_timeout(ms)
        p = page()
        return {"ok": True, "url": p.url, "title": await p.title()}

    @app.post("/screenshot")
    async def screenshot(request: Request):
        data = {}
        try:
            data = await request.json()
        except Exception:
            pass
        try:
            png = await page().screenshot(type="png", full_page=bool(data.get("full_page")))
            return {
                "mime": "image/png",
                "width": 1440,
                "height": 900,
                "base64": base64.b64encode(png).decode("ascii"),
            }
        except Exception as e:
            return JSONResponse({"error": str(e)[:600]}, status_code=500)

    @app.post("/evaluate")
    async def evaluate(request: Request):
        data = await request.json()
        try:
            script = str(data.get("script") or data.get("expression") or "")
            arg = data.get("arg", None)
            if arg is None and "arg" not in data:
                result = await page().evaluate(script)
            else:
                result = await page().evaluate(script, arg)
            return {"ok": True, "result": result}
        except Exception as e:
            return JSONResponse({"error": str(e)[:600]}, status_code=500)

    @app.post("/set_input_files")
    async def set_input_files(request: Request):
        data = await request.json()
        try:
            loc = await resolve(request, data)
            files = data.get("files") or []
            payloads = []
            import base64 as _b64
            for f in files:
                name = str(f.get("name") or "upload.bin")
                mime = str(f.get("mimeType") or f.get("type") or "application/octet-stream")
                b64 = str(f.get("base64") or f.get("data") or "")
                if "," in b64 and b64.strip().lower().startswith("data:"):
                    b64 = b64.split(",", 1)[1]
                raw = _b64.b64decode(b64)
                payloads.append({"name": name, "mimeType": mime, "buffer": raw})
            await loc.set_input_files(payloads)
            await page().wait_for_timeout(500)
            return {"ok": True, "count": len(payloads)}
        except Exception as e:
            return JSONResponse({"error": str(e)[:600]}, status_code=500)

    @app.get("/cookies")
    @app.post("/cookies")
    async def cookies(request: Request):
        data = {}
        try:
            if request.method == "POST":
                data = await request.json()
        except Exception:
            data = {}
        domain = str(data.get("domain") or request.query_params.get("domain") or "").strip().lstrip(".")
        all_cookies = await context.cookies()
        if request.method == "GET" or bool(data.get("get")):
            if domain:
                out = []
                for c in all_cookies:
                    cd = str(c.get("domain", "")).lstrip(".").lower()
                    dd = domain.lower()
                    if cd == dd or cd.endswith("." + dd) or dd.endswith("." + cd):
                        out.append(c)
                all_cookies = out
            return {"cookies": all_cookies, "count": len(all_cookies)}

        cookies = data.get("cookies")
        if not isinstance(cookies, list):
            cookies = []
        clear = bool(data.get("clear", False))
        if clear and domain:
            try:
                await context.clear_cookies(domain=domain)
            except Exception:
                pass
        deletes = data.get("deletes", data.get("delete"))
        if not isinstance(deletes, list):
            deletes = [] if deletes is None else [deletes]
        # version-safe deletion
        before_cookies = await context.cookies()
        delete_keys = set()
        for d in deletes:
            if not isinstance(d, dict):
                continue
            dn = str(d.get("name", "")).strip()
            if not dn:
                continue
            dd = str(d.get("domain") or domain or "").strip().lstrip(".").lower()
            dp = str(d.get("path") or "/").strip() or "/"
            delete_keys.add((dn, dd, dp))
        targeted_ok = True
        if delete_keys:
            try:
                for d in deletes:
                    if not isinstance(d, dict):
                        continue
                    dn = str(d.get("name", "")).strip()
                    if not dn:
                        continue
                    dd = str(d.get("domain") or domain or "").strip().lstrip(".").lower()
                    dp = str(d.get("path") or "/").strip() or "/"
                    await context.clear_cookies(name=dn, domain=dd, path=dp)
            except TypeError:
                targeted_ok = False
            except Exception:
                targeted_ok = False
        if delete_keys and not targeted_ok:
            remaining = []
            for c in before_cookies:
                cn = str(c.get("name", ""))
                cd = str(c.get("domain", "")).lstrip(".").lower()
                cp = str(c.get("path") or "/")
                if (cn, cd, cp) in delete_keys:
                    continue
                remaining.append(c)
            try:
                await context.clear_cookies()
            except Exception:
                pass
            if remaining:
                try:
                    await context.add_cookies(remaining)
                except Exception:
                    pass
        after_cookies = await context.cookies()
        deleted_count = 0
        for (dn, dd, dp) in delete_keys:
            present_before = any(
                str(c.get("name", "")) == dn
                and str(c.get("domain", "")).lstrip(".").lower() == dd
                and str(c.get("path") or "/") == dp
                for c in before_cookies
            )
            present_after = any(
                str(c.get("name", "")) == dn
                and str(c.get("domain", "")).lstrip(".").lower() == dd
                and str(c.get("path") or "/") == dp
                for c in after_cookies
            )
            if present_before and not present_after:
                deleted_count += 1
        normalized = []
        for item in cookies:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", "")).strip()
            if not name:
                continue
            value = "" if item.get("value") is None else str(item.get("value"))
            entry = {"name": name, "value": value}
            cdomain = str(item.get("domain") or domain or "").strip()
            if cdomain:
                entry["domain"] = cdomain
            cpath = str(item.get("path") or "/").strip() or "/"
            entry["path"] = cpath
            if "httpOnly" in item:
                entry["httpOnly"] = bool(item.get("httpOnly"))
            if "secure" in item:
                entry["secure"] = bool(item.get("secure"))
            if item.get("sameSite") is not None:
                entry["sameSite"] = str(item.get("sameSite"))
            expires = item.get("expires", item.get("expirationDate"))
            if isinstance(expires, (int, float)) and expires and expires > 0:
                entry["expires"] = float(expires)
            max_age = item.get("maxAge", item.get("max_age"))
            if max_age is not None:
                try:
                    entry["expires"] = time.time() + float(max_age)
                except Exception:
                    pass
            normalized.append(entry)
        if normalized:
            await context.add_cookies(normalized)
        return {"ok": True, "applied": len(normalized), "deleted": deleted_count, "cleared": clear and bool(domain)}

    async def _apply_storage(origin, setobj, delete_list, clear):
        if not isinstance(origin, str) or not __import__("re").match(r"^https?://", origin.strip()):
            raise ValueError("invalid origin")
        origin = origin.strip()
        saved_active = None
        try:
            saved_active = active_page_ref.get("page")
        except Exception:
            saved_active = None
        tmp = await context.new_page()
        try:
            try:
                await tmp.goto(origin, wait_until="domcontentloaded", timeout=30000)
            except Exception as e:
                raise RuntimeError(f"navigation to origin failed: {e}")
            if not (str(tmp.url or "").startswith(origin.rstrip("/")) or str(tmp.url or "").startswith(origin)):
                raise RuntimeError(f"origin mismatch after navigation: got {tmp.url}")
            if clear:
                try:
                    await tmp.evaluate("() => { try { localStorage.clear(); } catch (e) {} }")
                except Exception:
                    pass
            for k in (delete_list or []):
                try:
                    await tmp.evaluate("(key) => { try { localStorage.removeItem(key); } catch (e) {} }", str(k))
                except Exception:
                    pass
            for k, v in (setobj or {}).items():
                try:
                    await tmp.evaluate("(a) => { try { localStorage.setItem(a[0], a[1]); } catch (e) {} }", [str(k), "" if v is None else str(v)])
                except Exception:
                    pass
        finally:
            try:
                await tmp.close()
            except Exception:
                pass
            try:
                if saved_active is not None:
                    active_page_ref["page"] = saved_active
            except Exception:
                pass
        return {"ok": True, "origin": origin, "set": len(setobj or {}), "deleted": len(delete_list or [])}

    @app.get("/storage_state")
    @app.post("/storage_state")
    async def storage_state(request: Request):
        data = {}
        if request.method == "POST":
            try:
                data = await request.json()
            except Exception:
                data = {}
        if request.method == "POST" and isinstance(data, dict):
            cookies = data.get("cookies")
            if isinstance(cookies, list) and cookies:
                try:
                    await context.add_cookies(cookies)
                except Exception:
                    pass
            origins = data.get("origins")
            if isinstance(origins, list):
                for o in origins:
                    if not isinstance(o, dict):
                        continue
                    origin = str(o.get("origin", "")).strip()
                    if not origin:
                        continue
                    items = o.get("localStorage")
                    setobj = {}
                    if isinstance(items, list):
                        for it in items:
                            if isinstance(it, dict) and it.get("name") is not None:
                                setobj[str(it["name"])] = "" if it.get("value") is None else str(it["value"])
                    if setobj:
                        try:
                            await _apply_storage(origin, setobj, [], False)
                        except Exception:
                            pass
        ss = await context.storage_state()
        return ss

    @app.post("/storage")
    async def storage(request: Request):
        try:
            data = await request.json()
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        origin = str(data.get("origin", "")).strip()
        if not __import__("re").match(r"^https?://", origin):
            return JSONResponse({"error": "invalid origin"}, status_code=400)
        setobj = data.get("set", {})
        if not isinstance(setobj, dict):
            setobj = {}
        delete_list = data.get("delete", data.get("deletes"))
        if not isinstance(delete_list, list):
            delete_list = [] if delete_list is None else [delete_list]
        clear = bool(data.get("clear", False))
        try:
            res = await _apply_storage(origin, setobj, delete_list, clear)
            return res
        except Exception as e:
            return JSONResponse({"error": str(e)[:600]}, status_code=500)

    @app.get("/tabs")
    async def tabs():
        out = []
        for i, p in enumerate(context.pages):
            try:
                title = await p.title()
            except Exception:
                title = ""
            out.append({"index": i, "url": p.url, "title": title, "active": p is page()})
        return {"tabs": out}

    @app.post("/new_tab")
    async def new_tab(request: Request):
        data = await request.json()
        p = await context.new_page()
        active_page_ref["page"] = p
        url = str(data.get("url") or "").strip()
        if url:
            if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
                url = "https://" + url
            await p.goto(url, wait_until="domcontentloaded", timeout=45000)
        return {"ok": True, "index": context.pages.index(p), "url": p.url}

    @app.post("/switch_tab")
    async def switch_tab(request: Request):
        data = await request.json()
        idx = int(data.get("index", -1))
        pages = context.pages
        if idx < 0 or idx >= len(pages):
            return JSONResponse({"error": f"invalid tab index {idx}; have {len(pages)} tabs"}, status_code=400)
        active_page_ref["page"] = pages[idx]
        await pages[idx].bring_to_front()
        return {"ok": True, "index": idx, "url": pages[idx].url, "title": await pages[idx].title()}

    @app.post("/close_tab")
    async def close_tab(request: Request):
        data = await request.json()
        pages = context.pages
        if len(pages) <= 1:
            return JSONResponse({"error": "cannot close the last tab"}, status_code=400)
        idx = int(data.get("index", pages.index(page())))
        if idx < 0 or idx >= len(pages):
            return JSONResponse({"error": "invalid tab index"}, status_code=400)
        target = pages[idx]
        await target.close()
        active_page_ref["page"] = context.pages[-1]
        return {"ok": True, "url": active_page_ref["page"].url}

    return app


async def main():
    vnc_password = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(8))
    control_token = secrets.token_urlsafe(28)

    log("[setup] preparing packages (parallel apt + chromium)")
    await asyncio.gather(
        asyncio.to_thread(ensure_system_tools),
        asyncio.to_thread(ensure_playwright),
    )

    log("[setup] starting Xvfb, x11vnc, noVNC")
    procs = await asyncio.to_thread(start_vnc, vnc_password)

    log("[setup] launching Chromium")
    pw, context, first_page = await launch_browser()
    active_page_ref = {"page": first_page}

    def on_page(p):
        # Keep tracking explicit active page; new popups become active.
        try:
            active_page_ref["page"] = p
        except Exception:
            pass

    context.on("page", on_page)

    log("[setup] starting control API")
    app = build_app(context, active_page_ref, control_token)
    import uvicorn

    config = uvicorn.Config(app, host=API_HOST, port=API_PORT, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    api_task = asyncio.create_task(server.serve())
    await asyncio.to_thread(wait_for_port, API_PORT, 20)

    log("[setup] starting serveo tunnels")
    live_tunnel = Tunnel("live", NOVNC_PORT)
    api_tunnel = Tunnel("api", API_PORT)
    await asyncio.gather(
        asyncio.to_thread(live_tunnel.start, 60),
        asyncio.to_thread(api_tunnel.start, 60),
    )

    emit_session_markers(live_tunnel, api_tunnel, vnc_password, control_token)
    supervisor = asyncio.create_task(supervise_tunnels(live_tunnel, api_tunnel, vnc_password, control_token))

    # Keep the kernel alive and periodically log a heartbeat so the host can
    # tell the session is still healthy.
    while True:
        await asyncio.sleep(300)
        if supervisor.done():
            try:
                supervisor.result()
            except Exception as e:
                log("[tunnel] supervisor crashed:", str(e)[:300])
                supervisor = asyncio.create_task(supervise_tunnels(live_tunnel, api_tunnel, vnc_password, control_token))
        health = {"url": active_page_ref["page"].url, "time": int(time.time())}
        log("[alive]", json.dumps(health))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        import traceback

        traceback.print_exc()
        log("FATAL:", str(exc)[:1000])
        sys.exit(1)
