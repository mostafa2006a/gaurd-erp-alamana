#!/usr/bin/env python3
"""ينقل بيانات amanah.db المحلية (server.py) إلى ملف SQL يُستورد في قاعدة D1 على Cloudflare.

  python export_to_d1.py [مسار amanah.db]     ← الافتراضي ../data/amanah.db
  ثم: npm run db:import

ينقل المستخدمين والبيانات وmeta فقط (بدون الجلسات ومحاولات الدخول). يمسح محتوى D1 الحالي قبل الإدخال.
"""
import sqlite3, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent / 'data' / 'amanah.db'
OUT = HERE / 'migrate_data.sql'
TABLES = {'users': ['id', 'name', 'username', 'role', 'active', 'salt', 'hash', 'iter', 'created_at', 'last_login'],
          'collections': ['name', 'kind', 'pos'], 'records': ['coll', 'k', 'pos', 'data', 'h'], 'meta': ['key', 'value']}


def lit(v):
    if v is None:
        return 'NULL'
    if isinstance(v, (int, float)):
        return repr(v)
    return "'" + str(v).replace("'", "''") + "'"


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if not SRC.exists():
        sys.exit(f'لم أجد قاعدة البيانات: {SRC}')
    c = sqlite3.connect(f'file:{SRC}?mode=ro', uri=True)
    lines = [(HERE / 'schema.sql').read_text(encoding='utf-8')]
    lines += [f'DELETE FROM {t};' for t in ('sessions', 'login_fails', *TABLES)]
    counts, tables = {}, {k: list(v) for k, v in TABLES.items()}
    # v8: صلاحيات الصفحات والشركات — تُنقل فقط إن وُجدت (العمود يضيفه الخادم تلقائيًا في D1)
    if 'scope' in [r[1] for r in c.execute('PRAGMA table_info(users)')] and \
            c.execute('SELECT COUNT(*) FROM users WHERE scope IS NOT NULL').fetchone()[0]:
        tables['users'].append('scope')
    for t, cols in tables.items():
        rows = c.execute(f'SELECT {", ".join(cols)} FROM {t}').fetchall()
        counts[t] = len(rows)
        lines += [f'INSERT INTO {t}({", ".join(cols)}) VALUES({", ".join(lit(v) for v in r)});' for r in rows]
    old = [r[0] for r in c.execute('SELECT username FROM users WHERE iter > 100000')]
    c.close()
    OUT.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'تم إنشاء {OUT.name}:', ', '.join(f'{t}={n}' for t, n in counts.items()))
    if old:
        print('\nتنبيه: هذه الحسابات تحتاج كلمة مرور جديدة على Cloudflare بعد الاستيراد:')
        for u in old:
            print(f'  python set_password.py {u}')


if __name__ == '__main__':
    main()
