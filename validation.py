"""التحقق من بيانات العمل على الخادم حسب rules.json، ووصف التغييرات لسجل العمليات.
النسخة المطابقة لـ Cloudflare: cloudflare/src/validation.js (نفس القواعد ونفس الرسائل).

- check_rows : عند الحفظ العادي. يفحص القيم الجديدة أو المتغيرة فقط، فالبيانات القديمة لا توقف العمل.
- clean_state: عند استرجاع نسخة. يصحّح الأنواع ويتجاهل الحقول المجهولة بدل رفض النسخة كلها،
               ويرفضها فقط لو فيها معرّفات تحمل رموزًا خطرة.
- describe   : يكتب ما تغيّر فعلًا بالعربي لسجل العمليات، بدون قيم البيانات الشخصية."""
import json, re
from datetime import date
from pathlib import Path

RULES = json.loads((Path(__file__).resolve().parent / 'rules.json').read_text(encoding='utf-8'))
COLL, WHY, STATUSES = RULES['collections'], RULES['why'], RULES['statuses']
_DENY = set(RULES['idDeny'])  # أسماء خاصة في JavaScript لا تصلح معرّفات
MISSING = object()
_ID = re.compile(RULES['id'])
_ID_LOOSE = re.compile(r'(?!__)[^\x00-\x1f<>"\'&\\]{1,120}')
_CTRL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
_MONTH = re.compile(r'(\d{4})-(0[1-9]|1[0-2])')
_DATE = re.compile(r'(\d{4})-(\d{2})-(\d{2})')
_ISO = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,9})?)?(Z|[+-]\d{2}:\d{2})?')
_NUM = re.compile(r'-?\d{1,15}(\.\d{1,9})?')
_DAY = re.compile(r'[1-9]|[12]\d|3[01]')
_PAT = {}


class Invalid(Exception):
    def __init__(self, path, why, **p):
        super().__init__(why)
        text = WHY[why].format(**p) if p else WHY[why]
        self.message = f'قيمة غير صالحة — {_where(path)}: {text}'


def _where(path):
    """[cash, CASH-1, expense] ← «الخزينة، المنصرف»"""
    spec = COLL.get(str(path[0])) if path else None
    out = [spec['label'] if spec else str(path[0] if path else '')[:40]]
    node = spec
    for part in path[1:]:
        fields = (node or {}).get('fields')
        if fields is not None and (node or {}).get('kind') != 'array':
            node = fields.get(str(part))
            out.append((node or {}).get('label') or str(part)[:40])
        elif (node or {}).get('kind') == 'array':
            node = {'fields': fields}
        elif (node or {}).get('t') == 'list':
            node = node.get('of')
            out.append(f'رقم {part + 1}' if isinstance(part, int) else str(part)[:40])
        else:
            node = (node or {}).get('of')
            out.append(str(part)[:40])
    return '، '.join(out)


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) <= 10 ** 15  # يستبعد NaN و Infinity أيضًا


def _valid_date(s):
    m = _DATE.fullmatch(s)
    if not m:
        return False
    try:
        return 1990 <= date(int(m[1]), int(m[2]), int(m[3])).year <= 2100
    except ValueError:
        return False


def _valid_month(s):
    m = _MONTH.fullmatch(s)
    return bool(m) and 1990 <= int(m[1]) <= 2100


class Ctx:
    """المعرّفات الموجودة في البيانات بعد التعديل، لفحص الإشارات بين السجلات."""

    def __init__(self, state):
        self.state, self._ids = state, {}

    def ids(self, name):
        if name not in self._ids:
            if name == 'partners':
                lists = [c.get('partners') for c in self.rows('companies')]
                rows = [p for x in lists if isinstance(x, list) for p in x if isinstance(p, dict)]
            else:
                rows = self.rows(name)
            self._ids[name] = {str(r['id']) for r in rows if isinstance(r.get('id'), (str, int))}
        return self._ids[name]

    def rows(self, name):
        v = self.state.get(name)
        return [r for r in v if isinstance(r, dict)] if isinstance(v, list) else []


def _check_key(kind, k, ctx, path):
    if kind == 'month':
        if not _valid_month(k):
            raise Invalid(path, 'month')
    elif kind == 'day':
        if not _DAY.fullmatch(k):
            raise Invalid(path, 'date')
    elif kind == 'status':
        if k not in STATUSES:
            raise Invalid(path, 'enum')
    elif k not in ctx.ids(kind):
        raise Invalid(path, 'ref')


