/* يشغّل خادم Cloudflare محليًا للاختبارات فقط، بأداة الاختبار الرسمية من wrangler ونفس ملف الإعداد وبقاعدة D1 مؤقتة.
   node tests/worker_host.mjs [env]
   يطبع سطر JSON فيه رابط الخادم ورابط تحكم. التحكم يسمح للاختبار بقراءة القاعدة وتقديم الوقت وتجربة رابط https،
   ولا وجود له في الخادم الحقيقي. */
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const root = process.env.WORKER_ROOT || fileURLToPath(new URL('../cloudflare/', import.meta.url));  // WORKER_ROOT لتجربة إصدار سابق
process.chdir(root);  // أمر البناء build.mjs يعمل من مجلد cloudflare
const { createTestHarness } = createRequire(root)('wrangler');
const { PW_ITER = '1000', ALERT_URL = '', AUDIT_DAYS = '' } = process.env;
const server = createTestHarness({ root, workers: [{ configPath: './wrangler.jsonc', env: process.argv[2], vars: { PW_ITER, ALERT_URL, AUDIT_DAYS } }] });
const { url } = await server.listen();
const worker = server.getWorker(), { DB } = await worker.getEnv();

const ctl = createServer(async (req, res) => {
  let body = '';
  for await (const c of req) body += c;
  try {
    const q = JSON.parse(body);
    if (q.stop) { res.end('{}'); return stop(); }
    if (q.fetch) {  // طلب بعنوان كامل مثل https://app.example.com/ بدون تتبع التحويل
      const r = await server.fetch(q.fetch, { method: q.method || 'GET', headers: q.headers || {}, body: q.body, redirect: 'manual' });
      return res.end(JSON.stringify({ status: r.status, headers: Object.fromEntries(r.headers), text: await r.text() }));
    }
    const r = await DB.prepare(q.sql).bind(...(q.params || [])).all();
    res.end(JSON.stringify({ rows: r.results }));
  } catch (e) { res.statusCode = 500; res.end(JSON.stringify({ error: String((e && e.message) || e) })); }
});
ctl.listen(0, '127.0.0.1', () => console.log('READY ' + JSON.stringify({ url: url.href.replace(/\/$/, ''), ctl: `http://127.0.0.1:${ctl.address().port}` })));
const stop = async () => { ctl.close(); await server.close(); process.exit(0); };
process.on('SIGTERM', stop); process.on('SIGINT', stop);
