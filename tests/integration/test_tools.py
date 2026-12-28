"""أدوات التشغيل: صلاحيات القاعدة (9)، تجربة الاستعادة (26)، النقل إلى D1، وأدوات إعادة الضبط، وفحص الموقع (17)."""
import json, os, shutil, sqlite3, stat, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from helpers import HAS_WORKER, NODE, PW, ROOT, Api, PyServer, cash, default_state, employee  # noqa: E402

ENV = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'WRANGLER_SEND_METRICS': 'false', 'WRANGLER_HIDE_BANNER': 'true', 'NO_COLOR': '1', 'CI': '1'}


def run(*args, cwd=ROOT, **env):
    return subprocess.run([sys.executable, *map(str, args)], cwd=str(cwd), env={**ENV, **env}, capture_output=True, text=True, encoding='utf-8')


class Tools(unittest.TestCase):
    def own_reports(self, folder):
        """يحذف التقارير التي أنشأها الاختبار فقط. التقارير الحقيقية الموجودة قبله أدلة فلا تُلمس."""
        old = set(folder.glob('*.txt'))
        self.addCleanup(lambda: [f.unlink() for f in set(folder.glob('*.txt')) - old])

    def setUp(self):
        self.data = Path(tempfile.mkdtemp(prefix='amanah_tools_'))
        self.addCleanup(shutil.rmtree, str(self.data), True)
        self.srv = PyServer(data=str(self.data))
        self.a = Api(self.srv)
        self.a.post('/api/setup', {'name': 'مصطفى', 'username': 'mostafa', 'password': PW})
        self.a.enter()
        st = default_state()
        st['employees'] = [employee(1), employee(2, 'ewan')]
        st['cash'] = [cash(1), cash(2, income=2000, expense=0, balance=1500, date='2026-11-06')]
        self.assertEqual(self.a.save(st, 0)[0], 200)

    def tearDown(self):
        if self.srv.p.poll() is None:
            self.srv.stop()

    # ---- البند 9 ----
    def test_09_اتصال_الطلبات_لا_يملك_إلا_مهامه(self):
        code = '''
import server as S, sqlite3, json
S.ensure_ready(); c = S.connect(restricted=True); out = {}
for q in ["SELECT COUNT(*) FROM users", "INSERT INTO audit_log(at, event) VALUES('x', 'y')", "SELECT * FROM audit_log", "UPDATE meta SET value='1' WHERE key='zz'",
          "DELETE FROM audit_log", "UPDATE audit_log SET event='x'", "DROP TABLE users", "CREATE TABLE t(a)", "ALTER TABLE users ADD COLUMN z", "ATTACH 'x.db' AS x",
          "PRAGMA writable_schema=1", "SELECT * FROM sqlite_master", "CREATE TRIGGER t AFTER INSERT ON users BEGIN DELETE FROM records; END", "VACUUM"]:
    try: c.execute(q).fetchall(); out[q] = True
    except sqlite3.DatabaseError: out[q] = False
print(json.dumps(out))'''
        r = run('-c', code, AMANAH_DATA=str(self.data))
        out = json.loads(r.stdout)
        self.assertEqual([q for q, ok in out.items() if ok], list(out)[:4], r.stderr)

    @unittest.skipUnless(os.name == 'posix', 'صلاحيات الملفات على Linux')
    def test_09_ملفات_البيانات_لصاحبها_فقط(self):
        self.assertEqual(stat.S_IMODE(self.data.stat().st_mode), 0o700)
        for f in list(self.data.glob('amanah.db*')) + list((self.data / 'backups').glob('*.db')):
            self.assertEqual(stat.S_IMODE(f.stat().st_mode) & 0o077, 0, f.name)

    # ---- البند 26 ----
    def test_26_تجربة_استعادة_نسخة_الخادم(self):
        self.srv.stop()
        before = {f.name: f.read_bytes() for f in self.data.glob('amanah.db')}
        r = run('restore_test.py', AMANAH_DATA=str(self.data))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for part in ('نجحت الاستعادة', 'موظفون 2', 'رصيد خزينة مايفين مطابق لمجموع حركاتها: 1,500.00', 'البرنامج نفسه يعمل'):
            self.assertIn(part, r.stdout)
        self.assertEqual(before, {f.name: f.read_bytes() for f in self.data.glob('amanah.db')})  # البيانات الحقيقية لم تُلمس
        self.assertEqual(len(list((self.data / 'restore_tests').glob('restore_*.txt'))), 1)

    def test_26_النسخة_التالفة_تُكتشف(self):
        self.srv.stop()
        good = sorted((self.data / 'backups').glob('*.db'))[-1]
        broken = self.data / 'broken.db'
        shutil.copyfile(str(good), str(broken))
        c = sqlite3.connect(str(broken))
        c.execute("UPDATE records SET data=replace(data, '2000', '9000') WHERE coll='cash'")
        c.commit()
        c.close()
        r = run('restore_test.py', broken, AMANAH_DATA=str(self.data))
        self.assertEqual(r.returncode, 1)
        self.assertIn('التالف 1', r.stdout)
        (self.data / 'junk.db').write_bytes(b'not a database' * 100)
        self.assertEqual(run('restore_test.py', self.data / 'junk.db', AMANAH_DATA=str(self.data)).returncode, 1)

    @unittest.skipUnless(HAS_WORKER, 'يحتاج Node.js 22.19+ ثم npm install داخل مجلد cloudflare')
    def test_26_دورة_كاملة_لنسخة_Cloudflare(self):
        """SQLite ← export_to_d1 ← قاعدة D1 محلية ← d1 export (مثل npm run backup) ← تجربة استعادة."""
        self.srv.stop()
        cf, sql, state = ROOT / 'cloudflare', self.data / 'amanah_backup.sql', self.data / 'd1'
        out = cf / 'migrate_data.sql'
        kept = out.read_bytes() if out.exists() else None
        try:
            r = run(cf / 'export_to_d1.py', self.data / 'amanah.db')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('audit_log=', r.stdout)
            wrangler = [NODE, str(cf / 'node_modules' / 'wrangler' / 'bin' / 'wrangler.js'), 'd1']
            for args in (['execute', 'amanah', '--env=', '--local', '--persist-to', state, f'--file={out}', '--yes'],):
                r = subprocess.run([*wrangler, *map(str, args)], cwd=str(cf), env=ENV, capture_output=True, text=True, encoding='utf-8')
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        finally:
            out.unlink()
            if kept is not None:
                out.write_bytes(kept)
        # wrangler d1 export لا يقبل --persist-to، فيُصدَّر ملف القاعدة المحلية بنفس شكل ملفه
        db = next(p for p in state.rglob('*.sqlite') if 'metadata' not in p.name)
        c = sqlite3.connect(str(db))
        sql.write_text('PRAGMA defer_foreign_keys=TRUE;\n' + '\n'.join(x for x in c.iterdump() if x not in ('BEGIN TRANSACTION;', 'COMMIT;') and '_cf_' not in x), encoding='utf-8')
        c.close()
        self.own_reports(ROOT / 'cloudflare' / 'restore_tests')
        r = run('restore_test.py', sql)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('رصيد خزينة مايفين مطابق لمجموع حركاتها: 1,500.00', r.stdout)

    # ---- أدوات إعادة الضبط ----
    def test_03_إعادة_ضبط_الهاتف_من_جهاز_الخادم(self):
        self.assertEqual(Api(self.srv).login()[1], {'mfa': 'code'})
        r = run('db_tools.py', 'reset-mfa', 'mostafa', AMANAH_DATA=str(self.data))
        self.assertIn('تم', r.stdout)
        self.assertEqual(self.a.get('/api/state')[0], 401)
        self.assertEqual(Api(self.srv).login()[1]['mfa'], 'setup')
        self.assertIn('اكتب اسم مستخدم موجود', run('db_tools.py', 'reset-mfa', 'ghost', AMANAH_DATA=str(self.data)).stdout)

    def test_db_tools_الأوامر_القديمة_تعمل(self):
        self.assertIn('employees', run('db_tools.py', 'stats', AMANAH_DATA=str(self.data)).stdout)
        out = self.data / 'exp'
        self.assertEqual(run('db_tools.py', 'export-json', out, AMANAH_DATA=str(self.data)).returncode, 0)
        new = tempfile.mkdtemp(prefix='amanah_imp_')
        self.addCleanup(shutil.rmtree, new, True)
        r = run('db_tools.py', 'import-json', out, AMANAH_DATA=new)
        self.assertIn('تم النقل والتحقق', r.stdout, r.stderr)

    # ---- البند 26: حد حجم النسخ ----
    def test_26_النسخ_لا_تملأ_القرص_وتبقى_آخر_30(self):
        code = '''
import server as S, time, os
S.BACKUPS.mkdir(exist_ok=True)
for i in range(60):
    f = S.BACKUPS / f'amanah_20260101_{i:06d}.db'; f.write_bytes(b'x' * 1024 * 1024); os.utime(f, (i, i))
S.BACKUP_MB = 35; S.make_backup(force=True); print(len(list(S.BACKUPS.glob('amanah_*.db'))))'''
        left = int(run('-c', code, AMANAH_DATA=str(self.data)).stdout)
        self.assertTrue(30 <= left <= 36, left)

    # ---- البند 17 ----
    def test_17_فحص_الموقع_يرفض_ما_ليس_https(self):
        self.own_reports(ROOT / 'release_checks')
        r = run('release_check.py', f"https://127.0.0.1:{self.srv.url.rsplit(':', 1)[1]}")
        self.assertEqual(r.returncode, 1)
        self.assertIn('✗ الشهادة', r.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
