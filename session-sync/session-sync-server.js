'use strict';
const http = require('http');
const fs = require('fs');
const path = require('path');
const os = require('os');
const crypto = require('crypto');
const { execFileSync } = require('child_process');

const HOME = os.homedir();
const SECRET_DIR = path.join(HOME, '.config', 'opencode', 'secrets');
const TOKEN_FILE = path.join(SECRET_DIR, 'session-sync.token');
const STATE_DIR = path.join(HOME, '.local', 'share', 'opencode-session-sync');
const PID_FILE = path.join(STATE_DIR, 'server.pid');
const STATE_FILE = path.join(STATE_DIR, 'state.json');
const SESSION_FILE = path.join(HOME, '.local', 'share', 'opencode-kaggle-browser', 'session.json');
const KAGGLE_BROWSER = path.join(HOME, '.local', 'bin', 'kaggle-browser');

const PORT = Number(process.env.SESSION_SYNC_PORT || 8787);
const HOST = process.env.SESSION_SYNC_HOST || '127.0.0.1';
const DEFAULT_AUTH_DOMAINS = (process.env.SESSION_SYNC_AUTH_DOMAINS || 'accounts.google.com,google.com,gmail.com')
  .split(',').map((s) => s.trim()).filter(Boolean);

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

function redact(s) { return String(s || '').split(TOKEN).join('[REDACTED]'); }
function log(...args) {
  const line = args.map((x) => redact(x)).join(' ');
  process.stdout.write(`[session-sync] ${line}\n`);
}

function normDomain(d) { return String(d || '').trim().replace(/^\./, '').toLowerCase(); }
function normalizeOrigin(o) {
  if (!o) return null;
  let s = String(o).trim();
  if (!/^https?:\/\//i.test(s)) return null;
  try {
    const u = new URL(s);
    const scheme = u.protocol.replace(':', '').toLowerCase();
    let host = u.hostname.toLowerCase();
    if (u.port && !((scheme === 'https' && u.port === '443') || (scheme === 'http' && u.port === '80'))) {
      host = host + ':' + u.port;
    }
    return `${scheme}://${host}`;
  } catch {
    return null;
  }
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
let syncLock = Promise.resolve();
function withSyncLock(fn) {
  const next = syncLock.then(() => fn(), () => fn());
  syncLock = next.then(() => {}, () => {});
  return next;
}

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

function unauthorized(res) { json(res, 401, { error: 'unauthorized' }); }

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
  try { execFileSync(KAGGLE_BROWSER, ['sync'], { timeout: 25000, stdio: 'ignore' }); } catch {}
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
      headers: { Authorization: `Bearer ${s.controlToken}`, 'Content-Type': 'application/json' },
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
  } catch { return false; }
}

async function remoteHealthUrl() {
  try {
    const h = await controlFetch('GET', '/health', undefined, 5000);
    return h && h.url ? String(h.url) : '';
  } catch { return ''; }
}

// ---------- State persistence ----------
function loadState() {
  try {
    const raw = fs.readFileSync(STATE_FILE, 'utf8');
    const st = JSON.parse(raw);
    if (!st || typeof st !== 'object') return { version: 2, domains: {} };
    if (!st.domains || typeof st.domains !== 'object') st.domains = {};
    if (!st.version) st.version = 2;
    return st;
  } catch {
    return { version: 2, domains: {} };
  }
}

function saveState(state) {
  ensureDirs();
  const tmp = STATE_FILE + '.tmp';
  const data = JSON.stringify(state, null, 2);
  fs.writeFileSync(tmp, data, { mode: 0o600 });
  try { fs.chmodSync(tmp, 0o600); } catch {}
  fs.renameSync(tmp, STATE_FILE);
  try { fs.chmodSync(STATE_FILE, 0o600); } catch {}
}

function emptyDomainState() {
  return { cookies: {}, storage: {}, baselines: { phone: null, remote: null }, tombstones: [], phoneApplied: { version: 0, cookies: {}, storage: {} }, lastSent: null, updatedAt: Date.now() };
}

function getDomainState(state, domain) {
  if (!state.domains[domain]) state.domains[domain] = emptyDomainState();
  const d = state.domains[domain];
  if (!d.cookies) d.cookies = {};
  if (!d.storage) d.storage = {};
  if (!d.baselines) d.baselines = { phone: null, remote: null };
  if (!Array.isArray(d.tombstones)) d.tombstones = [];
  if (!d.phoneApplied || typeof d.phoneApplied !== 'object') d.phoneApplied = { version: 0, cookies: {}, storage: {} };
  if (!d.phoneApplied.cookies) d.phoneApplied.cookies = {};
  if (!d.phoneApplied.storage) d.phoneApplied.storage = {};
  if (d.phoneApplied.version === undefined) d.phoneApplied.version = 0;
  if (d.lastSent === undefined) d.lastSent = null;
  return d;
}

// ---------- Cookie normalization ----------
function normCookie(c, fallbackDomain) {
  const name = String((c && c.name) || '').trim();
  if (!name) return null;
  const domain = String((c && c.domain) || fallbackDomain || '').trim();
  const path = String((c && c.path) || '/').trim() || '/';
  const value = c && c.value == null ? '' : String(c.value);
  const secure = !!(c && c.secure);
  const httpOnly = !!(c && c.httpOnly);
  let sameSite = null;
  if (c && c.sameSite !== undefined && c.sameSite !== null && String(c.sameSite).trim() !== '') {
    sameSite = String(c.sameSite);
  }
  let expires = null;
  if (c) {
    if (typeof c.expires === 'number' && c.expires > 0) expires = c.expires;
    else if (typeof c.expirationDate === 'number' && c.expirationDate > 0) expires = c.expirationDate;
  }
  return { name, value, domain, path, secure, httpOnly, sameSite, expires };
}

function cookieKey(c) { return `${c.name}|${String(c.domain).toLowerCase()}|${c.path}`; }

function eqCookie(a, b) {
  if (a === null || a === undefined) return (b === null || b === undefined);
  if (b === null || b === undefined) return false;
  return a.name === b.name &&
    a.value === b.value &&
    String(a.domain).toLowerCase() === String(b.domain).toLowerCase() &&
    a.path === b.path &&
    !!a.secure === !!b.secure &&
    !!a.httpOnly === !!b.httpOnly &&
    (a.sameSite == null ? null : String(a.sameSite)) === (b.sameSite == null ? null : String(b.sameSite)) &&
    (a.expires == null ? null : Number(a.expires)) === (b.expires == null ? null : Number(b.expires));
}

function cookieToExport(c) {
  return {
    name: c.name, value: c.value, domain: c.domain, path: c.path,
    secure: !!c.secure, httpOnly: !!c.httpOnly, sameSite: c.sameSite, expires: c.expires,
  };
}