def _check(spec, old, new, ctx, path):
    t = spec['t']
    if new is None and spec.get('null'):
        return
    if t in ('map', 'obj'):
        if not isinstance(new, dict):
            raise Invalid(path, 'type')
        o = old if isinstance(old, dict) else {}
        if t == 'map':
            cap = spec.get('max', RULES['maxRecords'])
            if len(new) > cap:
                raise Invalid(path, 'many', max=cap)
            for k, v in new.items():
                if k not in o:
                    _check_key(spec['key'], k, ctx, path + [k])
                _check(spec['of'], o.get(k, MISSING), v, ctx, path + [k])
            return
        _check_fields(spec['fields'], old, new, ctx, path)
        return
    if t == 'list':
        if not isinstance(new, list):
            raise Invalid(path, 'type')
        if len(new) > spec['max']:
            raise Invalid(path, 'many', max=spec['max'])
        o = old if isinstance(old, list) else []
        by_id = {x['id']: x for x in o if isinstance(x, dict) and isinstance(x.get('id'), (str, int))}
        seen, dup_before = set(), len(by_id) < sum(1 for x in o if isinstance(x, dict) and 'id' in x)
        for i, v in enumerate(new):
            rid = v.get('id') if isinstance(v, dict) and isinstance(v.get('id'), (str, int)) else None
            if rid is not None and rid in seen and not dup_before:
                raise Invalid(path, 'dup')
            seen.add(rid)
            _check(spec['of'], by_id.get(rid, MISSING) if rid is not None else MISSING, v, ctx, path + [i])
        return
    # قيمة مفردة: ما لم يتغير لا يُفحص
    if old is not MISSING and type(old) is type(new) and old == new:
        return
    if t == 'num':
        if not _is_num(new):
            raise Invalid(path, 'type')
        if spec.get('int') and new != int(new):
            raise Invalid(path, 'int')
        if not spec['min'] <= new <= spec['max']:
            raise Invalid(path, 'range', min=_n(spec['min']), max=_n(spec['max']))
        return
    if t == 'bool':
        if not isinstance(new, bool):
            raise Invalid(path, 'type')
        return
    if t in ('id', 'ref'):
        if isinstance(new, bool) or not isinstance(new, (str, int)):
            raise Invalid(path, 'type')
        if not valid_id(str(new)):
            raise Invalid(path, 'id')
        if t == 'ref' and str(new) not in ctx.ids(spec['to']):
            raise Invalid(path, 'ref')
        return
    if not isinstance(new, str):
        raise Invalid(path, 'type')
    if t == 'str':
        if len(new) > spec['max']:
            raise Invalid(path, 'long', max=spec['max'])
        if len(new.strip()) < spec.get('min', 0):
            raise Invalid(path, 'empty')
        if _CTRL.search(new):
            raise Invalid(path, 'chars')
        pat = spec.get('pat')
        if pat and not _PAT.setdefault(pat, re.compile(pat)).fullmatch(new):
            raise Invalid(path, 'chars')
    elif t == 'date':
        if not _valid_date(new):
            raise Invalid(path, 'date')
    elif t == 'month':
        if not _valid_month(new):
            raise Invalid(path, 'month')
    elif t == 'iso':
        if not _ISO.fullmatch(new):
            raise Invalid(path, 'date')
    elif t == 'enum':
        if new not in (STATUSES if spec['in'] == 'statuses' else spec['in']):
            raise Invalid(path, 'enum')


def _check_fields(fields, old, new, ctx, path):
    o = old if isinstance(old, dict) else {}
    for k, v in new.items():
        f = fields.get(k)
        if f is None:
            if k in o and _dump(o[k]) == _dump(v):
                continue  # حقل من إصدار قديم لم يتغير
            raise Invalid(path + [k], 'unknown')
        _check(f, o.get(k, MISSING), v, ctx, path + [k])
    for k, f in fields.items():
        if f.get('req') and k not in new and (old is MISSING or k in o):
            raise Invalid(path + [k], 'required')


def _dump(v):
    return json.dumps(v, ensure_ascii=False, separators=(',', ':'))


def _n(v):
    return f'{v:,}'


def container(spec):
    return list if spec['kind'] == 'array' else dict


def check_shape(state, legacy=None):
    """كل مجموعة معروفة لازم تكون من نوعها الصحيح وفي حدود العدد.
    legacy: مجموعات قديمة موجودة أصلًا في القاعدة تُترك كما هي، وأي اسم آخر مجهول يُرفض."""
    if legacy is not None:
        for name in state:
            if name not in COLL and name not in legacy:
                raise Invalid([name], 'unknown')
    for name, spec in COLL.items():
        if name not in state:
            continue
        if not isinstance(state[name], container(spec)):
            raise Invalid([name], 'type')
        if len(state[name]) > RULES['maxRecords']:
            raise Invalid([name], 'many', max=RULES['maxRecords'])


