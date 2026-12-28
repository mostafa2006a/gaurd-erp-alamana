/* التحقق من بيانات العمل حسب rules.json ووصف التغييرات لسجل العمليات.
   مطابق لـ validation.py سطرًا بسطر: أي تعديل هنا لازم يتكرر هناك (tests/test_rules.py يقارن النتيجتين). */
import RULES from '../../rules.json' with { type: 'json' };

export const COLL = RULES.collections;
const WHY = RULES.why, STATUSES = RULES.statuses, DENY = new Set(RULES.idDeny);
const ID = new RegExp(RULES.id), ID_LOOSE = /^(?!__)[^\x00-\x1f<>"'&\\]{1,120}$/u;
const CTRL = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/, CTRL_ALL = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g;
const MONTH = /^(\d{4})-(0[1-9]|1[0-2])$/, DATE = /^(\d{4})-(\d{2})-(\d{2})$/, DAY = /^([1-9]|[12]\d|3[01])$/;
const ISO = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,9})?)?(Z|[+-]\d{2}:\d{2})?$/, NUM = /^-?\d{1,15}(\.\d{1,9})?$/;
const PAT = new Map();
const MISSING = undefined;  // JSON لا يحمل undefined، فهي تعني «لم تكن موجودة»

const isObj = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const own = (o, k) => (isObj(o) && Object.hasOwn(o, k) ? o[k] : MISSING);
const len = s => { let n = 0; for (const _ of s) n++; return n; };  // عدد الحروف مثل Python لا وحدات UTF-16
const cut = (s, n) => (s.length <= n ? s : [...s].slice(0, n).join(''));
const isId = v => typeof v === 'string' || Number.isInteger(v);

export class Invalid extends Error {
  constructor(path, why, p = {}) {
    super(why);
    const text = WHY[why].replace(/\{(\w+)\}/g, (_, k) => p[k]);
    this.message = `قيمة غير صالحة — ${where(path)}: ${text}`;
    this.invalid = true;
  }
}

function where(path) {
  const spec = path.length ? own(COLL, String(path[0])) : undefined;
  const out = [spec ? spec.label : cut(String(path[0] ?? ''), 40)];
  let node = spec;
  for (const part of path.slice(1)) {
    const n = node || {};
    if (n.fields && n.kind !== 'array') {
      node = own(n.fields, String(part));
      out.push((node || {}).label || cut(String(part), 40));
    } else if (n.kind === 'array') node = { fields: n.fields };
    else if (n.t === 'list') { node = n.of; out.push(typeof part === 'number' ? `رقم ${part + 1}` : cut(String(part), 40)); }
    else { node = n.of; out.push(cut(String(part), 40)); }
  }
  return out.join('، ');
}

const isNum = v => typeof v === 'number' && Number.isFinite(v) && Math.abs(v) <= 1e15;
function validDate(s) {
  const m = DATE.exec(s);
  if (!m) return false;
  const y = +m[1], mo = +m[2], d = +m[3], t = new Date(Date.UTC(y, mo - 1, d));
  return y >= 1990 && y <= 2100 && t.getUTCMonth() === mo - 1 && t.getUTCDate() === d;
}
const validMonth = s => { const m = MONTH.exec(s); return Boolean(m) && +m[1] >= 1990 && +m[1] <= 2100; };
export const validId = v => ID.test(v) && !DENY.has(v);
const looseId = v => ID_LOOSE.test(v) && !DENY.has(v);

class Ctx {
  constructor(state) { this.state = state; this.cache = {}; }
  rows(name) { const v = own(this.state, name); return Array.isArray(v) ? v.filter(isObj) : []; }
  ids(name) {
    if (!this.cache[name]) {
      const rows = name === 'partners'
        ? this.rows('companies').flatMap(c => (Array.isArray(c.partners) ? c.partners : [])).filter(isObj) : this.rows(name);
      this.cache[name] = new Set(rows.filter(r => isId(r.id)).map(r => String(r.id)));
    }
    return this.cache[name];
  }
}

function checkKey(kind, k, ctx, path) {
  if (kind === 'month') { if (!validMonth(k)) throw new Invalid(path, 'month'); }
  else if (kind === 'day') { if (!DAY.test(k)) throw new Invalid(path, 'date'); }
  else if (kind === 'status') { if (!STATUSES.includes(k)) throw new Invalid(path, 'enum'); }
  else if (!ctx.ids(kind).has(k)) throw new Invalid(path, 'ref');
}

