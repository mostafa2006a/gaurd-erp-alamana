"""قواعد التحقق ورموز التحقق: نتائج معروفة + مقارنة نسخة Python بنسخة JavaScript على حالات عشوائية ثابتة البذرة."""
import copy, json, random, subprocess, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from helpers import NODE, ROOT, cash, default_state, employee  # noqa: E402
import mfa as M  # noqa: E402
import validation as V  # noqa: E402

SEC = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'  # مفتاح أمثلة RFC 6238


def py(kind, *a):
    try:
        if kind == 'check':
            V.check_shape(a[1], a[2])
            V.check_rows([tuple(x) for x in a[0]], a[1], a[3])
            return 'ok'
        if kind == 'clean':
            return list(V.clean_state(a[0]))
        if kind == 'describe':
            return list(V.describe([tuple(x) for x in a[0]], a[1]))
        return {'code': M.code_at, 'match': M.match, 'cleanCode': M.clean_code, 'uri': M.uri, 'plain': V.plain, 'id': V.valid_id}[kind](*a)
    except V.Invalid as e:
        return {'error': e.message}


def js(cases):
    r = subprocess.run([NODE, '--no-warnings', str(ROOT / 'tests' / 'unit' / 'parity.mjs')], input=json.dumps(cases), capture_output=True, text=True, encoding='utf-8')
    if r.returncode:
        raise RuntimeError(r.stderr[-2000:])
    return json.loads(r.stdout)


JUNK = [None, True, False, 0, 1, -1, 2.5, 10 ** 12, 10 ** 16, '', ' ', 'x', '5', '-3.5', 'أ' * 130, 'ن' * 1100, '<b>', '"', "'", '&', 'a\x00b', 'a\nb', '2026-02-30', '2026-11-05', '2026-13',
        '2026-11', '1989-01', '2026-11-30T10:00:00Z', '2026-11-30T10:00', '__proto__', 'constructor', 'maven', 'ewan', 'EMP-lx2abc1-aa1', 'حاضر', 'PAY-2026-11-EMP-1', [], {}, [1], {'a': 1},
        [{'id': 'PAR-1', 'name': 'أ', 'rate': 50}], [{'id': 'PAR-1', 'name': 'أ', 'rate': 101}], {'5': 'حاضر'}, '😀' * 60, '+2010', '0100 000']


def world(rnd):
    s = default_state()
    s['companies'][0]['partners'] = [{'id': 'PAR-1', 'name': 'أ', 'rate': 40}]
    s['employees'] = [employee(1), employee(2, 'ewan')]
    s['cash'] = [cash(1), cash(2, 'ewan')]
    e = 'EMP-lx2abc1-aa1'
    s['attendance'] = {'2026-11': {e: {'5': 'حاضر', '6': 'غياب'}}}
    s['payroll'] = {'2026-11': {'items': {e: {'allowance': 0, 'bonus': 5, 'deduction': 0, 'paid': True, 'snapshot': {'days': 1, 'net': 200}, 'alloc': [{'id': 'LOAN-1', 'amt': 3}], 'rolled': []}},
                                'netTotal': 1, 'grossTotal': 2, 'approvedAt': '2026-11-30T10:00:00.000Z'}}
    s['loans'] = [{'id': 'LOAN-1', 'employeeId': e, 'companyId': 'maven', 'date': '2026-11-02', 'amount': 300, 'repaid': 0, 'month': '2026-11', 'note': ''}]
    s['transfers'] = [{'id': 'TR-1', 'date': '2026-11-01', 'fromCompanyId': 'maven', 'toCompanyId': 'ewan', 'amount': 5, 'description': 'ت'}]
    s['interLoans'] = [{'id': 'ILN-1', 'date': '2026-11-01', 'fromCompanyId': 'maven', 'toCompanyId': 'ewan', 'amount': 900, 'description': '', 'note': ''}]
    if rnd.random() < .2:
        s['legacy'] = {'a': 1}
    return s


def mutate(rnd, node, depth=0):
    """يغيّر قيمة عشوائية في مكان عشوائي."""
    if isinstance(node, dict) and node and (depth == 0 or rnd.random() < .85):
        k = rnd.choice(list(node))
        r = rnd.random()
        if r < .06:
            del node[k]
        elif r < .12:
            node[rnd.choice(['x', 'note', '__proto__', '2026-12', 'id', '<i>'])] = copy.deepcopy(rnd.choice(JUNK))
        elif isinstance(node[k], (dict, list)) and rnd.random() < .85:
            mutate(rnd, node[k], depth + 1)
        else:
            node[k] = copy.deepcopy(rnd.choice(JUNK))
    elif isinstance(node, list) and node:
        i = rnd.randrange(len(node))
        if rnd.random() < .1:
            node.append(copy.deepcopy(node[i]))
        elif rnd.random() < .1:
            node.pop(i)
        elif isinstance(node[i], (dict, list)):
            mutate(rnd, node[i], depth + 1)


