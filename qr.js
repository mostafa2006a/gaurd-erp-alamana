/* مؤسسة الأمانة — v10: توليد رمز QR داخل المتصفح بدون مكتبات ولا إنترنت.
   يُستخدم لإظهار مفتاح التحقق بخطوتين فقط، فلا يخرج المفتاح إلى أي خدمة خارجية.
   QR.matrix(text) ← مصفوفة true/false   |   QR.svg(text) ← نص SVG جاهز للعرض
   النطاق: نص حتى 367 بايت (الإصدارات 1–12، مستوى تصحيح L). */
const QR = (() => {
  // لكل إصدار: [عدد بايتات التصحيح لكل كتلة، [أحجام كتل البيانات]]
  const BLOCKS = [null, [7, [19]], [10, [34]], [15, [55]], [20, [80]], [26, [108]], [18, [68, 68]], [20, [78, 78]], [24, [97, 97]],
    [30, [116, 116]], [18, [68, 68, 69, 69]], [20, [81, 81, 81, 81]], [24, [92, 92, 93, 93]]];
  const ALIGN = [null, [], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34], [6, 22, 38], [6, 24, 42], [6, 26, 46], [6, 28, 50], [6, 30, 54], [6, 32, 58]];

  // حساب حقل جالوا GF(256) لتصحيح الأخطاء Reed–Solomon
  const EXP = new Uint8Array(512), LOG = new Uint8Array(256);
  for (let i = 0, x = 1; i < 255; i++) { EXP[i] = EXP[i + 255] = x; LOG[x] = i; x = (x << 1) ^ (x & 128 ? 0x11d : 0); }
  const mul = (a, b) => (a && b ? EXP[LOG[a] + LOG[b]] : 0);
  function ecc(data, n) {
    let gen = [1];
    for (let i = 0; i < n; i++) {
      const next = new Array(gen.length + 1).fill(0);
      gen.forEach((g, j) => { next[j] ^= g; next[j + 1] ^= mul(g, EXP[i]); });
      gen = next;
    }
    const rem = [...data, ...new Array(n).fill(0)];
    for (let i = 0; i < data.length; i++) { const f = rem[i]; if (f) gen.forEach((g, j) => { rem[i + j] ^= mul(g, f); }); }
    return rem.slice(data.length);
  }

  function codewords(bytes, ver) {
    const [ecLen, sizes] = BLOCKS[ver], total = sizes.reduce((a, b) => a + b, 0), bits = [];
    const put = (v, n) => { for (let i = n - 1; i >= 0; i--) bits.push((v >> i) & 1); };
    put(4, 4); put(bytes.length, ver < 10 ? 8 : 16);
    bytes.forEach(b => put(b, 8));
    put(0, Math.min(4, total * 8 - bits.length));
    while (bits.length % 8) bits.push(0);
    const data = [];
    for (let i = 0; i < bits.length; i += 8) data.push(parseInt(bits.slice(i, i + 8).join(''), 2));
    for (let p = 0; data.length < total; p++) data.push(p % 2 ? 0x11 : 0xec);
    let at = 0;
    const blocks = sizes.map(n => data.slice(at, at += n)), ec = blocks.map(b => ecc(b, ecLen)), out = [];
    for (let i = 0; i < Math.max(...sizes); i++) blocks.forEach(b => { if (i < b.length) out.push(b[i]); });
    for (let i = 0; i < ecLen; i++) ec.forEach(e => out.push(e[i]));
    return out;
  }

  const MASKS = [(r, c) => (r + c) % 2, r => r % 2, (r, c) => c % 3, (r, c) => (r + c) % 3, (r, c) => ((r >> 1) + Math.floor(c / 3)) % 2,
    (r, c) => (r * c) % 2 + (r * c) % 3, (r, c) => ((r * c) % 2 + (r * c) % 3) % 2, (r, c) => ((r + c) % 2 + (r * c) % 3) % 2];
  const bch = (v, gen, n) => { let r = v << n; const top = g => 31 - Math.clz32(g); while (r && top(r) >= n) r ^= gen << (top(r) - n); return (v << n) | r; };

  function matrix(text) {
    const bytes = [...new TextEncoder().encode(text)];
    const ver = BLOCKS.findIndex((b, v) => b && bytes.length <= b[1].reduce((x, y) => x + y, 0) - (v < 10 ? 2 : 3));
    if (ver < 0) throw new Error('النص أطول من سعة رمز QR');
    const N = 17 + 4 * ver, m = Array.from({ length: N }, () => new Array(N).fill(null));  // null = خانة بيانات
    const box = (r0, c0, h, w, f) => { for (let r = 0; r < h; r++) for (let c = 0; c < w; c++) if (m[r0 + r] && c0 + c >= 0 && c0 + c < N) m[r0 + r][c0 + c] = f(r, c); };
    // مربعات الزوايا الثلاث مع الإطار الأبيض حولها
    for (const [r, c] of [[-1, -1], [-1, N - 8], [N - 8, -1]])
      box(r, c, 9, 9, (y, x) => { const d = Math.max(Math.abs(y - 4), Math.abs(x - 4)); return d === 3 || d < 2; });
    for (let i = 8; i < N - 8; i++) m[6][i] = m[i][6] = i % 2 === 0;
    const A = ALIGN[ver], last = A[A.length - 1];
    for (const r of A) for (const c of A) if (!((r === 6 && c === 6) || (r === 6 && c === last) || (r === last && c === 6)))
      box(r - 2, c - 2, 5, 5, (y, x) => Math.max(Math.abs(y - 2), Math.abs(x - 2)) !== 1);
    // حجز مكان معلومات الصيغة والإصدار
    for (let i = 0; i < 9; i++) { if (m[8][i] === null) m[8][i] = false; if (m[i][8] === null) m[i][8] = false; }
    for (let i = 1; i <= 8; i++) { m[8][N - i] = false; m[N - i][8] = i === 8; }
    if (ver > 6) { const v = bch(ver, 0x1f25, 12); for (let i = 0; i < 18; i++) { const b = Boolean((v >> i) & 1), r = Math.floor(i / 3), c = N - 11 + i % 3; m[r][c] = m[c][r] = b; } }

    // البيانات بخط متعرج من أسفل اليمين
    const words = codewords(bytes, ver), free = m.map(row => row.map(x => x === null));
    let k = 0;
    for (let right = N - 1; right > 0; right -= 2) {
      if (right === 6) right = 5;
      for (let i = 0; i < N; i++) for (const c of [right, right - 1]) {
        const r = ((right + 1) & 2) === 0 ? N - 1 - i : i;
        if (free[r][c]) { m[r][c] = k < words.length * 8 && Boolean((words[k >> 3] >> (7 - (k & 7))) & 1); k++; }
      }
    }
    // تجربة الأقنعة الثمانية واختيار الأوضح للكاميرا
    let best = null, score = Infinity;
    MASKS.forEach((f, id) => {
      const t = m.map((row, r) => row.map((x, c) => (free[r][c] && f(r, c) === 0 ? !x : x)));
      const fmt = bch((1 << 3) | id, 0x537, 10) ^ 0x5412;
      for (let i = 0; i < 15; i++) {
        const b = Boolean((fmt >> i) & 1);
        if (i < 6) t[i][8] = b; else if (i < 8) t[i + 1][8] = b; else t[N - 15 + i][8] = b;
        if (i < 8) t[8][N - 1 - i] = b; else if (i < 9) t[8][7] = b; else t[8][14 - i] = b;
      }
      const p = penalty(t, N);
      if (p < score) { score = p; best = t; }
    });
    return best;
  }

  function penalty(t, N) {
    let p = 0, dark = 0;
    const lines = [...t, ...t[0].map((_, c) => t.map(row => row[c]))];
    for (const l of lines) {
      for (let i = 0; i < N;) { let j = i; while (j < N && l[j] === l[i]) j++; if (j - i >= 5) p += j - i - 2; i = j; }
      const s = l.map(Number).join('');
      for (const x of ['10111010000', '00001011101']) for (let i = s.indexOf(x); i >= 0; i = s.indexOf(x, i + 1)) p += 40;
    }
    for (let r = 0; r < N; r++) for (let c = 0; c < N; c++) {
      dark += t[r][c];
      if (r && c && t[r][c] === t[r - 1][c] && t[r][c] === t[r][c - 1] && t[r][c] === t[r - 1][c - 1]) p += 3;
    }
    return p + Math.floor(Math.abs(dark * 20 / (N * N) - 10)) * 10;
  }

  /* أسود على أبيض دائمًا (حتى في الوضع الليلي) مع هامش 4 خانات حتى تقرأه الكاميرا */
  function svg(text) {
    const m = matrix(text), n = m.length + 8;
    const d = m.flatMap((row, r) => row.map((x, c) => (x ? `M${c + 4} ${r + 4}h1v1h-1z` : ''))).join('');
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${n} ${n}" shape-rendering="crispEdges" role="img" aria-label="رمز QR"><rect width="${n}" height="${n}" fill="#fff"/><path d="${d}" fill="#000"/></svg>`;
  }
  return { matrix, svg };
})();
if (typeof module !== 'undefined') module.exports = QR;