function check(spec, old, nw, ctx, path) {
  const t = spec.t;
  if (nw === null && spec.null) return;
  if (t === 'map' || t === 'obj') {
    if (!isObj(nw)) throw new Invalid(path, 'type');
    if (t === 'obj') return checkFields(spec.fields, old, nw, ctx, path);
    const cap = spec.max ?? RULES.maxRecords, keys = Object.keys(nw);
    if (keys.length > cap) throw new Invalid(path, 'many', { max: cap });
    for (const k of keys) {
      const was = own(old, k);
      if (was === MISSING) checkKey(spec.key, k, ctx, [...path, k]);
      check(spec.of, was, nw[k], ctx, [...path, k]);
    }
    return;
  }
  if (t === 'list') {
    if (!Array.isArray(nw)) throw new Invalid(path, 'type');
    if (nw.length > spec.max) throw new Invalid(path, 'many', { max: spec.max });
    const o = (Array.isArray(old) ? old : []).filter(x => isObj(x) && 'id' in x);
    const byId = new Map(o.filter(x => isId(x.id)).map(x => [x.id, x])), seen = new Set(), dupBefore = byId.size < o.length;
    nw.forEach((v, i) => {
      const rid = isObj(v) && isId(v.id) ? v.id : null;
      if (rid !== null && seen.has(rid) && !dupBefore) throw new Invalid(path, 'dup');
      seen.add(rid);
      check(spec.of, rid !== null ? byId.get(rid) : MISSING, v, ctx, [...path, i]);
    });
    return;
  }
  if (old !== MISSING && old === nw) return;  // ما لم يتغير لا يُفحص
  if (t === 'num') {
    if (!isNum(nw)) throw new Invalid(path, 'type');
    if (spec.int && !Number.isInteger(nw)) throw new Invalid(path, 'int');
    if (nw < spec.min || nw > spec.max) throw new Invalid(path, 'range', { min: fmt(spec.min), max: fmt(spec.max) });
    return;
  }
  if (t === 'bool') { if (typeof nw !== 'boolean') throw new Invalid(path, 'type'); return; }
  if (t === 'id' || t === 'ref') {
    if (!isId(nw)) throw new Invalid(path, 'type');
    if (!validId(String(nw))) throw new Invalid(path, 'id');
    if (t === 'ref' && !ctx.ids(spec.to).has(String(nw))) throw new Invalid(path, 'ref');
    return;
  }
  if (typeof nw !== 'string') throw new Invalid(path, 'type');
  if (t === 'str') {
    if (len(nw) > spec.max) throw new Invalid(path, 'long', { max: spec.max });
    if (len(nw.trim()) < (spec.min || 0)) throw new Invalid(path, 'empty');
    if (CTRL.test(nw)) throw new Invalid(path, 'chars');
    if (spec.pat) {
      if (!PAT.has(spec.pat)) PAT.set(spec.pat, new RegExp(spec.pat));
      if (!PAT.get(spec.pat).test(nw)) throw new Invalid(path, 'chars');
    }
  } else if (t === 'date') { if (!validDate(nw)) throw new Invalid(path, 'date'); }
  else if (t === 'month') { if (!validMonth(nw)) throw new Invalid(path, 'month'); }
  else if (t === 'iso') { if (!ISO.test(nw)) throw new Invalid(path, 'date'); }
  else if (t === 'enum') { if (!(spec.in === 'statuses' ? STATUSES : spec.in).includes(nw)) throw new Invalid(path, 'enum'); }
}

function checkFields(fields, old, nw, ctx, path) {
  for (const k of Object.keys(nw)) {
    const f = own(fields, k), was = own(old, k);
    if (!f) {
      if (was !== MISSING && JSON.stringify(was) === JSON.stringify(nw[k])) continue;  // حقل من إصدار قديم لم يتغير
      throw new Invalid([...path, k], 'unknown');
    }
    check(f, was, nw[k], ctx, [...path, k]);
  }
  for (const [k, f] of Object.entries(fields))
    if (f.req && !Object.hasOwn(nw, k) && (old === MISSING || own(old, k) !== MISSING)) throw new Invalid([...path, k], 'required');
}

const fmt = v => v.toLocaleString('en-US', { maximumFractionDigits: 9 });

/** كل مجموعة معروفة لازم تكون من نوعها الصحيح وفي حدود العدد. legacy: أسماء قديمة موجودة في القاعدة. */
export function checkShape(state, legacy = null) {
  if (legacy) for (const n of Object.keys(state)) if (!Object.hasOwn(COLL, n) && !legacy.has(n)) throw new Invalid([n], 'unknown');
  for (const [name, spec] of Object.entries(COLL)) {
    if (!Object.hasOwn(state, name)) continue;
    const v = state[name];
    if (spec.kind === 'array' ? !Array.isArray(v) : !isObj(v)) throw new Invalid([name], 'type');
    if ((Array.isArray(v) ? v.length : Object.keys(v).length) > RULES.maxRecords) throw new Invalid([name], 'many', { max: RULES.maxRecords });
  }
}

