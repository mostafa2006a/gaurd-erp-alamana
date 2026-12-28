/* يقرأ حالات JSON من stdin ويعيد نتيجة نسخة JavaScript، ليقارنها test_rules.py بنسخة Python. */
import * as V from '../../cloudflare/src/validation.js';
import * as M from '../../cloudflare/src/mfa.js';
import { httpsUrl } from '../../cloudflare/src/https.js';
let text = '';
for await (const c of process.stdin) text += c;
const run = async ([kind, ...a]) => {
  try {
    if (kind === 'check') { V.checkShape(a[1], new Set(a[2])); V.checkRows(a[0].map(([o, c, k, x, y]) => [o, c, k, o === '+' ? undefined : x, o === '-' ? undefined : y]), a[1], new Set(a[3])); return 'ok'; }
    if (kind === 'clean') { const r = V.cleanState(a[0]); return [r.state, r.notes]; }
    if (kind === 'describe') return V.describe(a[0].map(([o, c, k, x, y]) => [o, c, k, o === '+' ? undefined : x, o === '-' ? undefined : y]), a[1]);
    if (kind === 'code') return await M.codeAt(a[0], a[1]);
    if (kind === 'match') return await M.match(a[0], a[1], a[2], a[3]);
    if (kind === 'cleanCode') return M.cleanCode(a[0]);
    if (kind === 'uri') return M.uri(a[0], a[1], a[2]);
    if (kind === 'plain') return V.plain(a[0], a[1]);
    if (kind === 'id') return V.validId(a[0]);
    if (kind === 'https') return httpsUrl(new URL(a[0]), new Headers(a[1]));
  } catch (e) { if (e.invalid) return { error: e.message }; throw e; }
};
const out = [];
for (const c of JSON.parse(text)) out.push(await run(c) ?? null);
process.stdout.write(JSON.stringify(out));