def diff(old, new):
    """نفس خطوة save_state: الصفوف التي تغيرت فقط."""
    import server
    a, b = server.flatten(old)[1], server.flatten(new)[1]
    out = [['-', *k, json.loads(a[k][1]), None] for k in a if k not in b]
    return out + [['~' if k in a else '+', *k, json.loads(a[k][1]) if k in a else None, json.loads(v[1])] for k, v in b.items() if k not in a or a[k][2] != v[2]]


class Known(unittest.TestCase):
    def test_رموز_المعيار_RFC_6238(self):
        for t, want in ((59, '287082'), (1111111109, '081804'), (1111111111, '050471'), (1234567890, '005924'), (2000000000, '279037'), (20000000000, '353130')):
            self.assertEqual(M.code_at(SEC, t // 30), want)

    def test_نافذة_الوقت_ومنع_التكرار(self):
        now = 1_800_000_000
        step = now // 30
        for shift, good in ((-2, False), (-1, True), (0, True), (1, True), (2, False)):
            self.assertEqual(M.match(SEC, M.code_at(SEC, step + shift), 0, now), step + shift if good else None)
        self.assertIsNone(M.match(SEC, M.code_at(SEC, step), step, now))
        for bad in ('', '12345', '1234567', 'abcdef', '١٢٣٤٥٦'):
            self.assertIsNone(M.match(SEC, bad, 0, now))

    def test_رموز_الاسترداد_عشوائية(self):
        shown, hashes = M.new_recovery()
        self.assertEqual((len(set(shown)), len(set(hashes))), (8, 8))
        self.assertEqual(M.recovery_hash(M.clean_code(shown[0].upper())), hashes[0])

    def test_كل_حقل_له_نوع_وحدود(self):
        kinds = {'id', 'ref', 'str', 'num', 'bool', 'date', 'month', 'iso', 'enum', 'map', 'list', 'obj'}

        def walk(spec, path):
            self.assertIn(spec['t'], kinds, path)
            if spec['t'] == 'str':
                self.assertIn('max', spec, path)
            if spec['t'] == 'num':
                self.assertTrue('min' in spec and 'max' in spec, path)
            for k, f in spec.get('fields', {}).items():
                walk(f, path + [k])
            if 'of' in spec:
                walk(spec['of'], path + ['*'])
        for name, c in V.COLL.items():
            self.assertTrue(c['label'])
            walk({'t': 'obj', **c}, [name])
        self.assertEqual(set(V.COLL), set(default_state()))

    def test_الوصف_بلا_بيانات_شخصية(self):
        n, text = V.describe([('+', 'employees', 'EMP-1', None, employee(1)), ('~', 'employees', 'EMP-2', employee(2), {**employee(2), 'name': 'اسم آخر', 'phone': '01', 'dailyRate': 250})], default_state())
        self.assertEqual(n, 4)
        for private in ('حارس', 'اسم آخر', '0100000000', '101', '102'):
            self.assertNotIn(private, text)
        self.assertIn('قيمة اليوم من 200 إلى 250', text)

    def test_الوصف_لا_يطول_بلا_حد(self):
        n, text = V.describe([('+', 'cash', f'CASH-{i}', None, cash(i)) for i in range(5000)], default_state())
        self.assertEqual(n, 5000)
        self.assertLess(len(text), 4200)
        self.assertTrue(text.endswith('تغيير آخر'))


class Files(unittest.TestCase):
    """قوائم ملفات الواجهة في 4 أماكن لازم تتطابق، وإلا اختلف ما يُنشر عن ما يُختبر."""

    def test_ملفات_الواجهة_متطابقة(self):
        import re
        import server
        read = lambda p: (ROOT / p).read_text(encoding='utf-8')
        static = set(server.STATIC.values())
        worker = {m[1:] or 'index.html' for m in re.findall(r"'(/[^']*)'", re.search(r'const STATIC = new Set\(\[(.*?)\]\)', read('cloudflare/src/worker.js'), re.S)[1])}
        build = set(re.findall(r"'([^']+)'", re.search(r'const files = \[(.*?)\]', read('cloudflare/build.mjs'), re.S)[1]))
        shell = {m[1:] or 'index.html' for m in re.findall(r"'(/[^']*)'", re.search(r'const SHELL = \[(.*?)\]', read('sw.js'), re.S)[1])}
        self.assertEqual((static, build), (worker, static))
        self.assertLessEqual(shell, static)
        page = {m.split('?')[0] for m in re.findall(r'(?:src|href)="([^":]+\.(?:js|css|png|webmanifest)[^"]*)"', read('index.html'))}
        self.assertLessEqual(page, static)
        self.assertEqual(set(re.findall(r'\?v=(\d+)', read('index.html'))), {server.VERSION})
        self.assertIn(f"'amanah-shell-v{server.VERSION}'", read('sw.js'))
        self.assertIn(f"const VERSION = '{server.VERSION}'", read('cloudflare/src/worker.js'))

    def test_حدود_الخادمين_واحدة(self):
        import re
        import server
        js = (ROOT / 'cloudflare/src/worker.js').read_text(encoding='utf-8')
        for n in ('MIN_PW', 'MAX_FAILS', 'LOCK_SECS', 'IP_MAX_FAILS', 'IP_LOCK_SECS', 'MFA_MAX_FAILS', 'MFA_LOCK_SECS', 'AUDIT_STATE_MAX', 'ALERT_GAP'):
            self.assertEqual(int(re.search(rf'\b{n} = (\d+)', js)[1]), getattr(server, n), n)
        self.assertEqual(set(re.findall(r"'([^']+)'", re.search(r'const COMMON_PW = new Set\(\[(.*?)\]\)', js, re.S)[1])), server.COMMON_PW)

    def test_لا_معرّف_خام_داخل_HTML(self):
        import re
        for f in ('app.js', 'extras.js', 'auth.js'):
            raw = re.findall(r'="\$\{[a-zA-Z.]+\.(?:id|name|rate|dailyRate|monthlyRevenue|taxRate)\}"', (ROOT / f).read_text(encoding='utf-8'))
            self.assertEqual(raw, [], f)


@unittest.skipUnless(NODE, 'يحتاج Node.js')
class Parity(unittest.TestCase):
    """أي فرق هنا معناه أن خادم المكتب وخادم Cloudflare يحكمان على نفس البيانات بشكل مختلف."""

    @staticmethod
    def norm(kind, r):
        """JavaScript يرتب المفاتيح الرقمية (مثل أيام الشهر) تصاعديًا دائمًا، فالترتيب وحده ليس فرقًا."""
        if kind == 'clean' and isinstance(r, list):
            return [r[0], sorted(r[1])]
        if kind == 'describe':
            return [r[0], sorted(r[1].split('\n'))]
        return r

    def same(self, cases):
        for c, a, b in zip(cases, [py(*c) for c in cases], js(cases)):
            if self.norm(c[0], json.loads(json.dumps(a))) != self.norm(c[0], b):
                self.fail(json.dumps({'case': c, 'python': a, 'js': b}, ensure_ascii=False)[:3000])

    def test_حفظ_عشوائي(self):
        rnd, cases, bad = random.Random(1512), [], 0
        for _ in range(3000):
            old = world(rnd)
            new = copy.deepcopy(old)
            for _ in range(rnd.choice([1, 1, 2, 4])):
                mutate(rnd, new)
            try:
                rows = diff(old, new)
            except Exception:  # شكل عام خاطئ يُرفض في check_shape قبل الوصول هنا
                rows = []
            cases.append(['check', rows, new, [k for k in old if k not in V.COLL], []])
            if py(*cases[-1]) == 'ok':
                cases.append(['describe', rows, new])  # لا يُستدعى في الخادم إلا بعد نجاح الفحص
            else:
                bad += 1
        self.assertGreater(bad, 500)
        self.same(cases)

    def test_استرجاع_عشوائي(self):
        rnd, cases = random.Random(27), []
        for _ in range(2000):
            s = world(rnd)
            for _ in range(rnd.choice([1, 2, 5])):
                mutate(rnd, s)
            cases.append(['clean', s])
        self.same(cases)
        cleaned = [py(*c) for c in cases]
        self.assertGreater(sum(isinstance(x, list) for x in cleaned), 800)

    def test_رموز_ونصوص(self):
        rnd = random.Random(3)
        cases = [['code', M.new_secret(), rnd.randrange(1, 2 ** 40)] for _ in range(100)]
        cases += [['match', SEC, M.code_at(SEC, 6 * 10 ** 7 + d), last, 18 * 10 ** 8] for d in (-2, -1, 0, 1, 2) for last in (0, 6 * 10 ** 7)]
        cases += [['cleanCode', x] for x in (' ١٢٣ 456', 'AB2CD-efg3h', None, 123456, '')]
        cases += [['uri', 'ABC', u, 'Amanah Guard'] for u in ('mostafa', 'مصطفى', 'a+b@c')]
        cases += [['plain', x, 5] for x in ('  a \n b\x07 c d e f', 'مؤسسة الأمانة', None, 5, '😀' * 9)] + [['id', x] for x in ('a', '__proto__', 'constructor', 'x' * 81, 'أ', 'a b')]
        self.same(cases)

    def test_التحويل_إلى_https(self):
        cases = [['https', 'http://a.workers.dev/x?y=1', {}], ['https', 'https://a.workers.dev/', {}], ['https', 'http://a.trycloudflare.com/', {'x-forwarded-proto': 'https'}],
                 ['https', 'http://127.0.0.1:8787/', {}], ['https', 'http://192.168.1.5:8787/', {}], ['https', 'http://localhost:8787/', {}]]
        self.assertEqual(js(cases), ['https://a.workers.dev/x?y=1', None, None, None, None, None])


if __name__ == '__main__':
    unittest.main(verbosity=2)