// ---------- Storage normalization ----------
// phone localStorage: { origin: { key: value } } OR possibly flat; normalize to origin->map
function normalizePhoneStorage(ls, origin) {
  const out = {}; // origin -> { key: value }
  if (!ls || typeof ls !== 'object') return out;
  // detect origin-keyed
  let originKeyed = false;
  for (const k of Object.keys(ls)) {
    if (/^https?:\/\//.test(k) && ls[k] && typeof ls[k] === 'object' && !Array.isArray(ls[k])) {
      originKeyed = true;
      break;
    }
  }
  if (originKeyed) {
    for (const k of Object.keys(ls)) {
      if (/^https?:\/\//.test(k)) {
        const v = ls[k];
        if (v && typeof v === 'object' && !Array.isArray(v)) {
          const m = {};
          for (const kk of Object.keys(v)) m[kk] = v[kk] == null ? '' : String(v[kk]);
          out[k] = m;
        }
      }
    }
  } else {
    // flat keys -> wrap under origin if provided
    const targetOrigin = origin && /^https?:\/\//.test(origin) ? origin : null;
    if (targetOrigin) {
      const m = {};
      for (const k of Object.keys(ls)) {
        const v = ls[k];
        if (v && typeof v === 'object' && !Array.isArray(v)) {
          // nested origin map? skip
        } else {
          m[k] = v == null ? '' : String(v);
        }
      }
      if (Object.keys(m).length) out[targetOrigin] = m;
    }
  }
  return out;
}

function remoteStorageToMap(storageState) {
  const out = {}; // origin -> { key: value }
  const origins = (storageState && Array.isArray(storageState.origins)) ? storageState.origins : [];
  for (const o of origins) {
    if (!o || !o.origin) continue;
    const origin = String(o.origin);
    const m = {};
    const items = Array.isArray(o.localStorage) ? o.localStorage : [];
    for (const it of items) {
      if (it && it.name != null) m[String(it.name)] = it.value == null ? '' : String(it.value);
    }
    out[origin] = m;
  }
  // also cookies in storage_state ignored (use /cookies)
  return out;
}

function storageCompositeKey(origin, key) { return `${origin}|${key}`; }

// ---------- Remote snapshot fetch ----------
async function fetchRemoteSnapshot(domain, authDomains) {
  // cookies: for each domain in [domain]+authDomains
  const domains = [domain].concat(authDomains || []).map(normDomain).filter(Boolean);
  const dedup = Array.from(new Set(domains));
  const cookieMap = {}; // key -> normalized cookie
  for (const d of dedup) {
    const r = await controlFetch('GET', `/cookies?domain=${encodeURIComponent(d)}`, undefined, 60000);
    const cookies = Array.isArray(r.cookies) ? r.cookies : [];
    for (const c of cookies) {
      const nc = normCookie(c, d);
      if (!nc) continue;
      cookieMap[cookieKey(nc)] = nc;
    }
  }
  const storageState = await controlFetch('GET', '/storage_state', undefined, 60000);
  const storageMap = remoteStorageToMap(storageState); // origin->key->value
  // flatten to composite keys
  const flatStorage = {}; // composite -> value
  for (const origin of Object.keys(storageMap)) {
    for (const k of Object.keys(storageMap[origin])) {
      flatStorage[storageCompositeKey(origin, k)] = storageMap[origin][k];
    }
  }
  // also keep origin->map
  return { cookies: cookieMap, storage: storageMap, flatStorage, storageState };
}

// ---------- Merge ----------
function tombstoneMap(tombstones) {
  const m = {};
  for (const t of (tombstones || [])) {
    if (!t || !t.key) continue;
    const key = t.kind === 'storage' ? `${t.origin}|${t.key}` : t.key;
    const prev = m[key];
    if (!prev || (t.deletedAt || 0) > (prev.deletedAt || 0)) m[key] = t;
  }
  return m;
}

function inheritCookieAttrs(phoneCookie, richer) {
  if (!phoneCookie || !richer) return phoneCookie;
  if (!eqValueDomainPath(phoneCookie, richer)) return phoneCookie;
  const out = Object.assign({}, phoneCookie);
  if (richer.httpOnly && !out.httpOnly) out.httpOnly = true;
  if (richer.secure && !out.secure) out.secure = true;
  if ((out.sameSite === null || out.sameSite === '' || out.sameSite === undefined) && richer.sameSite !== null && richer.sameSite !== undefined && String(richer.sameSite).trim() !== '') {
    out.sameSite = richer.sameSite;
  }
  if ((out.expires === null || out.expires === undefined) && (richer.expires !== null && richer.expires !== undefined)) {
    out.expires = richer.expires;
  }
  return out;
}
function eqValueDomainPath(a, b) {
  if (!a || !b) return false;
  return a.name === b.name && a.value === b.value &&
    String(a.domain).toLowerCase() === String(b.domain).toLowerCase() &&
    a.path === b.path;
}

function mergeCookies(Sp, Sr, Bp, Br, C, tombstones) {
  const bp = (Bp && Bp.cookies) ? Bp.cookies : {};
  const br = (Br && Br.cookies) ? Br.cookies : {};
  const cMap = C || {};
  // attr inheritance: phone defaults never downgrade remote/canonical attrs
  const SpWork = Object.assign({}, Sp || {});
  for (const key of Object.keys(SpWork)) {
    const richer = (Sr && Sr[key]) || cMap[key];
    if (richer) SpWork[key] = inheritCookieAttrs(SpWork[key], richer);
  }
  // tombstone resurrection guard
  const tmap = tombstoneMap(tombstones);
  for (const key of Object.keys(SpWork)) {
    const t = tmap[key];
    if (!t) continue;
    const baselineHas = Object.prototype.hasOwnProperty.call(bp, key) && bp[key] !== null && bp[key] !== undefined;
    const baselineEqual = baselineHas && bp[key].name === SpWork[key].name && bp[key].value === SpWork[key].value && String(bp[key].domain).toLowerCase() === String(SpWork[key].domain).toLowerCase() && bp[key].path === SpWork[key].path;
    if (baselineHas && baselineEqual) {
      delete SpWork[key];
    }
  }
  // For remote stale handling, build SrWork
  const SrWork = Object.assign({}, Sr || {});
  for (const key of Object.keys(SrWork)) {
    const t = tmap[key];
    if (!t) continue;
    const baselineHas = Object.prototype.hasOwnProperty.call(br, key) && br[key] !== null && br[key] !== undefined;
    const baselineEqual = baselineHas && br[key].name === SrWork[key].name && br[key].value === SrWork[key].value && String(br[key].domain).toLowerCase() === String(SrWork[key].domain).toLowerCase() && br[key].path === SrWork[key].path;
    if (baselineHas && baselineEqual) delete SrWork[key];
  }

  const keys = new Set();
  Object.keys(SpWork).forEach((k) => keys.add(k));
  Object.keys(SrWork).forEach((k) => keys.add(k));
  Object.keys(cMap).forEach((k) => keys.add(k));
  Object.keys(bp).forEach((k) => keys.add(k));
  Object.keys(br).forEach((k) => keys.add(k));
  // tombstone keys also considered (deleted)
  Object.keys(tmap).forEach((k) => keys.add(k));

  const merged = {};
  let conflicts = 0;
  const deletes = [];
  const deletedValues = {};
  for (const key of keys) {
    const inP = Object.prototype.hasOwnProperty.call(SpWork, key);
    const inR = Object.prototype.hasOwnProperty.call(SrWork, key);
    const pSnap = inP ? SpWork[key] : null;
    const rSnap = inR ? SrWork[key] : null;
    const bP = Object.prototype.hasOwnProperty.call(bp, key) ? bp[key] : null;
    const bR = Object.prototype.hasOwnProperty.call(br, key) ? br[key] : null;
    const c = Object.prototype.hasOwnProperty.call(cMap, key) ? cMap[key] : null;
    const t = tmap[key];

    // tombstone guard: if tombstone exists and key absent from both observed sources, keep deleted
    if (t && !inP && !inR) {
      deletes.push(key);
      deletedValues[key] = c || (t.value || null);
      continue;
    }

    const phoneChanged = !(pSnap && bP ? (pSnap.name === bP.name && pSnap.value === bP.value && String(pSnap.domain).toLowerCase() === String(bP.domain).toLowerCase() && pSnap.path === bP.path) : (pSnap === bP));
    const remoteChanged = !eqCookie(rSnap, bR);
    const phoneDeleted = Object.prototype.hasOwnProperty.call(bp, key) && !inP && bp[key] !== null;
    const remoteDeleted = Object.prototype.hasOwnProperty.call(br, key) && !inR && br[key] !== null;

    let result = undefined;
    let isConflict = false;

    if (phoneDeleted && remoteDeleted) {
      result = null;
    } else if (phoneDeleted && !remoteChanged) {
      result = null;
    } else if (remoteDeleted && !phoneChanged) {
      result = null;
    } else if (phoneDeleted && remoteChanged) {
      result = inR ? rSnap : null;
    } else if (remoteDeleted && phoneChanged) {
      result = inP ? pSnap : null;
    } else if (phoneChanged && !remoteChanged) {
      result = inP ? pSnap : null;
    } else if (remoteChanged && !phoneChanged) {
      result = inR ? rSnap : null;
    } else if (phoneChanged && remoteChanged) {
      result = inR ? rSnap : (inP ? pSnap : null);
      if (inP && inR) isConflict = true;
    } else {
      if (c) result = c;
      else if (inP) result = pSnap;
      else if (inR) result = rSnap;
      else result = null;
    }

    if (result === null) {
      deletes.push(key);
      deletedValues[key] = c || pSnap || rSnap || (t && t.value) || null;
    } else {
      const entry = Object.assign({}, result);
      entry.updatedAt = Date.now();
      if (phoneChanged && !remoteChanged) entry.source = 'phone';
      else if (remoteChanged && !phoneChanged) entry.source = 'remote';
      else if (phoneChanged && remoteChanged) entry.source = 'remote';
      else entry.source = (c && c.source) ? c.source : 'merged';
      merged[key] = entry;
    }
    if (isConflict) conflicts++;
  }
  return { merged, conflicts, deletes, deletedValues };
}