def check_rows(changes, state, had_dups=()):
    """changes: [(op, coll, key, old, new)] للصفوف المتغيرة فقط، وop: + إضافة، ~ تعديل، - حذف.
    had_dups: مجموعات كان فيها صفوف بلا معرّف مميز قبل هذا الحفظ (بيانات قديمة لا نوقفها)."""
    ctx = Ctx(state)
    for op, coll, k, old, new in changes:
        spec = COLL.get(coll)
        if spec is None:
            raise Invalid([coll], 'unknown')
        if op == '-':
            continue
        prev = MISSING if op == '+' else old
        if spec['kind'] == 'array':
            if not isinstance(new, dict):
                raise Invalid([coll, k], 'type')
            if k.startswith('#') and coll not in had_dups:
                raise Invalid([coll, k], 'dup')
            _check_fields(spec['fields'], prev, new, ctx, [coll, k])
            _check_cross(spec, prev, new, [coll, k])
        elif spec['kind'] == 'object':
            _check_fields({k: spec['fields'][k]} if k in spec['fields'] else {},
                          MISSING if prev is MISSING else {k: prev}, {k: new}, ctx, [coll])
        else:
            if prev is MISSING:
                _check_key(spec['key'], k, ctx, [coll, k])
            _check(spec['of'], prev, new, ctx, [coll, k])


def _check_cross(spec, old, new, path):
    pair = spec.get('differ')
    if pair and (old is MISSING or any(old.get(f) != new.get(f) for f in pair)) and new.get(pair[0]) == new.get(pair[1]):
        raise Invalid(path, 'differ')
    lst = spec.get('rates')
    if lst and (old is MISSING or _dump(old.get(lst)) != _dump(new.get(lst))) and \
            sum(p.get('rate', 0) for p in new.get(lst) or []) > 100.0001:
        raise Invalid(path, 'rates')


# ---------- الاسترجاع ----------
def _default(spec):
    return {'num': 0, 'bool': False, 'map': {}, 'obj': {}, 'list': []}.get(spec['t'], None if spec.get('null') else '')


def _clean(spec, v, path, notes):
    t = spec['t']
    if v is None and spec.get('null'):
        return None
    if t in ('id', 'ref'):
        if isinstance(v, bool) or not isinstance(v, (str, int)) or not _loose_id(str(v)):
            raise Invalid(path, 'id')
        return v
    if t == 'num':
        if _is_num(v):
            return v
        if isinstance(v, str) and _NUM.fullmatch(v.strip()):
            notes.append(_where(path))
            return float(v) if '.' in v else int(v)
    elif t == 'bool':
        if isinstance(v, bool):
            return v
        if v in (0, 1):
            notes.append(_where(path))
            return bool(v)
    elif t == 'map':
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                if _loose_id(k):
                    out[k] = _clean(spec['of'], x, path + [k], notes)
                else:
                    notes.append(_where(path))
            return out
    elif t == 'obj':
        if isinstance(v, dict):
            return _clean_fields(spec['fields'], v, path, notes)
    elif t == 'list':
        if isinstance(v, list):
            return [_clean(spec['of'], x, path + [i], notes) for i, x in enumerate(v[:spec['max']])]
    else:  # نصوص وتواريخ
        if isinstance(v, bool) or (v is not None and not isinstance(v, (str, int, float))):
            notes.append(_where(path))
            return ''
        s = '' if v is None else v if isinstance(v, str) else str(v)
        c = _CTRL.sub('', s)[:5000 if t == 'str' else 40]
        if c != v:
            notes.append(_where(path))
        return c
    notes.append(_where(path))
    return _default(spec)


def _clean_fields(fields, v, path, notes):
    out = {}
    for k, x in v.items():
        if k in fields:
            out[k] = _clean(fields[k], x, path + [k], notes)
        else:
            notes.append(_where(path + [k]))
    for k, f in fields.items():
        if f.get('req') and k not in out:
            if f['t'] in ('id', 'ref'):
                raise Invalid(path + [k], 'required')
            notes.append(_where(path + [k]))
            out[k] = _default(f)
    return out


def clean_state(state):
    """نسخة نظيفة من ملف الاسترجاع + قائمة بما صُحِّح أو أُهمل."""
    check_shape(state)
    out, notes = {}, []
    for name, v in state.items():
        if name == 'audit':
            continue
        spec = COLL.get(name)
        if spec is None:
            notes.append(str(name)[:40])
        elif spec['kind'] == 'array':
            rows, seen = [], set()
            for i, r in enumerate(v):
                if not isinstance(r, dict):
                    raise Invalid([name, i], 'type')
                r = _clean_fields(spec['fields'], r, [name, i], notes)
                if str(r['id']) in seen:
                    raise Invalid([name, i], 'dup')
                seen.add(str(r['id']))
                rows.append(r)
            out[name] = rows
        elif spec['kind'] == 'object':
            out[name] = _clean_fields(spec['fields'], v, [name], notes)
        else:
            out[name] = _clean({'t': 'map', 'of': spec['of']}, v, [name], notes)
    return out, notes


