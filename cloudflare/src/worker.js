/* خادم مؤسسة الأمانة على Cloudflare Workers + D1 — نفس واجهة /api/ في server.py،
   فالواجهة (app.js / auth.js) تعمل كما هي بدون تعديل. */
import SCHEMA from '../schema.sql';

const ROLES = { admin: 'مدير', accountant: 'محاسب', viewer: 'مشاهدة' };
const PERMS = { admin: ['write', 'backup', 'restore', 'users'], accountant: ['write', 'backup'], viewer: [] };
const IDLE = 15 * 60, MIN_PW = 6, MAX_FAILS = 5, LOCK_SECS = 60;
const IP_MAX_FAILS = 20, IP_LOCK_SECS = 300;      // حد عام لكل عنوان IP عبر كل أسماء المستخدمين
const MAX_BODY = 30 * 1024 * 1024;
const MAX_ITER = 100000;                         // أقصى عدد تكرارات يسمح به PBKDF2 في Workers
const CHUNK = 300000;                            // أقصى طول JSON في جملة كتابة جماعية واحدة (حد D1 2MB)
const STATIC = new Set(['/', '/index.html', '/app.js', '/auth.js', '/style.css', '/logo.js', '/logo.png',
  // v8: الوضع الليلي + تثبيت كتطبيق (PWA)
  '/theme.js', '/pwa-install.js', '/sw.js', '/manifest.webmanifest',
  // v9: Excel + الميزات الجديدة
  '/xlsx.js', '/extras.js',
  '/icons/icon-192.png', '/icons/icon-512.png', '/icons/maskable-512.png', '/icons/apple-touch-icon.png']);

class ApiError extends Error {
  constructor(code, msg, more = {}) { super(msg); this.code = code; this.body = { error: msg, ...more }; }
}

// ---------- أدوات ----------
const enc = new TextEncoder();
const hex = b => [...new Uint8Array(b)].map(x => x.toString(16).padStart(2, '0')).join('');
const unhex = s => Uint8Array.from(s.match(/../g) || [], h => parseInt(h, 16));
const rand = n => crypto.getRandomValues(new Uint8Array(n));
const b64url = b => btoa(String.fromCharCode(...b)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const now = () => Date.now() / 1000;
const digest = async (alg, s) => hex(await crypto.subtle.digest(alg, enc.encode(s)));

function nowIso() {  // وقت القاهرة بنفس شكل datetime.now().isoformat() في server.py
  const p = Object.fromEntries(new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Africa/Cairo', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
  }).formatToParts(new Date()).map(x => [x.type, x.value]));
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}:${p.second}`;
}

// ---------- قاعدة البيانات ----------
const q = (db, sql, ...a) => db.prepare(sql).bind(...a);
const one = (db, sql, ...a) => q(db, sql, ...a).first();
const all = async (db, sql, ...a) => (await q(db, sql, ...a).all()).results;
const run = (db, sql, ...a) => q(db, sql, ...a).run();

let ready = false;
async function ensureReady(db) {
  if (ready) return;
  await db.batch(SCHEMA.split(';').map(s => s.replace(/^\s*--.*$/gm, '').trim()).filter(Boolean).map(s => db.prepare(s)));
  // v8: عمود صلاحيات الصفحات والشركات لقواعد D1 القديمة
  const cols = await all(db, 'PRAGMA table_info(users)');
  if (!cols.some(c => c.name === 'scope')) await run(db, 'ALTER TABLE users ADD COLUMN scope TEXT');
  ready = true;
}

async function metaGet(db, key, def = null) {
  const r = await one(db, 'SELECT value FROM meta WHERE key=?', key);
  return r && r.value != null ? r.value : def;
}
const metaSet = (db, key, value) =>
  q(db, 'INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)', key, value == null ? null : String(value));

/** يحوّل state إلى صفوف: كل عنصر في كل مصفوفة/قاموس صف مستقل في جدول records. */
async function flatten(state) {
  const colls = [], rows = new Map();
  let ci = 0;
  for (const [name, val] of Object.entries(state)) {
    let kind, items;
    if (Array.isArray(val)) {
      kind = 'array'; items = [];
      const seen = new Set();
      val.forEach((item, i) => {
        const rid = item && typeof item === 'object' && !Array.isArray(item) ? item.id : undefined;
        let k = typeof rid === 'string' || Number.isInteger(rid) ? String(rid) : `#${i}`;
        if (seen.has(k)) k = `#${i}`;
        while (seen.has(k)) k += '_';
        seen.add(k);
        items.push([k, item]);
      });
    } else if (val && typeof val === 'object') {
      kind = 'object'; items = Object.entries(val);
    } else {
      kind = 'value'; items = [['_', val]];
    }
    colls.push([name, kind, ci++]);
    for (const [pos, [k, v]] of items.entries()) {
      const data = JSON.stringify(v === undefined ? null : v);
      rows.set(JSON.stringify([name, k]), [name, k, pos, data, await digest('SHA-1', data)]);
    }
  }
  return { colls, rows };
}