function mergeStorageFlat(SpFlat, SrFlat, BpFlat, BrFlat, CFlat, tombstones) {
  const bp = BpFlat || {};
  const br = BrFlat || {};
  const cMap = CFlat || {};
  const tmap = tombstoneMap(tombstones);
  // stale removal
  const SpWork = Object.assign({}, SpFlat || {});
  for (const key of Object.keys(SpWork)) {
    const t = tmap[key];
    if (!t) continue;
    const baselineHas = Object.prototype.hasOwnProperty.call(bp, key) && bp[key] !== null && bp[key] !== undefined;
    const baselineEqual = baselineHas && (bp[key] === SpWork[key]);
    if (baselineHas && baselineEqual) delete SpWork[key];
  }
  const SrWork = Object.assign({}, SrFlat || {});
  for (const key of Object.keys(SrWork)) {
    const t = tmap[key];
    if (!t) continue;
    const baselineHas = Object.prototype.hasOwnProperty.call(br, key) && br[key] !== null && br[key] !== undefined;
    const baselineEqual = baselineHas && (br[key] === SrWork[key]);
    if (baselineHas && baselineEqual) delete SrWork[key];
  }

  const keys = new Set();
  Object.keys(SpWork).forEach((k) => keys.add(k));
  Object.keys(SrWork).forEach((k) => keys.add(k));
  Object.keys(cMap).forEach((k) => keys.add(k));
  Object.keys(bp).forEach((k) => keys.add(k));
  Object.keys(br).forEach((k) => keys.add(k));
  Object.keys(tmap).forEach((k) => keys.add(k));

  const merged = {};
  let conflicts = 0;
  const deletes = [];
  const deletedValues = {};
  for (const key of keys) {
    const inP = Object.prototype.hasOwnProperty.call(SpWork, key);
    const inR = Object.prototype.hasOwnProperty.call(SrWork, key);
    const pSnap = inP ? SpWork[key] : null;
    const rSnap = inR ? SrWork[key] : null;
    const bP = Object.prototype.hasOwnProperty.call(bp, key) ? bp[key] : null;
    const bR = Object.prototype.hasOwnProperty.call(br, key) ? br[key] : null;
    const c = Object.prototype.hasOwnProperty.call(cMap, key) ? cMap[key] : null;
    const t = tmap[key];

    if (t && !inP && !inR) {
      deletes.push(key);
      deletedValues[key] = c !== null && c !== undefined ? c : (t.value !== undefined ? t.value : null);
      continue;
    }

    const phoneChanged = !(pSnap === bP);
    const remoteChanged = !(rSnap === bR);
    const phoneDeleted = Object.prototype.hasOwnProperty.call(bp, key) && !inP && bp[key] !== null;
    const remoteDeleted = Object.prototype.hasOwnProperty.call(br, key) && !inR && br[key] !== null;

    let result = undefined;
    let isConflict = false;
    if (phoneDeleted && remoteDeleted) result = null;
    else if (phoneDeleted && !remoteChanged) result = null;
    else if (remoteDeleted && !phoneChanged) result = null;
    else if (phoneDeleted && remoteChanged) result = inR ? rSnap : null;
    else if (remoteDeleted && phoneChanged) result = inP ? pSnap : null;
    else if (phoneChanged && !remoteChanged) result = inP ? pSnap : null;
    else if (remoteChanged && !phoneChanged) result = inR ? rSnap : null;
    else if (phoneChanged && remoteChanged) {
      result = inR ? rSnap : (inP ? pSnap : null);
      if (inP && inR) isConflict = true;
    } else {
      if (c !== null && c !== undefined) result = c;
      else if (inP) result = pSnap;
      else if (inR) result = rSnap;
      else result = null;
    }
    if (result === null) {
      deletes.push(key);
      deletedValues[key] = c !== null && c !== undefined ? c : (pSnap !== null ? pSnap : (rSnap !== null ? rSnap : (t && t.value)));
    } else merged[key] = result;
    if (isConflict) conflicts++;
  }
  return { merged, conflicts, deletes, deletedValues };
}