# ---------- وصف التغييرات لسجل العمليات ----------
def _show(spec, v, ctx):
    if v is MISSING or v is None or v == '':
        return 'فارغ'
    if isinstance(v, bool):
        return 'نعم' if v else 'لا'
    if spec.get('t') == 'ref' and spec.get('to') == 'companies':
        return next((str(c.get('name'))[:60] for c in ctx.rows('companies') if c.get('id') == v), str(v)[:80])
    if isinstance(v, float) and v == int(v):
        v = int(v)
    if isinstance(v, (int, float)):
        return str(v)
    s = v if isinstance(v, str) else _dump(v)
    s = ' '.join(s.split())
    return s if len(s) <= 80 else s[:80] + '…'


def _leaves(spec, old, new, ctx, label, out):
    """فروق القيم المفردة بين قيمتين، بأسماء عربية."""
    if spec.get('quiet') or _dump_or(old) == _dump_or(new):
        return
    t = spec['t']
    if t in ('map', 'obj'):
        o, n = (old if isinstance(old, dict) else {}), (new if isinstance(new, dict) else {})
        for k in list(o) + [k for k in n if k not in o]:
            if t == 'obj':
                f = spec['fields'].get(k)
                if f:
                    _leaves(f, o.get(k, MISSING), n.get(k, MISSING), ctx, _join(label, f.get('label') or k), out)
            else:
                key = f'يوم {k}' if spec['key'] == 'day' else k
                _leaves(spec['of'], o.get(k, MISSING), n.get(k, MISSING), ctx, _join(label, key), out)
    elif t == 'list':
        rows = lambda v: {str(x.get('id')): x for x in v if isinstance(x, dict)} if isinstance(v, list) else {}
        o, n = rows(old), rows(new)
        for k in list(o) + [k for k in n if k not in o]:
            _leaves(spec['of'], o.get(k, MISSING), n.get(k, MISSING), ctx, _join(label, k), out)
    elif spec.get('pii'):
        out.append(f'{label} تغيّر')
    elif spec.get('noOld'):
        out.append(f'{label} أصبح: {_show(spec, new, ctx)}')
    elif t != 'id':
        out.append(f'{label} من {_show(spec, old, ctx)} إلى {_show(spec, new, ctx)}')


def _join(a, b):
    return f'{a} {b}' if a else str(b)


def _dump_or(v):
    return None if v is MISSING else _dump(v)


def _record(spec, r, ctx):
    return '، '.join(f"{f.get('label') or k} {_show(f, r[k], ctx)}" for k, f in spec['fields'].items()
                     if isinstance(r, dict) and k in r and r[k] not in ('', None) and (r[k] != 0 or isinstance(r[k], bool)) and f['t'] not in ('id', 'list')
                     and not f.get('pii') and not f.get('quiet'))


def describe(changes, state, limit=30, chars=4000):
    """[(op, coll, key, old, new)] ← (عدد التغييرات، نص عربي سطر لكل تغيير)."""
    ctx, lines, n = Ctx(state), [], 0
    for op, coll, k, old, new in changes:
        spec = COLL.get(coll)
        if spec is None:
            n += 1
            lines.append(f'{coll} {k}')
            continue
        head = f"{spec['label']} {k}"
        if spec['kind'] == 'array' and op != '~':
            n += 1
            lines.append(f"{'إضافة' if op == '+' else 'حذف'} — {head}: {_record(spec, new if op == '+' else old, ctx)}".rstrip(': '))
            continue
        out = []
        if spec['kind'] == 'array':
            _leaves({'t': 'obj', 'fields': spec['fields']}, old, new, ctx, '', out)
        elif spec['kind'] == 'object':
            f = spec['fields'].get(k)
            head = spec['label']
            if f:
                _leaves(f, MISSING if op == '+' else old, MISSING if op == '-' else new, ctx, f.get('label') or k, out)
        else:
            _leaves(spec['of'], MISSING if op == '+' else old, MISSING if op == '-' else new, ctx, '', out)
        n += len(out)
        lines += [f'تعديل — {head}: {x}' for x in out]
    text = '\n'.join(lines[:limit])
    if len(text) > chars:
        text = text[:chars].rsplit('\n', 1)[0]
    shown = text.count('\n') + 1 if text else 0
    if len(lines) > shown:
        text += f'\n… و{len(lines) - shown} تغيير آخر'
    return n, text


# ---------- أدوات صغيرة ----------
def valid_id(v):
    return bool(_ID.fullmatch(v)) and v not in _DENY


def _loose_id(v):
    return bool(_ID_LOOSE.fullmatch(v)) and v not in _DENY


def plain(v, n):
    """نص بسطر واحد بدون رموز تحكم."""
    return ' '.join(_CTRL.sub('', v).split())[:n] if isinstance(v, str) else ''
