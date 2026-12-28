#!/usr/bin/env python3
"""يشغّل كل الاختبارات على بيانات مؤقتة ويكتب tests/TEST_REPORT.md.

  python tests/run_all.py            ← الكل
  python tests/run_all.py unit integration

Python وحده يكفي لاختبارات server.py. اختبارات Cloudflare تحتاج Node.js 22.19+ ثم npm install داخل cloudflare،
واختبارات المتصفح تحتاج: pip install playwright ثم playwright install chromium. ما لا تتوفر أداته يُكتب «لم يعمل»."""
import platform, subprocess, sys, time, unittest, warnings
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
NOTES = '''## أخطاء كانت في v9 وأُصلحت في v10

1. معرّفات وأرقام من البيانات كانت تُعرض داخل الصفحة بدون ترميز، فيمكن لنسخة JSON مستوردة أن تشغّل كودًا في 5 صفحات — عالية — `app.js` و`extras.js`
2. الخادم كان يحفظ أي قيمة: مبلغ نصي أو سالب، أو تاريخ 30 فبراير — عالية — `save_state` في `server.py` و`worker.js`
3. سجل العمليات كانت تكتبه الواجهة، فيمكن تغيير الاسم فيه أو مسحه — متوسطة — `save_state`
4. تغيير كلمة المرور لم يكن يخرج باقي الأجهزة — متوسطة — `change_password`
5. أداة النشر كان فيها 5 ثغرات معروفة، منها 3 عالية — `cloudflare/package-lock.json`

## ما لا تغطيه هذه الاختبارات

- ملفات `.bat` نفسها.
- الموقع الفعلي وشهادته: `python release_check.py https://رابط-الموقع` بعد النشر.
- استعادة بياناتك الحقيقية: `python restore_test.py`.
- وصول التنبيه إلى هاتف حقيقي: زر «تجربة التنبيه» في الإعدادات.
'''
LAYERS = (('unit', 'وحدات (قواعد ورموز)'), ('integration', 'الخادم وقاعدة البيانات'), ('e2e', 'متصفح حقيقي'))


def git(*a):
    r = subprocess.run(['git', '-C', str(HERE.parent), *a], capture_output=True, text=True, encoding='utf-8')
    return r.stdout.strip() if r.returncode == 0 else ''


class Result(unittest.TextTestResult):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.good = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.good.append(test)


def name(test):
    parts = test.id().split('.')
    return f'{parts[-2]}: {parts[-1]}'.replace('test_', '', 1).replace('_', ' ') if len(parts) > 2 else test.id()


def main(argv):
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    warnings.simplefilter('ignore', ResourceWarning)
    want, rows, fails, skips, passed = argv[1:] or [k for k, _ in LAYERS], [], [], {}, []
    dirty = bool(git('status', '--porcelain', '--untracked-files=no'))
    for key, label in LAYERS:
        if key not in want:
            continue
        print(f'\n===== {label} =====')
        t = time.time()
        r = unittest.TextTestRunner(resultclass=Result, verbosity=1, warnings='ignore').run(unittest.defaultTestLoader.discover(str(HERE / key), top_level_dir=str(HERE / key)))
        bad = r.failures + r.errors
        rows.append((label, r.testsRun, len(r.good), len(bad), len(r.skipped), time.time() - t))
        passed += [(label, name(x)) for x in r.good]
        fails += [f'{name(x)}\n\n```\n{e.strip()[-800:]}\n```' for x, e in bad]
        for _, why in r.skipped:
            skips[why] = skips.get(why, 0) + 1
    good = not fails
    commit = git('rev-parse', 'HEAD')
    lines = [f'# تقرير الاختبارات — v10 — {datetime.now():%Y-%m-%d %H:%M}', '',
             f"- الكود المختبَر: `{commit[:12] or 'بلا git'}`" + (' + تعديلات غير محفوظة' if dirty else ''),
             f'- البيئة: Python {platform.python_version()} على {platform.system()}، وبيانات مؤقتة فقط', '',
             '| الطبقة | العدد | نجح | فشل | لم يعمل | المدة |', '|---|---|---|---|---|---|']
    lines += [f'| {a} | {n} | {g} | {b} | {s} | {d:.0f} ث |' for a, n, g, b, s, d in rows]
    lines += ['', '**النتيجة: ' + ('كل ما عمل نجح.**' if good else f'فشل {len(fails)} اختبار.**'), '']
    if fails:
        lines += ['## ما فشل', ''] + [f'- {f}' for f in fails] + ['']
    if skips:
        lines += ['## ما لم يعمل وسببه', ''] + [f'- {n} اختبار: {why}' for why, n in skips.items()] + ['']
    lines += [NOTES, '## ما نجح', '', 'الرقم في أول الاسم هو رقم البند في قائمة الـ27. كل اختبار خادم يعمل 3 مرات: server.py مباشرة (TestPython)، وبطريقة cPanel (TestHosting)، وخادم Cloudflare (TestWorker).', '']
    for label in dict.fromkeys(a for a, _ in passed):
        lines += [f'### {label}', ''] + [f'- {n}' for a, n in passed if a == label] + ['']
    lines += ['## طريقة التشغيل', '', 'على Windows: `run-tests.bat`، أو `python tests/run_all.py`.', '']
    (HERE / 'TEST_REPORT.md').write_text('\n'.join(lines), encoding='utf-8')
    print('\n'.join(lines[2:12]))
    print('التقرير: tests/TEST_REPORT.md')
    return 0 if good else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv))
