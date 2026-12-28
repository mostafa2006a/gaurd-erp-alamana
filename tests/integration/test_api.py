"""اختبارات واجهة الخادم. كل اختبار يعمل مرتين: على server.py وعلى خادم Cloudflare، ولازم النتيجة تتطابق."""
import copy, json, sys, time, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from helpers import (HAS_WORKER, PW, Api, Inbox, PyServer, Worker, WsgiServer, cash, code, default_state, employee, forget_step, secret_of)  # noqa: E402

TABLES = ('users', 'sessions', 'login_fails', 'collections', 'records', 'audit_log', 'meta')


class Contract:
    make = None

    @classmethod
    def setUpClass(cls):
        cls.inbox = Inbox()
        cls.srv = cls.make(AMANAH_ALERT_URL=cls.inbox.url, ALERT_URL=cls.inbox.url)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.inbox.stop()

    def setUp(self):
        for t in TABLES:
            self.srv.sql(f'DELETE FROM {t}')
        self.srv.sql("INSERT INTO meta(key, value) VALUES('rev', '0'), ('schema', '1')")

    # ---- أدوات ----
    def admin(self, filled=False):
        a = Api(self.srv)
        s, d, _ = a.post('/api/setup', {'name': 'مصطفى', 'username': 'mostafa', 'password': PW})
        self.assertEqual((s, d.get('mfa')), (200, 'setup'))
        a.enter()
        if filled:
            st = default_state()
            st['employees'] = [employee(1), employee(2, 'ewan')]
            st['cash'] = [cash(1), cash(2, 'ewan', income=1000, expense=0, balance=1000)]
            self.ok(a.save(st, 0))
        return a

    def user(self, admin, name='sara', role='accountant', scope=None):
        self.ok(admin.post('/api/users', {'name': 'سارة', 'username': name, 'password': PW, 'role': role, 'scope': scope}))
        a = Api(self.srv)
        a.enter(name)
        return a

    def uid(self, name):
        return self.srv.sql('SELECT id FROM users WHERE username=?', name)[0]['id']

    def ok(self, r):
        self.assertEqual(r[0], 200, r[1])
        return r[1]

    def log(self, event=None):
        return [r for r in self.srv.sql('SELECT * FROM audit_log ORDER BY id') if event in (None, r['event'])]

    # ================= البند 3: عامل تحقق إضافي للمديرين =================
    def test_03_أول_مدير_لا_يدخل_قبل_ربط_الهاتف(self):
        a = Api(self.srv)
        s, d, h = a.post('/api/setup', {'name': 'م', 'username': 'mostafa', 'password': PW})
        self.assertEqual(s, 200)
        self.assertNotIn('Set-Cookie', h)
        self.assertEqual(a.get('/api/state')[0], 401)
        self.assertEqual(a.post('/api/setup', {'name': 'x', 'username': 'thief', 'password': PW})[0], 409)
        s, d, _ = a.login()
        s, d2, h = a.login(code=code(d['secret']))
        self.assertEqual(s, 200)
        self.assertEqual(len(set(d2['recovery'])), 8)
        self.assertTrue(d2['user']['mfa'])
        self.assertEqual(a.get('/api/state')[0], 200)

    def test_03_كلمة_المرور_وحدها_لا_تكفي_المدير(self):
        self.admin()
        b = Api(self.srv)
        s, d, h = b.login()
        self.assertEqual((s, d), (200, {'mfa': 'code'}))
        self.assertNotIn('Set-Cookie', h)
        self.assertEqual(b.get('/api/state')[0], 401)
        s, d, h = b.login(code='123456')
        self.assertEqual((s, d['mfa']), (401, 'code'))
        self.assertEqual(b.get('/api/state')[0], 401)

    def test_03_الرمز_يعمل_مرة_واحدة_فقط(self):
        self.admin()
        forget_step(self.srv, 'mostafa')
        now = code(secret_of(self.srv, 'mostafa'))
        self.ok(Api(self.srv).login(code=now))
        self.assertEqual(Api(self.srv).login(code=now)[0], 401)

    def test_03_الرمز_القديم_مرفوض_والأرقام_العربية_مقبولة(self):
        self.admin()
        forget_step(self.srv, 'mostafa')
        sec = secret_of(self.srv, 'mostafa')
        self.assertEqual(Api(self.srv).login(code=code(sec, -4))[0], 401)
        arabic = code(sec).translate(str.maketrans('0123456789', '٠١٢٣٤٥٦٧٨٩'))
        self.assertIn('user', self.ok(Api(self.srv).login(code=f' {arabic[:3]} {arabic[3:]} ')))

    def test_03_رمز_الاسترداد_يعمل_مرة_واحدة(self):
        a = Api(self.srv)
        a.post('/api/setup', {'name': 'م', 'username': 'mostafa', 'password': PW})
        rec = a.enter()['recovery']
        self.assertIn('user', self.ok(Api(self.srv).login(code=rec[0].upper())))
        self.assertEqual(Api(self.srv).login(code=rec[0])[0], 401)
        self.assertIn('user', self.ok(Api(self.srv).login(code=rec[1])))
        self.assertIn('المتبقي 6', self.log('دخول')[-1]['detail'])
        stored = self.srv.sql('SELECT mfa FROM users')[0]['mfa']
        self.assertNotIn(rec[2].replace('-', ''), stored)  # البصمة فقط

    def test_03_قفل_بعد_5_رموز_خاطئة_مهما_تغير_العنوان(self):
        self.admin()
        for i in range(5):
            self.assertEqual(Api(self.srv).login(code=f'00000{i}')[0], 401)
        self.srv.sql("UPDATE login_fails SET ip='9.9.9.9' WHERE ip<>'*'")
        forget_step(self.srv, 'mostafa')
        good = code(secret_of(self.srv, 'mostafa'))
        s, d, _ = Api(self.srv).login(code=good)
        self.assertEqual(s, 429)
        self.assertIn('دقيقة', d['error'])
        self.srv.sql("UPDATE login_fails SET until=until-901 WHERE ip='*'")
        self.assertIn('user', self.ok(Api(self.srv).login(code=code(secret_of(self.srv, 'mostafa')))))
        self.assertEqual(self.log('قفل مؤقت')[0]['detail'], 'محاولات رمز تحقق')

    def test_03_مفتاح_جديد_في_كل_عرض_قبل_التفعيل(self):
        a = Api(self.srv)
        first = a.post('/api/setup', {'name': 'م', 'username': 'mostafa', 'password': PW})[1]['secret']
        second = a.login()[1]['secret']
        self.assertNotEqual(first, second)
        self.assertEqual(a.login(code=code(first))[0], 401)

    def test_03_المحاسب_يدخل_بكلمة_المرور_ومن_يصبح_مديرا_يربط_هاتفه(self):
        a = self.admin()
        b = self.user(a)
        self.assertEqual(b.get('/api/state')[0], 200)
        self.ok(a.req('PATCH', f"/api/users/{self.uid('sara')}", {'role': 'admin'}))
        self.assertEqual(b.get('/api/state')[0], 401)  # خرج من جلسته القديمة
        self.assertEqual(b.login('sara')[1]['mfa'], 'setup')

    def test_03_تغيير_الهاتف_يحتاج_كلمة_المرور_والرمز(self):
        a = self.admin()
        for body in ({'password': 'wrong-pass', 'code': '123456'}, {'password': PW, 'code': '123456'}, {}):
            self.assertEqual(a.post('/api/mfa/reset', body)[0], 400)
        self.assertEqual(a.get('/api/state')[0], 200)  # المحاولة الخاطئة لا تخرجه
        forget_step(self.srv, 'mostafa')
        old = secret_of(self.srv, 'mostafa')
        self.ok(a.post('/api/mfa/reset', {'password': PW, 'code': code(old)}))
        self.assertEqual(a.get('/api/state')[0], 401)
        self.assertEqual(Api(self.srv).login()[1]['mfa'], 'setup')

    def test_03_مدير_آخر_يعيد_ضبط_الهاتف_ولا_يفعلها_لنفسه(self):
        a = self.admin()
        self.ok(a.post('/api/users', {'name': 'ب', 'username': 'boss2', 'password': PW, 'role': 'admin'}))
        b = Api(self.srv)
        b.enter('boss2')
        self.assertEqual(b.req('PATCH', f"/api/users/{self.uid('boss2')}", {'resetMfa': True})[0], 400)
        self.ok(b.req('PATCH', f"/api/users/{self.uid('mostafa')}", {'resetMfa': True}))
        self.assertEqual(a.get('/api/state')[0], 401)
        self.assertEqual(Api(self.srv).login()[1]['mfa'], 'setup')

    def test_03_المفتاح_لا_يظهر_في_أي_رد_بعد_التفعيل(self):
        a = self.admin()
        sec = secret_of(self.srv, 'mostafa')
        for path in ('/api/status', '/api/users', '/api/state', '/api/audit'):
            self.assertNotIn(sec, json.dumps(a.get(path)[1]))

    # ================= البند 5: انتهاء الجلسة =================
    def test_05_الخروج_ينهي_الجلسة_على_الخادم(self):
        a = self.admin()
        old = a.cookie
        self.ok(a.post('/api/logout'))
        a.cookie = old
        self.assertEqual(a.get('/api/state')[0], 401)
        self.assertEqual(self.log('خروج')[0]['username'], 'mostafa')

    def test_05_الجلسة_تنتهي_بعد_15_دقيقة_خمول(self):
        a = self.admin()
        self.srv.sql('UPDATE sessions SET last=last-890')
        self.assertEqual(a.get('/api/rev')[0], 200)
        self.srv.sql('UPDATE sessions SET last=last-20')
        self.assertEqual(a.get('/api/state')[0], 401)
        self.assertEqual(self.srv.sql('SELECT COUNT(*) AS n FROM sessions')[0]['n'], 0)

    def test_05_المزامنة_التلقائية_لا_تمد_الجلسة_والنشاط_يمدها(self):
        a = self.admin()
        self.srv.sql('UPDATE sessions SET last=last-600')
        before = self.srv.sql('SELECT last FROM sessions')[0]['last']
        a.get('/api/rev')
        self.assertEqual(self.srv.sql('SELECT last FROM sessions')[0]['last'], before)
        self.ok(a.post('/api/ping'))
        self.assertGreater(self.srv.sql('SELECT last FROM sessions')[0]['last'], before + 500)

    def test_05_تغيير_كلمة_المرور_ينهي_باقي_الأجهزة(self):
        a = self.admin()
        phone, pc = self.user(a), Api(self.srv)
        pc.enter('sara')
        self.assertEqual(phone.post('/api/password', {'old': 'x', 'new': 'An0ther-Pass7'})[0], 400)
        self.ok(phone.post('/api/password', {'old': PW, 'new': 'An0ther-Pass7'}))
        self.assertEqual(phone.get('/api/state')[0], 200)
        self.assertEqual(pc.get('/api/state')[0], 401)
        self.assertEqual(Api(self.srv).login('sara')[0], 401)

    def test_05_إيقاف_الحساب_أو_حذفه_يخرجه_فورا(self):
        a = self.admin()
        b = self.user(a)
        self.ok(a.req('PATCH', f"/api/users/{self.uid('sara')}", {'active': False}))
        self.assertEqual(b.get('/api/state')[0], 401)
        self.assertEqual(b.login('sara')[0], 401)
        self.ok(a.req('PATCH', f"/api/users/{self.uid('sara')}", {'active': True}))
        b.enter('sara')
        self.ok(a.req('DELETE', f"/api/users/{self.uid('sara')}"))
        self.assertEqual(b.get('/api/state')[0], 401)

    # ================= البنود 2 و4: كلمات المرور والمحاولات =================
    def test_02_كلمات_المرور_الضعيفة_مرفوضة(self):
        a = Api(self.srv)
        for pw in ('1234567', '12345678', 'password', 'aaaaaaaaaa', 'mostafa2026', 'Mostafa!!', 'x' * 201):
            s, d, _ = a.post('/api/setup', {'name': 'م', 'username': 'mostafa', 'password': pw})
            self.assertEqual(s, 400, pw[:20])
        self.assertEqual(self.srv.sql('SELECT COUNT(*) AS n FROM users')[0]['n'], 0)

    def test_04_قفل_بعد_5_كلمات_مرور_خاطئة(self):
        a = self.admin()
        self.user(a)
        b = Api(self.srv)
        for _ in range(5):
            self.assertEqual(b.login('sara', 'wrong-pass')[0], 401)
        self.assertEqual(b.login('sara', PW)[0], 429)
        self.srv.sql('UPDATE login_fails SET until=until-61 WHERE until>0')
        self.assertIn('user', self.ok(b.login('sara', PW)))

    # ================= البند 10: التحقق من المدخلات =================
    def test_10_قيم_غير_صالحة_تُرفض_ولا_تُحفظ(self):
        a = self.admin(filled=True)
        before = a.state()

        def emp(**k): return lambda s: s['employees'].append(employee(5, **k))
        def mov(**k): return lambda s: s['cash'].append(cash(5, **k))
        def attend(m, e, d, v): return lambda s: s['attendance'].update({m: {e: {d: v}}})
        def pay(**k): return lambda s: s['payroll'].update({'2026-11': {'items': {'EMP-lx2abc1-aa1': k}}})
        bad = {
            'مبلغ نصي': mov(expense='500'), 'مبلغ سالب': mov(expense=-1), 'مبلغ ضخم': mov(expense=1e12), 'منطقي مكان رقم': mov(expense=True),
            'تاريخ خاطئ': mov(date='2026-02-30'), 'تاريخ بصيغة أخرى': mov(date='30/10/2026'), 'سنة بعيدة': mov(date='9999-01-01'),
            'بيان طويل': mov(description='ب' * 501), 'رمز تحكم': mov(note='a\x00b'), 'شركة غير موجودة': mov(companyId='ghost'),
            'مرجع غريب': mov(ref='<script>'), 'معرف به HTML': mov(id='"><img src=x onerror=alert(1)>'), 'معرف خاص': mov(id='__proto__'),
            'معرف خاص 2': mov(id='constructor'), 'حقل مجهول': mov(isAdmin=True), 'كائن مكان نص': mov(description={'a': 1}), 'قائمة مكان نص': mov(holder=['x']),
            'اسم فارغ': emp(name='   '), 'اسم طويل': emp(name='أ' * 121), 'هاتف به حروف': emp(phone='01x'), 'يومية ضخمة': emp(dailyRate=2e6),
            'سجل بلا معرف': lambda s: s['employees'].append({'name': 'x', 'companyId': 'maven', 'dailyRate': 1}),
            'معرف مكرر': lambda s: s['employees'].append(employee(1)),
            'سجل ليس كائنًا': lambda s: s['cash'].append('x'), 'مجموعة بنوع خطأ': lambda s: s.update(cash={}), 'مجموعة مجهولة': lambda s: s.update(hack=[1]),
            'مجموعة مجهولة فارغة': lambda s: s.update({'<b>': []}),
            'شهر خاطئ': attend('2026-13', 'EMP-lx2abc1-aa1', '1', 'حاضر'), 'يوم خاطئ': attend('2026-11', 'EMP-lx2abc1-aa1', '32', 'حاضر'),
            'حالة حضور مجهولة': attend('2026-11', 'EMP-lx2abc1-aa1', '1', '<b>'), 'حضور لموظف مجهول': attend('2026-11', '__proto__', '1', 'حاضر'),
            'بدل سالب': pay(allowance=-5), 'مرتب بنوع خطأ': pay(paid='yes'), 'مفردات بها حقل مجهول': pay(snapshot={'x': 1}),
            'نسبة ضريبة': lambda s: s['companies'][0].update(taxRate=101), 'أساس ضريبة': lambda s: s['companies'][0].update(taxBasis='x'),
            'نسب الشركاء': lambda s: s['companies'][0].update(partners=[{'id': 'PAR-1', 'name': 'أ', 'rate': 60}, {'id': 'PAR-2', 'name': 'ب', 'rate': 50}]),
            'تحويل لنفس الشركة': lambda s: s['transfers'].append({'id': 'TR-1', 'date': '2026-11-01', 'fromCompanyId': 'maven', 'toCompanyId': 'maven', 'amount': 5, 'description': ''}),
            'دفعة لشريك مجهول': lambda s: s['partnerPayments'].append({'id': 'PP-1', 'companyId': 'maven', 'partnerId': 'PAR-9', 'amount': 5, 'month': '2026-11', 'date': '2026-11-01', 'note': ''}),
            'سداد لسلفة مجهولة': lambda s: s['interRepays'].append({'id': 'ILR-1', 'loanId': 'ILN-9', 'date': '2026-11-01', 'fromCompanyId': 'maven', 'toCompanyId': 'ewan', 'amount': 5, 'note': ''}),
            'حالة حضور في الإعدادات': lambda s: s['settings']['attendancePaid'].update({'x': True}), 'إعداد مجهول': lambda s: s['settings'].update(x=1),
            'مدة احتفاظ قصيرة': lambda s: s['settings'].update(retentionMonths=12), 'اسم مؤسسة ليس نصًا': lambda s: s['settings'].update(organization=5),
        }
        for name, fn in bad.items():
            with self.subTest(name):
                s, d, _ = a.change(fn)
                self.assertEqual(s, 400, d)
                self.assertTrue(d['error'].startswith('قيمة غير صالحة — '), d)
        self.assertEqual(a.state(), before)

    def test_10_بيانات_سليمة_من_كل_نوع_تُحفظ_كما_هي(self):
        a = self.admin(filled=True)

        def fill(s):
            e = 'EMP-lx2abc1-aa1'
            s['companies'][0]['partners'] = [{'id': 'PAR-1', 'name': 'شريك أ', 'rate': 33.33}, {'id': 'PAR-2', 'name': 'شريك ب', 'rate': 66.67}]
            s['loans'].append({'id': 'LOAN-1', 'employeeId': e, 'companyId': 'maven', 'date': '2026-11-02', 'amount': 300.5, 'repaid': 0, 'month': '2026-11', 'note': 'سطر\nثانٍ'})
            s['cash'].append(cash(3, ref='LOAN-1', category='سلف', expense=300.5))
            s['cash'].append(cash(4, ref=f'PAY-2026-11-{e}', category='مرتبات'))
            s['attendance']['2026-11'] = {e: {'1': 'حاضر', '30': 'غياب', '15': 'إجازة'}}
            snap = {'days': 1, 'daily': 200, 'basic': 200, 'allowance': 0, 'bonus': 50, 'gross': 250, 'loan': 300.5, 'deduction': 0, 'net': 0, 'carry': 50.5}
            s['payroll']['2026-11'] = {'items': {e: {'allowance': 0, 'bonus': 50, 'deduction': 0, 'paid': True, 'snapshot': snap,
                                                     'alloc': [{'id': 'LOAN-1', 'amt': 250}], 'rolled': [{'id': 'LOAN-1', 'from': '2026-11'}]}},
                                       'netTotal': 0, 'grossTotal': 250, 'approvedAt': '2026-11-30T10:00:00.000Z'}
            s['revenues'].append({'id': 'REV-1', 'companyId': 'maven', 'date': '2026-11-01', 'month': '2026-11', 'amount': 35520, 'description': 'فاتورة <1> & "2"', 'note': ''})
            s['expenses'].append({'id': 'EXP-1', 'companyId': 'ewan', 'date': '2026-11-01', 'month': '2026-11', 'amount': 0.01, 'description': '', 'note': '', 'holder': 'سعد'})
            s['transfers'].append({'id': 'TR-1', 'date': '2026-11-01', 'fromCompanyId': 'maven', 'toCompanyId': 'ewan', 'amount': 5, 'description': 'ت'})
            s['partnerPayments'].append({'id': 'PP-1', 'companyId': 'maven', 'partnerId': 'PAR-1', 'amount': 5, 'month': '2026-11', 'date': '2026-11-01', 'note': ''})
            s['partnerAdjustments'].append({'id': 'PA-1', 'companyId': 'maven', 'partnerId': 'PAR-2', 'month': '2026-11', 'amount': -50, 'note': '', 'date': '2026-11-01'})
            s['interLoans'].append({'id': 'ILN-1', 'date': '2026-11-01', 'fromCompanyId': 'maven', 'toCompanyId': 'ewan', 'amount': 900, 'description': '', 'note': ''})
            s['interRepays'].append({'id': 'ILR-1', 'loanId': 'ILN-1', 'date': '2026-11-03', 'fromCompanyId': 'ewan', 'toCompanyId': 'maven', 'amount': 100, 'note': ''})
            s['settings'].update(lastBackupAt='2026-11-30T10:00:00.000Z', retentionMonths=60)
            self.want = copy.deepcopy(s)
        self.ok(a.change(fill))
        got = a.state()['state']
        for k, v in self.want.items():
            if k != 'audit':
                self.assertEqual(got[k], v, k)

    def test_10_بيانات_قديمة_غير_مطابقة_لا_توقف_العمل(self):
        a = self.admin(filled=True)
        old = {**cash(9), 'date': '', 'expense': '750', 'legacyField': 1}
        self.srv.sql("INSERT INTO records(coll, k, pos, data, h) VALUES('cash', ?, 50, ?, 'old')", old['id'], json.dumps(old, ensure_ascii=False))
        self.ok(a.change(lambda s: s['cash'].append(cash(3))))                       # حفظ حركة أخرى
        self.ok(a.change(lambda s: s['cash'][2].update(note='ملاحظة جديدة')))         # تعديل حقل سليم في السجل القديم
        self.assertEqual(a.state()['state']['cash'][2]['expense'], '750')
        self.assertEqual(a.change(lambda s: s['cash'][2].update(expense='800'))[0], 400)  # والقيمة الجديدة لازم تكون سليمة
        self.ok(a.change(lambda s: s['cash'][2].update(expense=800, date='2026-10-01')))

    def test_10_طلبات_مشوهة_ترد_400_لا_500(self):
        a = self.admin(filled=True)
        rev = a.state()['rev']
        raws = [b'{', b'[]', b'"x"', b'\xff\xfe', b'{"baseRev":NaN,"state":{}}', b'[' * 5000, b'{"baseRev":' + str(rev).encode() + b',"state":{"companies":[],"employees":"x"}}']
        for raw in raws:
            with self.subTest(raw[:30]):
                self.assertEqual(a.req('PUT', '/api/state', raw=raw)[0], 400)
        st = a.state()['state']
        text = json.dumps({'baseRev': rev, 'state': {**st, 'cash': st['cash'] + [cash(7, expense=123456)]}}).replace('123456', '1e999')
        self.assertEqual(a.req('PUT', '/api/state', raw=text.encode())[0], 400)
        for body in ({'username': ['a'], 'password': {}}, {'username': None}, {'username': 'x' * 5000, 'password': 'y'}):
            self.assertIn(a.post('/api/login', body)[0], (400, 401))
        self.assertEqual(a.get('/api/state')[0], 200)
        self.assertNotIn('Traceback', self.srv.output())

    def test_10_حد_حجم_الطلب(self):
        self.assertEqual(Api(self.srv).req('POST', '/api/login', raw=b'{"username":"' + b'a' * 70000 + b'"}')[0], 413)

    def test_10_مجموعة_لم_تُرسل_لا_تُحذف(self):
        a = self.admin(filled=True)
        d = a.state()
        st = {k: v for k, v in d['state'].items() if k not in ('cash', 'audit')}
        st['settings']['organization'] = 'اسم جديد'
        self.ok(a.save(st, d['rev']))
        self.assertEqual(a.state()['state']['cash'], d['state']['cash'])

    def test_10_دور_بأسماء_خاصة_مرفوض(self):
        a = self.admin()
        for role in ('constructor', 'toString', '__proto__', '', None, 'root', [], ['admin'], {'a': 1}, 5, True):
            self.assertEqual(a.post('/api/users', {'name': 'x', 'username': 'xx1', 'password': PW, 'role': role})[0], 400, role)

    def test_10_أنواع_خاطئة_في_طلبات_المستخدمين_لا_ترد_500(self):
        a = self.admin()
        self.user(a)
        path = '/api/users/' + self.uid('sara')
        for body in ({'role': []}, {'role': ['viewer']}, {'role': {'a': 1}}, {'role': 7}, {'scope': 5}, {'scope': ['x']}, {'password': 'x'}, {'password': ['a' * 9]}):
            self.assertEqual(a.req('PATCH', path, body)[0], 400, body)
        for scope in ({'pages': 5}, {'pages': [[], {}, None, 'nope']}, {'companies': 'maven'}, {'companies': [1, None, {}]}):
            self.assertEqual(a.req('PATCH', path, {'scope': scope})[0], 200, scope)  # قيم مجهولة تُهمل
        self.assertIsNone(self.srv.sql('SELECT scope FROM users WHERE username=?', 'sara')[0]['scope'])
        self.assertEqual(self.srv.sql('SELECT role FROM users WHERE username=?', 'sara')[0]['role'], 'accountant')
        for body in ({'old': [], 'new': {}}, {'old': None}, {}):
            self.assertEqual(a.post('/api/password', body)[0], 400, body)

    # ================= البند 12: معرّفات خطرة لا تدخل أصلًا =================
    def test_12_معرف_شركة_به_وسوم_مرفوض(self):
        a = self.admin(filled=True)
        co = {'id': 'x"><svg onload=alert(1)>', 'name': 'ش', 'monthlyRevenue': 0, 'taxRate': 0, 'taxBasis': 'net', 'active': True, 'partners': []}
        self.assertEqual(a.change(lambda s: s['companies'].append(co))[0], 400)

    # ================= البند 24: سجل العمليات =================
    def test_24_السجل_يكتبه_الخادم_ولا_يصدق_الواجهة(self):
        a = self.admin(filled=True)
        b = self.user(a)
        fake = [{'id': 'AUD-x1', 'at': '2000-01-01T00:00:00Z', 'by': 'mostafa', 'action': 'لا شيء مهم', 'meta': {}}]
        self.ok(b.change(lambda s: s['cash'][0].update(expense=50000), fake))
        row = self.log('حفظ بيانات')[-1]
        self.assertEqual(row['username'], 'sara')
        self.assertIn('المنصرف من 500 إلى 50000', row['detail'])
        self.assertNotIn('2000-01-01', row['at'])
        mine = a.state()['state']['audit'][-1]
        self.assertEqual((mine['by'], mine['action']), ('sara', 'لا شيء مهم'))
        self.assertNotIn('2000-01-01', mine['at'])

    def test_24_التعديل_يُسجل_حتى_لو_لم_تعلنه_الواجهة(self):
        a = self.admin(filled=True)
        self.ok(a.change(lambda s: s['cash'].pop(0)))
        self.assertIn('حذف — الخزينة CASH-lx2abc1-bb1', self.log('حفظ بيانات')[-1]['detail'])

    def test_24_لا_يمكن_مسح_السجل_أو_تعديله_من_الواجهة(self):
        a = self.admin(filled=True)
        self.ok(a.change(lambda s: s['cash'][0].update(note='١'), [{'id': 'AUD-1', 'action': 'أصلي', 'meta': {}}]))
        d = a.state()
        n = len(self.log())
        self.ok(a.req('PUT', '/api/state', {'baseRev': d['rev'], 'state': {**d['state'], 'audit': []}}))  # محاولة إرسال سجل فارغ
        self.ok(a.req('PUT', '/api/state', {'baseRev': a.state()['rev'], 'state': {**d['state'], 'audit': [{'id': 'AUD-1', 'action': 'مزور', 'by': 'x'}]},
                                            'audit': [{'id': 'AUD-1', 'action': 'مزور', 'meta': {}}]}))
        self.assertEqual([x['action'] for x in a.state()['state']['audit']], ['أصلي'])
        self.assertGreaterEqual(len(self.log()), n)
        for m in ('POST', 'PUT', 'PATCH', 'DELETE'):
            self.assertIn(a.req(m, '/api/audit', {})[0], (404, 405))

    def test_24_السجل_للمدير_فقط_وبلا_أسرار(self):
        a = self.admin(filled=True)
        b, v = self.user(a), self.user(a, 'viewer1', 'viewer')
        self.assertEqual(b.get('/api/audit')[0], 403)
        self.assertEqual(v.get('/api/audit')[0], 403)
        self.assertEqual(Api(self.srv).get('/api/audit')[0], 401)
        Api(self.srv).login('Secret-Typed-As-User', 'x')
        self.ok(b.post('/api/password', {'old': PW, 'new': 'An0ther-Pass7'}))
        d = self.ok(a.get('/api/audit'))
        text = json.dumps(d, ensure_ascii=False)
        for secret in (PW, 'An0ther-Pass7', a.cookie.split('=')[1], secret_of(self.srv, 'mostafa'), 'secret-typed-as-user', 'حارس تجريبي', '01000000001'):
            self.assertNotIn(secret.lower(), text.lower())
        events = {i['event'] for i in d['items']}
        self.assertLessEqual({'إنشاء المدير الأول', 'تفعيل التحقق بخطوتين', 'دخول', 'إضافة مستخدم', 'محاولة دخول فاشلة', 'تغيير كلمة المرور', 'حفظ بيانات'}, events)

    def test_24_صفحات_السجل(self):
        a = self.admin()
        for i in range(230):
            self.srv.sql("INSERT INTO audit_log(at, username, event) VALUES('2026-12-01T00:00:00', 'x', ?)", f'حدث {i}')
        p1 = self.ok(a.get('/api/audit'))
        p2 = self.ok(a.get(f"/api/audit/{p1['items'][-1]['id']}"))
        p3 = self.ok(a.get(f"/api/audit/{p2['items'][-1]['id']}"))
        self.assertEqual((len(p1['items']), len(p2['items']), p1['more'], p3['more']), (100, 100, True, False))
        self.assertEqual(len({i['id'] for p in (p1, p2, p3) for i in p['items']}), len(self.log()))
        self.assertEqual(a.get('/api/audit/1DROP')[0], 400)

    def test_24_حفظ_بلا_تغيير_لا_يكتب_شيئا(self):
        a = self.admin(filled=True)
        d, n = a.state(), len(self.log())
        self.assertEqual(self.ok(a.save(d['state'], d['rev']))['rev'], d['rev'])
        self.assertEqual(len(self.log()), n)

    def test_23_التنظيف_اليومي_يحذف_ما_انتهت_مدته_فقط(self):
        a = self.admin(filled=True)
        self.ok(a.change(lambda s: s['cash'][0].update(note='١'), [{'id': 'AUD-new', 'action': 'جديد', 'meta': {}}]))
        self.srv.sql("INSERT INTO audit_log(at, username, ip, event) VALUES('2019-01-01T00:00:00', 'x', '1.1.1.1', 'قديم')")
        old = json.dumps({'id': 'AUD-old', 'at': '2019-01-01T00:00:00.000Z', 'by': 'x', 'action': 'قديم', 'meta': {}})
        self.srv.sql("INSERT INTO records(coll, k, pos, data, h) VALUES('audit', 'AUD-old', -1, ?, 'h')", old)
        self.srv.sql("INSERT INTO login_fails(ip, username, n, until) VALUES('2.2.2.2', 'x', 1, 0)")
        self.srv.sql("UPDATE meta SET value='2000-01-01' WHERE key='purged_on'")
        n = len(self.log())
        b = Api(self.srv)
        b.enter()
        self.assertEqual([x['action'] for x in b.state()['state']['audit']], ['جديد'])
        self.assertNotIn('قديم', [r['event'] for r in self.log()])
        self.assertEqual(len(self.log()), n - 1 + 1)  # حُذف القديم وأضيف حدث الدخول
        self.assertEqual(self.srv.sql("SELECT COUNT(*) AS n FROM login_fails WHERE ip='2.2.2.2'")[0]['n'], 0)

    def test_23_سجل_قديم_تالف_لا_يمنع_الدخول(self):
        self.admin(filled=True)
        for k, data in (('#0', '"نص"'), ('#1', '[1]'), ('#2', 'null'), ('#3', '{"at": 5}')):
            self.srv.sql("INSERT INTO records(coll, k, pos, data, h) VALUES('audit', ?, -5, ?, 'h')", k, data)
        self.srv.sql("UPDATE meta SET value='2000-01-01' WHERE key='purged_on'")
        self.assertIn('user', Api(self.srv).enter())
        self.assertNotEqual(self.srv.sql("SELECT value FROM meta WHERE key='purged_on'")[0]['value'], '2000-01-01')

    def test_23_فشل_التنظيف_لا_يمنع_الدخول_ويصل_به_تنبيه(self):
        self.admin(filled=True)
        self.srv.sql("INSERT INTO audit_log(at, event) VALUES('2019-01-01T00:00:00', 'قديم')")
        self.srv.sql("UPDATE meta SET value='2000-01-01' WHERE key='purged_on'")
        self.srv.sql("CREATE TRIGGER stop_purge BEFORE DELETE ON audit_log BEGIN SELECT RAISE(ABORT, 'x'); END")
        try:
            self.assertIn('user', Api(self.srv).enter())
        finally:
            self.srv.sql('DROP TRIGGER stop_purge')
        self.assertTrue(self.inbox.wait('التنظيف اليومي'))

    # ================= الاسترجاع =================
    def test_26_استرجاع_نسخة_قديمة_يصحح_الأنواع_ويحفظ_السجل(self):
        a = self.admin(filled=True)
        self.ok(a.change(lambda s: s['cash'][0].update(note='١'), [{'id': 'AUD-1', 'action': 'قبل الاسترجاع', 'meta': {}}]))
        f = default_state()
        f['employees'] = [{**employee(3), 'dailyRate': '250', 'active': 1, 'phone': None}]
        f['cash'] = [{**cash(8), 'x': 1, 'expense': '99.5'}]
        f['oldThing'] = [1]
        f['audit'] = [{'id': 'AUD-file', 'action': 'من الملف', 'by': 'x', 'at': 'y'}]
        s, d, _ = a.req('PUT', '/api/state', {'baseRev': -1, 'state': f, 'restore': True})
        self.assertEqual((s, d['fixed']), (200, 6), d)
        st = a.state()['state']
        self.assertEqual((st['employees'][0]['dailyRate'], st['employees'][0]['active'], st['employees'][0]['phone']), (250, True, ''))
        self.assertEqual((st['cash'][0]['expense'], 'x' in st['cash'][0], 'oldThing' in st), (99.5, False, False))
        self.assertEqual([x['action'] for x in st['audit']], ['قبل الاسترجاع'])
        self.assertIn('صُحِّحت', self.log('استرجاع نسخة')[0]['detail'])
        self.ok(a.change(lambda s: s['cash'][0].update(note='بعد')))  # البيانات المسترجعة قابلة للتعديل

    def test_26_ملف_استرجاع_خبيث_مرفوض(self):
        a = self.admin(filled=True)
        before = a.state()
        for fn in (lambda s: s['employees'].append(employee(3, id='x"><img src=x>')), lambda s: s.update(employees=['x']), lambda s: s.update(cash={}),
                   lambda s: s['employees'].extend([employee(3), employee(3)]), lambda s: s['cash'].append({k: v for k, v in cash(3).items() if k != 'id'}),
                   lambda s: s['companies'].append({'id': '__proto__', 'name': 'x'})):
            f = default_state()
            fn(f)
            self.assertEqual(a.req('PUT', '/api/state', {'baseRev': -1, 'state': f, 'restore': True})[0], 400)
        self.assertEqual(a.state(), before)

    def test_26_سجل_الملف_يُستورد_على_خادم_جديد_فقط(self):
        a = self.admin()
        f = {**default_state(), 'audit': [{'id': 'AUD-1', 'action': 'قديم\nسطر', 'by': 'saad', 'at': '2026-10-01T00:00:00Z', 'meta': {'a': 1}}, 'x', {'id': '<b>'}]}
        self.ok(a.req('PUT', '/api/state', {'baseRev': 0, 'state': f, 'restore': True}))
        self.assertEqual(a.state()['state']['audit'], [{'id': 'AUD-1', 'at': '2026-10-01T00:00:00Z', 'by': 'saad', 'action': 'قديم سطر', 'meta': {'a': 1}}])

    def test_26_الاسترجاع_للمدير_فقط(self):
        a = self.admin(filled=True)
        b = self.user(a)
        self.assertEqual(b.req('PUT', '/api/state', {'baseRev': 1, 'state': default_state(), 'restore': True})[0], 403)

    # ================= البنود 7 و8: الصلاحيات (تأكد أن الإصلاحات لم تكسرها) =================
    def test_08_المقيد_بشركة_لا_يرى_ولا_يعدل_غيرها(self):
        a = self.admin(filled=True)
        b = self.user(a, scope={'companies': ['ewan'], 'pages': ['employees', 'cash']})
        st = b.state()['state']
        self.assertEqual(([c['id'] for c in st['companies']], [e['companyId'] for e in st['employees']], len(st['cash'])), (['ewan'], ['ewan'], 1))
        self.assertEqual(b.change(lambda s: s['cash'].append(cash(6, 'maven')))[0], 403)
        self.assertEqual(b.change(lambda s: s['settings'].update(organization='x'))[0], 403)
        self.ok(b.change(lambda s: s['cash'].append(cash(6, 'ewan')), [{'id': 'AUD-9', 'action': 'إضافة', 'meta': {}}]))
        full = a.state()['state']
        self.assertEqual(len(full['cash']), 3)
        self.assertEqual(len(full['employees']), 2)
        self.assertEqual([x['by'] for x in b.state()['state']['audit']], ['sara'])

    def test_07_المشاهد_يقرأ_فقط_والمحاسب_لا_يدير_المستخدمين(self):
        a = self.admin(filled=True)
        v, b = self.user(a, 'viewer1', 'viewer'), self.user(a)
        self.assertEqual(v.change(lambda s: s['cash'].pop())[0], 403)
        for m, p in (('GET', '/api/users'), ('POST', '/api/users'), ('POST', '/api/alert-test'), ('DELETE', f"/api/users/{self.uid('mostafa')}")):
            self.assertEqual(b.req(m, p, {} if m != 'GET' else None)[0], 403, p)

    def test_تعديل_متزامن_لا_يمسح_عمل_الآخر(self):
        a = self.admin(filled=True)
        b = self.user(a)
        d = b.state()
        self.ok(a.change(lambda s: s['cash'].append(cash(3))))
        s, e, _ = b.save(d['state'], d['rev'])
        self.assertEqual((s, e['by']), (409, 'mostafa'))
        self.assertEqual(len(a.state()['state']['cash']), 3)

    # ================= البنود 6 و13 و14 و17 و18 و21: طبقة HTTP =================
    def test_13_طلب_بلا_ترويسة_الحماية_مرفوض(self):
        a = self.admin()
        self.assertEqual(a.post('/api/logout', headers={'X-Requested-With': None})[0], 403)
        self.assertEqual(a.get('/api/state')[0], 200)

    def test_14_لا_سماح_لموقع_آخر(self):
        a = self.admin()
        for m in ('GET', 'OPTIONS'):
            h = {k.lower() for k in a.req(m, '/api/state', headers={'Origin': 'https://evil.example'})[2]}
            self.assertFalse(h & {'access-control-allow-origin', 'access-control-allow-credentials'})

    def test_17_https_الكوكي_آمن_والتحويل(self):
        s, h = self.srv.absolute('https://app.example.com/api/health')
        self.assertEqual((s, 'max-age=31536000' in h.get('strict-transport-security', '')), (200, True))
        if self.srv.name == 'worker.js':
            self.assertEqual(self.srv.absolute('http://app.example.com/')[0], 301)
            self.assertEqual(self.srv.absolute('http://app.example.com/api/login', 'POST')[0], 403)
        a = Api(self.srv)
        a.post('/api/setup', {'name': 'م', 'username': 'mostafa', 'password': PW})
        d = a.login()[1]
        h = a.post('/api/login', {'username': 'mostafa', 'password': PW, 'code': code(d['secret'])}, headers={'X-Forwarded-Proto': 'https'})[2]
        ck = next(v for k, v in h.items() if k.lower() == 'set-cookie')
        for flag in ('HttpOnly', 'Secure', 'SameSite=Strict'):
            self.assertIn(flag, ck)

    def test_18_ترويسات_الأمان_والملفات_المسموحة_فقط(self):
        a = Api(self.srv)
        s, d, h = a.get('/')
        h = {k.lower(): v for k, v in h.items()}
        self.assertEqual(s, 200)
        for part in ("default-src 'self'", "frame-ancestors 'none'", "object-src 'none'", "base-uri 'none'", "form-action 'self'"):
            self.assertIn(part, h['content-security-policy'])
        self.assertNotIn("script-src 'unsafe", h['content-security-policy'])
        self.assertEqual((h['x-content-type-options'], h['x-frame-options']), ('nosniff', 'DENY'))
        for p in ('/server.py', '/rules.json', '/validation.py', '/data/amanah.db', '/../server.py', '/%2e%2e/server.py', '/.git/config', '/tests/helpers.py', '/cloudflare/wrangler.jsonc'):
            self.assertEqual(a.get(p)[0], 404, p)
        for p in ('/qr.js', '/auth.js', '/app.js', '/sw.js', '/manifest.webmanifest'):
            self.assertEqual(a.get(p)[0], 200, p)

    def test_21_رقم_الإصدار_ظاهر_للفحص(self):
        self.assertEqual(self.ok(Api(self.srv).get('/api/health')), {'ok': True, 'version': '10'})

    # ================= البند 25: التنبيهات =================
    def test_25_التنبيهات_تصل_وبلا_أسماء(self):
        a = self.admin(filled=True)
        self.ok(a.post('/api/alert-test'))
        self.assertTrue(self.inbox.wait('تجربة تنبيه'))
        self.assertEqual(self.log('تجربة تنبيه')[0]['detail'], 'تم الإرسال')
        self.ok(a.req('PUT', '/api/state', {'baseRev': 0, 'state': default_state(), 'restore': True}))
        self.assertTrue(self.inbox.wait('استرجاع نسخة'))
        for _ in range(5):
            Api(self.srv).login(pw='wrong-pass')
        self.assertTrue(self.inbox.wait('قفل مؤقت'))
        before = len([m for m in self.inbox.got if 'قفل مؤقت' in m])
        self.srv.sql('DELETE FROM login_fails')
        for _ in range(5):
            Api(self.srv).login(pw='wrong-pass')
        time.sleep(0.5)
        self.assertEqual(len([m for m in self.inbox.got if 'قفل مؤقت' in m]), before)  # لا إغراق: تنبيه واحد كل 10 دقائق
        for m in self.inbox.got:
            for private in ('mostafa', 'مصطفى', '127.0.0.1', PW):
                self.assertNotIn(private, m)


class TestPython(Contract, unittest.TestCase):
    make = PyServer


class TestHosting(Contract, unittest.TestCase):
    """استضافة cPanel."""
    make = WsgiServer


@unittest.skipUnless(HAS_WORKER, 'يحتاج Node.js 22.19+ ثم npm install داخل مجلد cloudflare')
class TestWorker(Contract, unittest.TestCase):
    make = Worker


if __name__ == '__main__':
    unittest.main(verbosity=2)