// ---------- Helpers to build snapshots from phone request ----------
function phoneSnapshotFromRequest(phone, domain, origin, authDomains) {
  const cookies = {}; // key -> normalized cookie
  const ls = {}; // origin -> {key:value}
  if (phone && typeof phone === 'object') {
    const arr = Array.isArray(phone.cookies) ? phone.cookies : [];
    for (const c of arr) {
      const nc = normCookie(c, c && c.domain ? c.domain : domain);
      if (!nc) continue;
      cookies[cookieKey(nc)] = nc;
    }
    const nls = normalizePhoneStorage(phone.localStorage, origin);
    for (const o of Object.keys(nls)) ls[o] = nls[o];
  }
  // flatten storage
  const flatStorage = {};
  for (const o of Object.keys(ls)) {
    for (const k of Object.keys(ls[o])) flatStorage[storageCompositeKey(o, k)] = ls[o][k];
  }
  // phone baseline storage shape: { origin: { key: valueOrNull } }
  const storageBaseline = {};
  for (const o of Object.keys(ls)) storageBaseline[o] = Object.assign({}, ls[o]);
  return {
    cookies,
    storage: ls,
    flatStorage,
    storageBaseline,
  };
}

// ---------- /v2/sync handler logic ----------
async function handleV2Sync(body) {
  if (body && body.origin) body.origin = normalizeOrigin(body.origin) || body.origin;
  if (body && body.phone && body.phone.localStorage && typeof body.phone.localStorage === 'object') {
    const nls = {};
    for (const k of Object.keys(body.phone.localStorage)) {
      const no = normalizeOrigin(k);
      nls[no || k] = body.phone.localStorage[k];
    }
    body.phone.localStorage = nls;
  }
  const domain = normDomain(body.domain);
  if (!domain) throw new Error('domain is required');
  const authDomains = Array.isArray(body.authDomains) && body.authDomains.length
    ? body.authDomains.map(normDomain).filter(Boolean)
    : DEFAULT_AUTH_DOMAINS.slice();
  const origin = (body.origin && /^https?:\/\//.test(body.origin)) ? String(body.origin) : null;
  const agent = !!body.agent;
  const applyRemote = body.applyRemote !== false;
  const phoneProvided = body.phone !== null && body.phone !== undefined;

  const state = loadState();
  const dState = getDomainState(state, domain);

  // remote snapshot
  const remoteSnap = await fetchRemoteSnapshot(domain, authDomains);

  // S_remote maps
  const S_remote_cookies = remoteSnap.cookies; // key->cookie
  const S_remote_storage_flat = remoteSnap.flatStorage; // composite->value
  const S_remote_storage_origin = remoteSnap.storage; // origin->map

  // S_phone
  let S_phone_cookies = {};
  let S_phone_storage_origin = {}; // origin->map
  let S_phone_flat = {};
  if (phoneProvided) {
    const ps = phoneSnapshotFromRequest(body.phone, domain, origin, authDomains);
    S_phone_cookies = ps.cookies;
    S_phone_storage_origin = ps.storage;
    S_phone_flat = ps.flatStorage;
  } else {
    // use stored phone baseline as S_phone
    const b = dState.baselines && dState.baselines.phone;
    if (b) {
      // baseline cookies: key->snapshot or null; treat present (non-null) as S_phone
      const bc = (b.cookies || {});
      for (const k of Object.keys(bc)) {
        if (bc[k]) S_phone_cookies[k] = bc[k];
      }
      const bs = (b.storage || {});
      for (const o of Object.keys(bs)) {
        const m = {};
        for (const k of Object.keys(bs[o] || {})) {
          if (bs[o][k] !== null && bs[o][k] !== undefined) m[k] = bs[o][k];
        }
        if (Object.keys(m).length) S_phone_storage_origin[o] = m;
      }
      for (const o of Object.keys(S_phone_storage_origin)) {
        for (const k of Object.keys(S_phone_storage_origin[o])) {
          S_phone_flat[storageCompositeKey(o, k)] = S_phone_storage_origin[o][k];
        }
      }
    }
  }

  // canonical
  const C_cookies = dState.cookies || {};
  const C_storage_flat = {};
  for (const o of Object.keys(dState.storage || {})) {
    for (const k of Object.keys(dState.storage[o] || {})) {
      C_storage_flat[storageCompositeKey(o, k)] = dState.storage[o][k].value;
    }
  }

  // baselines
  const B_phone = dState.baselines && dState.baselines.phone ? dState.baselines.phone : null;
  const B_remote = dState.baselines && dState.baselines.remote ? dState.baselines.remote : null;

  const _tombstones = Array.isArray(dState.tombstones) ? dState.tombstones.slice() : [];
  // merge cookies
  const cookieMerge = mergeCookies(S_phone_cookies, S_remote_cookies, B_phone, B_remote, C_cookies, _tombstones);
  // merge storage
  const storageMerge = mergeStorageFlat(S_phone_flat, remoteSnap.flatStorage, B_phone ? flattenBaselineStorage(B_phone) : {}, B_remote ? flattenBaselineStorage(B_remote) : {}, C_storage_flat, _tombstones);

  // Build merged cookie canonical entries
  const newCookies = {}; // key -> entry
  for (const k of Object.keys(cookieMerge.merged)) {
    newCookies[k] = cookieMerge.merged[k];
  }
  // merged storage: unflatten composite -> origin->key->value
  const newStorage = {}; // origin -> { key: value }
  for (const comp of Object.keys(storageMerge.merged)) {
    const idx = comp.indexOf('|');
    // origin may contain no pipe? origin has :// but no pipe. composite = origin|key. split on first pipe after origin? origin doesn't contain pipe. key may contain pipe? unlikely. Use indexOf('|') after origin. origin ends before first '|'. 
    const pipeIdx = comp.indexOf('|');
    const originPart = comp.slice(0, pipeIdx);
    const keyPart = comp.slice(pipeIdx + 1);
    const val = storageMerge.merged[comp];
    if (val === null || val === undefined) continue;
    if (!newStorage[originPart]) newStorage[originPart] = {};
    newStorage[originPart][keyPart] = val;
  }

  const tombstones = _tombstones.slice();
  const now = Date.now();
  for (const key of cookieMerge.deletes) {
    tombstones.push({ kind: 'cookie', key, origin: null, deletedAt: now, source: 'merged', value: (cookieMerge.deletedValues || {})[key] || null });
  }
  for (const comp of storageMerge.deletes) {
    const pipeIdx = comp.indexOf('|');
    const originPart = comp.slice(0, pipeIdx);
    const keyPart = comp.slice(pipeIdx + 1);
    tombstones.push({ kind: 'storage', key: keyPart, origin: originPart, deletedAt: now, source: 'merged', value: (storageMerge.deletedValues || {})[comp] });
  }

  // Apply to remote if applyRemote
  let remoteApply = { appliedCookies: 0, deletedCookies: 0, storageSet: 0, storageDeleted: 0 };
  if (applyRemote) {
    // cookies toAdd: present in merged but not in remote snapshot or changed
    const toAdd = [];
    for (const key of Object.keys(newCookies)) {
      const mergedC = newCookies[key];
      const remoteC = S_remote_cookies[key];
      if (!remoteC || !eqCookie(mergedC, remoteC)) {
        toAdd.push(cookieToExport(mergedC));
      }
    }
    const toDeleteCookies = [];
    for (const key of Object.keys(S_remote_cookies)) {
      if (!Object.prototype.hasOwnProperty.call(newCookies, key)) {
        const rc = S_remote_cookies[key];
        toDeleteCookies.push({ name: rc.name, domain: rc.domain, path: rc.path });
      }
    }
    try {
      const r = await controlFetch('POST', '/cookies', { cookies: toAdd, deletes: toDeleteCookies, clear: false }, 60000);
      remoteApply.appliedCookies = (r && typeof r.applied === 'number') ? r.applied : toAdd.length;
      remoteApply.deletedCookies = (r && typeof r.deleted === 'number') ? r.deleted : toDeleteCookies.length;
    } catch (e) {
      throw e;
    }
    // storage apply per origin
    let storageSet = 0, storageDeleted = 0;
    // determine origins to apply: all origins in newStorage or remote
    const allOrigins = new Set();
    Object.keys(newStorage).forEach((o) => allOrigins.add(o));
    Object.keys(S_remote_storage_origin).forEach((o) => allOrigins.add(o));
    for (const o of allOrigins) {
      const mergedMap = newStorage[o] || {};
      const remoteMap = S_remote_storage_origin[o] || {};
      const setObj = {};
      for (const k of Object.keys(mergedMap)) {
        if (remoteMap[k] !== mergedMap[k]) setObj[k] = mergedMap[k];
      }
      // if new key not in remote -> set (included since remoteMap[k] undefined !== value)
      const deleteList = [];
      for (const k of Object.keys(remoteMap)) {
        if (!Object.prototype.hasOwnProperty.call(mergedMap, k)) deleteList.push(k);
      }
      if (Object.keys(setObj).length || deleteList.length) {
        try {
          const r = await controlFetch('POST', '/storage', { origin: o, set: setObj, delete: deleteList, clear: false }, 60000);
          storageSet += (r && typeof r.set === 'number') ? r.set : Object.keys(setObj).length;
          storageDeleted += (r && typeof r.deleted === 'number') ? r.deleted : deleteList.length;
        } catch (e) {
          // continue
        }
      }
    }
    remoteApply.storageSet = storageSet;
    remoteApply.storageDeleted = storageDeleted;
  }

  // phoneApply
  // cookies: full merged set
  const mergedCookiesArr = Object.keys(newCookies).map((k) => cookieToExport(newCookies[k]));
  // phoneApply deleted cookies: keys in S_phone but absent from merged (including tombstone-blocked)
  const phoneDeletedCookies = [];
  for (const key of Object.keys(S_phone_cookies)) {
    if (!Object.prototype.hasOwnProperty.call(newCookies, key)) {
      const pc = S_phone_cookies[key];
      phoneDeletedCookies.push({ name: pc.name, domain: pc.domain, path: pc.path });
    }
  }
  // storage: per origin set/delete
  const phoneStorageApply = {}; // origin -> { set, delete }
  // determine hasChanges for phone
  let hasChanges = false;
  // cookies changed?
  const phoneCookieKeys = new Set(Object.keys(S_phone_cookies));
  const mergedCookieKeys = new Set(Object.keys(newCookies));
  if (phoneCookieKeys.size !== mergedCookieKeys.size) hasChanges = true;
  else {
    for (const k of mergedCookieKeys) {
      if (!phoneCookieKeys.has(k) || !eqCookie(S_phone_cookies[k], newCookies[k])) hasChanges = true;
    }
    for (const k of phoneCookieKeys) {
      if (!mergedCookieKeys.has(k)) hasChanges = true;
    }
  }
  // storage hasChanges
  for (const o of Object.keys(newStorage)) {
    const pm = S_phone_storage_origin[o] || {};
    const mm = newStorage[o] || {};
    const setObj = {};
    const deleteArr = [];
    // set all merged keys (idempotent) but for hasChanges only changed
    for (const k of Object.keys(mm)) {
      setObj[k] = mm[k];
      if (pm[k] !== mm[k]) hasChanges = true;
    }
    for (const k of Object.keys(pm)) {
      if (!Object.prototype.hasOwnProperty.call(mm, k)) {
        deleteArr.push(k);
        hasChanges = true;
      }
    }
    if (Object.keys(setObj).length || deleteArr.length) {
      phoneStorageApply[o] = { set: setObj, delete: deleteArr };
    }
  }
  // origins in phone but not merged -> delete all keys
  for (const o of Object.keys(S_phone_storage_origin)) {
    if (!Object.prototype.hasOwnProperty.call(newStorage, o)) {
      const pm = S_phone_storage_origin[o] || {};
      const deleteArr = Object.keys(pm);
      if (deleteArr.length) {
        if (!phoneStorageApply[o]) phoneStorageApply[o] = { set: {}, delete: [] };
        phoneStorageApply[o].delete = phoneStorageApply[o].delete.concat(deleteArr);
        hasChanges = true;
      }
    }
  }
  // If no storage apply entries but hasChanges maybe false; ensure empty object for origins? spec storage object. We'll include only changed origins.

  // phoneApply storage format: { origin: { set, delete } }
  const phoneApplyStorage = {};
  for (const o of Object.keys(phoneStorageApply)) {
    phoneApplyStorage[o] = {
      set: phoneStorageApply[o].set || {},
      delete: phoneStorageApply[o].delete || [],
    };
  }
  // hasChanges also if storage apply non-empty
  if (Object.keys(phoneApplyStorage).length > 0) hasChanges = hasChanges || true;
  // Actually if merged storage equals phone storage, no set/delete entries, hasChanges false. Good.

  // Update state
  // canonical cookies: remove deleted keys (already only merged present)
  dState.cookies = newCookies;
  // canonical storage: only merged present
  const newStorageEntries = {};
  for (const o of Object.keys(newStorage)) {
    newStorageEntries[o] = {};
    for (const k of Object.keys(newStorage[o])) {
      newStorageEntries[o][k] = { value: newStorage[o][k], deleted: false, updatedAt: now, source: 'merged' };
    }
  }
  dState.storage = newStorageEntries;
  // prune tombstones safe: remove when key absent from both baselines
  const bPhoneKeys = new Set(Object.keys((dState.baselines.phone && dState.baselines.phone.cookies) || {}));
  const bRemoteKeys = new Set(Object.keys((dState.baselines.remote && dState.baselines.remote.cookies) || {}));
  // storage baseline keys flattened
  const bPhoneStorageKeys = new Set();
  const bRemoteStorageKeys = new Set();
  for (const o of Object.keys((dState.baselines.phone && dState.baselines.phone.storage) || {})) {
    for (const k of Object.keys(dState.baselines.phone.storage[o] || {})) bPhoneStorageKeys.add(`${o}|${k}`);
  }
  for (const o of Object.keys((dState.baselines.remote && dState.baselines.remote.storage) || {})) {
    for (const k of Object.keys(dState.baselines.remote.storage[o] || {})) bRemoteStorageKeys.add(`${o}|${k}`);
  }
  const pruned = tombstones.filter((t) => {
    const key = t.kind === 'storage' ? `${t.origin}|${t.key}` : t.key;
    if (t.kind === 'cookie') {
      // keep if at least one baseline still has the key
      return bPhoneKeys.has(key) || bRemoteKeys.has(key);
    }
    return bPhoneStorageKeys.has(key) || bRemoteStorageKeys.has(key);
  });
  dState.tombstones = pruned.slice(-1000);
  dState.updatedAt = now;

  // baselines
  if (phoneProvided) {
    // B_phone' = S_phone observed
    const bPhoneCookies = {};
    for (const k of Object.keys(S_phone_cookies)) bPhoneCookies[k] = S_phone_cookies[k];
    const bPhoneStorage = {};
    for (const o of Object.keys(S_phone_storage_origin)) {
      bPhoneStorage[o] = Object.assign({}, S_phone_storage_origin[o]);
    }
    dState.baselines.phone = { cookies: bPhoneCookies, storage: bPhoneStorage, updatedAt: now };
  }
  // B_remote' = S_remote observed
  const bRemoteCookies = {};
  for (const k of Object.keys(S_remote_cookies)) bRemoteCookies[k] = S_remote_cookies[k];
  const bRemoteStorage = {};
  for (const o of Object.keys(S_remote_storage_origin)) {
    bRemoteStorage[o] = Object.assign({}, S_remote_storage_origin[o]);
  }
  dState.baselines.remote = { cookies: bRemoteCookies, storage: bRemoteStorage, updatedAt: now };

  saveState(state);

  const remoteActiveUrl = await remoteHealthUrl();

  let mergedStorageCount = 0;
  for (const o of Object.keys(newStorage)) mergedStorageCount += Object.keys(newStorage[o]).length;

  return {
    ok: true,
    domain,
    origin,
    authDomains,
    merged: {
      cookies: mergedCookiesArr,
      storage: newStorage,
    },
    phoneApply: {
      cookies: mergedCookiesArr,
      deletedCookies: phoneDeletedCookies,
      storage: phoneApplyStorage,
      hasChanges,
    },
    remoteApply,
    conflicts: cookieMerge.conflicts + storageMerge.conflicts,
    counts: {
      mergedCookies: mergedCookiesArr.length,
      mergedStorageKeys: mergedStorageCount,
    },
    remoteActiveUrl,
    remoteUrlPreserved: true,
  };
}

function flattenBaselineStorage(b) {
  const out = {};
  const st = (b && b.storage) ? b.storage : {};
  for (const o of Object.keys(st)) {
    const m = st[o] || {};
    for (const k of Object.keys(m)) {
      out[storageCompositeKey(o, k)] = (m[k] === null || m[k] === undefined) ? null : m[k];
    }
  }
  return out;
}

function S_remote_flat_storage(remoteSnap, S_remote_storage_origin) {
  return remoteSnap.flatStorage;
}


async function handleV3Sync(body) {
  if (body && body.origin) body.origin = normalizeOrigin(body.origin) || body.origin;
  if (body && body.phone && body.phone.localStorage && typeof body.phone.localStorage === 'object') {
    const nls = {};
    for (const k of Object.keys(body.phone.localStorage)) {
      const no = normalizeOrigin(k);
      nls[no || k] = body.phone.localStorage[k];
    }
    body.phone.localStorage = nls;
  }
  const appliedVersion = (body && body.phone && typeof body.phone.appliedVersion === 'number') ? body.phone.appliedVersion : 0;

  const state = loadState();
  const dState = getDomainState(state, normDomain(body.domain));
  const lastSent = dState.lastSent;
  const phoneApplied = dState.phoneApplied || { version: 0, cookies: {}, storage: {} };

  // ack transitions
  if (lastSent && appliedVersion === lastSent.version) {
    // fold lastSent into phoneApplied
    phoneApplied.version = lastSent.version;
    phoneApplied.cookies = Object.assign({}, lastSent.cookies || {});
    phoneApplied.storage = JSON.parse(JSON.stringify(lastSent.storage || {}));
    dState.lastSent = null;
  } else if (lastSent && appliedVersion > (lastSent.version || 0)) {
    phoneApplied.version = appliedVersion;
    if (lastSent.cookies) phoneApplied.cookies = Object.assign({}, lastSent.cookies);
    if (lastSent.storage) phoneApplied.storage = JSON.parse(JSON.stringify(lastSent.storage));
    dState.lastSent = null;
  } else if (lastSent && appliedVersion < (lastSent.version || 0)) {
    // do not fold; resend pending later
  } else if (!lastSent) {
    // compute fresh delta from merged state vs phoneApplied
  }

  // Delegate merge to handleV2Sync logic by calling it, but we need phoneApplied ledger update.
  // We'll run the v2 merge internally by invoking handleV2Sync with a flag? Instead, replicate call but capture result.
  const v2Result = await handleV2Sync(body);
  // Now adjust phoneApply to delta based on phoneApplied ledger + ack transitions.
  const domain = normDomain(body.domain);
  const dState2 = getDomainState(state, domain);

  // Determine lastSent resend
  const stillPending = dState2.lastSent;
  let phoneApply;
  let newVersion;
  if (stillPending && appliedVersion < (stillPending.version || 0)) {
    // resend pending, plus any new deletes
    newVersion = stillPending.version;
    phoneApply = {
      version: newVersion,
      cookies: (stillPending.cookiesDelta || []).slice(),
      deletedCookies: (stillPending.deletedCookies || []).slice(),
      storage: JSON.parse(JSON.stringify(stillPending.storageDelta || {})),
      hasChanges: true,
    };
    // add newly discovered deletes from merged state vs phoneApplied
    const mergedCookieKeys = new Set((v2Result.merged.cookies || []).map((c) => `${c.name}|${String(c.domain).toLowerCase()}|${c.path}`));
    const newDeletes = [];
    for (const k of Object.keys(phoneApplied.cookies || {})) {
      if (!mergedCookieKeys.has(k)) {
        const pc = phoneApplied.cookies[k];
        newDeletes.push({ name: pc.name, domain: pc.domain, path: pc.path });
      }
    }
    if (newDeletes.length) {
      const existing = new Set((phoneApply.deletedCookies || []).map((d) => `${d.name}|${String(d.domain).toLowerCase()}|${d.path}`));
      for (const nd of newDeletes) {
        if (!existing.has(`${nd.name}|${String(nd.domain).toLowerCase()}|${nd.path}`)) phoneApply.deletedCookies.push(nd);
      }
    }
  } else {
    // fresh delta
    newVersion = (phoneApplied.version || 0) + 1;
    // cookies delta: merged cookies absent/differ from phoneApplied.cookies
    const paCookies = [];
    for (const c of (v2Result.merged.cookies || [])) {
      const key = `${c.name}|${String(c.domain).toLowerCase()}|${c.path}`;
      const prev = (phoneApplied.cookies || {})[key];
      if (!prev || JSON.stringify(prev) !== JSON.stringify(c)) paCookies.push(c);
    }
    // deletedCookies: phoneApplied keys absent from merged
    const mergedKeys = new Set((v2Result.merged.cookies || []).map((c) => `${c.name}|${String(c.domain).toLowerCase()}|${c.path}`));
    const deletedCookies = [];
    for (const k of Object.keys(phoneApplied.cookies || {})) {
      if (!mergedKeys.has(k)) {
        const pc = phoneApplied.cookies[k];
        deletedCookies.push({ name: pc.name, domain: pc.domain, path: pc.path });
      }
    }
    // storage delta
    const phoneApplyStorage = {};
    const mergedStorage = v2Result.merged.storage || {};
    const paStorage = phoneApplied.storage || {};
    for (const origin of Object.keys(mergedStorage)) {
      const mm = mergedStorage[origin] || {};
      const pm = paStorage[origin] || {};
      const setObj = {};
      const delArr = [];
      for (const k of Object.keys(mm)) {
        if (pm[k] !== mm[k]) setObj[k] = mm[k];
      }
      for (const k of Object.keys(pm)) {
        if (!Object.prototype.hasOwnProperty.call(mm, k)) delArr.push(k);
      }
      if (Object.keys(setObj).length || delArr.length) {
        phoneApplyStorage[origin] = { set: setObj, delete: delArr };
      }
    }
    // origins in phoneApplied but not merged
    for (const origin of Object.keys(paStorage)) {
      if (!Object.prototype.hasOwnProperty.call(mergedStorage, origin)) {
        const delArr = Object.keys(paStorage[origin] || {});
        if (delArr.length) {
          if (!phoneApplyStorage[origin]) phoneApplyStorage[origin] = { set: {}, delete: [] };
          phoneApplyStorage[origin].delete = phoneApplyStorage[origin].delete.concat(delArr);
        }
      }
    }
    const hasChanges = paCookies.length > 0 || deletedCookies.length > 0 || Object.keys(phoneApplyStorage).length > 0;
    phoneApply = {
      version: newVersion,
      cookies: paCookies,
      deletedCookies: deletedCookies,
      storage: phoneApplyStorage,
      hasChanges,
    };
    // store lastSent
    dState2.lastSent = {
      version: newVersion,
      cookiesDelta: paCookies,
      deletedCookies: deletedCookies,
      storageDelta: phoneApplyStorage,
      cookies: Object.fromEntries((v2Result.merged.cookies || []).map((c) => [`${c.name}|${String(c.domain).toLowerCase()}|${c.path}`, c])),
      storage: JSON.parse(JSON.stringify(mergedStorage)),
    };
  }

  // Update phoneApplied ledger in state only after ack (handled on next sync). But store merged phoneApplied? Keep unchanged until ack.
  // However we need to update canonical/baselines already done by handleV2Sync (it saved state). 
  // Re-save state with lastSent + phoneApplied.
  dState2.phoneApplied = phoneApplied;
  // lastSent already set above
  saveState(state);

  // Replace phoneApply in v2Result with our computed one
  v2Result.phoneApply = phoneApply;
  return v2Result;
}

// ---------- Legacy helpers ----------
async function applyPushedToRemote(domain) {
  const entry = pushed.get(domain);
  if (!entry) throw new Error(`No pushed session state for domain: ${domain}`);
  const cookies = Array.isArray(entry.cookies) ? entry.cookies : [];
  const cookieRes = await controlFetch('POST', '/cookies', { domain, cookies, clear: false }, 60000);
  let storageKeys = 0;
  if (entry.localStorage && typeof entry.localStorage === 'object') {
    // determine origin
    const origin = `https://${domain}`;
    const ls = entry.localStorage;
    // if origin-keyed, apply each origin; else wrap
    let originMap = {};
    if (Object.keys(ls).some((k) => /^https?:\/\//.test(k))) {
      originMap = ls;
    } else {
      originMap[origin] = ls;
    }
    for (const o of Object.keys(originMap)) {
      const m = originMap[o];
      if (m && typeof m === 'object') {
        const setObj = {};
        for (const k of Object.keys(m)) setObj[k] = m[k] == null ? '' : String(m[k]);
        if (Object.keys(setObj).length) {
          await controlFetch('POST', '/storage', { origin: o, set: setObj, clear: false }, 60000);
          storageKeys += Object.keys(setObj).length;
        }
      }
    }
  }
  return { ok: true, domain, appliedCookies: cookieRes.applied || cookies.length, storageKeys };
}

// ---------- HTTP handler ----------

async function refreshRemoteSession() {
  const sessionFile = SESSION_FILE;
  let session = loadSession();
  const result = {
    remoteSession: !!session,
    controlReachable: false,
    activeUrl: '',
    liveUrl: session ? (session.liveUrl || '') : '',
    vncPassword: session ? (session.vncPassword || '') : '',
    updatedAt: Date.now(),
    tunnelRefreshed: false,
  };
  // probe
  async function probe(s) {
    if (!s || !s.controlUrl || !s.controlToken) return false;
    try {
      const res = await fetch(s.controlUrl + '/health', {
        method: 'GET',
        headers: { Authorization: `Bearer ${s.controlToken}` },
        signal: AbortSignal.timeout(3000),
      });
      if (res.ok) {
        try {
          const d = await res.json();
          if (d && d.url) result.activeUrl = String(d.url);
        } catch {}
        return true;
      }
    } catch {}
    return false;
  }
  if (session && await probe(session)) {
    result.controlReachable = true;
    result.remoteSession = true;
    result.liveUrl = session.liveUrl || result.liveUrl;
    result.vncPassword = session.vncPassword || result.vncPassword;
    result.updatedAt = Date.now();
    return result;
  }
  // refresh from SSE
  const kaggleToken = (() => {
    try { return fs.readFileSync(path.join(HOME, '.kaggle', 'access_token'), 'utf8').trim(); } catch { return ''; }
  })();
  if (!kaggleToken) {
    result.updatedAt = Date.now();
    return result;
  }
  const ref = session && session.ref ? session.ref : 'mxffgamer/opencode-live-browser';
  const parts = ref.split('/');
  const owner = parts[0] || 'mxffgamer';
  const slug = parts.slice(1).join('/') || 'opencode-live-browser';
  // SSE
  let text = '';
  try {
    const res = await fetch(`https://api.kaggle.com/v1/kernels/logs/stream/${owner}/${slug}`, {
      headers: { Authorization: `Bearer ${kaggleToken}` },
      signal: AbortSignal.timeout(10000),
    });
    if (res.ok && res.body) {
      const reader = res.body.getReader();
      const dec = new TextDecoder();
      let idleTimer = null;
      let done = false;
      const deadline = Date.now() + 10000;
      while (!done && Date.now() < deadline) {
        const r = await Promise.race([
          reader.read(),
          new Promise((resolve) => { idleTimer = setTimeout(() => resolve({ done: true, value: undefined }), 1200); }),
        ]);
        if (idleTimer) { clearTimeout(idleTimer); idleTimer = null; }
        if (r.done) { done = true; break; }
        if (r.value) text += dec.decode(r.value, { stream: true });
      }
      try { reader.cancel(); } catch {}
    }
  } catch {}
  // parse markers from SSE
  let parsed = '';
  for (const line of text.split(/\r?\n/)) {
    if (line.startsWith('data:')) {
      const payload = line.slice(5).trim();
      try {
        const obj = JSON.parse(payload);
        if (obj && typeof obj.data === 'string') parsed += obj.data;
        else parsed += payload + '\n';
      } catch {
        parsed += payload + '\n';
      }
    } else {
      parsed += line + '\n';
    }
  }
  // fallback to ListKernelSessionOutput if no markers
  const markers = {};
  function collectMarkers(src) {
    for (const line of src.split(/\r?\n/)) {
      const t = line.trim();
      for (const key of ['LIVE_VIEW_URL', 'VNC_PASSWORD', 'CONTROL_URL', 'CONTROL_TOKEN', 'READY', 'SESSION_UPDATE']) {
        if (t.startsWith(key + '=')) {
          markers[key] = t.slice(key.length + 1).trim();
        }
      }
    }
  }
  collectMarkers(parsed);
  if (!markers.CONTROL_URL || !markers.CONTROL_TOKEN) {
    // fallback
    try {
      const out = await controlFetchFallbackList(owner, slug, kaggleToken);
      if (out) collectMarkers(out);
    } catch {}
  }
  if (markers.READY === '1' && markers.CONTROL_URL && markers.CONTROL_TOKEN) {
    const newSession = {
      ref,
      controlUrl: markers.CONTROL_URL,
      controlToken: markers.CONTROL_TOKEN,
      liveUrl: markers.LIVE_VIEW_URL || (session && session.liveUrl) || '',
      vncPassword: markers.VNC_PASSWORD || (session && session.vncPassword) || '',
      startedAt: session ? session.startedAt : new Date().toISOString(),
      updatedAt: new Date().toISOString(),
    };
    // atomic write
    try {
      const tmp = sessionFile + '.tmp';
      fs.writeFileSync(tmp, JSON.stringify(newSession, null, 2) + '\n', { mode: 0o600 });
      try { fs.chmodSync(tmp, 0o600); } catch {}
      fs.renameSync(tmp, sessionFile);
      try { fs.chmodSync(sessionFile, 0o600); } catch {}
      session = newSession;
      result.tunnelRefreshed = true;
    } catch {}
  }
  if (session) {
    result.remoteSession = true;
    result.liveUrl = session.liveUrl || result.liveUrl;
    result.vncPassword = session.vncPassword || result.vncPassword;
    if (await probe(session)) {
      result.controlReachable = true;
      if (!result.activeUrl) result.activeUrl = '';
    }
  }
  result.updatedAt = Date.now();
  return result;
}

async function controlFetchFallbackList(owner, slug, token) {
  try {
    const res = await fetch('https://api.kaggle.com/v1/kernels.KernelsApiService/ListKernelSessionOutput', {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ userName: owner, kernelSlug: slug, pageSize: 50 }),
      signal: AbortSignal.timeout(10000),
    });
    const data = await res.json();
    const log = data && data.log ? data.log : '';
    let text = '';
    try {
      const arr = JSON.parse(log);
      if (Array.isArray(arr)) text = arr.map((e) => (e && typeof e.data === 'string') ? e.data : '').join('');
      else text = String(log);
    } catch {
      text = String(log);
    }
    return text;
  } catch {
    return '';
  }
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

  if (url.pathname === '/v2/remote-session' && req.method === 'GET') {
    if (!requireAuth(req)) { unauthorized(res); return; }
    try {
      const info = await refreshRemoteSession();
      json(res, 200, {
        ok: true,
        remoteSession: !!info.remoteSession,
        controlReachable: !!info.controlReachable,
        activeUrl: info.activeUrl || '',
        liveUrl: info.liveUrl || '',
        vncPassword: info.vncPassword || '',
        updatedAt: info.updatedAt || Date.now(),
        tunnelRefreshed: !!info.tunnelRefreshed,
      });
    } catch (e) {
      json(res, 502, { error: 'remote session unavailable' });
    }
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
    json(res, 200, { ok: true, domain, cookieCount: cookies.length, storageKeys: Object.keys(localStorage).length });
    return;
  }

  if (url.pathname === '/phone/state' && req.method === 'GET') {
    const domain = normDomain(url.searchParams.get('domain'));
    if (!domain) { json(res, 400, { error: 'domain is required' }); return; }
    const entry = pushed.get(domain);
    if (!entry) { json(res, 404, { error: 'no pushed state', domain }); return; }
    json(res, 200, {
      ok: true, domain,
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
      const ss = await controlFetch('GET', '/storage_state', undefined, 60000);
      const storageMap = remoteStorageToMap(ss);
      // pick origin matching domain
      let chosen = null;
      const candidates = Object.keys(storageMap);
      for (const o of candidates) {
        try {
          if (new URL(o).hostname === domain) { chosen = o; break; }
        } catch {}
      }
      if (!chosen && candidates.length) {
        // prefer https
        const httpsC = candidates.find((o) => o.startsWith('https://'));
        chosen = httpsC || candidates[0];
      }
      const obj = chosen ? storageMap[chosen] : {};
      remoteCache.set(domain, Object.assign(remoteCache.get(domain) || {}, { localStorage: obj, fetchedAt: Date.now() }));
      json(res, 200, { ok: true, domain, localStorage: obj, keys: Object.keys(obj).length, origin: chosen });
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
        const r = await withSyncLock(() => handleV2Sync({ domain, authDomains: body.authDomains, origin: body.origin, phone: null, agent: true, applyRemote: true }));
        // include legacy shape
        json(res, 200, { ok: true, direction, ...r });
      } else if (direction === 'remote-to-phone') {
        const cookiesRes = await controlFetch('GET', `/cookies?domain=${encodeURIComponent(domain)}`, undefined, 60000);
        const ss = await controlFetch('GET', '/storage_state', undefined, 60000);
        const storageMap = remoteStorageToMap(ss);
        let chosen = null;
        const cands = Object.keys(storageMap);
        for (const o of cands) { try { if (new URL(o).hostname === domain) { chosen = o; break; } } catch {} }
        if (!chosen && cands.length) chosen = cands.find((o) => o.startsWith('https://')) || cands[0];
        const storage = chosen ? storageMap[chosen] : {};
        json(res, 200, { ok: true, direction, domain, cookies: cookiesRes.cookies || [], count: (cookiesRes.cookies || []).length, localStorage: storage, storageKeys: Object.keys(storage).length });
      } else {
        json(res, 400, { error: 'unknown direction' });
      }
    } catch (e) {
      json(res, 502, { error: String(e && e.message || e) });
    }
    return;
  }

  if (url.pathname === '/v2/sync' && req.method === 'POST') {
    let body = {};
    try {
      const raw = await readBody(req);
      body = raw.length ? JSON.parse(raw.toString('utf8')) : {};
    } catch { json(res, 400, { error: 'invalid json' }); return; }
    try {
      const r = await withSyncLock(() => handleV3Sync(body));
      json(res, 200, r);
    } catch (e) {
      const msg = String(e && e.message || e);
      if (/No active Kaggle|Browser control error|fetch failed|unreachable/i.test(msg)) {
        json(res, 502, { error: msg });
      } else {
        json(res, 400, { error: msg });
      }
    }
    return;
  }

  if (url.pathname === '/v3/sync' && req.method === 'POST') {
    let body = {};
    try {
      const raw = await readBody(req);
      body = raw.length ? JSON.parse(raw.toString('utf8')) : {};
    } catch { json(res, 400, { error: 'invalid json' }); return; }
    try {
      const r = await withSyncLock(() => handleV3Sync(body));
      json(res, 200, r);
    } catch (e) {
      const msg = String(e && e.message || e);
      if (/No active Kaggle|Browser control error|fetch failed|unreachable/i.test(msg)) {
        json(res, 502, { error: msg });
      } else {
        json(res, 400, { error: msg });
      }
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
