"""أدوات مشتركة للاختبارات: تشغيل الخادمين على بيانات مؤقتة، وعميل HTTP بسيط يحفظ الكوكي.
لا تلمس الاختبارات مجلد data الحقيقي أبدًا."""
import http.client, json, os, shutil, socket, sqlite3, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import mfa  # noqa: E402

PW = 'Str0ng-Pass9'
NODE = shutil.which('node')
HAS_WORKER = bool(NODE) and (ROOT / 'cloudflare' / 'node_modules' / 'wrangler').exists()


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class PyServer:
    """server.py بقاعدة SQLite في مجلد مؤقت."""
    name = 'server.py'

    @staticmethod
    def command(root, port):
        return [str(Path(root) / 'server.py'), '--local', '--port', str(port)]

    def __init__(self, root=ROOT, data=None, **env):
        self.tmp = None if data else tempfile.mkdtemp(prefix='amanah_test_')
        self.data, port = Path(data or self.tmp), free_port()
        self.log = tempfile.TemporaryFile()
        self.p = subprocess.Popen([os.environ.get('TEST_PYTHON', sys.executable), *self.command(root, port)],
                                  env={**os.environ, 'AMANAH_DATA': str(self.data), 'PYTHONIOENCODING': 'utf-8', **env}, stdout=self.log, stderr=self.log)
        self.url = f'http://127.0.0.1:{port}'
        for _ in range(100):
            try:
                if Api(self).get('/api/health')[0] == 200:
                    return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError('server.py لم يبدأ: ' + self.output())

    def output(self):
        self.log.seek(0)
        return self.log.read().decode('utf-8', 'replace')

    def sql(self, q, *params):
        c = sqlite3.connect(str(self.data / 'amanah.db'), timeout=10)
        c.row_factory = sqlite3.Row
        try:
            with c:
                return [dict(r) for r in c.execute(q, params).fetchall()]
        finally:
            c.close()

    def absolute(self, url, method='GET', headers=None):
        """طلب كأنه وصل من وسيط بهذا العنوان."""
        u = urlparse(url)
        s, d, h = Api(self).req(method, u.path or '/', headers={**(headers or {}), 'X-Forwarded-Proto': u.scheme, 'Host': u.netloc})
        return s, {k.lower(): v for k, v in h.items()}

    def stop(self):
        self.p.terminate()
        self.p.wait(10)
        self.log.close()
        if self.tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)


class WsgiServer(PyServer):
    """نفس الخادم بطريقة استضافة cPanel (passenger_wsgi.py)."""
    name = 'wsgi'

    @staticmethod
    def command(root, port):
        return ['-c', f'''import sys; sys.path.insert(0, {str(root)!r})
from wsgiref.simple_server import make_server, WSGIRequestHandler
from passenger_wsgi import application
WSGIRequestHandler.log_message = lambda *a: None
make_server('127.0.0.1', {port}, application).serve_forever()''']


class Worker:
    """خادم Cloudflare على محرك workerd المحلي وقاعدة D1 مؤقتة."""
    name = 'worker.js'

    def __init__(self, env_name=None, first_call=True, **env):
        self.p = subprocess.Popen([NODE, str(ROOT / 'tests' / 'worker_host.mjs')] + ([env_name] if env_name else []), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                                  env={**os.environ, 'WRANGLER_SEND_METRICS': 'false', 'WRANGLER_HIDE_BANNER': 'true', 'NO_COLOR': '1', **env})
        seen = []
        for line in self.p.stdout:
            seen.append(line)
            if line.startswith('READY '):
                info = json.loads(line[6:])
                self.url, self.ctl = info['url'], info['ctl']
                threading.Thread(target=self._drain, args=(seen,), daemon=True).start()
                self.seen = seen
                if first_call:
                    Api(self).get('/api/health')  # أول طلب ينشئ الجداول
                return
        raise RuntimeError('worker لم يبدأ: ' + ''.join(seen[-20:]))

    def _drain(self, seen):
        for line in self.p.stdout:
            seen.append(line)

    def output(self):
        return ''.join(self.seen)

    def _ctl(self, body):
        s, d, _ = Api(self, self.ctl).req('POST', '/', body)
        if s != 200:
            raise RuntimeError(d.get('error'))
        return d

    def sql(self, q, *params):
        return self._ctl({'sql': q, 'params': list(params)})['rows']

    def absolute(self, url, method='GET', headers=None):
        scheme = {'X-Forwarded-Proto': 'https'} if url.startswith('https:') else {}  # محرك التجربة يمرر http دائمًا
        r = self._ctl({'fetch': url, 'method': method, 'headers': {**(headers or {}), **scheme}})
        return r['status'], r['headers']

    def stop(self):
        try:
            self._ctl({'stop': True})  # إغلاق منظّم، فلا يبقى محرك workerd يعمل بعد الاختبار (خصوصًا على Windows)
        except (OSError, RuntimeError, http.client.HTTPException):
            self.p.terminate()
        self.p.wait(20)
        self.p.stdout.close()


