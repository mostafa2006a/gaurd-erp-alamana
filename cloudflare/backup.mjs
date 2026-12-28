// ينزّل نسخة SQL كاملة من قاعدة D1 على Cloudflare إلى مجلد backups/ بتاريخ اليوم.
import { mkdirSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
const stamp = new Date().toISOString().replace(/[-:]/g, '').replace('T', '_').slice(0, 15);
mkdirSync('backups', { recursive: true });
const out = `backups/amanah_${stamp}.sql`;
const r = spawnSync('npx', ['wrangler', 'd1', 'export', 'amanah', '--env=', '--remote', `--output=${out}`], { stdio: 'inherit', shell: true });
if (r.status === 0) console.log('تم حفظ النسخة:', out, '\nجرّب استعادتها الآن: python ../restore_test.py');
process.exit(r.status ?? 1);