/** changes: [[op, coll, key, old, new]] للصفوف المتغيرة فقط، وop: + إضافة، ~ تعديل، - حذف. */
export function checkRows(changes, state, hadDups = new Set()) {
  const ctx = new Ctx(state);
  for (const [op, coll, k, old, nw] of changes) {
    const spec = own(COLL, coll);
    if (!spec) throw new Invalid([coll], 'unknown');
    if (op === '-') continue;
    const prev = op === '+' ? MISSING : old;
    if (spec.kind === 'array') {
      if (!isObj(nw)) throw new Invalid([coll, k], 'type');
      if (k.startsWith('#') && !hadDups.has(coll)) throw new Invalid([coll, k], 'dup');
      checkFields(spec.fields, prev, nw, ctx, [coll, k]);
      checkCross(spec, prev, nw, [coll, k]);
    } else if (spec.kind === 'object') {
      checkFields(Object.hasOwn(spec.fields, k) ? { [k]: spec.fields[k] } : {}, prev === MISSING ? MISSING : { [k]: prev }, { [k]: nw }, ctx, [coll]);
    } else {
      if (prev === MISSING) checkKey(spec.key, k, ctx, [coll, k]);
      check(spec.of, prev, nw, ctx, [coll, k]);
    }
  }
}

function checkCross(spec, old, nw, path) {
  const pair = spec.differ;
  if (pair && (old === MISSING || pair.some(f => old[f] !== nw[f])) && nw[pair[0]] === nw[pair[1]]) throw new Invalid(path, 'differ');
  const lst = spec.rates;
  if (lst && (old === MISSING || JSON.stringify(old[lst]) !== JSON.stringify(nw[lst])) &&
      (nw[lst] || []).reduce((t, p) => t + (p.rate || 0), 0) > 100.0001) throw new Invalid(path, 'rates');
}

/* ---------- الاسترجاع ---------- */
const defaultOf = spec => ({ num: 0, bool: false, map: {}, obj: {}, list: [] }[spec.t] ?? (spec.null ? null : ''));

function clean(spec, v, path, notes) {
  const t = spec.t;
  if (v === null && spec.null) return null;
  if (t === 'id' || t === 'ref') {
    if (!isId(v) || !looseId(String(v))) throw new Invalid(path, 'id');
    return v;
  }
  if (t === 'num') {
    if (isNum(v)) return v;
    if (typeof v === 'string' && NUM.test(v.trim())) { notes.push(where(path)); return Number(v); }
  } else if (t === 'bool') {
    if (typeof v === 'boolean') return v;
    if (v === 0 || v === 1) { notes.push(where(path)); return Boolean(v); }
  } else if (t === 'map') {
    if (isObj(v)) {
      const out = {};
      for (const [k, x] of Object.entries(v)) { if (looseId(k)) out[k] = clean(spec.of, x, [...path, k], notes); else notes.push(where(path)); }
      return out;
    }
  } else if (t === 'obj') {
    if (isObj(v)) return cleanFields(spec.fields, v, path, notes);
  } else if (t === 'list') {
    if (Array.isArray(v)) return v.slice(0, spec.max).map((x, i) => clean(spec.of, x, [...path, i], notes));
  } else {
    if (typeof v === 'boolean' || (v !== null && typeof v === 'object')) { notes.push(where(path)); return ''; }
    const c = cut(String(v ?? '').replace(CTRL_ALL, ''), t === 'str' ? 5000 : 40);
    if (c !== v) notes.push(where(path));
    return c;
  }
  notes.push(where(path));
  return defaultOf(spec);
}

function cleanFields(fields, v, path, notes) {
  const out = {};
  for (const [k, x] of Object.entries(v)) {
    if (Object.hasOwn(fields, k)) out[k] = clean(fields[k], x, [...path, k], notes);
    else notes.push(where([...path, k]));
  }
  for (const [k, f] of Object.entries(fields)) {
    if (!f.req || Object.hasOwn(out, k)) continue;
    if (f.t === 'id' || f.t === 'ref') throw new Invalid([...path, k], 'required');
    notes.push(where([...path, k]));
    out[k] = defaultOf(f);
  }
  return out;
}

/** نسخة نظيفة من ملف الاسترجاع + قائمة بما صُحِّح أو أُهمل. */
export function cleanState(state) {
  checkShape(state);
  const out = {}, notes = [];
  for (const [name, v] of Object.entries(state)) {
    if (name === 'audit') continue;
    const spec = own(COLL, name);
    if (!spec) notes.push(cut(name, 40));
    else if (spec.kind === 'array') {
      const seen = new Set();
      out[name] = v.map((r, i) => {
        if (!isObj(r)) throw new Invalid([name, i], 'type');
        const c = cleanFields(spec.fields, r, [name, i], notes);
        if (seen.has(String(c.id))) throw new Invalid([name, i], 'dup');
        seen.add(String(c.id));
        return c;
      });
    } else if (spec.kind === 'object') out[name] = cleanFields(spec.fields, v, [name], notes);
    else out[name] = clean({ t: 'map', of: spec.of }, v, [name], notes);
  }
  return { state: out, notes };
}

