#!/usr/bin/env python3
"""فحص الموقع بعد النشر: الشهادة، والتحويل إلى https، وترويسات الأمان، ورقم الإصدار. طلبات قراءة عادية فقط.

  python release_check.py https://اسم-الموقع

يحفظ تقريرًا بالتاريخ في مجلد release_checks/، وهو دليل البند «اتصال مشفّر» للرابط الفعلي. كرّره بعد كل نشر."""
import http.client, json, re, socket, ssl, sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
WANT = (re.search(r"VERSION = '([^']+)'", (HERE / 'server.py').read_text(encoding='utf-8')) or [0, '?'])[1]


def certificate(host, port):
    """بيانات الشهادة بعد تحقق كامل من صحتها واسم الموقع."""
    with socket.create_connection((host, port), timeout=15) as raw:
        with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as s:
            c = s.getpeercert()
            issuer = {k: v for part in c['issuer'] for k, v in part}
            day = lambda t: datetime.fromtimestamp(ssl.cert_time_to_seconds(t), timezone.utc)
            return s.version(), issuer.get('organizationName') or issuer.get('commonName'), day(c['notBefore']), day(c['notAfter'])


def get(host, port, path, tls=True, headers=None):
    c = (http.client.HTTPSConnection if tls else http.client.HTTPConnection)(host, port, timeout=20)
    try:
        c.request('GET', path, headers={'User-Agent': 'amanah-release-check', **(headers or {})})
        r = c.getresponse()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read(200000).decode('utf-8', 'replace')
    finally:
        c.close()


def run(url):
    u = urlparse(url if '//' in url else 'https://' + url)
    host, port, out = u.hostname, u.port or 443, []
    try:
        ver, issuer, start, end = certificate(host, port)
        left = (end - datetime.now(timezone.utc)).days
        out.append((True, 'الشهادة صالحة لاسم الموقع', f'{ver}، المُصدر {issuer}'))
        out.append((left > 7, 'مدة الشهادة', f'من {start:%Y-%m-%d} إلى {end:%Y-%m-%d} (باقي {left} يومًا). تاريخ بداية أحدث من آخر فحص يعني أن التجديد التلقائي يعمل'))
    except (OSError, ssl.SSLError) as e:
        return [(False, 'الشهادة', f'{type(e).__name__}: {e}')]
    if port == 443:
        try:
            s, h, _ = get(host, 80, '/', tls=False)
            out.append((s in (301, 302, 307, 308) and h.get('location', '').startswith('https://'), 'http يتحول إلى https', f"{s} ← {h.get('location', 'بدون تحويل')}"))
        except OSError:
            out.append((True, 'http يتحول إلى https', 'المنفذ 80 مغلق أصلًا'))
    s, h, body = get(host, port, '/api/health')
    try:
        live = json.loads(body).get('version')
    except ValueError:
        live = None
    out.append((s == 200 and live == WANT, 'الإصدار المنشور هو هذا الكود', f'المنشور {live or "قديم"}، والمتوقع {WANT}'))
    s, h, body = get(host, port, '/')
    out.append((s == 200 and 'مؤسسة الأمانة' in body, 'الصفحة تفتح', str(s)))
    out.append(('max-age' in h.get('strict-transport-security', ''), 'HSTS', h.get('strict-transport-security', 'غير موجودة')))
    csp = h.get('content-security-policy', '')
    out.append(("frame-ancestors 'none'" in csp and "object-src 'none'" in csp, 'سياسة أمن المحتوى', 'مطابقة' if csp else 'غير موجودة'))
    s, h, _ = get(host, port, '/api/status', headers={'Origin': 'https://example.org'})
    out.append(('access-control-allow-origin' not in h, 'لا سماح لموقع آخر بقراءة الردود', h.get('access-control-allow-origin', 'لا يوجد CORS')))
    leaked = [p for p in ('/server.py', '/rules.json', '/.git/config', '/data/amanah.db') if get(host, port, p)[0] == 200]
    out.append((not leaked, 'ملفات الخادم والبيانات غير متاحة', '، '.join(leaked) or 'كلها 404'))
    return out


def main(argv):
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    if len(argv) != 2:
        print(__doc__)
        return 2
    now = datetime.now()
    result = run(argv[1])
    good = all(r[0] for r in result)
    text = '\n'.join([f'فحص الموقع — {argv[1]} — {now:%Y-%m-%d %H:%M}', ''] + [f"{'✓' if ok else '✗'} {what}: {detail}" for ok, what, detail in result]
                     + ['', 'النتيجة: ' + ('كل الفحوص ناجحة' if good else 'توجد مشكلة — راجع السطور المعلّمة ✗')])
    print(text)
    (HERE / 'release_checks').mkdir(exist_ok=True)
    path = HERE / 'release_checks' / f'release_{now:%Y%m%d_%H%M%S}.txt'
    path.write_text(text + '\n', encoding='utf-8')
    print(f'\nحُفظ التقرير: {path}')
    return 0 if good else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv))