async function readState(db) {
  const [m, c, r] = await db.batch([
    db.prepare('SELECT key, value FROM meta'),
    db.prepare('SELECT name, kind FROM collections ORDER BY pos'),
    db.prepare('SELECT coll, k, data FROM records ORDER BY coll, pos'),
  ]);
  const meta = Object.fromEntries(m.results.map(x => [x.key, x.value]));
  const base = { rev: Number(meta.rev || 0), updatedAt: meta.updated_at ?? null, updatedBy: meta.updated_by ?? null, state: null };
  if (meta.has_state !== '1') return base;
  const kinds = {}, out = {};
  for (const { name, kind } of c.results) {
    kinds[name] = kind;
    out[name] = kind === 'array' ? [] : kind === 'object' ? {} : null;
  }
  for (const { coll, k, data } of r.results) {
    const v = JSON.parse(data), kd = kinds[coll];
    if (kd === 'array') out[coll].push(v);
    else if (kd === 'object') out[coll][k] = v;
    else if (kd === 'value') out[coll] = v;
  }
  base.state = out;
  return base;
}

// يقسّم الصفوف إلى دفعات JSON تُكتب كل دفعة بجملة واحدة عبر json_each
function chunks(list) {
  const out = []; let cur = [], len = 0;
  for (const item of list) {
    const n = JSON.stringify(item).length;
    if (cur.length && len + n > CHUNK) { out.push(cur); cur = []; len = 0; }
    cur.push(item); len += n;
  }
  if (cur.length) out.push(cur);
  return out.map(c => JSON.stringify(c));
}

/** يكتب الفروق فقط في معاملة واحدة (batch). تفشل كلها إذا تغيّر rev عن expectRev أثناء الكتابة. */
async function writeState(db, st, rev, by, at, expectRev) {
  const { colls, rows } = await flatten(st);
  const old = new Map((await all(db, 'SELECT coll, k, pos, h FROM records')).map(r => [JSON.stringify([r.coll, r.k]), r]));
  const dels = [...old.keys()].filter(k => !rows.has(k)).map(k => JSON.parse(k));
  const puts = [...rows].filter(([key, [, , pos, , h]]) => { const o = old.get(key); return !o || o.pos !== pos || o.h !== h; }).map(([, r]) => r);
  const s = [q(db, "INSERT INTO guard(ok) SELECT 0 WHERE (SELECT value FROM meta WHERE key='rev') <> ?", String(expectRev))];
  for (const j of chunks(dels))
    s.push(q(db, "DELETE FROM records WHERE (coll, k) IN (SELECT json_extract(value,'$[0]'), json_extract(value,'$[1]') FROM json_each(?))", j));
  for (const j of chunks(puts))
    s.push(q(db, `INSERT OR REPLACE INTO records(coll, k, pos, data, h)
      SELECT json_extract(value,'$[0]'), json_extract(value,'$[1]'), json_extract(value,'$[2]'), json_extract(value,'$[3]'), json_extract(value,'$[4]')
      FROM json_each(?)`, j));
  s.push(db.prepare('DELETE FROM collections'));
  for (const j of chunks(colls))
    s.push(q(db, "INSERT INTO collections(name, kind, pos) SELECT json_extract(value,'$[0]'), json_extract(value,'$[1]'), json_extract(value,'$[2]') FROM json_each(?)", j));
  s.push(metaSet(db, 'rev', rev), metaSet(db, 'updated_at', at), metaSet(db, 'updated_by', by), metaSet(db, 'has_state', '1'));
  await db.batch(s);
}

