"""رحلات المستخدم في متصفح حقيقي على الخادمين. يتأكد أن كل نموذج وزر حفظ في البرنامج يمر من التحقق الجديد على الخادم."""
import json, os, re, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from helpers import (HAS_WORKER, PW, ROOT, Api, PyServer, Worker, cash, code, default_state, employee, forget_step, secret_of)  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

TABLES = ('users', 'sessions', 'login_fails', 'collections', 'records', 'audit_log', 'meta')
E1 = 'EMP-lx2abc1-aa1'


class App:
    make = None
    mobile = False

    @classmethod
    def setUpClass(cls):
        cls.srv = cls.make()
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.srv.stop()

    def setUp(self):
        for t in TABLES:
            self.srv.sql(f'DELETE FROM {t}')
        self.srv.sql("INSERT INTO meta(key, value) VALUES('rev', '0'), ('schema', '1')")
        self.errors, self.dialogs, self.contexts = [], [], []

    def tearDown(self):
        for c in self.contexts:
            c.close()
        # 401 و400 متوقعة في الاختبارات التي تجرّب الرفض، وما عداها خطأ
        self.assertEqual([e for e in self.errors if 'Failed to load resource' not in e and 'ERR_' not in e and 'fonts.g' not in e], [])

    # ---- أدوات ----
    def context(self):
        o = {**self.pw.devices['Pixel 7']} if self.mobile else {'viewport': {'width': 1366, 'height': 900}}
        c = self.browser.new_context(locale='ar-EG', timezone_id='Africa/Cairo', accept_downloads=True, service_workers='block', **o)
        self.contexts.append(c)
        return c

    def page(self, cookie=None, ctx=None):
        ctx = ctx or self.context()
        if cookie:
            k, v = cookie.split('=', 1)
            ctx.add_cookies([{'name': k, 'value': v, 'url': self.srv.url}])
        pg = ctx.new_page()
        pg.set_default_timeout(8000)
        pg.on('console', lambda m: self.errors.append(m.text) if m.type == 'error' else None)
        pg.on('pageerror', lambda e: self.errors.append('pageerror: ' + str(e)))
        pg.on('dialog', lambda d: (self.dialogs.append(d.message), d.accept()))
        pg.goto(self.srv.url)
        return pg

    def inside(self, fill=None):
        """مدير داخل البرنامج ببيانات جاهزة."""
        a = Api(self.srv)
        a.post('/api/setup', {'name': 'مصطفى', 'username': 'mostafa', 'password': PW})
        a.enter()
        st = default_state()
        st['companies'][0]['partners'] = [{'id': 'PAR-1', 'name': 'شريك أ', 'rate': 40}]
        st['employees'] = [employee(1), employee(2, 'ewan')]
        if fill:
            fill(st)
        self.assertEqual(a.save(st, 0)[0], 200)
        pg = self.page(a.cookie)
        pg.wait_for_selector('#content .stat-card')
        return a, pg

    def go(self, pg, route):
        if self.mobile:
            b = pg.locator(f'#bottomNav [data-route={route}]')
            if not b.count():
                pg.click('[data-more]')
                b = pg.locator(f'#nav [data-route={route}]')
            b.click()
        else:
            pg.click(f'#nav [data-route={route}]')
        pg.wait_for_function('r => currentRoute === r', arg=route)

    def act(self, pg, action, nth=0, **data):
        pg.locator(f'[data-action="{action}"]' + ''.join(f'[data-{k}="{v}"]' for k, v in data.items())).nth(nth).click()

    def form(self, pg, **values):
        """يملأ نافذة ويحفظها ويتأكد أنها أُغلقت."""
        m = pg.locator('.modal-backdrop').last
        for k, v in values.items():
            el = m.locator('#' + k)
            if el.evaluate('e => e.tagName') == 'SELECT':
                el.select_option(v)
            else:
                el.fill(str(v))
        m.locator('#modalSave').click()
        pg.wait_for_function('() => !document.querySelector(".modal-backdrop")')

    def saved(self, pg, a):
        """ينتظر الحفظ ويعيد البيانات كما هي على الخادم، ويفشل لو رفض الخادم العملية."""
        pg.wait_for_function('() => !dirty && !saving && !saveTimer')
        toast = pg.locator('#toast').inner_text()
        self.assertNotIn('لم تُحفظ', toast)
        d = a.state()
        self.assertEqual(pg.evaluate('serverRev'), d['rev'])
        self.assertEqual(json.loads(pg.evaluate('snap()')), {**d['state'], 'audit': 0})  # ما على الشاشة = ما على الخادم
        return d['state']

    # ================= الرحلات =================
    def test_03_أول_تشغيل_وربط_الهاتف_والدخول_والخروج(self):
        pg = self.page()
        self.assertEqual(pg.evaluate('document.documentElement.dir'), 'rtl')
        for k, v in {'aName': 'مصطفى', 'aUser': 'mostafa', 'aPass': PW, 'aPass2': PW}.items():
            pg.fill('#' + k, v)
        pg.click('#aSubmit')
        pg.wait_for_selector('.auth-qr svg')
        self.assertTrue(pg.locator('.auth-alt a').get_attribute('href').startswith('otpauth://totp/'))
        pg.fill('#mCode', '000000')
        pg.click('#mSubmit')
        pg.wait_for_selector('#authErr:visible')
        self.assertIn('غير صحيح', pg.locator('#authErr').inner_text())
        key = pg.locator('.auth-key code').inner_text().replace(' ', '')
        pg.fill('#mCode', code(key))
        pg.click('#mSubmit')
        pg.wait_for_selector('.auth-codes')
        codes = pg.locator('.auth-codes code').all_inner_texts()
        self.assertEqual(len(codes), 8)
        self.assertTrue(pg.locator('#rGo').is_disabled())
        with pg.expect_download() as dl:
            pg.click('#rSave')
        self.assertIn(codes[0], Path(dl.value.path()).read_text(encoding='utf-8-sig'))
        pg.check('#rOk')
        pg.click('#rGo')
        pg.wait_for_selector('#content .stat-card')
        # خروج ثم دخول برمز استرداد
        if self.mobile:
            pg.click('[data-more]')
        pg.click('[data-action=logout]')
        pg.wait_for_selector('#aUser')
        pg.reload()
        pg.wait_for_selector('#aUser')
        pg.fill('#aUser', 'mostafa')
        pg.fill('#aPass', PW)
        pg.click('#aSubmit')
        pg.fill('#mCode', codes[3])
        pg.click('#mSubmit')
        pg.wait_for_selector('#content .stat-card')

    def test_شاشة_الشركات_والشركاء(self):
        a, pg = self.inside()
        self.go(pg, 'companies')
        self.act(pg, 'edit-company', id='maven')
        pg.click('#addPartner')
        pg.locator('.partner-edit .p-name').last.fill('شريك ب')
        pg.locator('.partner-edit .p-rate').last.fill('60')
        self.form(pg, fName='مايفين للحراسة', fRevenue=40000, fTax='11.5')
        co = self.saved(pg, a)['companies'][0]
        self.assertEqual((co['name'], co['monthlyRevenue'], co['taxRate'], [p['rate'] for p in co['partners']]), ('مايفين للحراسة', 40000, 11.5, [40, 60]))
        self.act(pg, 'add-company')
        self.form(pg, fName='شركة جديدة', fRevenue='', fTax='')
        new = self.saved(pg, a)['companies'][2]
        self.act(pg, 'delete-company', id=new['id'])
        self.form(pg)
        self.assertEqual(len(self.saved(pg, a)['companies']), 2)
        self.go(pg, 'partners')
        self.act(pg, 'add-partner-payment', company='maven')
        self.form(pg, fAmount=500)
        self.act(pg, 'add-partner-adjustment', company='maven')
        self.form(pg, fAmount='75.5', fType='-1', fNote='خصم')
        st = self.saved(pg, a)
        self.assertEqual((st['partnerPayments'][0]['amount'], st['partnerAdjustments'][0]['amount'], st['cash'][0]['category']), (500, -75.5, 'شركاء'))
        self.go(pg, 'settlements')
        self.act(pg, 'delete-partner-adjustment')
        self.assertEqual(self.saved(pg, a)['partnerAdjustments'], [])

    def test_شاشة_الموظفون_والحضور_والمرتبات_والسلف(self):
        a, pg = self.inside()
        self.go(pg, 'employees')
        self.act(pg, 'add-employee')
        self.form(pg, fNo='205', fName='محمود "أبو علي" <تجربة>', fRate='180.5', fPhone='٠١٠ 1234-5678')
        e = self.saved(pg, a)['employees'][2]
        self.assertEqual((e['name'], e['dailyRate'], e['phone']), ('محمود "أبو علي" <تجربة>', 180.5, '01012345678'))
        self.act(pg, 'edit-employee', id=e['id'])
        self.form(pg, fActive='0', fJob='مشرف')
        self.assertFalse(self.saved(pg, a)['employees'][2]['active'])
        self.go(pg, 'attendance')
        for day in (1, 2, 3):
            self.act(pg, 'att-cycle', emp=E1, day=day)
        self.act(pg, 'att-cycle', emp=E1, day=3)  # حاضر ← غياب
        month = pg.evaluate('sel.att')
        self.assertEqual(self.saved(pg, a)['attendance'][month][E1], {'1': 'حاضر', '2': 'حاضر', '3': 'غياب'})
        self.go(pg, 'loans')
        self.act(pg, 'add-loan')
        self.form(pg, fEmp=E1, fAmount=1000, fNote='سلفة\nعلى سطرين')
        self.assertEqual(self.saved(pg, a)['cash'][0]['category'], 'سلف')
        self.go(pg, 'payroll')
        for field, v in (('allowance', '50'), ('bonus', '25.5'), ('deduction', '10')):
            i = pg.locator(f'[data-pay-field={field}][data-emp="{E1}"]')
            i.fill(v)
            i.press('Tab')
        self.saved(pg, a)
        self.act(pg, 'save-payroll')
        self.act(pg, 'payroll-paid', emp=E1)
        st = self.saved(pg, a)
        it = st['payroll'][month]['items'][E1]
        self.assertTrue(it['paid'])
        self.assertEqual((it['snapshot']['days'], it['snapshot']['gross'], it['snapshot']['carry']), (2, 475.5, 534.5))
        self.assertNotEqual(st['loans'][0]['month'], month)  # الباقي رُحّل
        self.act(pg, 'payroll-paid', emp=E1)  # إلغاء الصرف
        st = self.saved(pg, a)
        self.assertEqual((st['loans'][0]['repaid'], st['loans'][0]['month'], st['payroll'][month]['items'][E1]['paid']), (0, month, False))
        self.act(pg, 'report-slip-one', emp=E1)
        pg.wait_for_selector('.slip-preview img')
        pg.click('#slipClose')

    def test_شاشة_الخزينة_كل_الحركات(self):
        a, pg = self.inside()
        self.go(pg, 'cash')
        self.act(pg, 'add-revenue')
        self.form(pg, fAmount='35520', fDesc='فاتورة نوفمبر', fNote='ملاحظة')
        self.act(pg, 'add-expense')
        self.form(pg, fAmount='0.75', fDesc='أدوات')
        self.act(pg, 'add-cash')
        self.form(pg, fExpense='120', fDesc='')
        st = self.saved(pg, a)
        self.assertEqual((len(st['cash']), len(st['revenues']), len(st['expenses'])), (3, 1, 1))
        self.assertEqual(st['cash'][2]['balance'], 35399.25)
        rev = next(c for c in st['cash'] if c.get('ref', '').startswith('REV-'))
        self.act(pg, 'edit-cash', id=rev['id'])
        self.form(pg, eAmount='36000', eDesc='بيان معدل')
        st = self.saved(pg, a)
        self.assertEqual((st['revenues'][0]['amount'], st['revenues'][0]['description']), (36000, 'بيان معدل'))
        pg.fill('#cashQ', 'أدوات')
        self.assertEqual(pg.locator('#cashBody tr').count(), 1)
        with pg.expect_download() as dl:
            pg.click('#cashExport')
        self.assertTrue(dl.value.suggested_filename.endswith('.xlsx'))
        self.act(pg, 'delete-cash')
        self.assertEqual(len(self.saved(pg, a)['expenses']), 0)
        log = a.get('/api/audit')[1]['items']
        self.assertTrue(any('المبلغ من 35520 إلى 36000' in (i['detail'] or '') for i in log))
        self.assertTrue(any('العملية: حذف حركة خزينة' in (i['detail'] or '') for i in log))

    def test_شاشة_التحويلات_والسلف_بين_الشركات(self):
        a, pg = self.inside()
        self.go(pg, 'loans')
        self.act(pg, 'add-transfer')
        self.form(pg, fFrom='maven', fTo='ewan', fAmount=700)
        self.assertEqual(len(self.saved(pg, a)['cash']), 2)
        self.act(pg, 'transfer-to-interloan')
        st = self.saved(pg, a)
        self.assertEqual((st['transfers'], st['interLoans'][0]['amount']), ([], 700))
        self.act(pg, 'add-interloan')
        self.form(pg, fFrom='ewan', fTo='maven', fAmount='250.25', fDesc='لصرف المرتبات')
        self.act(pg, 'repay-interloan', nth=0)
        self.form(pg)
        st = self.saved(pg, a)
        self.assertEqual((len(st['interLoans']), len(st['interRepays']), len(st['cash'])), (2, 1, 6))
        self.act(pg, 'report-interloan-repays')
        pg.click('[data-del]')
        self.assertEqual(self.saved(pg, a)['interRepays'], [])
        pg.click('[data-close]')
        self.act(pg, 'delete-interloan', nth=0)
        self.act(pg, 'delete-interloan', nth=0)
        st = self.saved(pg, a)
        self.assertEqual((st['interLoans'], st['cash']), ([], []))

    def test_شاشة_الاستيراد_من_CSV_ويتخطى_الصف_الكبير(self):
        a, pg = self.inside()
        d = Path(tempfile.mkdtemp())
        (d / 'emp.csv').write_text('الاسم,الرقم الوظيفي,الشركة,قيمة اليوم,رقم الهاتف\nحسن,301,ايوان,210,01055555555\n' + 'ط' * 130 + ',302,ايوان,210,\n', encoding='utf-8')
        (d / 'cash.csv').write_text('التاريخ,البيان,الإيراد,المنصرف,الشركة\n24/10/2026,إيراد,5000,,مايفين\n2026-10-25,صيانة,,99.9,ايوان\n2026-10-26,ضخم,,5000000000,ايوان\n', encoding='utf-8')
        self.go(pg, 'employees')
        self.act(pg, 'import-employees')
        pg.set_input_files('#impFile', str(d / 'emp.csv'))
        pg.wait_for_selector('.imp-sum')
        self.assertIn('نص أطول من المسموح', pg.locator('.imp-sum').inner_text())
        self.form(pg)
        self.assertEqual(self.saved(pg, a)['employees'][-1]['name'], 'حسن')
        self.go(pg, 'cash')
        self.act(pg, 'import-cash')
        pg.set_input_files('#impFile', str(d / 'cash.csv'))
        pg.wait_for_selector('.imp-sum')
        self.assertIn('رقم أكبر من المسموح', pg.locator('.imp-sum').inner_text())
        pg.check('#impProfit')
        self.form(pg)
        st = self.saved(pg, a)
        self.assertEqual((len(st['cash']), len(st['revenues']), len(st['expenses'])), (2, 1, 1))

    def test_شاشة_الإعدادات_والنسخ_والاسترجاع_والسجل(self):
        a, pg = self.inside(lambda s: s['cash'].append(cash(1)))
        self.go(pg, 'settings')
        self.act(pg, 'toggle-paid', status='إجازة')
        self.assertTrue(self.saved(pg, a)['settings']['attendancePaid']['إجازة'])
        with pg.expect_download() as dl:
            self.act(pg, 'backup')
        f = Path(tempfile.mkdtemp()) / 'b.json'
        dl.value.save_as(str(f))
        before = self.saved(pg, a)
        self.go(pg, 'cash')
        self.act(pg, 'delete-cash')
        self.assertEqual(self.saved(pg, a)['cash'], [])
        self.go(pg, 'settings')
        pg.wait_for_selector('#logRows tr td b')
        pg.set_input_files('#restoreFile', str(f))
        pg.wait_for_function('() => document.getElementById("toast").textContent.includes("تم استرجاع النسخة")')
        after = self.saved(pg, a)
        for k in before:
            if k != 'audit':
                self.assertEqual(after[k], before[k], k)
        pg.wait_for_function('() => document.querySelector("#logRows").textContent.includes("استرجاع نسخة")')
        with pg.expect_download() as dl:
            self.act(pg, 'log-xlsx')
        self.assertTrue(dl.value.suggested_filename.startswith('سجل_العمليات'))
        pg.select_option('#retMonths', '84')
        self.assertEqual(self.saved(pg, a)['settings']['retentionMonths'], 84)
        self.act(pg, 'alert-test')
        pg.wait_for_function('() => document.getElementById("toast").textContent.includes("لم يُضبط رابط التنبيه")')

    def test_شاشة_المستخدمون_والصلاحيات_وكلمة_المرور(self):
        a, pg = self.inside()
        self.go(pg, 'users')
        self.act(pg, 'add-user')
        m = pg.locator('.modal')
        m.locator('.sc-page[value=cash]').check()
        m.locator('.sc-co[value=ewan]').check()
        self.form(pg, uName='سارة', uUser='sara', uPass=PW)
        pg.wait_for_function('() => document.getElementById("content").textContent.includes("sara")')
        b = self.page()
        b.fill('#aUser', 'sara')
        b.fill('#aPass', PW)
        b.click('#aSubmit')
        b.wait_for_selector('#cashBody')  # المحاسب بلا رمز، ويرى الخزينة فقط
        self.assertEqual(b.evaluate('state.companies.map(c => c.id).join()'), 'ewan')
        self.act(b, 'add-expense')
        self.form(b, fAmount=5, fDesc='من سارة')
        b.wait_for_function('() => !dirty && !saving && !saveTimer')
        self.assertEqual(a.state()['state']['expenses'][0]['description'], 'من سارة')
        if self.mobile:
            b.click('[data-more]')
        b.click('[data-action=change-password]')
        self.form(b, pOld=PW, pNew='An0ther-Pass7', pNew2='An0ther-Pass7')
        self.assertIn('user', Api(self.srv).login('sara', 'An0ther-Pass7')[1])
        # إيقاف الحساب يظهر للمستخدم فورًا
        self.act(pg, 'edit-user', nth=1)
        self.form(pg, uActive='0')
        b.evaluate('pollServer()')
        b.wait_for_selector('#aUser')
        self.assertIn('انتهت الجلسة', b.locator('.auth-msg.info').inner_text())

    def test_03_تغيير_هاتف_المدير(self):
        a, pg = self.inside()
        if self.mobile:
            pg.click('[data-more]')
        pg.click('[data-action=my-mfa]')
        pg.fill('#mPass', PW)
        pg.fill('#mNow', '111111')
        pg.click('#modalSave')
        pg.wait_for_timeout(500)
        self.assertIn('غير صحيح', self.dialogs[-1])
        forget_step(self.srv, 'mostafa')
        old = secret_of(self.srv, 'mostafa')
        pg.fill('#mNow', code(old))
        pg.click('#modalSave')
        pg.wait_for_selector('#aUser')
        pg.fill('#aUser', 'mostafa')
        pg.fill('#aPass', PW)
        pg.click('#aSubmit')
        pg.wait_for_selector('.auth-qr svg')
        self.assertNotEqual(pg.locator('.auth-key code').inner_text().replace(' ', ''), old)

    def test_10_قيمة_يرفضها_الخادم_تظهر_للمستخدم_ولا_تبقى(self):
        a, pg = self.inside()
        self.go(pg, 'cash')
        self.act(pg, 'add-expense')
        self.form(pg, fAmount='5000000000', fDesc='ضخم')
        pg.wait_for_function('() => document.getElementById("toast").textContent.includes("لم تُحفظ آخر عملية")')
        self.assertIn('الخزينة، المنصرف', pg.locator('#toast').inner_text())
        self.assertEqual(pg.evaluate('state.cash.length'), 0)
        self.act(pg, 'add-expense')
        self.form(pg, fAmount='50', fDesc='عادي')
        pg.wait_for_function('() => !dirty && !saving && !saveTimer')
        self.assertEqual(a.state()['state']['cash'][0]['expense'], 50)

    def test_12_بيانات_خبيثة_قديمة_لا_تنفذ_في_الصفحات(self):
        """يزرع معرّفات وأسماء فيها HTML مباشرة في القاعدة (كأنها من قبل التحقق) ويفتح كل الصفحات."""
        a, pg = self.inside()
        x = '"><img src=x onerror="window.__xss=1"><b class=evil>'
        rows = {'companies': {'id': 'co' + x, 'name': x, 'monthlyRevenue': x, 'taxRate': x, 'taxBasis': 'net', 'active': True, 'partners': [{'id': 'p' + x, 'name': x, 'rate': x}]},
                'employees': {**employee(7), 'id': 'EMP' + x, 'name': x, 'dailyRate': x, 'phone': x, 'job': x},
                'loans': {'id': 'LOAN' + x, 'employeeId': 'EMP' + x, 'companyId': 'co' + x, 'date': x, 'amount': 5, 'repaid': 0, 'month': x, 'note': x},
                'cash': {**cash(7), 'id': 'CASH' + x, 'companyId': 'co' + x, 'category': x, 'holder': x, 'description': x, 'note': x},
                'transfers': {'id': 'TR' + x, 'date': x, 'fromCompanyId': 'co' + x, 'toCompanyId': 'maven', 'amount': 5, 'description': x},
                'interLoans': {'id': 'ILN' + x, 'date': x, 'fromCompanyId': 'co' + x, 'toCompanyId': 'maven', 'amount': 9, 'description': x, 'note': x},
                'audit': {'id': 'AUD' + x, 'at': x, 'by': x, 'action': x, 'meta': {'a': x}}}
        for coll, r in rows.items():
            self.srv.sql("INSERT INTO records(coll, k, pos, data, h) VALUES(?, ?, 900, ?, 'x')", coll, r['id'], json.dumps(r, ensure_ascii=False))
        month = pg.evaluate('monthKey(currentMonth().y, currentMonth().m)')
        pay = {'items': {'EMP' + x: {'allowance': x, 'bonus': x, 'deduction': x, 'paid': True, 'snapshot': {k: x for k in ('days', 'daily', 'basic', 'allowance', 'bonus', 'gross', 'loan', 'deduction', 'net', 'carry')}}}}
        self.srv.sql("INSERT INTO records(coll, k, pos, data, h) VALUES('payroll', ?, 900, ?, 'x')", month, json.dumps(pay, ensure_ascii=False))
        self.srv.sql("INSERT INTO audit_log(at, username, ip, event, detail) VALUES(?, ?, ?, ?, ?)", x, x, x, x, 'EMP' + x)
        self.srv.sql("UPDATE users SET name=?", x)
        pg.reload()
        pg.wait_for_selector('#content .stat-card')
        for route in ('dashboard', 'companies', 'employees', 'attendance', 'payroll', 'loans', 'cash', 'settlements', 'partners', 'profits', 'reports', 'settings', 'users'):
            with self.subTest(route):
                self.go(pg, route)
                pg.wait_for_timeout(120)
                self.assertEqual(pg.locator('.evil, img[src=x]').count(), 0)
        self.go(pg, 'companies')
        for action, route in (('edit-company', 'companies'), ('edit-employee', 'employees'), ('edit-cash', 'cash')):
            self.go(pg, route)
            pg.locator(f'[data-action={action}]').last.dispatch_event('click')
            self.assertEqual(pg.locator('.evil, img[src=x]').count(), 0)
            pg.locator('.close-btn').last.click()
        self.assertIsNone(pg.evaluate('window.__xss ?? null'))
        self.errors = [e for e in self.errors if 'does not conform' not in e and 'specified value' not in e]

    def test_23_إخفاء_بيانات_موظف_انتهت_مدته(self):
        def fill(s):
            s['employees'] += [{**employee(5), 'active': False, 'name': 'قديم جدا'}, {**employee(6), 'active': False, 'name': 'خرج حديثا'}]
            s['attendance'] = {'2019-06': {'EMP-lx2abc5-aa5': {'1': 'حاضر'}}, '2026-10': {'EMP-lx2abc6-aa6': {'1': 'حاضر'}}}
            s['cash'] = [cash(1, category='مرتبات', ref='PAY-2019-06-EMP-lx2abc5-aa5', description='صرف مرتب قديم جدا - 2019-06', date='2019-06-30')]
        a, pg = self.inside(fill)
        self.go(pg, 'settings')
        self.assertEqual(pg.locator('[data-action=hide-former]').count(), 1)
        self.act(pg, 'hide-former')
        st = self.saved(pg, a)
        e = st['employees'][2]
        self.assertEqual((e['name'], e['phone'], e['employeeNo'], e['dailyRate']), ('موظف سابق 5-aa5', '', '', 200))
        self.assertEqual((st['cash'][0]['description'], st['cash'][0]['expense']), ('صرف مرتب موظف سابق 5-aa5 - 2019-06', 500))
        self.assertEqual(st['employees'][3]['name'], 'خرج حديثا')
        # عملية الإخفاء نفسها لا تكتب الاسم القديم في السجل (السطور الأقدم تُحذف بعد 5 سنوات)
        self.assertNotIn('قديم جدا', a.get('/api/audit')[1]['items'][0]['detail'])

    def test_التقارير_تفتح_وتُصدَّر(self):
        a, pg = self.inside(lambda s: s['cash'].append(cash(1)))
        self.go(pg, 'reports')
        for action in ('report-payroll-print', 'report-cash-print', 'report-settle-print', 'report-slip-print'):
            with pg.expect_popup() as pop:
                self.act(pg, action)
            self.assertIn('الأمانة', pop.value.locator('body').inner_text())
            pop.value.close()
        for action in ('report-payroll-csv', 'report-cash-word', 'report-settle-csv'):
            with pg.expect_download():
                self.act(pg, action)

    def test_التطبيق_المثبَّت_يحفظ_واجهته_كاملة(self):
        ctx = self.browser.new_context(locale='ar-EG')
        self.contexts.append(ctx)
        pg = self.page(ctx=ctx)
        pg.evaluate('navigator.serviceWorker.ready.then(() => 1)')
        pg.wait_for_function('caches.open("amanah-shell-v10").then(c => c.keys()).then(k => k.length >= 14)')
        names = pg.evaluate('caches.open("amanah-shell-v10").then(c => c.keys()).then(k => k.map(r => new URL(r.url).pathname))')
        self.assertIn('/qr.js', names)
        self.assertFalse([n for n in names if n.startswith('/api')])

    def test_لا_تمرير_أفقي_للصفحة(self):
        a, pg = self.inside()
        for route in ('dashboard', 'employees', 'cash', 'settings', 'users'):
            self.go(pg, route)
            pg.wait_for_timeout(150)
            self.assertLessEqual(pg.evaluate('document.documentElement.scrollWidth - innerWidth'), 1, route)


@unittest.skipUnless(sync_playwright, 'يحتاج: pip install playwright ثم playwright install chromium')
class Desktop(App, unittest.TestCase):
    make = PyServer


@unittest.skipUnless(sync_playwright, 'يحتاج: pip install playwright ثم playwright install chromium')
class Phone(App, unittest.TestCase):
    make = PyServer
    mobile = True


@unittest.skipUnless(sync_playwright and HAS_WORKER, 'يحتاج Playwright و npm install داخل مجلد cloudflare')
class DesktopOnCloudflare(App, unittest.TestCase):
    make = Worker


if __name__ == '__main__':
    unittest.main(verbosity=2)
