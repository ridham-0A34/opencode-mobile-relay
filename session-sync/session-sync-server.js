'use strict';
const http = require('http');
const fs = require('fs');
const path = require('path');
const os = require('os');
const crypto = require('crypto');
const { execFileSync, spawn } = require('child_process');

const HOME = os.homedir();
const SECRET_DIR = path.join(HOME, '.config', 'opencode', 'secrets');
const TOKEN_FILE = path.join(SECRET_DIR, 'session-sync.token');
const STATE_DIR = path.join(HOME, '.local', 'share', 'opencode-session-sync');
const PID_FILE = path.join(STATE_DIR, 'server.pid');
const SESSION_FILE = path.join(HOME, '.local', 'share', 'opencode-kaggle-browser', 'session.json');
const KAGGLE_BROWSER = path.join(HOME, '.local', 'bin', 'kaggle-browser');

const PORT = Number(process.env.SESSION_SYNC_PORT || 8787);
const HOST = process.env.SESSION_SYNC_HOST || '127.0.0.1';

function ensureDirs() {
  fs.mkdirSync(SECRET_DIR, { recursive: true, mode: 0o700 });
  fs.mkdirSync(STATE_DIR, { recursive: true, mode: 0o700 });
}

function getToken() {
  ensureDirs();
  try {
    const t = fs.readFileSync(TOKEN_FILE, 'utf8').trim();
    if (t) return t;
  } catch {}
  const t = crypto.randomBytes(32).toString('base64url');
  fs.writeFileSync(TOKEN_FILE, t + '\n', { mode: 0o600 });
  try { fs.chmodSync(TOKEN_FILE, 0o600); } catch {}
  return t;
}

const TOKEN = getToken();

function redact(s) {
  return String(s || '').split(TOKEN).join('[REDACTED]');
}

function log(...args) {
  const line = args.map((x) => redact(x)).join(' ');
  process.stdout.write(`[session-sync] ${line}\n`);
}

function normDomain(d) {
  return String(d || '').trim().replace(/^\./, '').toLowerCase();
}

function matchesDomain(cookie, domain) {
  const cd = String((cookie && cookie.domain) || '').replace(/^\./, '').toLowerCase();
  const dd = normDomain(domain);
  if (!dd) return true;
  if (!cd) return true;
  return cd === dd || cd.endsWith('.' + dd) || dd.endsWith('.' + cd);
}

const pushed = new Map();
const remoteCache = new Map();

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on('data', (c) => {
      size += c.length;
      if (size > 10 * 1024 * 1024) { reject(new Error('body too large')); return; }
      chunks.push(c);
    });
    req.on('end', () => resolve(Buffer.concat(chunks)));
    req.on('error', reject);
  });
}

function json(res, status, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Headers': 'Authorization, Content-Type, X-Session-Sync-Token',
    'Access-Control-Allow-Methods': 'GET,POST,OPTIONS',
  });
  res.end(body);
}

function unauthorized(res) {
  json(res, 401, { error: 'unauthorized' });
}

function requireAuth(req) {
  const auth = String(req.headers.authorization || '');
  const m = auth.match(/^Bearer\s+(.+)$/i);
  const headerToken = m ? m[1].trim() : String(req.headers['x-session-sync-token'] || '').trim();
  if (!headerToken) return false;
  const a = Buffer.from(headerToken);
  const b = Buffer.from(TOKEN);
  if (a.length !== b.length) return false;
  return crypto.timingSafeEqual(a, b);
}

function loadSession() {
  try { return JSON.parse(fs.readFileSync(SESSION_FILE, 'utf8')); } catch { return null; }
}

async function syncSession() {
  const existing = loadSession();
  if (!existing || !existing.ref) return existing;
  try {
    execFileSync(KAGGLE_BROWSER, ['sync'], { timeout: 25000, stdio: 'ignore' });
  } catch {}
  try { return JSON.parse(fs.readFileSync(SESSION_FILE, 'utf8')); } catch { return existing; }
}

async function controlFetch(method, apiPath, body, timeoutMs = 60000) {
  let session = loadSession();
  if (!session || !session.controlUrl || !session.controlToken) {
    session = await syncSession();
  }
  if (!session || !session.controlUrl || !session.controlToken) {
    throw new Error('No active Kaggle browser session. Run: kaggle-browser start');
  }
  async function attempt(s) {
    const res = await fetch(s.controlUrl + apiPath, {
      method,
      headers: {
        Authorization: `Bearer ${s.controlToken}`,
        'Content-Type': 'application/json',
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs),
    });
    const text = await res.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { raw: text }; }
    if (!res.ok) {
      const msg = data.error || data.message || `HTTP ${res.status}`;
      throw new Error(`Browser control error: ${msg}`);
    }
    return data;
  }
  try {
    return await attempt(session);
  } catch (e) {
    const msg = String(e && e.message || e);
    if (/unreachable|fetch failed|ECONNREFUSED|ETIMEDOUT|aborted/i.test(msg)) {
      const s2 = await syncSession();
      if (s2 && s2.controlUrl) {
        try { return await attempt(s2); } catch {}
      }
    }
    throw e;
  }
}