class Api:
    """متصفح صغير: يحفظ كوكي الجلسة ويرسل ترويسة الحماية من CSRF."""

    def __init__(self, server, base=None):
        self.server, self.base, self.cookie = server, base or server.url, None

    def req(self, method, path, body=None, headers=None, raw=None):
        u = urlparse(self.base)
        c = http.client.HTTPConnection(u.hostname, u.port, timeout=60)
        h = {'X-Requested-With': 'amanah', **({'Cookie': self.cookie} if self.cookie else {}), **(headers or {})}
        h = {k: v for k, v in h.items() if v is not None}
        data = raw if raw is not None else (json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None)
        try:
            c.request(method, path, body=data, headers=h)
            r = c.getresponse()
            text = r.read().decode('utf-8', 'replace')
            for k, v in r.getheaders():
                if k.lower() == 'set-cookie':
                    first = v.split(';')[0]
                    self.cookie = first if first.split('=', 1)[1] else None
            try:
                d = json.loads(text) if text else {}
            except ValueError:
                d = {'text': text}
            return r.status, d, dict(r.getheaders())
        finally:
            c.close()

    def get(self, path, **k):
        return self.req('GET', path, **k)

    def post(self, path, body=None, **k):
        return self.req('POST', path, body if body is not None else {}, **k)

    # ---- الدخول ----
    def login(self, user='mostafa', pw=PW, code=None):
        return self.post('/api/login', {'username': user, 'password': pw, **({'code': code} if code else {})})

    def enter(self, user='mostafa', pw=PW):
        """دخول كامل، بما فيه رمز التحقق أو الربط لأول مرة."""
        s, d, _ = self.login(user, pw)
        assert s == 200, (s, d)
        if d.get('mfa') == 'setup':
            s, d, _ = self.login(user, pw, code(d['secret']))
        elif d.get('mfa') == 'code':
            forget_step(self.server, user)
            s, d, _ = self.login(user, pw, code(secret_of(self.server, user)))
        assert s == 200 and d.get('user'), (s, d)
        return d

    # ---- البيانات ----
    def state(self):
        s, d, _ = self.get('/api/state')
        assert s == 200, (s, d)
        return d

    def save(self, state, rev, audit=None, **more):
        body = {'baseRev': rev, 'state': {k: v for k, v in state.items() if k != 'audit'}, 'audit': audit or [], **more}
        return self.req('PUT', '/api/state', body)

    def change(self, fn, audit=None):
        """يقرأ البيانات ويعدّلها ويحفظها مثل الواجهة."""
        d = self.state()
        st = d['state'] or default_state()
        fn(st)
        return self.save(st, d['rev'], audit)


def code(secret, shift=0):
    return mfa.code_at(secret, int(time.time() // mfa.STEP) + shift)


def secret_of(server, user):
    return json.loads(server.sql('SELECT mfa FROM users WHERE username=?', user)[0]['mfa'])['s']


def forget_step(server, user):
    """يسمح باستخدام رمز الثلاثين ثانية الحالية مرة أخرى حتى لا ينتظر الاختبار."""
    m = json.loads(server.sql('SELECT mfa FROM users WHERE username=?', user)[0]['mfa'])
    server.sql('UPDATE users SET mfa=? WHERE username=?', json.dumps({**m, 'last': 0}), user)


def default_state():
    """نفس DEFAULT_STATE في app.js."""
    return {
        'settings': {'organization': 'مؤسسة الأمانة', 'lastBackupAt': None, 'schema': 2,
                     'attendancePaid': {'حاضر': True, 'غياب': False, 'إجازة': False, 'مرضية': False, 'عطلة': False}},
        'companies': [{'id': 'maven', 'name': 'مايفين', 'monthlyRevenue': 35520, 'taxRate': 11, 'taxBasis': 'net', 'active': True, 'partners': []},
                      {'id': 'ewan', 'name': 'ايوان', 'monthlyRevenue': 18000, 'taxRate': 0, 'taxBasis': 'gross', 'active': True, 'partners': []}],
        'employees': [], 'attendance': {}, 'loans': [], 'cash': [], 'expenses': [], 'revenues': [], 'transfers': [],
        'partnerPayments': [], 'partnerAdjustments': [], 'interLoans': [], 'interRepays': [], 'payroll': {}, 'settlements': {},
    }


def employee(i=1, co='maven', **k):
    return {'id': f'EMP-lx2abc{i}-aa{i}', 'employeeNo': str(100 + i), 'name': f'حارس تجريبي {i}', 'companyId': co, 'job': 'غفر',
            'dailyRate': 200, 'phone': f'0100000000{i % 10}', 'active': True, **k}


def cash(i=1, co='maven', **k):
    return {'id': f'CASH-lx2abc{i}-bb{i}', 'companyId': co, 'date': '2026-11-05', 'category': 'مصاريف', 'income': 0, 'expense': 500, 'balance': -500,
            'holder': 'مصطفى', 'description': 'أدوات نظافة', 'ref': '', 'note': '', **k}


class Inbox:
    """خدمة تنبيهات وهمية تستقبل ما يرسله الخادم."""

    def __init__(self):
        self.got = got = []

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                got.append(self.rfile.read(int(self.headers.get('Content-Length') or 0)).decode('utf-8'))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass
        self.srv = HTTPServer(('127.0.0.1', 0), H)
        self.url = f'http://127.0.0.1:{self.srv.server_port}/topic'
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def wait(self, text, secs=8):
        end = time.time() + secs
        while time.time() < end:
            if any(text in m for m in self.got):
                return True
            time.sleep(0.05)
        return False

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()
