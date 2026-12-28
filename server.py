#!/usr/bin/env python3
"""خادم مؤسسة الأمانة v10 — قاعدة بيانات SQL (SQLite).
لا يحتاج أي مكتبات خارجية (Python 3.8+ فقط). يحتاج بجواره: validation.py و mfa.py و rules.json.

تشغيل مستقل (جهاز مكتب أو VPS):
  python server.py              ← شبكة المكتب (0.0.0.0:8765)
  python server.py --local      ← هذا الجهاز فقط (127.0.0.1)
  python server.py --port 9000  ← منفذ آخر

استضافة cPanel / Passenger: انظر passenger_wsgi.py (يستورد `application` من هنا).

متغيرات البيئة (اختيارية):
  AMANAH_DATA         مجلد قاعدة البيانات والنسخ الاحتياطية (الافتراضي: data بجوار الملف)
  AMANAH_PORT / PORT  المنفذ
  AMANAH_IDLE         خمول الجلسة بالثواني (900)
  AMANAH_BACKUP_EVERY أقل فاصل بين النسخ التلقائية بالثواني (600)
  AMANAH_BACKUP_KEEP  عدد النسخ المحفوظة (150)
  AMANAH_SECURE=1     إجبار علامة Secure على الكوكي (تلقائي عند HTTPS)
  AMANAH_TRUST_PROXY=1 الوثوق بعنوان IP القادم من وسيط (Cloudflare/nginx)
  AMANAH_ALERT_URL    رابط يستقبل التنبيهات التشغيلية (مثل https://ntfy.sh/اسم-سري-طويل)
  AMANAH_AUDIT_DAYS   مدة الاحتفاظ بسجل العمليات بالأيام (1826 = 5 سنوات)
  AMANAH_BACKUP_MB    أقصى حجم لكل النسخ التلقائية معًا (2000)، وتبقى آخر 30 نسخة دائمًا

الترقية من v5: ضع state.json و users.json داخل مجلد data وشغّل الخادم — يُنقلان تلقائيًا ويُتحقق من تطابقهما.
"""
import argparse, hashlib, hmac, json, os, secrets, socket, sqlite3, sys, threading, time, urllib.request
from datetime import date, datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import mfa as M
import validation as V

VERSION = '10'
BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get('AMANAH_DATA', BASE / 'data'))
DB_PATH = DATA / 'amanah.db'
BACKUPS = DATA / 'backups'
LEGACY_STATE, LEGACY_USERS = DATA / 'state.json', DATA / 'users.json'

STATIC = {'/': 'index.html', '/index.html': 'index.html', '/app.js': 'app.js',
          '/auth.js': 'auth.js', '/style.css': 'style.css',
          '/logo.js': 'logo.js', '/logo.png': 'logo.png',
          # v8: الوضع الليلي + تثبيت كتطبيق (PWA)
          '/theme.js': 'theme.js', '/pwa-install.js': 'pwa-install.js', '/sw.js': 'sw.js',
          # v9: Excel + الميزات الجديدة
          '/xlsx.js': 'xlsx.js', '/extras.js': 'extras.js',
          # v10: رمز QR للتحقق بخطوتين
          '/qr.js': 'qr.js',
          '/manifest.webmanifest': 'manifest.webmanifest',
          '/icons/icon-192.png': 'icons/icon-192.png', '/icons/icon-512.png': 'icons/icon-512.png',
          '/icons/maskable-512.png': 'icons/maskable-512.png', '/icons/apple-touch-icon.png': 'icons/apple-touch-icon.png'}
MIME = {'.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
        '.css': 'text/css; charset=utf-8', '.png': 'image/png',
        '.webmanifest': 'application/manifest+json; charset=utf-8'}
ROLES = {'admin': 'مدير', 'accountant': 'محاسب', 'viewer': 'مشاهدة'}
PERMS = {'admin': {'write', 'backup', 'restore', 'users'}, 'accountant': {'write', 'backup'}, 'viewer': set()}

IDLE = int(os.environ.get('AMANAH_IDLE', 15 * 60))
BACKUP_EVERY = int(os.environ.get('AMANAH_BACKUP_EVERY', 600))
BACKUP_KEEP = int(os.environ.get('AMANAH_BACKUP_KEEP', 150))
BACKUP_MB = int(os.environ.get('AMANAH_BACKUP_MB', 2000))
ITER, MIN_PW, MAX_FAILS, LOCK_SECS = 200_000, 8, 5, 60
IP_MAX_FAILS, IP_LOCK_SECS = 20, 300          # حد عام لكل عنوان IP عبر كل أسماء المستخدمين
MFA_MAX_FAILS, MFA_LOCK_SECS = 5, 900         # رمز التحقق: حد لكل حساب مهما تغيّر عنوان IP
MAX_BODY = 30 * 1024 * 1024                   # لحفظ البيانات فقط
SMALL_BODY = 64 * 1024                        # لباقي الطلبات
AUDIT_DAYS = int(os.environ.get('AMANAH_AUDIT_DAYS', 1826))
AUDIT_STATE_MAX = 1000                        # أقصى عدد لسجل العمليات المعروض داخل البيانات
ISSUER = os.environ.get('AMANAH_ISSUER', 'Amanah Guard')

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS users(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, username TEXT NOT NULL UNIQUE,
  role TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
  salt TEXT NOT NULL, hash TEXT NOT NULL, iter INTEGER NOT NULL,
  created_at TEXT, last_login TEXT);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, uid TEXT NOT NULL, last REAL NOT NULL);
CREATE TABLE IF NOT EXISTS login_fails(ip TEXT NOT NULL, username TEXT NOT NULL, n INTEGER NOT NULL, until REAL NOT NULL,
  PRIMARY KEY(ip, username));
