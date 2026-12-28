"""البند 27: الترقية من v9 ببيانات موجودة، والتراجع إلى v9 بعد العمل على v10، بدون فقد بيانات."""
import json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from helpers import HAS_WORKER, PW, ROOT, Api, PyServer, Worker, cash, default_state, employee  # noqa: E402

V9 = '57ac8564ee9ce7d23439cfdc5d75e4f0846430fb'  # آخر إصدار قبل هذا الفرع
TABLES = ('meta', 'users', 'sessions', 'login_fails', 'collections', 'records', 'audit_log')


def checkout_v9():
    """نسخة v9 كما هي في git داخل مجلد مؤقت، أو None لو المشروع ليس مستنسخًا من git."""
    d = Path(tempfile.mkdtemp(prefix='amanah_v9_'))
    p = subprocess.run(['git', '-C', str(ROOT), 'archive', '--format=tar', '-o', str(d / 'v9.tar'), V9], capture_output=True)
    if p.returncode:
        shutil.rmtree(d, ignore_errors=True)
        return None
    shutil.unpack_archive(str(d / 'v9.tar'), str(d / 'src'), **({'filter': 'data'} if sys.version_info >= (3, 12) else {}))
    return d


class Flow:
    @classmethod
    def setUpClass(cls):
        cls.v9 = checkout_v9()
        if not cls.v9:
            raise unittest.SkipTest('يحتاج نسخة git فيها commit ' + V9[:7])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.v9, ignore_errors=True)

    def save9(self, a, st, rev):
        """حفظ بطريقة واجهة v9: السجل داخل البيانات."""
        s, d, _ = a.req('PUT', '/api/state', {'baseRev': rev, 'state': st})
        self.assertEqual(s, 200, d)
        return d['rev']

    def test_ترقية_ثم_تراجع_ثم_ترقية(self):
        # ---- v9 ببيانات فيها أشياء لا يقبلها التحقق الجديد ----
        old = self.start9()
        a = Api(old)
        self.assertEqual(a.post('/api/setup', {'name': 'مصطفى', 'username': 'mostafa', 'password': PW})[0], 200)
        self.assertEqual(a.post('/api/users', {'name': 'سارة', 'username': 'sara', 'password': 'abc123', 'role': 'accountant'})[0], 200)
        st = {**default_state(), 'audit': [{'id': 'AUD-1', 'at': '2026-11-01T10:00:00.000Z', 'by': 'mostafa', 'action': 'تسجيل دخول', 'meta': {}}]}
        st['employees'] = [employee(1), employee(2, 'ewan')]
        st['cash'] = [cash(1), cash(2, date='', description='ب' * 900), cash(3, 'ewan', income=1000, expense=0)]
        self.save9(a, st, 0)
        before = a.state()

        # ---- الترقية ----
        new = self.start10(old)
        b = Api(new)
        self.assertEqual(b.login()[1]['mfa'], 'setup')  # كلمة المرور القديمة صالحة، ويُطلب ربط الهاتف
        b.enter()
        self.assertEqual(b.state(), before)
        c = Api(new)
        c.enter('sara', 'abc123')  # المحاسب بكلمة مرور قصيرة قديمة لا يتوقف عمله
        self.assertEqual(c.change(lambda s: s['cash'].append(cash(4)), [{'id': 'AUD-2', 'action': 'إضافة حركة خزينة', 'meta': {}}])[0], 200)
        after = b.state()
        self.assertEqual((len(after['state']['cash']), len(after['state']['audit'])), (4, 2))
        log = b.get('/api/audit')[1]['items']
        self.assertEqual((log[0]['username'], log[0]['event']), ('sara', 'حفظ بيانات'))

        # ---- التراجع: كود v9 على قاعدة v10 كما هي ----
        back = self.start9(new)
        a = Api(back)
        s, d, _ = a.login()
        self.assertEqual((s, d['user']['username']), (200, 'mostafa'))  # v9 يتجاهل التحقق بخطوتين
        self.assertEqual(a.state(), after)
        st = a.state()['state']
        st['cash'].append(cash(5))
        rev = self.save9(a, st, after['rev'])
        self.assertEqual(rev, after['rev'] + 1)

        # ---- ثم الترقية مرة أخرى: الهاتف المربوط والسجل ما زالا موجودين ----
        again = self.start10(back)
        b = Api(again)
        self.assertEqual(b.login()[1], {'mfa': 'code'})
        b.enter()
        self.assertEqual(len(b.state()['state']['cash']), 5)
        self.assertGreaterEqual(len(b.get('/api/audit')[1]['items']), len(log))
        again.stop()


class TestPython(Flow, unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp(prefix='amanah_up_')
        self.addCleanup(shutil.rmtree, self.data, True)

    def start9(self, prev=None):
        if prev:
            prev.stop()
        return PyServer(root=self.v9 / 'src', data=self.data)

    def start10(self, prev):
        prev.stop()
        return PyServer(data=self.data)


@unittest.skipUnless(HAS_WORKER, 'يحتاج Node.js 22.19+ ثم npm install داخل مجلد cloudflare')
class TestWorker(Flow, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        try:
            os.symlink(ROOT / 'cloudflare' / 'node_modules', cls.v9 / 'src' / 'cloudflare' / 'node_modules', target_is_directory=True)
        except OSError:
            shutil.rmtree(cls.v9, ignore_errors=True)
            raise unittest.SkipTest('على Windows يحتاج تفعيل Developer Mode (إنشاء رابط لمجلد)')

    def move(self, prev, nxt):
        """ينقل جداول D1 وأعمدتها كما هي إلى خادم الإصدار الآخر."""
        for t in TABLES:
            ddl = prev.sql("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", t)
            if not ddl:
                continue
            nxt.sql(f'DROP TABLE IF EXISTS {t}')
            nxt.sql(ddl[0]['sql'])
            for r in prev.sql(f'SELECT * FROM {t}'):
                nxt.sql(f"INSERT INTO {t}({', '.join(r)}) VALUES({', '.join('?' * len(r))})", *r.values())
        prev.stop()
        return nxt

    def start9(self, prev=None):
        s = Worker(first_call=False, WORKER_ROOT=str(self.v9 / 'src' / 'cloudflare') + os.sep)
        return self.move(prev, s) if prev else s

    def start10(self, prev):
        return self.move(prev, Worker(first_call=False))  # يضيف الأعمدة الجديدة عند أول طلب، مثل أول نشر


if __name__ == '__main__':
    unittest.main(verbosity=2)