async function probeRemoteControl() {
  const session = loadSession();
  if (!session || !session.controlUrl || !session.controlToken) return false;
  try {
    const res = await fetch(session.controlUrl + '/health', {
      method: 'GET',
      headers: { Authorization: `Bearer ${session.controlToken}` },
      signal: AbortSignal.timeout(3000),
    });
    return res.ok;
  } catch {
    return false;
  }
}

async function remoteCurrentDomain() {
  try {
    const h = await controlFetch('GET', '/health', undefined, 3000);
    if (h && h.url) return normDomain(new URL(h.url).hostname);
  } catch {}
  return '';
}

async function navigateRemote(domain) {
  if (!domain) return false;
  const dd = normDomain(domain);
  if (dd && dd === await remoteCurrentDomain()) return true;
  for (const scheme of ['https', 'http']) {
    try {
      const r = await controlFetch('POST', '/navigate', { url: `${scheme}://${domain}/` }, 25000);
      if (r && !r.error) return true;
    } catch {}
  }
  return false;
}

async function remoteReadStorage(domain) {
  await navigateRemote(domain);
  const r = await controlFetch('POST', '/evaluate', {
    script: '() => { const o = {}; for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); o[k] = localStorage.getItem(k); } return JSON.stringify(o); }',
  }, 30000);
  try { return JSON.parse(r.result || '{}'); } catch { return {}; }
}

async function remoteWriteStorage(domain, obj) {
  if (!obj || !Object.keys(obj).length) return;
  await navigateRemote(domain);
  await controlFetch('POST', '/evaluate', {
    script: '(arg) => { for (const [k, v] of Object.entries(arg || {})) localStorage.setItem(k, v == null ? "" : String(v)); }',
    arg: obj,
  }, 30000);
}

async function applyPushedToRemote(domain) {
  const entry = pushed.get(domain);
  if (!entry) throw new Error(`No pushed session state for domain: ${domain}`);
  const cookies = Array.isArray(entry.cookies) ? entry.cookies : [];
  const cookieRes = await controlFetch('POST', '/cookies', { domain, cookies, clear: true }, 60000);
  let storageKeys = 0;
  if (entry.localStorage && typeof entry.localStorage === 'object') {
    storageKeys = Object.keys(entry.localStorage).length;
    if (storageKeys) await remoteWriteStorage(domain, entry.localStorage);
  }
  return { ok: true, domain, appliedCookies: cookieRes.applied || cookies.length, storageKeys };
}