CREATE TABLE IF NOT EXISTS collections(name TEXT PRIMARY KEY, kind TEXT NOT NULL, pos INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS records(
  coll TEXT NOT NULL, k TEXT NOT NULL, pos INTEGER NOT NULL, data TEXT NOT NULL, h TEXT NOT NULL,
  PRIMARY KEY(coll, k)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS records_order ON records(coll, pos);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, username TEXT, ip TEXT, event TEXT NOT NULL, detail TEXT);
"""

_init_lock = threading.Lock()
_ready = False


class ApiError(Exception):
    def __init__(self, code, msg, **more):
        super().__init__(msg)
        self.code, self.body = code, {'error': msg, **more}


# ---------- قاعدة البيانات ----------
# صلاحيات اتصال الطلبات (مكافئ «حساب التطبيق» في SQLite): قراءة وكتابة في جداول التطبيق فقط،
# وسجل العمليات إضافة وقراءة بدون تعديل أو حذف. إنشاء الجداول والصيانة باتصال منفصل خارج الطلبات.
RW_TABLES = {'meta', 'users', 'sessions', 'login_fails', 'collections', 'records'}
APPEND_TABLES = {'audit_log'}


def _authorize(action, a, b, dbname, source):
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_TRANSACTION):
        return sqlite3.SQLITE_OK
    if action in (sqlite3.SQLITE_READ, sqlite3.SQLITE_INSERT) and (a in RW_TABLES or a in APPEND_TABLES):
        return sqlite3.SQLITE_OK
    if action in (sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE) and a in RW_TABLES:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _private(path, mode):
    """على Linux: الملف لصاحبه فقط. على Windows تتولى صلاحيات المجلد ذلك."""
    if os.name == 'posix':
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def connect(restricted=False):
    DATA.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=30, isolation_level=None)
    c.row_factory = sqlite3.Row
    try:
        c.execute('PRAGMA journal_mode=WAL')
    except sqlite3.DatabaseError:
        pass
    c.execute('PRAGMA synchronous=NORMAL')
    if restricted:
        c.set_authorizer(_authorize)
    return c


def meta_get(c, key, default=None):
    r = c.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
    return r['value'] if r and r['value'] is not None else default


def meta_set(c, key, value):
    c.execute('INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)', (key, None if value is None else str(value)))


def ensure_ready():
    global _ready
    if _ready:
        return
    with _init_lock:
        if _ready:
            return
        c = connect()
        _private(DATA, 0o700)
        _private(DB_PATH, 0o600)
        try:
            c.executescript(SCHEMA)
            cols = [r['name'] for r in c.execute('PRAGMA table_info(users)')]
            if 'scope' not in cols:
                c.execute('ALTER TABLE users ADD COLUMN scope TEXT')  # v8: صلاحيات الصفحات والشركات
            if 'mfa' not in cols:
                c.execute('ALTER TABLE users ADD COLUMN mfa TEXT')  # v10: التحقق بخطوتين
            c.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('rev', '0')")
            c.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('schema', '1')")
            if LEGACY_STATE.exists() or LEGACY_USERS.exists():
                import_legacy(c, LEGACY_STATE, LEGACY_USERS)
        finally:
            c.close()
        _ready = True


def _hash_row(data):
    return hashlib.sha1(data.encode('utf-8')).hexdigest()  # nosec B324 — بصمة لمعرفة الصف الذي تغيّر، لا للأمان


def flatten(state):
    """يحوّل state إلى صفوف: كل عنصر في كل مصفوفة/قاموس صف مستقل في جدول records."""
    colls, rows = [], {}
    for ci, (name, val) in enumerate(state.items()):
        name = str(name)
        if isinstance(val, list):
            kind, items, seen = 'array', [], set()
            for i, item in enumerate(val):
                rid = item.get('id') if isinstance(item, dict) else None
                k = str(rid) if isinstance(rid, (str, int)) and not isinstance(rid, bool) else f'#{i}'
                if k in seen:
                    k = f'#{i}'
                while k in seen:
                    k += '_'
                seen.add(k)
                items.append((k, item))
        elif isinstance(val, dict):
            kind, items = 'object', [(str(k), v) for k, v in val.items()]
        else:
            kind, items = 'value', [('_', val)]
        colls.append((name, kind, ci))
        for pos, (k, v) in enumerate(items):
            data = json.dumps(v, ensure_ascii=False, separators=(',', ':'))
            rows[(name, k)] = (pos, data, _hash_row(data))
    return colls, rows


def _read_state(c):
    base = {'rev': int(meta_get(c, 'rev', '0')), 'updatedAt': meta_get(c, 'updated_at'),
            'updatedBy': meta_get(c, 'updated_by'), 'state': None}
    if meta_get(c, 'has_state') != '1':
        return base
    kinds = {r['name']: r['kind'] for r in c.execute('SELECT name, kind FROM collections ORDER BY pos')}
    out = {n: ([] if k == 'array' else {} if k == 'object' else None) for n, k in kinds.items()}
    for r in c.execute('SELECT coll, k, data FROM records ORDER BY coll, pos'):
        v, kd = json.loads(r['data']), kinds.get(r['coll'])
        if kd == 'array':
            out[r['coll']].append(v)
        elif kd == 'object':
            out[r['coll']][r['k']] = v
        elif kd == 'value':
            out[r['coll']] = v
    base['state'] = out
    return base


def load_state(c):
    c.execute('BEGIN')
    try:
        return _read_state(c)
    finally:
        c.execute('COMMIT')


def _write_state(c, st, rev, by, at):
    """يكتب state كاملة (للترقية من v5 فقط). الحفظ العادي في save_state."""
    colls, rows = flatten(st)
    c.execute('DELETE FROM records')
    c.executemany('INSERT INTO records(coll, k, pos, data, h) VALUES(?,?,?,?,?)', [(*key, *v) for key, v in rows.items()])
    _write_head(c, colls, rev, by, at)


def _write_head(c, colls, rev, by, at):
    c.execute('DELETE FROM collections')
    c.executemany('INSERT INTO collections(name, kind, pos) VALUES(?,?,?)', colls)
    meta_set(c, 'rev', rev)
    meta_set(c, 'updated_at', at)
    meta_set(c, 'updated_by', by)
    meta_set(c, 'has_state', '1')


def save_state(c, u, st, base_rev, restore=False, audit=None, ip=None):
    """يتحقق من التعديلات ثم يكتب الفروق فقط ويسجّلها في سجل العمليات، كلها في معاملة واحدة.
    audit: عمليات أعلنتها الواجهة (الاسم والوصف). اسم المستخدم والوقت يضعهما الخادم دائمًا."""
    notes, file_audit = [], None
    if restore:
        file_audit = st.get('audit')
        st, notes = V.clean_state(st)
    else:
        st = {k: v for k, v in st.items() if k != 'audit'}
    c.execute('BEGIN IMMEDIATE')
    try:
        cur = int(meta_get(c, 'rev', '0'))
        if not restore and base_rev != cur:
            raise ApiError(409, 'تعدّلت البيانات من مستخدم آخر', rev=cur, by=meta_get(c, 'updated_by'))
        kinds = {r['name']: r['kind'] for r in c.execute('SELECT name, kind FROM collections ORDER BY pos')} \
            if meta_get(c, 'has_state') == '1' else {}
        V.check_shape(st, kinds)
        scope = user_scope(u)
        if scope and kinds:
            before = _read_state(c)['state']
            before.pop('audit', None)
            st = {**{k: v for k, v in before.items() if k not in st}, **st}
            st = scope_merge(before, st, scope, u['username'])
            scope_pages_check(before, st, scope)
        # مجموعة لم ترسلها الواجهة أصلًا تبقى كما هي ولا تُحذف
        keep = set() if restore else {n for n in kinds if n not in st and n != 'audit'}
        colls, rows = flatten(st)
        old, audit_old = {}, []
        for r in c.execute('SELECT coll, k, pos, h FROM records ORDER BY coll, pos'):
            if r['coll'] == 'audit':
                audit_old.append((r['k'], r['pos']))
            elif r['coll'] not in keep:
                old[(r['coll'], r['k'])] = (r['pos'], r['h'])
        dels = [key for key in old if key not in rows]
        puts = [(key, v) for key, v in rows.items() if old.get(key) != (v[0], v[2])]
        changes = []
        for key in dels + [key for key, v in puts if key not in old or old[key][1] != v[2]]:
            was = json.loads(c.execute('SELECT data FROM records WHERE coll=? AND k=?', key).fetchone()['data']) if key in old else None
            now = json.loads(rows[key][1]) if key in rows else None
            changes.append(('-' if key not in rows else '~' if key in old else '+', key[0], key[1], was, now))
        if not restore:
            V.check_rows(changes, st, {coll for coll, k in old if k.startswith('#')})
        entries = _audit_entries(file_audit if restore else audit, {k for k, _ in audit_old}, u['username'], restore)
        if restore and audit_old:
            entries = []  # السجل الحالي لا يستبدله ملف
        names = colls + [(n, kinds[n], 0) for n in kinds if n in keep]
        colls = [(n, k, i) for i, (n, k, _) in enumerate(names + [('audit', 'array', 0)])]
        if not (restore or puts or dels or entries or [(n, k) for n, k, _ in colls] != list(kinds.items())):
            c.execute('ROLLBACK')
            return cur, notes
        c.executemany('DELETE FROM records WHERE coll=? AND k=?', dels)
        c.executemany('INSERT OR REPLACE INTO records(coll, k, pos, data, h) VALUES(?,?,?,?,?)', [(*key, *v) for key, v in puts])
        pos = audit_old[-1][1] + 1 if audit_old else 0
        for i, e in enumerate(entries):
            data = json.dumps(e, ensure_ascii=False, separators=(',', ':'))
            c.execute('INSERT INTO records(coll, k, pos, data, h) VALUES(?,?,?,?,?)', ('audit', e['id'], pos + i, data, _hash_row(data)))
        extra = len(audit_old) + len(entries) - AUDIT_STATE_MAX
        c.executemany('DELETE FROM records WHERE coll=? AND k=?', [('audit', k) for k, _ in audit_old[:max(0, extra)]])
        _write_head(c, colls, cur + 1, u['username'], now_iso())
        if restore:
            count = '، '.join(f"{V.COLL[n]['label']} {len(v)}" for n, v in st.items() if n in V.COLL and v)
            fixed = f'\nقيم صُحِّحت أو أُهملت: {len(notes)}' if notes else ''
            log_event(c, u['username'], ip, 'استرجاع نسخة', count + fixed)
        else:
            said = '، '.join(dict.fromkeys(e['action'] for e in entries))[:300]
            _, text = V.describe(changes, st)
            log_event(c, u['username'], ip, 'حفظ بيانات', '\n'.join(x for x in (f'العملية: {said}' if said else '', text) if x))
        c.execute('COMMIT')
        return cur + 1, notes
    except BaseException:
        if c.in_transaction:
            c.execute('ROLLBACK')
        raise


def _audit_entries(items, known, username, restore):
    """يقبل من الواجهة وصف العملية فقط. المستخدم والوقت من الخادم، إلا في سجل ملف مسترجَع."""
    out = []
    for a in (items if isinstance(items, list) else [])[-(AUDIT_STATE_MAX if restore else 200):]:
        if not isinstance(a, dict) or not isinstance(a.get('id'), str) or not V.valid_id(a['id']) or a['id'] in known:
            continue
        known.add(a['id'])
        try:
            meta = a.get('meta') if isinstance(a.get('meta'), dict) else {}
            if len(json.dumps(meta, ensure_ascii=False, allow_nan=False)) > 2000:
                meta = {}
        except ValueError:
            meta = {}
        at = datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
        by = username
        if restore:
            at, by = V.plain(a.get('at'), 40), V.plain(a.get('by'), 30) or None
        out.append({'id': a['id'], 'at': at, 'by': by, 'action': V.plain(a.get('action'), 120) or 'عملية', 'meta': meta})
    return out


# ---------- سجل العمليات والتنبيهات والتنظيف ----------
def log_event(c, username, ip, event, detail=None):
    """يكتبه الخادم وحده. لا تُكتب فيه كلمات مرور ولا رموز ولا محتوى الكوكي."""
    c.execute('INSERT INTO audit_log(at, username, ip, event, detail) VALUES(?,?,?,?,?)',
              (datetime.now().isoformat(timespec='seconds'), username, ip, event, detail or None))


_last_alert = {}
ALERT_GAP = 600  # ثانية بين تنبيهين من نفس النوع


def _post_alert(url, text):
    """يعيد None عند النجاح أو سبب الفشل. نص بسيط بدون أسماء أو مبالغ لأنه يخرج إلى خدمة خارجية."""
    if not (url.startswith('https://') or url.startswith(('http://127.0.0.1:', 'http://localhost:'))):
        return 'رابط التنبيه لازم يبدأ بـ https://'
    req = urllib.request.Request(url, data=text.encode('utf-8'), method='POST',
                                 headers={'Content-Type': 'text/plain; charset=utf-8', 'User-Agent': 'amanah-guard'})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:  # nosec B310 — الرابط من إعدادات الخادم ومقيّد بـ https أعلاه
            return None if 200 <= r.status < 300 else f'رد الخدمة {r.status}'
    except (OSError, ValueError) as e:
        return f'تعذر الإرسال ({type(e).__name__})'


def alert(kind, text):
    """تنبيه في الخلفية حتى لا يؤخر الطلب، وبحد أقصى تنبيه لكل نوع كل 10 دقائق."""
    url = os.environ.get('AMANAH_ALERT_URL', '').strip()
    if not url or time.time() - _last_alert.get(kind, 0) < ALERT_GAP:
        return
    _last_alert[kind] = time.time()
    threading.Thread(target=_post_alert, args=(url, f'{ISSUER}: {text}'), daemon=True).start()


def purge_old():
    """مرة في اليوم: يحذف ما انتهت مدته من سجل العمليات وعناوين IP والجلسات."""
    c = connect()
    try:
        today = date.today().isoformat()
        if meta_get(c, 'purged_on') == today:
            return
        limit = datetime.now() - timedelta(days=AUDIT_DAYS)
        c.execute('BEGIN IMMEDIATE')
        c.execute('DELETE FROM audit_log WHERE at < ?', (limit.isoformat(),))
        c.execute('DELETE FROM login_fails WHERE until < ?', (time.time(),))
        c.execute('DELETE FROM sessions WHERE last < ?', (time.time() - IDLE,))
        for r in c.execute("SELECT k, data FROM records WHERE coll='audit'").fetchall():
            row = json.loads(r['data'])
            if isinstance(row, dict) and str(row.get('at') or '9') < limit.isoformat():
                c.execute("DELETE FROM records WHERE coll='audit' AND k=?", (r['k'],))
        meta_set(c, 'purged_on', today)
        c.execute('COMMIT')
    finally:
        c.close()


def import_legacy(c, state_path, users_path):
    """ينقل state.json و users.json من v5 إلى SQL ويتحقق أن المحتوى متطابق قبل الاعتماد.
    يعيد ملخصًا، أو None إذا كانت القاعدة تحتوي بيانات سابقة (لا يكتب فوقها)."""
    users = (json.loads(Path(users_path).read_text(encoding='utf-8')).get('users', [])) if Path(users_path).exists() else []
    legacy = json.loads(Path(state_path).read_text(encoding='utf-8')) if Path(state_path).exists() else None
    c.execute('BEGIN IMMEDIATE')
    try:
        if c.execute('SELECT COUNT(*) FROM users').fetchone()[0] or meta_get(c, 'has_state') == '1':
            c.execute('ROLLBACK')
            return None
        for u in users:
            cred = u['cred']
            c.execute('INSERT INTO users(id, name, username, role, active, salt, hash, iter, created_at, last_login) VALUES(?,?,?,?,?,?,?,?,?,?)',
                      (u['id'], u['name'], u['username'], u['role'], 1 if u.get('active', True) else 0,
                       cred['salt'], cred['hash'], int(cred['iter']), u.get('createdAt'), u.get('lastLogin')))
        summary = {'users': len(users), 'rev': 0, 'collections': {}}
        if legacy and legacy.get('state') is not None:
            st = legacy['state']
            _write_state(c, st, int(legacy.get('rev', 0)), legacy.get('updatedBy'), legacy.get('updatedAt'))
            back = _read_state(c)
            if back['state'] != st or back['rev'] != int(legacy.get('rev', 0)):
                raise RuntimeError('فشل التحقق: البيانات بعد النقل لا تطابق الأصل')
            summary['rev'] = back['rev']
            summary['collections'] = {k: (len(v) if isinstance(v, (list, dict)) else 1) for k, v in st.items()}
        if c.execute('SELECT COUNT(*) FROM users').fetchone()[0] != len(users):
            raise RuntimeError('فشل التحقق: عدد المستخدمين غير مطابق')
        c.execute('COMMIT')
        return summary
    except BaseException:
        try:
            c.execute('ROLLBACK')
        except sqlite3.Error:
            pass
        raise


def make_backup(force=False):
    """نسخة احتياطية متسقة بواجهة SQLite الرسمية (آمنة أثناء الكتابة)."""
    if not DB_PATH.exists():
        return
    BACKUPS.mkdir(parents=True, exist_ok=True)
    _private(BACKUPS, 0o700)
    files = sorted(BACKUPS.glob('amanah_*.db'))
    if not force and files and time.time() - files[-1].stat().st_mtime < BACKUP_EVERY:
        return
    name = f"amanah_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
    tmp = BACKUPS / (name + '.tmp')
    src, dst = connect(), sqlite3.connect(str(tmp))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    _private(tmp, 0o600)
    os.replace(tmp, BACKUPS / name)
    total = 0
    for i, f in enumerate(sorted(BACKUPS.glob('amanah_*.db'), reverse=True)):  # الأحدث أولًا
        try:
            total += f.stat().st_size
            if i >= BACKUP_KEEP or (i >= 30 and total > BACKUP_MB * 1024 * 1024):
                f.unlink()
        except OSError:
            pass


def now_iso():
    return datetime.now().isoformat()


# ---------- كلمات المرور والجلسات ----------
def hash_pw(pw, salt, iters=ITER):
    return hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), salt, iters).hex()


COMMON_PW = {'12345678', '123456789', '1234567890', '87654321', '11223344', '12341234', '12344321', 'password', 'password1',
             'passw0rd', 'qwertyui', 'qwerty123', 'abcd1234', 'abc12345', '1q2w3e4r', 'admin123', 'admin1234', 'iloveyou'}


def check_new_pw(pw, username):
    if len(pw) < MIN_PW:
        raise ApiError(400, f'كلمة المرور لا تقل عن {MIN_PW} أحرف')
    if len(pw) > 200:
        raise ApiError(400, 'كلمة المرور أطول من المسموح')
    low, name = pw.lower(), username.lower()
    if low in COMMON_PW or len(set(low)) < 4 or (len(name) > 3 and name in low) or low.strip('0123456789!@#$%&*._-') == name:
        raise ApiError(400, 'كلمة المرور سهلة التخمين. اختر كلمة بدون اسم المستخدم أو أرقام متسلسلة')


def make_cred(pw):
    salt = secrets.token_bytes(16)
    return {'salt': salt.hex(), 'hash': hash_pw(pw, salt), 'iter': ITER}


def check_pw(u, pw):
    return hmac.compare_digest(hash_pw(pw, bytes.fromhex(u['salt']), u['iter']), u['hash'])


def public(u):
    return {'id': u['id'], 'name': u['name'], 'username': u['username'], 'role': u['role'],
            'active': bool(u['active']), 'lastLogin': u['last_login'], 'createdAt': u['created_at'],
            'scope': user_scope(u, raw=True), 'mfa': bool((M.load(u['mfa']) or {}).get('on'))}


# ---------- v8: صلاحيات أدق — صفحات وشركات لكل مستخدم ----------
# scope = {"pages": [...] أو null = كل الصفحات, "companies": [...] أو null = كل الشركات}. المدير بلا قيود دائمًا.
# - القراءة: المستخدم المقيّد بشركات يستلم بيانات شركاته فقط (scope_filter).
# - الحفظ: تُدمج تعديلاته مع بيانات باقي الشركات كما هي (scope_merge)، ويُرفض أي تعديل
#   خارج صفحاته (scope_pages_check) أو خارج شركاته.
PAGES = ('dashboard', 'companies', 'employees', 'attendance', 'payroll', 'loans', 'cash',
         'settlements', 'partners', 'profits', 'reports', 'settings')
PAGE_KEYS = {
    'companies': {'companies'}, 'employees': {'employees'}, 'attendance': {'attendance'},
    'payroll': {'payroll', 'loans', 'cash'},
    'loans': {'loans', 'cash', 'transfers', 'interLoans', 'interRepays'},
    'cash': {'cash', 'revenues', 'expenses', 'loans', 'transfers', 'partnerPayments', 'interLoans', 'interRepays'},
    'settlements': {'partnerPayments', 'partnerAdjustments', 'cash', 'settlements'},
    'partners': {'partnerPayments', 'partnerAdjustments', 'cash'},
    'settings': {'settings'},
}
KEY_LABELS = {'companies': 'الشركات', 'employees': 'الموظفين', 'attendance': 'الحضور', 'payroll': 'المرتبات',
              'loans': 'السلف', 'cash': 'الخزينة', 'revenues': 'الإيرادات', 'expenses': 'المصروفات',
              'transfers': 'التحويلات', 'partnerPayments': 'مدفوعات الشركاء', 'partnerAdjustments': 'مبالغ الشركاء',
              'settings': 'الإعدادات', 'interLoans': 'السلف بين الشركات', 'interRepays': 'سداد السلف بين الشركات'}
CO_FIELDS = ('companyId', 'fromCompanyId', 'toCompanyId')


def user_scope(u, raw=False):
    """صلاحيات المستخدم أو None (بلا قيود). raw=True يعيدها حتى للمدير (لعرضها في شاشة المستخدمين)."""
    try:
        s = json.loads(u['scope'] or 'null') if 'scope' in u.keys() else None
    except (ValueError, TypeError):
        s = None
    if not isinstance(s, dict) or (not s.get('pages') and not s.get('companies')):
        return None
    if u['role'] == 'admin' and not raw:
        return None
    return {'pages': s.get('pages') or None, 'companies': s.get('companies') or None}


def clean_scope(v):
    if v is None:
        return None
    if not isinstance(v, dict):
        raise ApiError(400, 'صلاحيات غير صالحة')
    pages, cos = (v[n] if isinstance(v.get(n), list) else [] for n in ('pages', 'companies'))
    pages, cos = [p for p in pages if p in PAGES], [x[:80] for x in cos if isinstance(x, str) and x][:100]
    if not pages and not cos:
        return None
    return json.dumps({'pages': pages or None, 'companies': cos or None}, ensure_ascii=False, separators=(',', ':'))


def _visible(coll, it, cos, username):
    if coll == 'companies':
        return isinstance(it, dict) and it.get('id') in cos
    if coll == 'audit':
        return isinstance(it, dict) and it.get('by') == username
    if not isinstance(it, dict):
        return True
    return all(it[f] in cos for f in CO_FIELDS if it.get(f))


def _emp_ids(emps, cos):
    return {e.get('id') for e in (emps or []) if isinstance(e, dict) and e.get('companyId') in cos}


def scope_filter(st, scope, username):
    cos = scope and scope.get('companies')
    if not st or not cos:
        return st
    emp = _emp_ids(st.get('employees'), cos)
    out = {}
    for k, v in st.items():
        if k == 'attendance' and isinstance(v, dict):
            out[k] = {mk: ({e: r for e, r in row.items() if e in emp} if isinstance(row, dict) else row) for mk, row in v.items()}
        elif k == 'payroll' and isinstance(v, dict):
            out[k] = {mk: ({**p, 'items': {e: i for e, i in (p.get('items') or {}).items() if e in emp}}
                           if isinstance(p, dict) else p) for mk, p in v.items()}
        elif isinstance(v, list):
            out[k] = [it for it in v if _visible(k, it, cos, username)]
        else:
            out[k] = v
    return out


def scope_merge(old, new, scope, username):
    cos = scope and scope.get('companies')
    if not cos or not old:
        return new
    deny = ApiError(403, 'لا تملك صلاحية على هذه الشركة')
    res = {}
    for k in list(old) + [k for k in new if k not in old]:
        ov, nv = old.get(k), new.get(k)
        if k not in new:
            res[k] = ov
        elif isinstance(ov, list) and isinstance(nv, list):
            by_id, no_id = {}, []
            for it in nv:
                if not _visible(k, it, cos, username):
                    raise deny
                i = it.get('id') if isinstance(it, dict) else None
                if isinstance(i, (str, int)) and not isinstance(i, bool) and i not in by_id:
                    by_id[i] = it
                else:
                    no_id.append(it)
            out, used = [], set()
            for it in ov:
                i = it.get('id') if isinstance(it, dict) else None
                if _visible(k, it, cos, username):
                    if i in by_id and i not in used:
                        out.append(by_id[i])
                        used.add(i)
                else:
                    if i in by_id:
                        raise deny
                    out.append(it)
            res[k] = out + [it for i, it in by_id.items() if i not in used] + no_id
        else:
            res[k] = nv
    emp_new, emp_old = _emp_ids(res.get('employees'), cos), _emp_ids(old.get('employees'), cos)
    for k in ('attendance', 'payroll'):
        ov, nv = old.get(k), new.get(k)
        if not isinstance(ov, dict) or not isinstance(nv, dict):
            continue
        out = {}
        for mk in list(ov) + [m for m in nv if m not in ov]:
            o = ov.get(mk) if isinstance(ov.get(mk), dict) else {}
            n = nv.get(mk) if isinstance(nv.get(mk), dict) else {}
            if k == 'attendance':
                if any(e not in emp_new for e in n):
                    raise deny
                m = {e: r for e, r in o.items() if e not in emp_old}
                m.update(n)
                out[mk] = m
            else:
                ni = n.get('items') or {}
                if any(e not in emp_new for e in ni):
                    raise deny
                items = {e: x for e, x in (o.get('items') or {}).items() if e not in emp_old}
                items.update(ni)
                out[mk] = {**(({**o, **n}) if mk in nv else o), 'items': items}
        res[k] = out
    return res


def scope_pages_check(old, new, scope):
    pages = scope and scope.get('pages')
    if not pages or old is None:
        return
    allowed = {'audit'}
    for p in pages:
        allowed |= PAGE_KEYS.get(p, set())
    for k in set(old) | set(new):
        a, b = old.get(k), new.get(k)
        if a == b or k in allowed:
            continue
        if k == 'settings' and isinstance(a, dict) and isinstance(b, dict) and \
                {**a, 'lastBackupAt': None} == {**b, 'lastBackupAt': None}:
            continue  # النسخة الاحتياطية تحدّث تاريخ آخر نسخة فقط
        raise ApiError(403, f'لا تملك صلاحية تعديل {KEY_LABELS.get(k, k)}')


def valid_username(s):
    return isinstance(s, str) and 3 <= len(s) <= 30 and not any(ch.isspace() for ch in s)


def active_admin_count(c):
    return c.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1").fetchone()[0]


def cookie_token(headers):
    for part in (headers.get('cookie') or '').split(';'):
        k, _, v = part.strip().partition('=')
        if k == 'amanah_sid':
            return v
    return None


def tok_hash(tok):
    return hashlib.sha256(tok.encode('utf-8')).hexdigest()


def cookie_header(value, secure, clear=False):
    s = f'amanah_sid={value}; Path=/; HttpOnly; SameSite=Strict'
    if clear:
        s = 'amanah_sid=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict'
    return {'Set-Cookie': s + ('; Secure' if secure else '')}


def start_session(c, uid, secure):
    tok = secrets.token_urlsafe(32)
    c.execute('INSERT INTO sessions(token, uid, last) VALUES(?,?,?)', (tok_hash(tok), uid, time.time()))
    return cookie_header(tok, secure)


def session_user(c, headers, touch=True):
    tok = cookie_token(headers)
    if not tok:
        return None
    th, now = tok_hash(tok), time.time()
    r = c.execute('SELECT s.last AS s_last, u.* FROM sessions s JOIN users u ON u.id = s.uid WHERE s.token=?', (th,)).fetchone()
    if not r:
        return None
    if now - r['s_last'] > IDLE or not r['active']:
        c.execute('DELETE FROM sessions WHERE token=?', (th,))
        return None
    if touch:
        c.execute('UPDATE sessions SET last=? WHERE token=?', (now, th))
    return r


def need(c, headers, perm=None, touch=True):
    u = session_user(c, headers, touch)
    if not u:
        raise ApiError(401, 'سجّل الدخول أولًا')
    if perm and perm not in PERMS.get(u['role'], set()):
        raise ApiError(403, 'لا تملك الصلاحية لهذه العملية')
    return u


# ---------- واجهة API ----------
def field(d, key):
    """نص من الطلب. أي نوع آخر (قائمة، كائن، رقم) يُعامل كخانة فارغة."""
    v = d.get(key)
    return v if isinstance(v, str) else ''


def api_route(c, method, path, d, headers, ip, secure):
    if path == '/api/health' and method == 'GET':
        c.execute('SELECT 1').fetchone()
        return 200, {'ok': True, 'version': VERSION}, None
    if path == '/api/status' and method == 'GET':
        u = session_user(c, headers, touch=False)
        return 200, {'setup': c.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0, 'user': public(u) if u else None}, None
    if path == '/api/setup' and method == 'POST':
        return first_setup(c, d, ip)
    if path == '/api/login' and method == 'POST':
        return login(c, d, ip, secure)
    if path == '/api/logout' and method == 'POST':
        tok, u = cookie_token(headers), session_user(c, headers, touch=False)
        if tok:
            c.execute('DELETE FROM sessions WHERE token=?', (tok_hash(tok),))
        if u:
            log_event(c, u['username'], ip, 'خروج')
        return 200, {'ok': True}, cookie_header('', secure, clear=True)
    if path == '/api/ping' and method == 'POST':
        need(c, headers)
        return 200, {'ok': True}, None
    if path == '/api/rev' and method == 'GET':
        need(c, headers, touch=False)
        return 200, {'rev': int(meta_get(c, 'rev', '0')), 'by': meta_get(c, 'updated_by'), 'at': meta_get(c, 'updated_at')}, None
    if path == '/api/state' and method == 'GET':
        u = need(c, headers)
        st = load_state(c)
        return 200, {'rev': st['rev'], 'state': scope_filter(st['state'], user_scope(u), u['username'])}, None
    if path == '/api/state' and method == 'PUT':
        return put_state(c, d, headers, ip)
    if path == '/api/password' and method == 'POST':
        return change_password(c, d, headers, ip)
    if path == '/api/mfa/reset' and method == 'POST':
        return reset_own_mfa(c, d, headers, ip, secure)
    if (path == '/api/audit' or path.startswith('/api/audit/')) and method == 'GET':
        return read_audit(c, path[11:], headers)
    if path == '/api/alert-test' and method == 'POST':
        return alert_test(c, headers, ip)
    if path == '/api/users' and method == 'GET':
        need(c, headers, 'users')
        return 200, {'users': [public(u) for u in c.execute('SELECT * FROM users ORDER BY created_at, username')]}, None
    if path == '/api/users' and method == 'POST':
        return add_user(c, d, headers, ip)
    if path.startswith('/api/users/') and method in ('PATCH', 'DELETE'):
        return user_item(c, method, path.rsplit('/', 1)[1], d, headers, ip)
    raise ApiError(404, 'غير موجود')


def first_setup(c, d, ip):
    name, username, pw = field(d, 'name').strip()[:80], field(d, 'username').strip().lower(), field(d, 'password')
    if not name:
        raise ApiError(400, 'أدخل الاسم')
    if not valid_username(username):
        raise ApiError(400, 'اسم المستخدم من 3 إلى 30 حرفًا بدون مسافات')
    check_new_pw(pw, username)
    cred, uid, now = make_cred(pw), 'USR-' + secrets.token_hex(5), now_iso()
    c.execute('BEGIN IMMEDIATE')
    try:
        if c.execute('SELECT COUNT(*) FROM users').fetchone()[0]:
            c.execute('ROLLBACK')
            raise ApiError(409, 'تم إنشاء المدير مسبقًا')
        c.execute('INSERT INTO users(id, name, username, role, active, salt, hash, iter, created_at, last_login) VALUES(?,?,?,?,?,?,?,?,?,?)',
                  (uid, name, username, 'admin', 1, cred['salt'], cred['hash'], cred['iter'], now, now))
        c.execute('COMMIT')
    except ApiError:
        raise
    except BaseException:
        c.execute('ROLLBACK')
        raise
    log_event(c, username, ip, 'إنشاء المدير الأول')
    u = c.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
    return 200, mfa_step(c, u, {}, ip), None  # لا جلسة قبل تفعيل التحقق بخطوتين


def _fail_row(c, ip, name):
    r = c.execute('SELECT n, until FROM login_fails WHERE ip=? AND username=?', (ip, name)).fetchone()
    return (r['n'], r['until']) if r else (0, 0.0)


def _bump_fail(c, ip, name, limit, lock, now):
    """يعيد True لو بدأ القفل بهذه المحاولة."""
    n, _ = _fail_row(c, ip, name)
    n, until = n + 1, 0.0
    if n >= limit:
        n, until = 0, now + lock
    c.execute('INSERT OR REPLACE INTO login_fails(ip, username, n, until) VALUES(?,?,?,?)', (ip, name, n, until))
    return until > 0


def _locked(c, username, ip, what):
    log_event(c, username, ip, 'قفل مؤقت', what)
    alert('lock', f'قفل مؤقت بعد {what} كثيرة. راجع سجل العمليات في الإعدادات.')


def login(c, d, ip, secure):
    username, pw = field(d, 'username').strip().lower(), field(d, 'password')
    u = c.execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
    ukey, now = (username if u else '*'), time.time()
    u_until, ip_until = _fail_row(c, ip, ukey)[1], _fail_row(c, ip, '#ip')[1]
    if u_until > now or ip_until > now:
        if ip_until <= now:  # المحاولات أثناء القفل تُحتسب على الـ IP أيضًا
            _bump_fail(c, ip, '#ip', IP_MAX_FAILS, IP_LOCK_SECS, now)
        raise ApiError(429, f'محاولات كثيرة. انتظر {int(max(u_until, ip_until) - now) + 1} ثانية')
    ok = bool(u and u['active'] and check_pw(u, pw))
    if not (u and u['active']):
        hash_pw(pw, b'\0' * 16)  # موازنة الزمن
    if not ok:
        who = username if u else None  # اسم غير موجود قد يكون كلمة مرور كُتبت في الخانة الخطأ، فلا يُسجَّل
        log_event(c, who, ip, 'محاولة دخول فاشلة', None if u else 'اسم مستخدم غير موجود')
        locked = _bump_fail(c, ip, ukey, MAX_FAILS, LOCK_SECS, now)
        if _bump_fail(c, ip, '#ip', IP_MAX_FAILS, IP_LOCK_SECS, now) or locked:
            _locked(c, who, ip, 'محاولات دخول فاشلة')
        raise ApiError(401, 'هذا الحساب موقوف. راجع المدير.' if (u and not u['active']) else 'اسم المستخدم أو كلمة المرور غير صحيحة')
    step = mfa_step(c, u, d, ip)
    if 'mfa' in step:
        return 200, step, None  # كلمة المرور صحيحة، والجلسة لا تبدأ قبل رمز التحقق
    c.execute('DELETE FROM login_fails WHERE ip=? AND username=?', (ip, ukey))
    c.execute('DELETE FROM login_fails WHERE n=0 AND until<?', (now,))
    c.execute('DELETE FROM sessions WHERE last<?', (now - IDLE,))
    c.execute('UPDATE users SET last_login=? WHERE id=?', (now_iso(), u['id']))
    log_event(c, u['username'], ip, 'دخول', step.pop('how', None))
    u = c.execute('SELECT * FROM users WHERE id=?', (u['id'],)).fetchone()
    try:
        purge_old()
    except Exception as e:  # noqa — التنظيف لا يمنع أحدًا من الدخول، ويُعاد مع الدخول التالي
        sys.stderr.write(f'تعذر التنظيف اليومي: {e!r}\n')
        alert('purge', 'تعذر التنظيف اليومي لسجل العمليات. راجع الخادم.')
    return 200, {'user': public(u), **step}, start_session(c, u['id'], secure)


# ---------- التحقق بخطوتين ----------
def _set_mfa(c, u, new):
    """يحفظ فقط لو لم تتغير القيمة منذ قراءتها، فلا يُستخدم الرمز نفسه مرتين في طلبين متزامنين."""
    return c.execute('UPDATE users SET mfa=? WHERE id=? AND mfa IS ?', (M.dump(new) if new else None, u['id'], u['mfa'])).rowcount == 1


def _mfa_guard(c, u):
    until = _fail_row(c, '*', 'mfa:' + u['username'])[1]
    if until > time.time():
        raise ApiError(429, f'محاولات كثيرة لرمز التحقق. انتظر {int((until - time.time()) // 60) + 1} دقيقة')


def _mfa_fail(c, u, ip, mode):
    now = time.time()
    log_event(c, u['username'], ip, 'رمز تحقق غير صحيح')
    if _bump_fail(c, '*', 'mfa:' + u['username'], MFA_MAX_FAILS, MFA_LOCK_SECS, now):
        _locked(c, u['username'], ip, 'محاولات رمز تحقق')
    _bump_fail(c, ip, '#ip', IP_MAX_FAILS, IP_LOCK_SECS, now)
    code, what = (400, 'كلمة المرور أو رمز التحقق غير صحيح') if mode == 'reset' else (401, 'رمز التحقق غير صحيح')
    raise ApiError(code, f'{what}. ساعة الخادم الآن {datetime.now():%H:%M}؛ لو ساعة الهاتف مختلفة اضبطها ثم جرّب الرمز الجديد', mfa=mode)


def _use_code(c, u, m, code, ip, mode='code'):
    """يقبل رمز التطبيق مرة واحدة، أو رمز استرداد ثم يحذفه. يعيد وصف الطريقة."""
    step = M.match(m['s'], code, m.get('last', 0))
    if step is not None:
        ok, how = _set_mfa(c, u, {**m, 'last': step}), 'كلمة مرور ورمز تحقق'
    else:
        h, codes = M.recovery_hash(code), m.get('codes') or []
        left = [x for x in codes if not hmac.compare_digest(x, h)]
        ok = len(code) == 10 and len(left) < len(codes) and _set_mfa(c, u, {**m, 'codes': left})
        how = f'كلمة مرور ورمز استرداد (المتبقي {len(left)})'
    if not ok:
        _mfa_fail(c, u, ip, mode)
    c.execute('DELETE FROM login_fails WHERE ip=? AND username=?', ('*', 'mfa:' + u['username']))
    return how


def mfa_step(c, u, d, ip):
    """المدير لازم له رمز تحقق دائمًا. يعيد {'mfa': ...} لو الدخول يحتاج خطوة أخرى."""
    m = M.load(u['mfa'])
    active = bool(m and m.get('on'))
    if u['role'] != 'admin' and not active:
        return {'how': 'كلمة مرور'}
    _mfa_guard(c, u)
    code = M.clean_code(d.get('code'))
    if active:
        return {'how': _use_code(c, u, m, code, ip)} if code else {'mfa': 'code'}
    if not code or not m:
        # مفتاح جديد في كل عرض، فلا يفيد من رآه قبل أن يفعّله صاحب الحساب
        secret = M.new_secret()
        if not _set_mfa(c, u, {'s': secret}):
            raise ApiError(409, 'أعد المحاولة')
        return {'mfa': 'setup', 'secret': secret, 'uri': M.uri(secret, u['username'], ISSUER)}
    step = M.match(m['s'], code)
    if step is None:
        _mfa_fail(c, u, ip, 'setup')
    codes, hashes = M.new_recovery()
    if not _set_mfa(c, u, {'s': m['s'], 'on': 1, 'last': step, 'codes': hashes}):
        raise ApiError(409, 'أعد المحاولة')
    c.execute('DELETE FROM login_fails WHERE ip=? AND username=?', ('*', 'mfa:' + u['username']))
    log_event(c, u['username'], ip, 'تفعيل التحقق بخطوتين')
    alert('mfa', 'تم تفعيل التحقق بخطوتين لحساب مدير. لو لم تكن أنت، راجع سجل العمليات فورًا.')
    return {'how': 'كلمة مرور ورمز تحقق', 'recovery': codes}


def reset_own_mfa(c, d, headers, ip, secure):
    """تغيير الهاتف: يحتاج كلمة المرور ورمزًا حاليًا (أو رمز استرداد)، ثم تفعيل جديد عند الدخول."""
    u = need(c, headers)
    m = M.load(u['mfa'])
    if not (m and m.get('on')):
        raise ApiError(400, 'التحقق بخطوتين غير مفعّل لهذا الحساب')
    _mfa_guard(c, u)
    if not check_pw(u, field(d, 'password')):
        _mfa_fail(c, u, ip, 'reset')
    _use_code(c, u, m, M.clean_code(d.get('code')), ip, 'reset')
    c.execute('UPDATE users SET mfa=NULL WHERE id=?', (u['id'],))
    c.execute('DELETE FROM sessions WHERE uid=?', (u['id'],))
    log_event(c, u['username'], ip, 'إعادة ضبط التحقق بخطوتين')
    return 200, {'ok': True}, cookie_header('', secure, clear=True)


def read_audit(c, before, headers):
    need(c, headers, 'users')
    if before and not (before.isascii() and before.isdigit() and len(before) < 16):
        raise ApiError(400, 'بيانات غير صالحة')
    rows = c.execute('SELECT id, at, username, ip, event, detail FROM audit_log WHERE id < ? ORDER BY id DESC LIMIT 101',
                     (int(before) if before else 10 ** 15,)).fetchall()
    return 200, {'items': [dict(r) for r in rows[:100]], 'more': len(rows) > 100, 'days': AUDIT_DAYS}, None


def alert_test(c, headers, ip):
    u = need(c, headers, 'users')
    url = os.environ.get('AMANAH_ALERT_URL', '').strip()
    if not url:
        raise ApiError(400, 'لم يُضبط رابط التنبيه بعد (AMANAH_ALERT_URL). الخطوات في docs/RELEASE-v10.md')
    err = _post_alert(url, f'{ISSUER}: تجربة تنبيه. لو وصلتك هذه الرسالة فالتنبيهات تعمل. {datetime.now():%Y-%m-%d %H:%M}')
    log_event(c, u['username'], ip, 'تجربة تنبيه', err or 'تم الإرسال')
    if err:
        raise ApiError(502, err)
    return 200, {'ok': True}, None


def put_state(c, d, headers, ip):
    u = need(c, headers, 'write')
    st, restore = d.get('state'), bool(d.get('restore'))
    if not isinstance(st, dict) or not isinstance(st.get('companies'), list) or not isinstance(st.get('employees'), list):
        raise ApiError(400, 'بيانات غير صالحة')
    if restore:
        if 'restore' not in PERMS[u['role']] or user_scope(u):
            raise ApiError(403, 'الاسترجاع للمدير فقط')
        make_backup(force=True)
    try:
        rev, notes = save_state(c, u, st, d.get('baseRev'), restore, d.get('audit'), ip)
    except V.Invalid as e:
        raise ApiError(400, e.message)
    make_backup()
    if restore:
        alert('restore', 'تم استرجاع نسخة احتياطية مكان البيانات الحالية. راجع سجل العمليات في الإعدادات.')
        return 200, {'rev': rev, 'fixed': len(notes), 'notes': list(dict.fromkeys(notes))[:5]}, None
    return 200, {'rev': rev}, None


def _end_sessions(c, uid, headers=None):
    """ينهي جلسات المستخدم على كل الأجهزة، ما عدا الجهاز الحالي لو مُرِّرت headers."""
    tok = cookie_token(headers) if headers else None
    c.execute('DELETE FROM sessions WHERE uid=? AND token<>?', (uid, tok_hash(tok) if tok else ''))


def change_password(c, d, headers, ip):
    u = need(c, headers)
    new = field(d, 'new')
    check_new_pw(new, u['username'])
    if not check_pw(u, field(d, 'old')):
        raise ApiError(400, 'كلمة المرور الحالية غير صحيحة')
    cred = make_cred(new)
    c.execute('UPDATE users SET salt=?, hash=?, iter=? WHERE id=?', (cred['salt'], cred['hash'], cred['iter'], u['id']))
    _end_sessions(c, u['id'], headers)
    log_event(c, u['username'], ip, 'تغيير كلمة المرور', 'أُنهيت الجلسات على باقي الأجهزة')
    return 200, {'ok': True}, None


def add_user(c, d, headers, ip):
    me = need(c, headers, 'users')
    name, username, pw, role = field(d, 'name').strip()[:80], field(d, 'username').strip().lower(), field(d, 'password'), d.get('role')
    if not name:
        raise ApiError(400, 'أدخل الاسم')
    if not valid_username(username):
        raise ApiError(400, 'اسم المستخدم من 3 إلى 30 حرفًا بدون مسافات')
    if not isinstance(role, str) or role not in ROLES:
        raise ApiError(400, 'دور غير صالح')
    check_new_pw(pw, username)
    cred, scope = make_cred(pw), clean_scope(d.get('scope'))
    try:
        c.execute('INSERT INTO users(id, name, username, role, active, salt, hash, iter, created_at, last_login, scope) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                  ('USR-' + secrets.token_hex(5), name, username, role, 1, cred['salt'], cred['hash'], cred['iter'], now_iso(), None, scope))
    except sqlite3.IntegrityError:
        raise ApiError(409, 'اسم المستخدم مستخدم من قبل')
    log_event(c, me['username'], ip, 'إضافة مستخدم', f'{username} — {ROLES[role]}')
    return 200, {'ok': True}, None


def user_item(c, method, uid, d, headers, ip):
    me = need(c, headers, 'users')
    u = c.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
    if not u:
        raise ApiError(404, 'المستخدم غير موجود')
    if method == 'DELETE':
        if uid == me['id']:
            raise ApiError(400, 'لا يمكنك حذف حسابك')
        if u['role'] == 'admin' and active_admin_count(c) <= 1:
            raise ApiError(400, 'لا يمكن حذف آخر مدير')
        c.execute('DELETE FROM sessions WHERE uid=?', (uid,))
        c.execute('DELETE FROM users WHERE id=?', (uid,))
        log_event(c, me['username'], ip, 'حذف مستخدم', f"{u['username']} — {ROLES.get(u['role'], u['role'])}")
        return 200, {'ok': True}, None
    role, active = d.get('role', u['role']), bool(d.get('active', bool(u['active'])))
    if not isinstance(role, str) or role not in ROLES:
        raise ApiError(400, 'دور غير صالح')
    if u['role'] == 'admin' and (role != 'admin' or not active) and active_admin_count(c) <= 1:
        raise ApiError(400, 'لا يمكن إيقاف أو تخفيض آخر مدير')
    if uid == me['id'] and not active:
        raise ApiError(400, 'لا يمكنك إيقاف حسابك')
    if d.get('resetMfa') and uid == me['id']:
        raise ApiError(400, 'أعد ضبط حسابك من زر «التحقق بخطوتين» تحت اسمك')
    did, own = [], headers if uid == me['id'] else None
    if d.get('password'):
        check_new_pw(field(d, 'password'), u['username'])
        cred = make_cred(field(d, 'password'))
        c.execute('UPDATE users SET salt=?, hash=?, iter=? WHERE id=?', (cred['salt'], cred['hash'], cred['iter'], uid))
        _end_sessions(c, uid, own)
        did.append('كلمة مرور جديدة')
    name = field(d, 'name').strip()[:80] or u['name']
    c.execute('UPDATE users SET name=?, role=?, active=? WHERE id=?', (name, role, 1 if active else 0, uid))
    if name != u['name']:
        did.append('الاسم')
    if role != u['role']:
        did.append(f"الدور من {ROLES.get(u['role'], u['role'])} إلى {ROLES[role]}")
        _end_sessions(c, uid, own)  # من يصبح مديرًا يدخل من جديد برمز التحقق
    if active != bool(u['active']):
        did.append('تفعيل الحساب' if active else 'إيقاف الحساب')
    if d.get('resetMfa'):
        c.execute('UPDATE users SET mfa=NULL WHERE id=?', (uid,))
        _end_sessions(c, uid)
        did.append('إعادة ضبط التحقق بخطوتين')
    if 'scope' in d:
        sc = clean_scope(d.get('scope'))
        if sc != u['scope']:
            c.execute('UPDATE users SET scope=? WHERE id=?', (sc, uid))
            did.append('الصفحات والشركات المسموحة')
            if uid != me['id'] and role != 'admin':
                c.execute('DELETE FROM sessions WHERE uid=?', (uid,))  # يعيد الدخول فيستلم بيانات صلاحياته الجديدة
    if not active:
        c.execute('DELETE FROM sessions WHERE uid=?', (uid,))
    if did:
        log_event(c, me['username'], ip, 'تعديل مستخدم', f"{u['username']}: {'، '.join(did)}")
    return 200, {'ok': True}, None


# ---------- طبقة HTTP المشتركة (تخدم http.server و WSGI) ----------
def sec_headers(secure):
    h = {'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY', 'Referrer-Policy': 'no-referrer',
         'Content-Security-Policy': "default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                                    "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob:; "
                                    "connect-src 'self'; manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'; "
                                    "object-src 'none'; base-uri 'none'; form-action 'self'",
         'Permissions-Policy': 'camera=(), microphone=(), geolocation=()'}
    if secure:
        h['Strict-Transport-Security'] = 'max-age=31536000'
    return h


def json_resp(code, obj, secure, extra=None):
    h = {**sec_headers(secure), 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store', **(extra or {})}
    return code, h, json.dumps(obj, ensure_ascii=False).encode('utf-8')


def client_ip(headers, peer):
    if peer in ('127.0.0.1', '::1') or os.environ.get('AMANAH_TRUST_PROXY') == '1':
        v = headers.get('cf-connecting-ip') or (headers.get('x-forwarded-for') or '').split(',')[0].strip()
        if v:
            return v
    return peer


def _bad_number(_):
    raise ValueError('NaN/Infinity')


def body_limit(target):
    return MAX_BODY if urlparse(target).path == '/api/state' else SMALL_BODY


def handle(method, target, headers, body, peer):
    """(code, headers, bytes). headers: مفاتيح بحروف صغيرة."""
    secure = (headers.get('x-forwarded-proto') or '').split(',')[0].strip() == 'https' or os.environ.get('AMANAH_SECURE') == '1'
    try:
        path = urlparse(target).path
        if path.startswith('/api/'):
            if method != 'GET' and headers.get('x-requested-with') != 'amanah':
                raise ApiError(403, 'طلب مرفوض')
            d = {}
            if method in ('POST', 'PUT', 'PATCH') and body:
                try:
                    d = json.loads(body.decode('utf-8'), parse_constant=_bad_number)
                except (ValueError, RecursionError):
                    raise ApiError(400, 'بيانات غير صالحة')
            if not isinstance(d, dict):
                raise ApiError(400, 'بيانات غير صالحة')
            ensure_ready()
            c = connect(restricted=True)
            try:
                code, obj, extra = api_route(c, method, path, d, headers, client_ip(headers, peer), secure)
            finally:
                c.close()
            return json_resp(code, obj, secure, extra)
        if method not in ('GET', 'HEAD'):
            raise ApiError(405, 'غير مسموح')
        name = STATIC.get(path)
        if not name:
            return 404, {**sec_headers(secure), 'Content-Type': 'text/plain; charset=utf-8'}, b'Not found'
        p = BASE / name
        return 200, {**sec_headers(secure), 'Content-Type': MIME[p.suffix], 'Cache-Control': 'no-cache'}, p.read_bytes()
    except ApiError as e:
        return json_resp(e.code, e.body, secure)
    except UnicodeEncodeError:  # نص فيه رموز Unicode ناقصة
        return json_resp(400, {'error': 'بيانات غير صالحة'}, secure)
    except Exception as e:  # noqa
        sys.stderr.write(f'خطأ: {e!r}\n')
        alert('error', f'خطأ غير متوقع في الخادم ({type(e).__name__}).')
        return json_resp(500, {'error': 'خطأ في الخادم'}, secure)


# ---------- WSGI (cPanel / Passenger / gunicorn) ----------
def application(environ, start_response):
    method = environ.get('REQUEST_METHOD', 'GET').upper()
    try:
        n = int(environ.get('CONTENT_LENGTH') or 0)
    except ValueError:
        n = 0
    if n > body_limit(environ.get('PATH_INFO', '/') or '/'):
        code, hdrs, payload = json_resp(413, {'error': 'الحجم كبير جدًا'}, False)
    else:
        body = environ['wsgi.input'].read(n) if n else b''
        headers = {k[5:].replace('_', '-').lower(): v for k, v in environ.items() if k.startswith('HTTP_')}
        headers.setdefault('x-forwarded-proto', environ.get('wsgi.url_scheme', 'http'))
        code, hdrs, payload = handle(method, environ.get('PATH_INFO', '/') or '/', headers, body, environ.get('REMOTE_ADDR', '0.0.0.0'))  # nosec B104
    out = list(hdrs.items()) + [('Content-Length', str(len(payload)))]
    start_response(f'{code} {HTTPStatus(code).phrase}', out)
    return [b'' if method == 'HEAD' else payload]


# ---------- خادم مستقل ----------
class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'AmanahGuard'

    def log_message(self, fmt, *args):
        if os.environ.get('AMANAH_VERBOSE'):
            sys.stderr.write('%s - %s\n' % (self.address_string(), fmt % args))

    def _serve(self, method):
        try:
            size = self.headers.get('Content-Length') or '0'
            n = int(size) if size.isascii() and size.isdigit() else MAX_BODY + 1
            if n > body_limit(self.path):
                code, hdrs, payload = json_resp(413, {'error': 'الحجم كبير جدًا'}, False, {'Connection': 'close'})
                self.close_connection = True
            else:
                body = self.rfile.read(n) if n else b''
                headers = {k.lower(): v for k, v in self.headers.items()}
                code, hdrs, payload = handle(method, self.path, headers, body, self.client_address[0])
            self.send_response(code)
            for k, v in hdrs.items():
                self.send_header(k, v)
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            if method != 'HEAD':
                self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self): self._serve('GET')
    def do_HEAD(self): self._serve('HEAD')
    def do_POST(self): self._serve('POST')
    def do_PUT(self): self._serve('PUT')
    def do_PATCH(self): self._serve('PATCH')
    def do_DELETE(self): self._serve('DELETE')


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('10.255.255.255', 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default=None)
    ap.add_argument('--port', type=int, default=int(os.environ.get('AMANAH_PORT') or os.environ.get('PORT') or 8765))
    ap.add_argument('--local', action='store_true', help='هذا الجهاز فقط')
    a = ap.parse_args()
    host = a.host or ('127.0.0.1' if a.local else '0.0.0.0')  # nosec B104 — التشغيل لأجهزة المكتب مقصود، و--local لهذا الجهاز فقط
    if os.name == 'posix':
        os.umask(0o077)
    ensure_ready()
    srv = ThreadingHTTPServer((host, a.port), Handler)
    srv.daemon_threads = True
    print('خادم مؤسسة الأمانة (SQL) يعمل. أغلق هذه النافذة لإيقافه.')
    print(f'من هذا الجهاز:   http://127.0.0.1:{a.port}/')
    if host == '0.0.0.0':  # nosec B104
        ip = lan_ip()
        if ip:
            print(f'من أجهزة المكتب: http://{ip}:{a.port}/')
    print(f'قاعدة البيانات:  {DB_PATH}')
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
