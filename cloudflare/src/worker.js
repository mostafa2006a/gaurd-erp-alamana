/* خادم مؤسسة الأمانة على Cloudflare Workers + D1 — نفس واجهة /api/ في server.py،
   فالواجهة (app.js / auth.js) تعمل كما هي بدون تعديل. */
import SCHEMA from '../schema.sql';
import * as V from './validation.js';
import * as M from './mfa.js';
import { isSecure, httpsUrl } from './https.js';

const VERSION = '10';
const ROLES = { admin: 'مدير', accountant: 'محاسب', viewer: 'مشاهدة' };
const PERMS = { admin: ['write', 'backup', 'restore', 'users'], accountant: ['write', 'backup'], viewer: [] };
const IDLE = 15 * 60, MIN_PW = 8, MAX_FAILS = 5, LOCK_SECS = 60;
const IP_MAX_FAILS = 20, IP_LOCK_SECS = 300;      // حد عام لكل عنوان IP عبر كل أسماء المستخدمين
const MFA_MAX_FAILS = 5, MFA_LOCK_SECS = 900;     // رمز التحقق: حد لكل حساب مهما تغيّر عنوان IP
const MAX_BODY = 30 * 1024 * 1024, SMALL_BODY = 64 * 1024;  // الكبير لحفظ البيانات فقط
const AUDIT_STATE_MAX = 1000;                    // أقصى عدد لسجل العمليات المعروض داخل البيانات
const ALERT_GAP = 600;                           // ثانية بين تنبيهين من نفس النوع
const MAX_ITER = 100000;                         // أقصى عدد تكرارات يسمح به PBKDF2 في Workers
const CHUNK = 300000;                            // أقصى طول JSON في جملة كتابة جماعية واحدة (حد D1 2MB)
const STATIC = new Set(['/', '/index.html', '/app.js', '/auth.js', '/style.css', '/logo.js', '/logo.png',
  // v8: الوضع الليلي + تثبيت كتطبيق (PWA)
  '/theme.js', '/pwa-install.js', '/sw.js', '/manifest.webmanifest',
  // v9: Excel + الميزات الجديدة
  '/xlsx.js', '/extras.js',
  // v10: رمز QR للتحقق بخطوتين
  '/qr.js',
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

function nowIso(at = new Date()) {  // وقت القاهرة بنفس شكل datetime.now().isoformat() في server.py
  const p = Object.fromEntries(new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Africa/Cairo', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
  }).formatToParts(at).map(x => [x.type, x.value]));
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
  if (!cols.some(c => c.name === 'mfa')) await run(db, 'ALTER TABLE users ADD COLUMN mfa TEXT');  // v10: التحقق بخطوتين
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

const PAIRS = "SELECT json_extract(value,'$[0]'), json_extract(value,'$[1]') FROM json_each(?)";

/** يتحقق من التعديلات ثم يكتب الفروق فقط ويسجّلها في سجل العمليات، كلها في معاملة واحدة (batch)
    تفشل بالكامل لو تغيّر rev أثناء الكتابة. مطابق لـ save_state في server.py. */
async function saveState(ctx, u, st, baseRev, restore, audit) {
  const db = ctx.db;
  let notes = [], fileAudit = null;
  if (restore) { fileAudit = st.audit; ({ state: st, notes } = V.cleanState(st)); }
  else { st = { ...st }; delete st.audit; }
  const [m, c, r] = await db.batch([
    db.prepare('SELECT key, value FROM meta'),
    db.prepare('SELECT name, kind FROM collections ORDER BY pos'),
    db.prepare('SELECT coll, k, pos, h FROM records ORDER BY coll, pos'),
  ]);
  const meta = Object.fromEntries(m.results.map(x => [x.key, x.value])), cur = Number(meta.rev || 0);
  const conflict = (rev, by) => new ApiError(409, 'تعدّلت البيانات من مستخدم آخر', { rev: Number(rev), by });
  if (!restore && baseRev !== cur) throw conflict(cur, meta.updated_by ?? null);
  const kinds = new Map(meta.has_state === '1' ? c.results.map(x => [x.name, x.kind]) : []);
  V.checkShape(st, kinds);
  const scope = userScope(u);
  if (scope && kinds.size) {
    const before = (await readState(db)).state;
    delete before.audit;
    st = { ...Object.fromEntries(Object.entries(before).filter(([k]) => !(k in st))), ...st };
    st = scopeMerge(before, st, scope, u.username);
    scopePagesCheck(before, st, scope);
  }
  // مجموعة لم ترسلها الواجهة أصلًا تبقى كما هي ولا تُحذف
  const keep = new Set(restore ? [] : [...kinds.keys()].filter(n => !(n in st) && n !== 'audit'));
  const flat = await flatten(st), rows = flat.rows, old = new Map(), auditOld = [];
  for (const x of r.results) {
    if (x.coll === 'audit') auditOld.push(x);
    else if (!keep.has(x.coll)) old.set(JSON.stringify([x.coll, x.k]), x);
  }
  const dels = [...old.keys()].filter(k => !rows.has(k)).map(k => JSON.parse(k));
  const puts = [...rows].filter(([key, [, , pos, , h]]) => { const o = old.get(key); return !o || o.pos !== pos || o.h !== h; });
  const touched = puts.filter(([key, v]) => !old.has(key) || old.get(key).h !== v[4]);
  // القيمة القديمة للصفوف المتغيرة فقط
  const was = new Map(), wanted = [...dels, ...touched.filter(([key]) => old.has(key)).map(([key]) => JSON.parse(key))];
  for (const j of chunks(wanted))
    for (const x of await all(db, `SELECT coll, k, data FROM records WHERE (coll, k) IN (${PAIRS})`, j)) was.set(JSON.stringify([x.coll, x.k]), JSON.parse(x.data));
  const changes = [...dels.map(([coll, k]) => ['-', coll, k, was.get(JSON.stringify([coll, k])), undefined]),
    ...touched.map(([key, v]) => [old.has(key) ? '~' : '+', v[0], v[1], was.get(key), JSON.parse(v[3])])];
  if (!restore) V.checkRows(changes, st, new Set([...old.values()].filter(x => x.k.startsWith('#')).map(x => x.coll)));
  let entries = auditEntries(restore ? fileAudit : audit, new Set(auditOld.map(x => x.k)), u.username, restore);
  if (restore && auditOld.length) entries = [];  // السجل الحالي لا يستبدله ملف
  const names = [...flat.colls.map(([n, k]) => [n, k]), ...[...kinds].filter(([n]) => keep.has(n)), ['audit', 'array']];
  if (!(restore || puts.length || dels.length || entries.length || JSON.stringify(names) !== JSON.stringify([...kinds])))
    return { rev: cur, notes };

  const s = [q(db, "INSERT INTO guard(ok) SELECT 0 WHERE (SELECT value FROM meta WHERE key='rev') <> ?", String(cur))];
  const pos = auditOld.length ? auditOld[auditOld.length - 1].pos + 1 : 0;
  const drop = auditOld.slice(0, Math.max(0, auditOld.length + entries.length - AUDIT_STATE_MAX)).map(x => ['audit', x.k]);
  const auditRows = await Promise.all(entries.map(async (e, i) => { const data = JSON.stringify(e); return ['audit', e.id, pos + i, data, await digest('SHA-1', data)]; }));
  for (const j of chunks([...dels, ...drop])) s.push(q(db, `DELETE FROM records WHERE (coll, k) IN (${PAIRS})`, j));
  for (const j of chunks([...puts.map(([, v]) => v), ...auditRows]))
    s.push(q(db, `INSERT OR REPLACE INTO records(coll, k, pos, data, h)
      SELECT json_extract(value,'$[0]'), json_extract(value,'$[1]'), json_extract(value,'$[2]'), json_extract(value,'$[3]'), json_extract(value,'$[4]')
      FROM json_each(?)`, j));
  s.push(db.prepare('DELETE FROM collections'));
  for (const j of chunks(names.map(([n, k], i) => [n, k, i])))
    s.push(q(db, "INSERT INTO collections(name, kind, pos) SELECT json_extract(value,'$[0]'), json_extract(value,'$[1]'), json_extract(value,'$[2]') FROM json_each(?)", j));
  s.push(metaSet(db, 'rev', cur + 1), metaSet(db, 'updated_at', nowIso()), metaSet(db, 'updated_by', u.username), metaSet(db, 'has_state', '1'));
  if (restore) {
    const count = Object.entries(st).map(([n, v]) => [n, Array.isArray(v) ? v.length : Object.keys(v).length])
      .filter(([n, k]) => V.COLL[n] && k).map(([n, k]) => `${V.COLL[n].label} ${k}`).join('، ');
    s.push(logStmt(ctx, u.username, 'استرجاع نسخة', count + (notes.length ? `\nقيم صُحِّحت أو أُهملت: ${notes.length}` : '')));
  } else {
    const said = [...new Set(entries.map(e => e.action))].join('، ').slice(0, 300);
    s.push(logStmt(ctx, u.username, 'حفظ بيانات', [said && `العملية: ${said}`, V.describe(changes, st)[1]].filter(Boolean).join('\n')));
  }
  try {
    await db.batch(s);
  } catch (e) {
    if (/CHECK constraint/i.test(String(e && e.message))) throw conflict(await metaGet(db, 'rev', '0'), await metaGet(db, 'updated_by'));
    throw e;
  }
  return { rev: cur + 1, notes };
}

/** يقبل من الواجهة وصف العملية فقط. المستخدم والوقت من الخادم، إلا في سجل ملف مسترجَع. */
function auditEntries(items, known, username, restore) {
  const out = [];
  for (const a of (Array.isArray(items) ? items : []).slice(-(restore ? AUDIT_STATE_MAX : 200))) {
    if (!isObj(a) || typeof a.id !== 'string' || !V.validId(a.id) || known.has(a.id)) continue;
    known.add(a.id);
    const meta = isObj(a.meta) && JSON.stringify(a.meta).length <= 2000 ? a.meta : {};
    out.push({
      id: a.id, at: restore ? V.plain(a.at, 40) : new Date().toISOString(), by: restore ? V.plain(a.by, 30) || null : username,
      action: V.plain(a.action, 120) || 'عملية', meta,
    });
  }
  return out;
}

// ---------- سجل العمليات والتنبيهات والتنظيف ----------
/** يكتبه الخادم وحده. لا تُكتب فيه كلمات مرور ولا رموز ولا محتوى الكوكي. */
const logStmt = (ctx, username, event, detail = null) =>
  q(ctx.db, 'INSERT INTO audit_log(at, username, ip, event, detail) VALUES(?,?,?,?,?)', nowIso(), username ?? null, ctx.ip, event, detail || null);
const logEvent = (ctx, username, event, detail) => logStmt(ctx, username, event, detail).run();

const issuer = env => env.ISSUER || 'Amanah Guard';
const auditDays = env => Number(env.AUDIT_DAYS) || 1826;  // 5 سنوات
const lastAlert = {};

/** يعيد null عند النجاح أو سبب الفشل. نص بسيط بدون أسماء أو مبالغ لأنه يخرج إلى خدمة خارجية. */
async function postAlert(url, text) {
  if (!/^https:\/\//.test(url) && !/^http:\/\/(127\.0\.0\.1|localhost):/.test(url)) return 'رابط التنبيه لازم يبدأ بـ https://';
  try {
    const r = await fetch(url, { method: 'POST', body: text, headers: { 'Content-Type': 'text/plain; charset=utf-8', 'User-Agent': 'amanah-guard' }, signal: AbortSignal.timeout(8000) });
    return r.ok ? null : `رد الخدمة ${r.status}`;
  } catch (e) { return `تعذر الإرسال (${e && e.name})`; }
}

/** تنبيه في الخلفية حتى لا يؤخر الطلب، وبحد أقصى تنبيه لكل نوع كل 10 دقائق. */
function alert(env, ec, kind, text) {
  const url = String(env.ALERT_URL || '').trim();
  if (!url || now() - (lastAlert[kind] || 0) < ALERT_GAP) return;
  lastAlert[kind] = now();
  ec.waitUntil(postAlert(url, `${issuer(env)}: ${text}`));
}

/** مرة في اليوم: يحذف ما انتهت مدته من سجل العمليات وعناوين IP والجلسات. */
async function purgeOld(ctx) {
  const db = ctx.db, today = nowIso().slice(0, 10);
  if (await metaGet(db, 'purged_on') === today) return;
  const limit = nowIso(new Date(Date.now() - auditDays(ctx.env) * 86400000));
  await db.batch([
    q(db, 'DELETE FROM audit_log WHERE at < ?', limit), q(db, 'DELETE FROM login_fails WHERE until < ?', now()),
    q(db, 'DELETE FROM sessions WHERE last < ?', now() - IDLE),
    q(db, "DELETE FROM records WHERE coll='audit' AND json_extract(data,'$.at') < ?", limit), metaSet(db, 'purged_on', today),
  ]);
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

const COMMON_PW = new Set(['12345678', '123456789', '1234567890', '87654321', '11223344', '12341234', '12344321', 'password', 'password1',
  'passw0rd', 'qwertyui', 'qwerty123', 'abcd1234', 'abc12345', '1q2w3e4r', 'admin123', 'admin1234', 'iloveyou']);

function checkNewPw(pw, username) {
  if (pw.length < MIN_PW) throw new ApiError(400, `كلمة المرور لا تقل عن ${MIN_PW} أحرف`);
  if (pw.length > 200) throw new ApiError(400, 'كلمة المرور أطول من المسموح');
  const low = pw.toLowerCase(), name = username.toLowerCase();
  if (COMMON_PW.has(low) || new Set(low).size < 4 || (name.length > 3 && low.includes(name)) || low.replace(/^[0-9!@#$%&*._-]+|[0-9!@#$%&*._-]+$/g, '') === name)
    throw new ApiError(400, 'كلمة المرور سهلة التخمين. اختر كلمة بدون اسم المستخدم أو أرقام متسلسلة');
}

async function checkPw(u, pw) {
  if (u.iter > MAX_ITER)  // حسابات منقولة من server.py بـ 200 ألف تكرار — تُعاد كلمة مرورها بـ set_password.py
    throw new ApiError(400, 'كلمة مرور هذا الحساب تحتاج إعادة تعيين بعد النقل إلى Cloudflare (set_password.py)');
  return M.sameStr(await hashPw(pw, unhex(u.salt), u.iter), u.hash);
}

const pub = u => ({ id: u.id, name: u.name, username: u.username, role: u.role, active: Boolean(u.active), lastLogin: u.last_login, createdAt: u.created_at, scope: userScope(u, true), mfa: Boolean((M.load(u.mfa) || {}).on) });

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
/** نص من الطلب. أي نوع آخر (قائمة، كائن، رقم) يُعامل كخانة فارغة. */
const field = (d, key) => (typeof d[key] === 'string' ? d[key] : '');

async function apiRoute(ctx, method, path, d) {
  const db = ctx.db;
  if (path === '/api/health' && method === 'GET') { await one(db, 'SELECT 1'); return [200, { ok: true, version: VERSION }]; }
  if (path === '/api/status' && method === 'GET') {
    const u = await sessionUser(ctx, false);
    return [200, { setup: (await userCount(db)) === 0, user: u ? pub(u) : null }];
  }
  if (path === '/api/setup' && method === 'POST') return firstSetup(ctx, d);
  if (path === '/api/login' && method === 'POST') return login(ctx, d);
  if (path === '/api/logout' && method === 'POST') {
    const tok = cookieToken(ctx.h), u = await sessionUser(ctx, false);
    if (tok) await run(db, 'DELETE FROM sessions WHERE token=?', await tokHash(tok));
    if (u) await logEvent(ctx, u.username, 'خروج');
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
  if (path === '/api/mfa/reset' && method === 'POST') return resetOwnMfa(ctx, d);
  if ((path === '/api/audit' || path.startsWith('/api/audit/')) && method === 'GET') return readAudit(ctx, path.slice(11));
  if (path === '/api/alert-test' && method === 'POST') return alertTest(ctx);
  if (path === '/api/users' && method === 'GET') {
    await need(ctx, 'users');
    return [200, { users: (await all(db, 'SELECT * FROM users ORDER BY created_at, username')).map(pub) }];
  }
  if (path === '/api/users' && method === 'POST') return addUser(ctx, d);
  if (path.startsWith('/api/users/') && (method === 'PATCH' || method === 'DELETE'))
    return userItem(ctx, method, path.split('/').pop(), d);
  throw new ApiError(404, 'غير موجود');
}

function checkNewUser(name, username, pw) {
  if (!name) throw new ApiError(400, 'أدخل الاسم');
  if (!validUsername(username)) throw new ApiError(400, 'اسم المستخدم من 3 إلى 30 حرفًا بدون مسافات');
  checkNewPw(pw, username);
}

async function firstSetup(ctx, d) {
  const name = field(d, 'name').trim().slice(0, 80), username = field(d, 'username').trim().toLowerCase(), pw = field(d, 'password');
  checkNewUser(name, username, pw);
  const cred = await makeCred(pw, ctx.iter), uid = 'USR-' + hex(rand(5)), t = nowIso();
  const r = await run(ctx.db, `INSERT INTO users(id, name, username, role, active, salt, hash, iter, created_at, last_login)
    SELECT ?,?,?,?,?,?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM users)`,
    uid, name, username, 'admin', 1, cred.salt, cred.hash, cred.iter, t, t);
  if (!r.meta.changes) throw new ApiError(409, 'تم إنشاء المدير مسبقًا');
  await logEvent(ctx, username, 'إنشاء المدير الأول');
  const u = await one(ctx.db, 'SELECT * FROM users WHERE id=?', uid);
  return [200, await mfaStep(ctx, u, {})];  // لا جلسة قبل تفعيل التحقق بخطوتين
}

async function failRow(db, ip, name) {
  const r = await one(db, 'SELECT n, until FROM login_fails WHERE ip=? AND username=?', ip, name);
  return r ? [r.n, r.until] : [0, 0];
}

/** يعيد true لو بدأ القفل بهذه المحاولة. */
async function bumpFail(db, ip, name, limit, lock, t) {
  let [n] = await failRow(db, ip, name), until = 0;
  n += 1;
  if (n >= limit) { n = 0; until = t + lock; }
  await run(db, 'INSERT OR REPLACE INTO login_fails(ip, username, n, until) VALUES(?,?,?,?)', ip, name, n, until);
  return until > 0;
}

async function locked(ctx, username, what) {
  await logEvent(ctx, username, 'قفل مؤقت', what);
  alert(ctx.env, ctx.ec, 'lock', `قفل مؤقت بعد ${what} كثيرة. راجع سجل العمليات في الإعدادات.`);
}

async function login(ctx, d) {
  const db = ctx.db, ip = ctx.ip;
  const username = field(d, 'username').trim().toLowerCase(), pw = field(d, 'password');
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
    const who = u ? username : null;  // اسم غير موجود قد يكون كلمة مرور كُتبت في الخانة الخطأ، فلا يُسجَّل
    await logEvent(ctx, who, 'محاولة دخول فاشلة', u ? null : 'اسم مستخدم غير موجود');
    const a = await bumpFail(db, ip, ukey, MAX_FAILS, LOCK_SECS, t), b = await bumpFail(db, ip, '#ip', IP_MAX_FAILS, IP_LOCK_SECS, t);
    if (a || b) await locked(ctx, who, 'محاولات دخول فاشلة');
    throw new ApiError(401, u && !u.active ? 'هذا الحساب موقوف. راجع المدير.' : 'اسم المستخدم أو كلمة المرور غير صحيحة');
  }
  const { how, ...step } = await mfaStep(ctx, u, d);
  if (step.mfa) return [200, step];  // كلمة المرور صحيحة، والجلسة لا تبدأ قبل رمز التحقق
  await db.batch([
    q(db, 'DELETE FROM login_fails WHERE ip=? AND username=?', ip, ukey),
    q(db, 'DELETE FROM login_fails WHERE n=0 AND until<?', t),
    q(db, 'DELETE FROM sessions WHERE last<?', t - IDLE),
    q(db, 'UPDATE users SET last_login=? WHERE id=?', nowIso(), u.id),
    logStmt(ctx, u.username, 'دخول', how),
  ]);
  u = await one(db, 'SELECT * FROM users WHERE id=?', u.id);
  try { await purgeOld(ctx); }
  catch (e) {  // التنظيف لا يمنع أحدًا من الدخول، ويُعاد مع الدخول التالي
    console.error('تعذر التنظيف اليومي:', e && e.message);
    alert(ctx.env, ctx.ec, 'purge', 'تعذر التنظيف اليومي لسجل العمليات. راجع الخادم.');
  }
  return [200, { user: pub(u), ...step }, await startSession(ctx, u.id)];
}

// ---------- التحقق بخطوتين ----------
/** يحفظ فقط لو لم تتغير القيمة منذ قراءتها، فلا يُستخدم الرمز نفسه مرتين في طلبين متزامنين. */
const setMfa = async (ctx, u, m) =>
  (await run(ctx.db, 'UPDATE users SET mfa=? WHERE id=? AND mfa IS ?', m ? JSON.stringify(m) : null, u.id, u.mfa ?? null)).meta.changes === 1;
const clearMfaFails = (ctx, u) => run(ctx.db, 'DELETE FROM login_fails WHERE ip=? AND username=?', '*', 'mfa:' + u.username);

async function mfaGuard(ctx, u) {
  const until = (await failRow(ctx.db, '*', 'mfa:' + u.username))[1];
  if (until > now()) throw new ApiError(429, `محاولات كثيرة لرمز التحقق. انتظر ${Math.floor((until - now()) / 60) + 1} دقيقة`);
}

async function mfaFail(ctx, u, mode) {
  const t = now();
  await logEvent(ctx, u.username, 'رمز تحقق غير صحيح');
  if (await bumpFail(ctx.db, '*', 'mfa:' + u.username, MFA_MAX_FAILS, MFA_LOCK_SECS, t)) await locked(ctx, u.username, 'محاولات رمز تحقق');
  await bumpFail(ctx.db, ctx.ip, '#ip', IP_MAX_FAILS, IP_LOCK_SECS, t);
  throw new ApiError(mode === 'reset' ? 400 : 401, `${mode === 'reset' ? 'كلمة المرور أو ' : ''}رمز التحقق غير صحيح. ساعة الخادم الآن ${nowIso().slice(11, 16)}؛ لو ساعة الهاتف مختلفة اضبطها ثم جرّب الرمز الجديد`, { mfa: mode });
}

/** يقبل رمز التطبيق مرة واحدة، أو رمز استرداد ثم يحذفه. يعيد وصف الطريقة. */
async function useCode(ctx, u, m, code, mode = 'code') {
  const step = await M.match(m.s, code, m.last || 0);
  let ok, how;
  if (step !== null) { ok = await setMfa(ctx, u, { ...m, last: step }); how = 'كلمة مرور ورمز تحقق'; }
  else {
    const h = await M.recoveryHash(code), codes = Array.isArray(m.codes) ? m.codes : [], left = codes.filter(x => !M.sameStr(x, h));
    ok = code.length === 10 && left.length < codes.length && await setMfa(ctx, u, { ...m, codes: left });
    how = `كلمة مرور ورمز استرداد (المتبقي ${left.length})`;
  }
  if (!ok) await mfaFail(ctx, u, mode);
  await clearMfaFails(ctx, u);
  return how;
}

/** المدير لازم له رمز تحقق دائمًا. يعيد {mfa: ...} لو الدخول يحتاج خطوة أخرى. */
async function mfaStep(ctx, u, d) {
  const m = M.load(u.mfa), active = Boolean(m && m.on);
  if (u.role !== 'admin' && !active) return { how: 'كلمة مرور' };
  await mfaGuard(ctx, u);
  const code = M.cleanCode(d.code);
  if (active) return code ? { how: await useCode(ctx, u, m, code) } : { mfa: 'code' };
  if (!code || !m) {
    // مفتاح جديد في كل عرض، فلا يفيد من رآه قبل أن يفعّله صاحب الحساب
    const secret = M.newSecret();
    if (!await setMfa(ctx, u, { s: secret })) throw new ApiError(409, 'أعد المحاولة');
    return { mfa: 'setup', secret, uri: M.uri(secret, u.username, issuer(ctx.env)) };
  }
  const step = await M.match(m.s, code);
  if (step === null) await mfaFail(ctx, u, 'setup');
  const [codes, hashes] = await M.newRecovery();
  if (!await setMfa(ctx, u, { s: m.s, on: 1, last: step, codes: hashes })) throw new ApiError(409, 'أعد المحاولة');
  await clearMfaFails(ctx, u);
  await logEvent(ctx, u.username, 'تفعيل التحقق بخطوتين');
  alert(ctx.env, ctx.ec, 'mfa', 'تم تفعيل التحقق بخطوتين لحساب مدير. لو لم تكن أنت، راجع سجل العمليات فورًا.');
  return { how: 'كلمة مرور ورمز تحقق', recovery: codes };
}

/** تغيير الهاتف: يحتاج كلمة المرور ورمزًا حاليًا (أو رمز استرداد)، ثم تفعيل جديد عند الدخول. */
async function resetOwnMfa(ctx, d) {
  const u = await need(ctx), m = M.load(u.mfa);
  if (!(m && m.on)) throw new ApiError(400, 'التحقق بخطوتين غير مفعّل لهذا الحساب');
  await mfaGuard(ctx, u);
  if (!await checkPw(u, field(d, 'password'))) await mfaFail(ctx, u, 'reset');
  await useCode(ctx, u, m, M.cleanCode(d.code), 'reset');
  await ctx.db.batch([q(ctx.db, 'UPDATE users SET mfa=NULL WHERE id=?', u.id), q(ctx.db, 'DELETE FROM sessions WHERE uid=?', u.id),
    logStmt(ctx, u.username, 'إعادة ضبط التحقق بخطوتين')]);
  return [200, { ok: true }, cookieHeader('', ctx.secure, true)];
}

async function readAudit(ctx, before) {
  await need(ctx, 'users');
  if (before && !/^[0-9]{1,15}$/.test(before)) throw new ApiError(400, 'بيانات غير صالحة');
  const rows = await all(ctx.db, 'SELECT id, at, username, ip, event, detail FROM audit_log WHERE id < ? ORDER BY id DESC LIMIT 101', before ? Number(before) : 1e15);
  return [200, { items: rows.slice(0, 100), more: rows.length > 100, days: auditDays(ctx.env) }];
}

async function alertTest(ctx) {
  const u = await need(ctx, 'users'), url = String(ctx.env.ALERT_URL || '').trim();
  if (!url) throw new ApiError(400, 'لم يُضبط رابط التنبيه بعد (ALERT_URL). الخطوات في docs/RELEASE-v10.md');
  const err = await postAlert(url, `${issuer(ctx.env)}: تجربة تنبيه. لو وصلتك هذه الرسالة فالتنبيهات تعمل. ${nowIso().slice(0, 16).replace('T', ' ')}`);
  await logEvent(ctx, u.username, 'تجربة تنبيه', err || 'تم الإرسال');
  if (err) throw new ApiError(502, err);
  return [200, { ok: true }];
}

async function putState(ctx, d) {
  const u = await need(ctx, 'write');
  const st = d.state;
  if (!st || typeof st !== 'object' || Array.isArray(st) || !Array.isArray(st.companies) || !Array.isArray(st.employees))
    throw new ApiError(400, 'بيانات غير صالحة');
  const restore = Boolean(d.restore);
  if (restore && (!PERMS[u.role].includes('restore') || userScope(u))) throw new ApiError(403, 'الاسترجاع للمدير فقط');
  // النسخ الاحتياطي في D1 تلقائي (Time Travel) — لا حاجة لـ make_backup هنا
  let res;
  try { res = await saveState(ctx, u, st, d.baseRev, restore, d.audit); }
  catch (e) { if (e.invalid) throw new ApiError(400, e.message); throw e; }
  if (!restore) return [200, { rev: res.rev }];
  alert(ctx.env, ctx.ec, 'restore', 'تم استرجاع نسخة احتياطية مكان البيانات الحالية. راجع سجل العمليات في الإعدادات.');
  return [200, { rev: res.rev, fixed: res.notes.length, notes: [...new Set(res.notes)].slice(0, 5) }];
}

/** ينهي جلسات المستخدم على كل الأجهزة، ما عدا الجهاز الحالي لو keepMine. */
async function endSessionsStmt(ctx, uid, keepMine) {
  const tok = keepMine ? cookieToken(ctx.h) : null;
  return q(ctx.db, 'DELETE FROM sessions WHERE uid=? AND token<>?', uid, tok ? await tokHash(tok) : '');
}

async function changePassword(ctx, d) {
  const u = await need(ctx);
  const nw = field(d, 'new');
  checkNewPw(nw, u.username);
  if (!await checkPw(u, field(d, 'old'))) throw new ApiError(400, 'كلمة المرور الحالية غير صحيحة');
  const cred = await makeCred(nw, ctx.iter);
  await ctx.db.batch([q(ctx.db, 'UPDATE users SET salt=?, hash=?, iter=? WHERE id=?', cred.salt, cred.hash, cred.iter, u.id),
    await endSessionsStmt(ctx, u.id, true), logStmt(ctx, u.username, 'تغيير كلمة المرور', 'أُنهيت الجلسات على باقي الأجهزة')]);
  return [200, { ok: true }];
}

async function addUser(ctx, d) {
  const me = await need(ctx, 'users');
  const name = field(d, 'name').trim().slice(0, 80), username = field(d, 'username').trim().toLowerCase(), pw = field(d, 'password'), role = d.role;
  if (!name) throw new ApiError(400, 'أدخل الاسم');
  if (!validUsername(username)) throw new ApiError(400, 'اسم المستخدم من 3 إلى 30 حرفًا بدون مسافات');
  if (typeof role !== 'string' || !Object.hasOwn(ROLES, role)) throw new ApiError(400, 'دور غير صالح');
  checkNewPw(pw, username);
  const cred = await makeCred(pw, ctx.iter), scope = cleanScope(d.scope);
  try {
    await run(ctx.db, 'INSERT INTO users(id, name, username, role, active, salt, hash, iter, created_at, last_login, scope) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
      'USR-' + hex(rand(5)), name, username, role, 1, cred.salt, cred.hash, cred.iter, nowIso(), null, scope);
  } catch (e) {
    if (/UNIQUE/i.test(String(e && e.message))) throw new ApiError(409, 'اسم المستخدم مستخدم من قبل');
    throw e;
  }
  await logEvent(ctx, me.username, 'إضافة مستخدم', `${username} — ${ROLES[role]}`);
  return [200, { ok: true }];
}

async function userItem(ctx, method, uid, d) {
  const db = ctx.db, me = await need(ctx, 'users');
  const u = await one(db, 'SELECT * FROM users WHERE id=?', uid);
  if (!u) throw new ApiError(404, 'المستخدم غير موجود');
  if (method === 'DELETE') {
    if (uid === me.id) throw new ApiError(400, 'لا يمكنك حذف حسابك');
    if (u.role === 'admin' && await activeAdmins(db) <= 1) throw new ApiError(400, 'لا يمكن حذف آخر مدير');
    await db.batch([q(db, 'DELETE FROM sessions WHERE uid=?', uid), q(db, 'DELETE FROM users WHERE id=?', uid),
      logStmt(ctx, me.username, 'حذف مستخدم', `${u.username} — ${ROLES[u.role] || u.role}`)]);
    return [200, { ok: true }];
  }
  const role = d.role ?? u.role, active = 'active' in d ? Boolean(d.active) : Boolean(u.active);
  if (typeof role !== 'string' || !Object.hasOwn(ROLES, role)) throw new ApiError(400, 'دور غير صالح');
  if (u.role === 'admin' && (role !== 'admin' || !active) && await activeAdmins(db) <= 1)
    throw new ApiError(400, 'لا يمكن إيقاف أو تخفيض آخر مدير');
  if (uid === me.id && !active) throw new ApiError(400, 'لا يمكنك إيقاف حسابك');
  if (d.resetMfa && uid === me.id) throw new ApiError(400, 'أعد ضبط حسابك من زر «التحقق بخطوتين» تحت اسمك');
  const s = [], did = [], mine = uid === me.id;
  if (d.password) {
    checkNewPw(field(d, 'password'), u.username);
    const cred = await makeCred(field(d, 'password'), ctx.iter);
    s.push(q(db, 'UPDATE users SET salt=?, hash=?, iter=? WHERE id=?', cred.salt, cred.hash, cred.iter, uid), await endSessionsStmt(ctx, uid, mine));
    did.push('كلمة مرور جديدة');
  }
  const name = field(d, 'name').trim().slice(0, 80) || u.name;
  if (name !== u.name) did.push('الاسم');
  if (role !== u.role) {
    did.push(`الدور من ${ROLES[u.role] || u.role} إلى ${ROLES[role]}`);
    s.push(await endSessionsStmt(ctx, uid, mine));  // من يصبح مديرًا يدخل من جديد برمز التحقق
  }
  if (active !== Boolean(u.active)) did.push(active ? 'تفعيل الحساب' : 'إيقاف الحساب');
  if (d.resetMfa) {
    s.push(q(db, 'UPDATE users SET mfa=NULL WHERE id=?', uid), await endSessionsStmt(ctx, uid, false));
    did.push('إعادة ضبط التحقق بخطوتين');
  }
  s.push(q(db, 'UPDATE users SET name=?, role=?, active=? WHERE id=?', name, role, active ? 1 : 0, uid));
  if ('scope' in d) {
    const sc = cleanScope(d.scope);
    if (sc !== (u.scope ?? null)) {
      s.push(q(db, 'UPDATE users SET scope=? WHERE id=?', sc, uid));
      did.push('الصفحات والشركات المسموحة');
      // يعيد الدخول فيستلم بيانات صلاحياته الجديدة
      if (uid !== me.id && role !== 'admin') s.push(q(db, 'DELETE FROM sessions WHERE uid=?', uid));
    }
  }
  if (!active) s.push(q(db, 'DELETE FROM sessions WHERE uid=?', uid));
  if (did.length) s.push(logStmt(ctx, me.username, 'تعديل مستخدم', `${u.username}: ${did.join('، ')}`));
  await db.batch(s);
  return [200, { ok: true }];
}

// ---------- طبقة HTTP ----------
function secHeaders(secure) {
  const h = {
    'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY', 'Referrer-Policy': 'no-referrer',
    'Content-Security-Policy': "default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob:; connect-src 'self'; manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'",
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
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
  async fetch(req, env, ec) {
    const url = new URL(req.url), path = url.pathname, method = req.method;
    const secure = isSecure(url, req.headers), better = httpsUrl(url, req.headers);
    if (better) {
      if (method !== 'GET' && method !== 'HEAD') return jsonResp(403, { error: 'استخدم https' }, false);
      return new Response(null, { status: 301, headers: { Location: better } });
    }
    try {
      if (path.startsWith('/api/')) {
        if (method !== 'GET' && req.headers.get('x-requested-with') !== 'amanah') throw new ApiError(403, 'طلب مرفوض');
        let d = {};
        if (['POST', 'PUT', 'PATCH'].includes(method)) {
          const cap = path === '/api/state' ? MAX_BODY : SMALL_BODY;
          if (Number(req.headers.get('content-length') || 0) > cap) throw new ApiError(413, 'الحجم كبير جدًا');
          const text = await req.text();
          if (text.length > cap) throw new ApiError(413, 'الحجم كبير جدًا');
          if (text) { try { d = JSON.parse(text); } catch { throw new ApiError(400, 'بيانات غير صالحة'); } }
        }
        if (!d || typeof d !== 'object' || Array.isArray(d)) throw new ApiError(400, 'بيانات غير صالحة');
        await ensureReady(env.DB);
        const ctx = {
          db: env.DB, h: req.headers, secure, env, ec,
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
      alert(env, ec, 'error', `خطأ غير متوقع في الخادم (${e && e.name}).`);
      return jsonResp(500, { error: 'خطأ في الخادم' }, secure);
    }
  },
};