async function handle(req, res) {
  if (req.method === 'OPTIONS') {
    res.writeHead(204, {
      'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Headers': 'Authorization, Content-Type, X-Session-Sync-Token',
      'Access-Control-Allow-Methods': 'GET,POST,OPTIONS',
    });
    res.end();
    return;
  }

  let url;
  try { url = new URL(req.url, `http://${HOST}:${PORT}`); } catch {
    json(res, 400, { error: 'bad url' });
    return;
  }

  if (url.pathname === '/health' && req.method === 'GET') {
    const session = loadSession();
    json(res, 200, {
      ok: true,
      service: 'session-sync',
      host: HOST,
      port: PORT,
      remoteSession: !!session,
      remoteControlReachable: await probeRemoteControl(),
      time: Date.now(),
    });
    return;
  }

  if (!requireAuth(req)) { unauthorized(res); return; }

  if (url.pathname === '/phone/push' && req.method === 'POST') {
    let body = {};
    try {
      const raw = await readBody(req);
      body = raw.length ? JSON.parse(raw.toString('utf8')) : {};
    } catch { json(res, 400, { error: 'invalid json' }); return; }
    const domain = normDomain(body.domain);
    if (!domain) { json(res, 400, { error: 'domain is required' }); return; }
    const cookies = Array.isArray(body.cookies) ? body.cookies : [];
    const localStorage = (body.localStorage && typeof body.localStorage === 'object') ? body.localStorage : {};
    pushed.set(domain, { cookies, localStorage, updatedAt: Date.now() });
    json(res, 200, {
      ok: true,
      domain,
      cookieCount: cookies.length,
      storageKeys: Object.keys(localStorage).length,
    });
    return;
  }

  if (url.pathname === '/phone/state' && req.method === 'GET') {
    const domain = normDomain(url.searchParams.get('domain'));
    if (!domain) { json(res, 400, { error: 'domain is required' }); return; }
    const entry = pushed.get(domain);
    if (!entry) { json(res, 404, { error: 'no pushed state', domain }); return; }
    json(res, 200, {
      ok: true,
      domain,
      cookieCount: entry.cookies.length,
      storageKeys: Object.keys(entry.localStorage || {}).length,
      updatedAt: entry.updatedAt,
    });
    return;
  }

  if (url.pathname === '/remote/cookies' && req.method === 'GET') {
    const domain = normDomain(url.searchParams.get('domain'));
    if (!domain) { json(res, 400, { error: 'domain is required' }); return; }
    try {
      const r = await controlFetch('GET', `/cookies?domain=${encodeURIComponent(domain)}`, undefined, 60000);
      const cookies = Array.isArray(r.cookies) ? r.cookies : [];
      remoteCache.set(domain, { cookies, fetchedAt: Date.now() });
      json(res, 200, { ok: true, domain, cookies, count: cookies.length });
    } catch (e) {
      json(res, 502, { error: String(e && e.message || e) });
    }
    return;
  }

  if (url.pathname === '/remote/storage' && req.method === 'GET') {
    const domain = normDomain(url.searchParams.get('domain'));
    if (!domain) { json(res, 400, { error: 'domain is required' }); return; }
    try {
      const obj = await remoteReadStorage(domain);
      const entry = remoteCache.get(domain) || {};
      entry.localStorage = obj;
      entry.fetchedAt = Date.now();
      remoteCache.set(domain, entry);
      json(res, 200, { ok: true, domain, localStorage: obj, keys: Object.keys(obj).length });
    } catch (e) {
      json(res, 502, { error: String(e && e.message || e) });
    }
    return;
  }

  if (url.pathname === '/remote/apply' && req.method === 'POST') {
    let body = {};
    try {
      const raw = await readBody(req);
      body = raw.length ? JSON.parse(raw.toString('utf8')) : {};
    } catch { json(res, 400, { error: 'invalid json' }); return; }
    const domain = normDomain(body.domain);
    if (!domain) { json(res, 400, { error: 'domain is required' }); return; }
    try {
      const r = await applyPushedToRemote(domain);
      json(res, 200, r);
    } catch (e) {
      json(res, 502, { error: String(e && e.message || e) });
    }
    return;
  }

  if (url.pathname === '/sync' && req.method === 'POST') {
    let body = {};
    try {
      const raw = await readBody(req);
      body = raw.length ? JSON.parse(raw.toString('utf8')) : {};
    } catch { json(res, 400, { error: 'invalid json' }); return; }
    const domain = normDomain(body.domain);
    const direction = String(body.direction || 'phone-to-remote');
    if (!domain) { json(res, 400, { error: 'domain is required' }); return; }
    try {
      if (direction === 'phone-to-remote') {
        const r = await applyPushedToRemote(domain);
        json(res, 200, { ok: true, direction, ...r });
      } else if (direction === 'remote-to-phone') {
        const cookiesRes = await controlFetch('GET', `/cookies?domain=${encodeURIComponent(domain)}`, undefined, 60000);
        const storage = await remoteReadStorage(domain);
        json(res, 200, { ok: true, direction, domain, cookies: cookiesRes.cookies || [], count: (cookiesRes.cookies || []).length, localStorage: storage, storageKeys: Object.keys(storage).length });
      } else {
        json(res, 400, { error: 'unknown direction' });
      }
    } catch (e) {
      json(res, 502, { error: String(e && e.message || e) });
    }
    return;
  }

  json(res, 404, { error: 'not found' });
}

function main() {
  ensureDirs();
  const server = http.createServer((req, res) => {
    handle(req, res).catch((e) => {
      try { json(res, 500, { error: String(e && e.message || e) }); } catch {}
    });
  });
  server.listen(PORT, HOST, () => {
    log(`listening on http://${HOST}:${PORT}`);
    log(`token file: ${TOKEN_FILE}`);
    try { fs.writeFileSync(PID_FILE, String(process.pid) + '\n', { mode: 0o600 }); } catch {}
  });
  process.on('SIGTERM', () => { try { fs.unlinkSync(PID_FILE); } catch {} process.exit(0); });
  process.on('SIGINT', () => { try { fs.unlinkSync(PID_FILE); } catch {} process.exit(0); });
}

if (require.main === module) main();

module.exports = { getToken, TOKEN_FILE, PORT, HOST };