/* ---------- وصف التغييرات لسجل العمليات ---------- */
function show(spec, v, ctx) {
  if (v === MISSING || v === null || v === '') return 'فارغ';
  if (typeof v === 'boolean') return v ? 'نعم' : 'لا';
  if (spec.t === 'ref' && spec.to === 'companies') {
    const co = ctx.rows('companies').find(c => c.id === v);
    return co ? cut(String(co.name), 60) : cut(String(v), 80);
  }
  if (typeof v === 'number') return String(v);
  const s = (typeof v === 'string' ? v : JSON.stringify(v)).split(/\s+/).filter(Boolean).join(' ');
  return len(s) <= 80 ? s : cut(s, 80) + '…';
}
const join = (a, b) => (a ? `${a} ${b}` : String(b));

function leaves(spec, old, nw, ctx, label, out) {
  if (spec.quiet || JSON.stringify(old) === JSON.stringify(nw)) return;
  const t = spec.t;
  if (t === 'map' || t === 'obj') {
    const o = isObj(old) ? old : {}, n = isObj(nw) ? nw : {};
    for (const k of [...Object.keys(o), ...Object.keys(n).filter(k => !Object.hasOwn(o, k))]) {
      if (t === 'obj') {
        const f = own(spec.fields, k);
        if (f) leaves(f, own(o, k), own(n, k), ctx, join(label, f.label || k), out);
      } else leaves(spec.of, own(o, k), own(n, k), ctx, join(label, spec.key === 'day' ? `يوم ${k}` : k), out);
    }
  } else if (t === 'list') {
    const rows = v => new Map((Array.isArray(v) ? v : []).filter(isObj).map(x => [String(x.id), x])), o = rows(old), n = rows(nw);
    for (const k of new Set([...o.keys(), ...n.keys()])) leaves(spec.of, o.get(k), n.get(k), ctx, join(label, k), out);
  } else if (spec.pii) out.push(`${label} تغيّر`);
  else if (spec.noOld) out.push(`${label} أصبح: ${show(spec, nw, ctx)}`);
  else if (t !== 'id') out.push(`${label} من ${show(spec, old, ctx)} إلى ${show(spec, nw, ctx)}`);
}

const record = (spec, r, ctx) => Object.entries(spec.fields)
  .filter(([k, f]) => isObj(r) && Object.hasOwn(r, k) && r[k] !== '' && r[k] !== null && r[k] !== 0 && f.t !== 'id' && f.t !== 'list' && !f.pii && !f.quiet)
  .map(([k, f]) => `${f.label || k} ${show(f, r[k], ctx)}`).join('، ');

/** [[op, coll, key, old, new]] ← [عدد التغييرات، نص عربي سطر لكل تغيير]. */
export function describe(changes, state, limit = 30, chars = 4000) {
  const ctx = new Ctx(state), lines = [];
  let n = 0;
  for (const [op, coll, k, old, nw] of changes) {
    const spec = own(COLL, coll);
    if (!spec) { n++; lines.push(`${coll} ${k}`); continue; }
    if (spec.kind === 'array' && op !== '~') {
      n++;
      lines.push(`${op === '+' ? 'إضافة' : 'حذف'} — ${spec.label} ${k}: ${record(spec, op === '+' ? nw : old, ctx)}`.replace(/[: ]+$/, ''));
      continue;
    }
    const out = [], was = op === '+' ? MISSING : old, now = op === '-' ? MISSING : nw;
    let head = `${spec.label} ${k}`;
    if (spec.kind === 'array') leaves({ t: 'obj', fields: spec.fields }, old, nw, ctx, '', out);
    else if (spec.kind === 'object') {
      const f = own(spec.fields, k);
      head = spec.label;
      if (f) leaves(f, was, now, ctx, f.label || k, out);
    } else leaves(spec.of, was, now, ctx, '', out);
    n += out.length;
    for (const x of out) lines.push(`تعديل — ${head}: ${x}`);
  }
  let text = lines.slice(0, limit).join('\n');
  if (len(text) > chars) { text = cut(text, chars); const i = text.lastIndexOf('\n'); if (i >= 0) text = text.slice(0, i); }
  const shown = text ? text.split('\n').length : 0;
  if (lines.length > shown) text += `\n… و${lines.length - shown} تغيير آخر`;
  return [n, text];
}

/** نص بسطر واحد بدون رموز تحكم. */
export const plain = (v, n) => (typeof v === 'string' ? cut(v.replace(CTRL_ALL, '').split(/\s+/).filter(Boolean).join(' '), n) : '');
