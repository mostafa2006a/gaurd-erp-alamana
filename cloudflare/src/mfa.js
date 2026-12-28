/* التحقق بخطوتين (TOTP — RFC 6238) بـ WebCrypto فقط. مطابق لـ mfa.py. */
const STEP = 30, WINDOW = 1, RECOVERY = 8;
const B32 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
const ALPHABET = '23456789abcdefghjkmnpqrstuvwxyz';  // بدون حروف متشابهة
const enc = new TextEncoder();

export function newSecret() {
  const b = crypto.getRandomValues(new Uint8Array(20));
  let bits = '';
  for (const x of b) bits += x.toString(2).padStart(8, '0');
  return bits.match(/.{5}/g).map(x => B32[parseInt(x, 2)]).join('');  // 160 بت = 32 حرفًا بلا حشو
}

function decode(s) {
  let bits = '';
  for (const ch of s.replace(/=+$/, '')) bits += B32.indexOf(ch).toString(2).padStart(5, '0');
  return Uint8Array.from((bits.match(/.{8}/g) || []).map(x => parseInt(x, 2)));
}

export async function codeAt(secret, step) {
  const key = await crypto.subtle.importKey('raw', decode(secret), { name: 'HMAC', hash: 'SHA-1' }, false, ['sign']);
  const msg = new DataView(new ArrayBuffer(8));
  msg.setUint32(0, Math.floor(step / 2 ** 32)); msg.setUint32(4, step >>> 0);
  const mac = new DataView(await crypto.subtle.sign('HMAC', key, msg.buffer));
  return String((mac.getUint32(mac.getUint8(19) & 15) & 0x7fffffff) % 1e6).padStart(6, '0');
}

export function sameStr(a, b) {
  if (a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

/** رقم الفترة لو الرمز صحيح ولم يُستخدم من قبل، وإلا null. */
export async function match(secret, code, last = 0, now = Date.now() / 1000) {
  if (!/^[0-9]{6}$/.test(code)) return null;
  const cur = Math.floor(now / STEP);
  let found = null;
  for (let step = cur - WINDOW; step <= cur + WINDOW; step++) if (sameStr(await codeAt(secret, step), code) && step > last) found = step;
  return found;
}

export async function recoveryHash(code) {
  return [...new Uint8Array(await crypto.subtle.digest('SHA-256', enc.encode(code)))].map(x => x.toString(16).padStart(2, '0')).join('');
}

/** [الرموز للعرض مرة واحدة، بصماتها للحفظ] */
export async function newRecovery() {
  const pick = () => { for (;;) { const x = crypto.getRandomValues(new Uint8Array(1))[0]; if (x < 248) return ALPHABET[x % 31]; } };  // بلا انحياز
  const raw = Array.from({ length: RECOVERY }, () => Array.from({ length: 10 }, pick).join(''));
  return [raw.map(r => `${r.slice(0, 5)}-${r.slice(5)}`), await Promise.all(raw.map(recoveryHash))];
}

/** يوحّد ما يكتبه المستخدم: أرقام عربية، ومسافات، وشرطة رمز الاسترداد. */
export const cleanCode = v => [...String(v ?? '').slice(0, 40)]
  .map(ch => { const i = '٠١٢٣٤٥٦٧٨٩'.indexOf(ch); return i >= 0 ? String(i) : /\s/.test(ch) || ch === '-' ? '' : ch.toLowerCase(); }).join('');

export const uri = (secret, username, issuer) =>
  `otpauth://totp/${encodeURIComponent(issuer)}:${encodeURIComponent(username)}?secret=${secret}&issuer=${encodeURIComponent(issuer)}&algorithm=SHA1&digits=6&period=${STEP}`;

export function load(text) {
  try { const m = JSON.parse(text || 'null'); return m && typeof m === 'object' && typeof m.s === 'string' ? m : null; } catch { return null; }
}
