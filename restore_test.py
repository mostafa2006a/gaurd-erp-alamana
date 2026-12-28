#!/usr/bin/env python3
"""تجربة استعادة نسخة احتياطية في مجلد مؤقت منفصل، بدون أي لمس للبيانات الحقيقية.

  python restore_test.py               ← أحدث نسخة: من data/backups أو cloudflare/backups
  python restore_test.py <ملف.db|ملف.sql>

نسخة Cloudflare: داخل مجلد cloudflare شغّل npm run backup أولًا (ينزّل ملف .sql)، ثم هذا الأمر.
يحفظ تقريرًا بالتاريخ والنتيجة في مجلد restore_tests/، وهو دليل البند «استعادة البيانات». كرّرها كل شهر."""
import hashlib, json, os, shutil, socket, sqlite3, subprocess, sys, tempfile, time, urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get('AMANAH_DATA', HERE / 'data'))
TABLES = {'meta', 'users', 'collections', 'records'}


def newest():
    files = list((DATA / 'backups').glob('amanah_*.db')) + list((HERE / 'cloudflare' / 'backups').glob('amanah_*.sql'))
    return max(files, key=lambda f: f.stat().st_mtime) if files else None


def restore(src, target):
    """يعيد بناء القاعدة في target من نسخة SQLite أو من ملف SQL."""
    if src.suffix.lower() == '.sql':
        c = sqlite3.connect(str(target))
        # الملف لا يحتاج إلا إنشاء الجداول والإدخال، فيُمنع من فتح أي قاعدة أخرى على الجهاز
        c.set_authorizer(lambda action, *a: sqlite3.SQLITE_DENY if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH) else sqlite3.SQLITE_OK)
        try:
            c.executescript(src.read_text(encoding='utf-8'))
            c.commit()
        finally:
            c.close()
    else:
        shutil.copyfile(str(src), str(target))


def app_opens(folder):
    """يشغّل server.py نفسه على النسخة المستعادة ويتأكد أنه يرد."""
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    p = subprocess.Popen([sys.executable, str(HERE / 'server.py'), '--local', '--port', str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         env={**os.environ, 'AMANAH_DATA': str(folder), 'PYTHONIOENCODING': 'utf-8'})
    try:
        for _ in range(80):
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health', timeout=2) as r:  # nosec B310 — عنوان محلي ثابت
                    return json.loads(r.read().decode('utf-8')).get('ok') is True
            except OSError:
                time.sleep(0.1)
        return False
    finally:
        p.terminate()
        p.wait(10)


def check(folder):
    """[(نجح؟, البند, التفاصيل)] على القاعدة المستعادة."""
    c = sqlite3.connect(str(folder / 'amanah.db'))
    c.row_factory = sqlite3.Row
    out = []
    try:
        ok = c.execute('PRAGMA integrity_check').fetchone()[0]
        out.append((ok == 'ok', 'سلامة ملف القاعدة', ok))
        have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        out.append((TABLES <= have, 'الجداول الأساسية موجودة', '، '.join(sorted(TABLES - have)) or 'كاملة'))
        if not TABLES <= have:
            return out
        rows, bad = c.execute('SELECT coll, k, data, h FROM records').fetchall(), 0
        data = {}
        for r in rows:
            try:
                v = json.loads(r['data'])
                bad += hashlib.sha1(r['data'].encode('utf-8')).hexdigest() != r['h']  # nosec B324 — بصمة مطابقة لا تشفير
                data.setdefault(r['coll'], {})[r['k']] = v
            except ValueError:
                bad += 1
        out.append((not bad, 'كل السجلات مقروءة ومطابقة لبصمتها', f'{len(rows)} سجل، التالف {bad}'))
        users = c.execute("SELECT COUNT(*), COALESCE(SUM(role='admin' AND active=1), 0) FROM users").fetchone()
        out.append((users[1] > 0, 'يوجد مدير نشط يقدر يدخل', f'{users[0]} مستخدم، منهم {users[1]} مدير'))
        out.append((bool(data.get('companies')), 'بيانات العمل موجودة', '، '.join(
            f'{label} {len(data.get(k, {}))}' for k, label in (('companies', 'شركات'), ('employees', 'موظفون'), ('cash', 'حركات خزينة'), ('loans', 'سلف')))))
        for co in data.get('companies', {}).values():
            moves = sorted((x for x in data.get('cash', {}).values() if x.get('companyId') == co['id']), key=lambda x: (str(x.get('date')), str(x.get('id'))))
            total = sum(float(x.get('income') or 0) - float(x.get('expense') or 0) for x in moves)
            last = float(moves[-1].get('balance') or 0) if moves else 0
            out.append((abs(total - last) < 0.01, f"رصيد خزينة {co['name']} مطابق لمجموع حركاتها", f'{total:,.2f}'))
        rev = c.execute("SELECT value FROM meta WHERE key='rev'").fetchone()
        out.append((True, 'رقم آخر تعديل في النسخة', rev[0] if rev else '؟'))
    finally:
        c.close()
    out.append((app_opens(folder), 'البرنامج نفسه يعمل على النسخة المستعادة', 'server.py ← /api/health'))
    return out


def main(argv):
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    src = Path(argv[1]) if len(argv) > 1 else newest()
    if not src or not src.is_file():
        print('لم أجد نسخة احتياطية. شغّل python db_tools.py backup أو npm run backup داخل cloudflare.')
        return 2
    folder = Path(tempfile.mkdtemp(prefix='amanah_restore_'))
    try:
        try:
            restore(src, folder / 'amanah.db')
            result = check(folder)
        except (sqlite3.Error, OSError, ValueError) as e:
            result = [(False, 'فتح النسخة', f'{type(e).__name__}: {e}')]
    finally:
        shutil.rmtree(str(folder), ignore_errors=True)
    good = all(r[0] for r in result)
    now = datetime.now()
    lines = [f'تجربة استعادة — {now:%Y-%m-%d %H:%M}', f'الملف: {src.name} ({src.stat().st_size:,} بايت، بتاريخ {datetime.fromtimestamp(src.stat().st_mtime):%Y-%m-%d %H:%M})',
             f'SHA-256: {hashlib.sha256(src.read_bytes()).hexdigest()}', 'المكان: مجلد مؤقت منفصل عن بيانات التشغيل، وحُذف بعد التجربة', '']
    lines += [f"{'✓' if ok else '✗'} {what}: {detail}" for ok, what, detail in result]
    lines += ['', 'النتيجة: ' + ('نجحت الاستعادة' if good else 'فشلت الاستعادة — لا تعتمد على هذه النسخة')]
    text = '\n'.join(lines)
    print(text)
    reports = (DATA if src.suffix.lower() == '.db' else HERE / 'cloudflare') / 'restore_tests'
    reports.mkdir(parents=True, exist_ok=True)
    path = reports / f'restore_{now:%Y%m%d_%H%M%S}.txt'
    path.write_text(text + '\n', encoding='utf-8')
    print(f'\nحُفظ التقرير: {path}')
    return 0 if good else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv))