async function saveState(db, st, username, baseRev, restore) {
  const cur = Number(await metaGet(db, 'rev', '0'));
  const conflict = async () => {
    const [r, by] = await Promise.all([metaGet(db, 'rev', '0'), metaGet(db, 'updated_by')]);
    return new ApiError(409, 'تعدّلت البيانات من مستخدم آخر', { rev: Number(r), by });
  };
  if (!restore && baseRev !== cur) throw await conflict();
  try {
    await writeState(db, st, cur + 1, username, nowIso(), cur);
  } catch (e) {
    if (/CHECK constraint/i.test(String(e && e.message))) throw await conflict();
    throw e;
  }
  return cur + 1;
}

// ---------- كلمات المرور والجلسات ----------
async function hashPw(pw, salt, iters) {
  const key = await crypto.subtle.importKey('raw', enc.encode(pw), 'PBKDF2', false, ['deriveBits']);
  return hex(await crypto.subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt, iterations: iters }, key, 256));
}

async function makeCred(pw, iter) {
  const salt = rand(16);
  return { salt: hex(salt), hash: await hashPw(pw, salt, iter), iter };
}

function sameStr(a, b) {
  if (a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

async function checkPw(u, pw) {
  if (u.iter > MAX_ITER)  // حسابات منقولة من server.py بـ 200 ألف تكرار — تُعاد كلمة مرورها بـ set_password.py
    throw new ApiError(400, 'كلمة مرور هذا الحساب تحتاج إعادة تعيين بعد النقل إلى Cloudflare (set_password.py)');
  return sameStr(await hashPw(pw, unhex(u.salt), u.iter), u.hash);
}

const pub = u => ({ id: u.id, name: u.name, username: u.username, role: u.role, active: Boolean(u.active), lastLogin: u.last_login, createdAt: u.created_at, scope: userScope(u, true) });

// ---------- v8: صلاحيات أدق — صفحات وشركات لكل مستخدم (مطابقة لـ server.py) ----------
const PAGES = ['dashboard', 'companies', 'employees', 'attendance', 'payroll', 'loans', 'cash', 'settlements', 'partners', 'profits', 'reports', 'settings'];
const PAGE_KEYS = {
  companies: ['companies'], employees: ['employees'], attendance: ['attendance'],
  payroll: ['payroll', 'loans', 'cash'],
  loans: ['loans', 'cash', 'transfers', 'interLoans', 'interRepays'],
  cash: ['cash', 'revenues', 'expenses', 'loans', 'transfers', 'partnerPayments', 'interLoans', 'interRepays'],
  settlements: ['partnerPayments', 'partnerAdjustments', 'cash', 'settlements'],
  partners: ['partnerPayments', 'partnerAdjustments', 'cash'],
  settings: ['settings'],
};
const KEY_LABELS = { companies: 'الشركات', employees: 'الموظفين', attendance: 'الحضور', payroll: 'المرتبات', loans: 'السلف', cash: 'الخزينة', revenues: 'الإيرادات', expenses: 'المصروفات', transfers: 'التحويلات', partnerPayments: 'مدفوعات الشركاء', partnerAdjustments: 'مبالغ الشركاء', settings: 'الإعدادات', interLoans: 'السلف بين الشركات', interRepays: 'سداد السلف بين الشركات' };
const CO_FIELDS = ['companyId', 'fromCompanyId', 'toCompanyId'];
const isObj = v => v && typeof v === 'object' && !Array.isArray(v);
const canon = v => JSON.stringify(v, (k, x) => isObj(x) ? Object.fromEntries(Object.keys(x).sort().map(n => [n, x[n]])) : x);

function userScope(u, raw = false) {
  let s = null;
  try { s = JSON.parse(u.scope || 'null'); } catch { s = null; }
  if (!isObj(s) || (!(s.pages && s.pages.length) && !(s.companies && s.companies.length))) return null;
  if (u.role === 'admin' && !raw) return null;
  return { pages: (s.pages && s.pages.length) ? s.pages : null, companies: (s.companies && s.companies.length) ? s.companies : null };
}
function cleanScope(v) {
  if (v == null) return null;
  if (!isObj(v)) throw new ApiError(400, 'صلاحيات غير صالحة');
  const pages = (Array.isArray(v.pages) ? v.pages : []).filter(p => PAGES.includes(p));
  const cos = (Array.isArray(v.companies) ? v.companies : []).filter(x => typeof x === 'string' && x).map(x => x.slice(0, 80)).slice(0, 100);
  if (!pages.length && !cos.length) return null;
  return JSON.stringify({ pages: pages.length ? pages : null, companies: cos.length ? cos : null });
}
function visible(coll, it, cos, username) {
  if (coll === 'companies') return isObj(it) && cos.includes(it.id);
  if (coll === 'audit') return isObj(it) && it.by === username;
  if (!isObj(it)) return true;
  return CO_FIELDS.every(f => !it[f] || cos.includes(it[f]));
}
const empIds = (emps, cos) => new Set((emps || []).filter(e => isObj(e) && cos.includes(e.companyId)).map(e => e.id));
const pick = (o, keep) => Object.fromEntries(Object.entries(o || {}).filter(([e]) => keep(e)));

function scopeFilter(st, scope, username) {
  const cos = scope && scope.companies;
  if (!st || !cos) return st;
  const emp = empIds(st.employees, cos), out = {};
  for (const [k, v] of Object.entries(st)) {
    if (k === 'attendance' && isObj(v)) out[k] = Object.fromEntries(Object.entries(v).map(([mk, row]) => [mk, isObj(row) ? pick(row, e => emp.has(e)) : row]));
    else if (k === 'payroll' && isObj(v)) out[k] = Object.fromEntries(Object.entries(v).map(([mk, p]) => [mk, isObj(p) ? { ...p, items: pick(p.items, e => emp.has(e)) } : p]));
    else if (Array.isArray(v)) out[k] = v.filter(it => visible(k, it, cos, username));
    else out[k] = v;
  }
  return out;
}

function scopeMerge(old, nw, scope, username) {
  const cos = scope && scope.companies;
  if (!cos || !old) return nw;
  const deny = () => new ApiError(403, 'لا تملك صلاحية على هذه الشركة');
  const res = {};
  for (const k of [...Object.keys(old), ...Object.keys(nw).filter(k => !(k in old))]) {
    const ov = old[k], nv = nw[k];
    if (!(k in nw)) res[k] = ov;
    else if (Array.isArray(ov) && Array.isArray(nv)) {
      const byId = new Map(), noId = [];
      for (const it of nv) {
        if (!visible(k, it, cos, username)) throw deny();
        const i = isObj(it) ? it.id : undefined;
        if ((typeof i === 'string' || Number.isInteger(i)) && !byId.has(i)) byId.set(i, it); else noId.push(it);
      }
      const out = [], used = new Set();
      for (const it of ov) {
        const i = isObj(it) ? it.id : undefined;
        if (visible(k, it, cos, username)) { if (byId.has(i) && !used.has(i)) { out.push(byId.get(i)); used.add(i); } }
        else { if (byId.has(i)) throw deny(); out.push(it); }
      }
      for (const [i, it] of byId) if (!used.has(i)) out.push(it);
      res[k] = out.concat(noId);
    } else res[k] = nv;
  }
  const empNew = empIds(res.employees, cos), empOld = empIds(old.employees, cos);
  for (const k of ['attendance', 'payroll']) {
    const ov = old[k], nv = nw[k];
    if (!isObj(ov) || !isObj(nv)) continue;
    const out = {};
    for (const mk of [...Object.keys(ov), ...Object.keys(nv).filter(m => !(m in ov))]) {
      const o = isObj(ov[mk]) ? ov[mk] : {}, n = isObj(nv[mk]) ? nv[mk] : {};
      if (k === 'attendance') {
        if (Object.keys(n).some(e => !empNew.has(e))) throw deny();
        out[mk] = { ...pick(o, e => !empOld.has(e)), ...n };
      } else {
        const ni = n.items || {};
        if (Object.keys(ni).some(e => !empNew.has(e))) throw deny();
        out[mk] = { ...(mk in nv ? { ...o, ...n } : o), items: { ...pick(o.items, e => !empOld.has(e)), ...ni } };
      }
    }
    res[k] = out;
  }
  return res;
}

function scopePagesCheck(old, nw, scope) {
  const pages = scope && scope.pages;
  if (!pages || !old) return;
  const allowed = new Set(['audit', ...pages.flatMap(p => PAGE_KEYS[p] || [])]);
  for (const k of new Set([...Object.keys(old), ...Object.keys(nw)])) {
    const a = old[k], b = nw[k];
    if (allowed.has(k) || canon(a) === canon(b)) continue;
    if (k === 'settings' && isObj(a) && isObj(b) && canon({ ...a, lastBackupAt: null }) === canon({ ...b, lastBackupAt: null })) continue;
    throw new ApiError(403, `لا تملك صلاحية تعديل ${KEY_LABELS[k] || k}`);
  }
}
const validUsername = s => typeof s === 'string' && s.length >= 3 && s.length <= 30 && !/\s/.test(s);
const activeAdmins = async db => (await one(db, "SELECT COUNT(*) AS n FROM users WHERE role='admin' AND active=1")).n;
const userCount = async db => (await one(db, 'SELECT COUNT(*) AS n FROM users')).n;

function cookieToken(h) {
  for (const part of (h.get('cookie') || '').split(';')) {
    const [k, ...v] = part.trim().split('=');
    if (k === 'amanah_sid') return v.join('=');
  }
  return null;
}
const tokHash = tok => digest('SHA-256', tok);

function cookieHeader(value, secure, clear = false) {
  const s = clear ? 'amanah_sid=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict' : `amanah_sid=${value}; Path=/; HttpOnly; SameSite=Strict`;
  return { 'Set-Cookie': s + (secure ? '; Secure' : '') };
}

async function startSession(ctx, uid) {
  const tok = b64url(rand(32));
  await run(ctx.db, 'INSERT INTO sessions(token, uid, last) VALUES(?,?,?)', await tokHash(tok), uid, now());
  return cookieHeader(tok, ctx.secure);
}

async function sessionUser(ctx, touch = true) {
  const tok = cookieToken(ctx.h);
  if (!tok) return null;
  const th = await tokHash(tok), t = now();
  const r = await one(ctx.db, 'SELECT s.last AS s_last, u.* FROM sessions s JOIN users u ON u.id = s.uid WHERE s.token=?', th);
  if (!r) return null;
  if (t - r.s_last > IDLE || !r.active) {
    await run(ctx.db, 'DELETE FROM sessions WHERE token=?', th);
    return null;
  }
  if (touch) await run(ctx.db, 'UPDATE sessions SET last=? WHERE token=?', t, th);
  return r;
}

async function need(ctx, perm = null, touch = true) {
  const u = await sessionUser(ctx, touch);
  if (!u) throw new ApiError(401, 'سجّل الدخول أولًا');
  if (perm && !(PERMS[u.role] || []).includes(perm)) throw new ApiError(403, 'لا تملك الصلاحية لهذه العملية');
  return u;
}

// ---------- واجهة API ----------
async function apiRoute(ctx, method, path, d) {
  const db = ctx.db;
  if (path === '/api/health' && method === 'GET') { await one(db, 'SELECT 1'); return [200, { ok: true }]; }
  if (path === '/api/status' && method === 'GET') {
    const u = await sessionUser(ctx, false);
    return [200, { setup: (await userCount(db)) === 0, user: u ? pub(u) : null }];
  }
  if (path === '/api/setup' && method === 'POST') return firstSetup(ctx, d);
  if (path === '/api/login' && method === 'POST') return login(ctx, d);
  if (path === '/api/logout' && method === 'POST') {
    const tok = cookieToken(ctx.h);
    if (tok) await run(db, 'DELETE FROM sessions WHERE token=?', await tokHash(tok));
    return [200, { ok: true }, cookieHeader('', ctx.secure, true)];
  }
  if (path === '/api/ping' && method === 'POST') { await need(ctx); return [200, { ok: true }]; }
  if (path === '/api/rev' && method === 'GET') {
    await need(ctx, null, false);
    return [200, { rev: Number(await metaGet(db, 'rev', '0')), by: await metaGet(db, 'updated_by'), at: await metaGet(db, 'updated_at') }];
  }
  if (path === '/api/state' && method === 'GET') {
    const u = await need(ctx);
    const st = await readState(db);
    return [200, { rev: st.rev, state: scopeFilter(st.state, userScope(u), u.username) }];
  }
  if (path === '/api/state' && method === 'PUT') return putState(ctx, d);
  if (path === '/api/password' && method === 'POST') return changePassword(ctx, d);
  if (path === '/api/users' && method === 'GET') {
    await need(ctx, 'users');
    return [200, { users: (await all(db, 'SELECT * FROM users ORDER BY created_at, username')).map(pub) }];
  }
  if (path === '/api/users' && method === 'POST') return addUser(ctx, d);
  if (path.startsWith('/api/users/') && (method === 'PATCH' || method === 'DELETE'))
    return userItem(ctx, method, decodeURIComponent(path.split('/').pop()), d);
  throw new ApiError(404, 'غير موجود');
}

function checkNewUser(name, username, pw) {
  if (!name) throw new ApiError(400, 'أدخل الاسم');
  if (!validUsername(username)) throw new ApiError(400, 'اسم المستخدم من 3 إلى 30 حرفًا بدون مسافات');
  if (pw.length < MIN_PW) throw new ApiError(400, `كلمة المرور لا تقل عن ${MIN_PW} أحرف`);
}

async function firstSetup(ctx, d) {
  const name = String(d.name ?? '').trim(), username = String(d.username ?? '').trim().toLowerCase(), pw = String(d.password ?? '');
  checkNewUser(name, username, pw);
  const cred = await makeCred(pw, ctx.iter), uid = 'USR-' + hex(rand(5)), t = nowIso();
  const r = await run(ctx.db, `INSERT INTO users(id, name, username, role, active, salt, hash, iter, created_at, last_login)
    SELECT ?,?,?,?,?,?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM users)`,
    uid, name, username, 'admin', 1, cred.salt, cred.hash, cred.iter, t, t);
  if (!r.meta.changes) throw new ApiError(409, 'تم إنشاء المدير مسبقًا');
  const u = await one(ctx.db, 'SELECT * FROM users WHERE id=?', uid);
  return [200, { user: pub(u) }, await startSession(ctx, uid)];
}

async function failRow(db, ip, name) {
  const r = await one(db, 'SELECT n, until FROM login_fails WHERE ip=? AND username=?', ip, name);
  return r ? [r.n, r.until] : [0, 0];
}

async function bumpFail(db, ip, name, limit, lock, t) {
  let [n] = await failRow(db, ip, name), until = 0;
  n += 1;
  if (n >= limit) { n = 0; until = t + lock; }
  await run(db, 'INSERT OR REPLACE INTO login_fails(ip, username, n, until) VALUES(?,?,?,?)', ip, name, n, until);
}

async function login(ctx, d) {
  const db = ctx.db, ip = ctx.ip;
  const username = String(d.username ?? '').trim().toLowerCase(), pw = String(d.password ?? '');
  let u = await one(db, 'SELECT * FROM users WHERE username=?', username);
  const ukey = u ? username : '*', t = now();
  const uUntil = (await failRow(db, ip, ukey))[1], ipUntil = (await failRow(db, ip, '#ip'))[1];
  if (uUntil > t || ipUntil > t) {
    if (ipUntil <= t) await bumpFail(db, ip, '#ip', IP_MAX_FAILS, IP_LOCK_SECS, t);  // المحاولات أثناء القفل تُحتسب على الـ IP أيضًا
    throw new ApiError(429, `محاولات كثيرة. انتظر ${Math.floor(Math.max(uUntil, ipUntil) - t) + 1} ثانية`);
  }
  const ok = Boolean(u && u.active && await checkPw(u, pw));
  if (!(u && u.active)) await hashPw(pw, new Uint8Array(16), ctx.iter);  // موازنة الزمن
  if (!ok) {
    await bumpFail(db, ip, ukey, MAX_FAILS, LOCK_SECS, t);
    await bumpFail(db, ip, '#ip', IP_MAX_FAILS, IP_LOCK_SECS, t);
    throw new ApiError(401, u && !u.active ? 'هذا الحساب موقوف. راجع المدير.' : 'اسم المستخدم أو كلمة المرور غير صحيحة');
  }
  await db.batch([
    q(db, 'DELETE FROM login_fails WHERE ip=? AND username=?', ip, ukey),
    q(db, 'DELETE FROM login_fails WHERE n=0 AND until<?', t),
    q(db, 'DELETE FROM sessions WHERE last<?', t - IDLE),
    q(db, 'UPDATE users SET last_login=? WHERE id=?', nowIso(), u.id),
  ]);
  u = await one(db, 'SELECT * FROM users WHERE id=?', u.id);
  return [200, { user: pub(u) }, await startSession(ctx, u.id)];
}

async function putState(ctx, d) {
  const u = await need(ctx, 'write');
  let st = d.state;
  if (!st || typeof st !== 'object' || Array.isArray(st) || !Array.isArray(st.companies) || !Array.isArray(st.employees))
    throw new ApiError(400, 'بيانات غير صالحة');
  const restore = Boolean(d.restore);
  if (restore && !PERMS[u.role].includes('restore')) throw new ApiError(403, 'الاسترجاع للمدير فقط');
  const scope = userScope(u);
  if (scope) {
    if (restore) throw new ApiError(403, 'الاسترجاع للمدير فقط');
    const old = (await readState(ctx.db)).state;  // لو تغيّرت بعد القراءة يرفض saveState الحفظ بـ 409
    st = scopeMerge(old, st, scope, u.username);
    scopePagesCheck(old, st, scope);
  }
  // النسخ الاحتياطي في D1 تلقائي (Time Travel) — لا حاجة لـ make_backup هنا
  const rev = await saveState(ctx.db, st, u.username, d.baseRev, restore);
  return [200, { rev }];
}

async function changePassword(ctx, d) {
  const u = await need(ctx);
  const nw = String(d.new ?? '');
  if (nw.length < MIN_PW) throw new ApiError(400, `كلمة المرور الجديدة لا تقل عن ${MIN_PW} أحرف`);
  if (!await checkPw(u, String(d.old ?? ''))) throw new ApiError(400, 'كلمة المرور الحالية غير صحيحة');
  const cred = await makeCred(nw, ctx.iter);
  await run(ctx.db, 'UPDATE users SET salt=?, hash=?, iter=? WHERE id=?', cred.salt, cred.hash, cred.iter, u.id);
  return [200, { ok: true }];
}

async function addUser(ctx, d) {
  await need(ctx, 'users');
  const name = String(d.name ?? '').trim(), username = String(d.username ?? '').trim().toLowerCase(), pw = String(d.password ?? ''), role = d.role;
  if (!name) throw new ApiError(400, 'أدخل الاسم');
  if (!validUsername(username)) throw new ApiError(400, 'اسم المستخدم من 3 إلى 30 حرفًا بدون مسافات');
  if (!(role in ROLES)) throw new ApiError(400, 'دور غير صالح');
  if (pw.length < MIN_PW) throw new ApiError(400, `كلمة المرور لا تقل عن ${MIN_PW} أحرف`);
  const cred = await makeCred(pw, ctx.iter), scope = cleanScope(d.scope);
  try {
    await run(ctx.db, 'INSERT INTO users(id, name, username, role, active, salt, hash, iter, created_at, last_login, scope) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
      'USR-' + hex(rand(5)), name, username, role, 1, cred.salt, cred.hash, cred.iter, nowIso(), null, scope);
  } catch (e) {
    if (/UNIQUE/i.test(String(e && e.message))) throw new ApiError(409, 'اسم المستخدم مستخدم من قبل');
    throw e;
  }
  return [200, { ok: true }];
}

async function userItem(ctx, method, uid, d) {
  const db = ctx.db, me = await need(ctx, 'users');
  const u = await one(db, 'SELECT * FROM users WHERE id=?', uid);
  if (!u) throw new ApiError(404, 'المستخدم غير موجود');
  if (method === 'DELETE') {
    if (uid === me.id) throw new ApiError(400, 'لا يمكنك حذف حسابك');
    if (u.role === 'admin' && await activeAdmins(db) <= 1) throw new ApiError(400, 'لا يمكن حذف آخر مدير');
    await db.batch([q(db, 'DELETE FROM sessions WHERE uid=?', uid), q(db, 'DELETE FROM users WHERE id=?', uid)]);
    return [200, { ok: true }];
  }
  const role = d.role ?? u.role, active = 'active' in d ? Boolean(d.active) : Boolean(u.active);
  if (!(role in ROLES)) throw new ApiError(400, 'دور غير صالح');
  if (u.role === 'admin' && (role !== 'admin' || !active) && await activeAdmins(db) <= 1)
    throw new ApiError(400, 'لا يمكن إيقاف أو تخفيض آخر مدير');
  if (uid === me.id && !active) throw new ApiError(400, 'لا يمكنك إيقاف حسابك');
  const s = [];
  if (d.password) {
    if (String(d.password).length < MIN_PW) throw new ApiError(400, `كلمة المرور لا تقل عن ${MIN_PW} أحرف`);
    const cred = await makeCred(String(d.password), ctx.iter);
    s.push(q(db, 'UPDATE users SET salt=?, hash=?, iter=? WHERE id=?', cred.salt, cred.hash, cred.iter, uid));
  }
  const name = String(d.name ?? '').trim() || u.name;
  s.push(q(db, 'UPDATE users SET name=?, role=?, active=? WHERE id=?', name, role, active ? 1 : 0, uid));
  if ('scope' in d) {
    const sc = cleanScope(d.scope);
    if (sc !== (u.scope ?? null)) {
      s.push(q(db, 'UPDATE users SET scope=? WHERE id=?', sc, uid));
      // يعيد الدخول فيستلم بيانات صلاحياته الجديدة
      if (uid !== me.id && role !== 'admin') s.push(q(db, 'DELETE FROM sessions WHERE uid=?', uid));
    }
  }
  if (!active) s.push(q(db, 'DELETE FROM sessions WHERE uid=?', uid));
  await db.batch(s);
  return [200, { ok: true }];
}

// ---------- طبقة HTTP ----------
function secHeaders(secure) {
  const h = {
    'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY', 'Referrer-Policy': 'no-referrer',
    'Content-Security-Policy': "default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob:; connect-src 'self'; manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'",
  };
  if (secure) h['Strict-Transport-Security'] = 'max-age=31536000';
  return h;
}

function jsonResp(code, obj, secure, extra) {
  return new Response(JSON.stringify(obj), {
    status: code,
    headers: { ...secHeaders(secure), 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store', ...(extra || {}) },
  });
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url), path = url.pathname, method = req.method;
    const secure = url.protocol === 'https:';
    try {
      if (path.startsWith('/api/')) {
        if (method !== 'GET' && req.headers.get('x-requested-with') !== 'amanah') throw new ApiError(403, 'طلب مرفوض');
        let d = {};
        if (['POST', 'PUT', 'PATCH'].includes(method)) {
          if (Number(req.headers.get('content-length') || 0) > MAX_BODY) throw new ApiError(413, 'الحجم كبير جدًا');
          const text = await req.text();
          if (text.length > MAX_BODY) throw new ApiError(413, 'الحجم كبير جدًا');
          if (text) { try { d = JSON.parse(text); } catch { throw new ApiError(400, 'بيانات غير صالحة'); } }
        }
        if (!d || typeof d !== 'object' || Array.isArray(d)) throw new ApiError(400, 'بيانات غير صالحة');
        await ensureReady(env.DB);
        const ctx = {
          db: env.DB, h: req.headers, secure,
          ip: req.headers.get('cf-connecting-ip') || '0.0.0.0',
          iter: Math.min(Number(env.PW_ITER) || MAX_ITER, MAX_ITER),
        };
        const [code, obj, extra] = await apiRoute(ctx, method, path, d);
        return jsonResp(code, obj, secure, extra);
      }
      if (method !== 'GET' && method !== 'HEAD') throw new ApiError(405, 'غير مسموح');
      if (!STATIC.has(path))
        return new Response('Not found', { status: 404, headers: { ...secHeaders(secure), 'Content-Type': 'text/plain; charset=utf-8' } });
      const res = await env.ASSETS.fetch(new Request(new URL(path === '/' ? '/index.html' : path, url), { method, headers: req.headers }));
      const h = new Headers(res.headers);
      for (const [k, v] of Object.entries({ ...secHeaders(secure), 'Cache-Control': 'no-cache' })) h.set(k, v);
      return new Response(method === 'HEAD' ? null : res.body, { status: res.status, headers: h });
    } catch (e) {
      if (e instanceof ApiError) return jsonResp(e.code, e.body, secure);
      console.error('خطأ:', e && e.stack || e);
      return jsonResp(500, { error: 'خطأ في الخادم' }, secure);
    }
  },
};
