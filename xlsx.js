/* مؤسسة الأمانة — قراءة وكتابة ملفات Excel (.xlsx) بدون مكتبات خارجية.
   XLSX.write(sheets) → Blob   حيث sheets = [{name, rows:[[...]], bold:[أرقام الصفوف العريضة]}]
   XLSX.read(arrayBuffer) → Promise<[{name, rows}]>   (يقرأ أيضًا الملفات المضغوطة من Excel نفسه)
   الكتابة: ملف zip بدون ضغط، الأوراق من اليمين لليسار، والأرقام تُكتب كأرقام حقيقية. */
const XLSX = (() => {
  const enc = new TextEncoder();
  const CRC = (() => { const t = new Uint32Array(256); for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; } return t; })();
  const crc32 = b => { let c = 0xFFFFFFFF; for (let i = 0; i < b.length; i++) c = CRC[(c ^ b[i]) & 0xFF] ^ (c >>> 8); return (c ^ 0xFFFFFFFF) >>> 0; };
  const xmlEsc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])).replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, '');
  const colName = i => { let s = ''; i++; while (i) { const m = (i - 1) % 26; s = String.fromCharCode(65 + m) + s; i = Math.floor((i - 1) / 26); } return s; };
  const colIndex = s => { let n = 0; for (const ch of s) n = n * 26 + ch.charCodeAt(0) - 64; return n - 1; };

  function zip(files) {  // files: [{name, data:Uint8Array}] — طريقة التخزين بدون ضغط
    const parts = [], central = []; let off = 0;
    for (const f of files) {
      const name = enc.encode(f.name), crc = crc32(f.data), n = f.data.length;
      const h = new DataView(new ArrayBuffer(30));
      h.setUint32(0, 0x04034b50, true); h.setUint16(4, 20, true); h.setUint16(6, 0x0800, true);
      h.setUint32(14, crc, true); h.setUint32(18, n, true); h.setUint32(22, n, true); h.setUint16(26, name.length, true);
      parts.push(new Uint8Array(h.buffer), name, f.data);
      const c = new DataView(new ArrayBuffer(46));
      c.setUint32(0, 0x02014b50, true); c.setUint16(4, 20, true); c.setUint16(6, 20, true); c.setUint16(8, 0x0800, true);
      c.setUint32(16, crc, true); c.setUint32(20, n, true); c.setUint32(24, n, true); c.setUint16(28, name.length, true); c.setUint32(42, off, true);
      central.push(new Uint8Array(c.buffer), name);
      off += 30 + name.length + n;
    }
    const cdSize = central.reduce((t, p) => t + p.length, 0);
    const e = new DataView(new ArrayBuffer(22));
    e.setUint32(0, 0x06054b50, true); e.setUint16(8, files.length, true); e.setUint16(10, files.length, true);
    e.setUint32(12, cdSize, true); e.setUint32(16, off, true);
    return new Blob([...parts, ...central, new Uint8Array(e.buffer)], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
  }

  function sheetXml(rows, bold) {
    const B = new Set(bold || []), widths = [];
    const body = rows.map((row, r) => `<row r="${r + 1}">${(row || []).map((v, c) => {
      if (v === null || v === undefined || v === '') return '';
      const ref = colName(c) + (r + 1), isB = B.has(r);
      widths[c] = Math.max(widths[c] || 0, Math.min(60, String(typeof v === 'number' ? v.toLocaleString('en-US') : v).length));
      if (typeof v === 'number' && isFinite(v)) return `<c r="${ref}" s="${isB ? (Number.isInteger(v) ? 4 : 5) : (Number.isInteger(v) ? 2 : 3)}"><v>${v}</v></c>`;
      return `<c r="${ref}" t="inlineStr"${isB ? ' s="1"' : ''}><is><t xml:space="preserve">${xmlEsc(v)}</t></is></c>`;
    }).join('')}</row>`).join('');
    const cols = widths.length ? `<cols>${widths.map((w, i) => `<col min="${i + 1}" max="${i + 1}" width="${Math.max(9, (w || 6) + 3)}" customWidth="1"/>`).join('')}</cols>` : '';
    return `<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetViews><sheetView rightToLeft="1" workbookViewId="0"/></sheetViews>${cols}<sheetData>${body}</sheetData></worksheet>`;
  }

  function write(sheets) {
    const used = new Set();
    const names = sheets.map((s, i) => {
      let n = String(s.name || `ورقة ${i + 1}`).replace(/[\[\]:*?/\\]/g, ' ').slice(0, 31).trim() || `ورقة ${i + 1}`;
      while (used.has(n)) n = (n.slice(0, 28) + ' ' + (i + 1)).trim();
      used.add(n); return n;
    });
    const f = (name, s) => ({ name, data: enc.encode(s) });
    const files = [
      f('[Content_Types].xml', `<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>${sheets.map((_, i) => `<Override PartName="/xl/worksheets/sheet${i + 1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>`).join('')}</Types>`),
      f('_rels/.rels', `<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>`),
      f('xl/workbook.xml', `<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>${names.map((n, i) => `<sheet name="${xmlEsc(n)}" sheetId="${i + 1}" r:id="rId${i + 1}"/>`).join('')}</sheets></workbook>`),
      f('xl/_rels/workbook.xml.rels', `<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">${sheets.map((_, i) => `<Relationship Id="rId${i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet${i + 1}.xml"/>`).join('')}<Relationship Id="rId${sheets.length + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>`),
      f('xl/styles.xml', `<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="2"><font><sz val="11"/><name val="Arial"/></font><font><b/><sz val="11"/><name val="Arial"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FFE8F3EC"/><bgColor indexed="64"/></patternFill></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="6"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/><xf numFmtId="3" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/><xf numFmtId="4" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/><xf numFmtId="3" fontId="1" fillId="2" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1"/><xf numFmtId="4" fontId="1" fillId="2" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>`),
      ...sheets.map((s, i) => f(`xl/worksheets/sheet${i + 1}.xml`, sheetXml(s.rows, s.bold))),
    ];
    return zip(files);
  }

  /* ---------- القراءة ---------- */
  async function inflate(data) {
    if (typeof DecompressionStream === 'undefined') throw new Error('المتصفح لا يدعم فك الضغط؛ استخدم Chrome أو Edge حديث');
    const s = new Blob([data]).stream().pipeThrough(new DecompressionStream('deflate-raw'));
    return new Uint8Array(await new Response(s).arrayBuffer());
  }
  async function unzip(buf) {
    const b = new Uint8Array(buf), v = new DataView(buf), out = {};
    let e = -1;
    for (let i = b.length - 22; i >= Math.max(0, b.length - 70000); i--) if (v.getUint32(i, true) === 0x06054b50) { e = i; break; }
    if (e < 0) throw new Error('الملف ليس ملف Excel (.xlsx) صالحًا');
    const count = v.getUint16(e + 10, true); let p = v.getUint32(e + 16, true);
    const dec = new TextDecoder();
    for (let k = 0; k < count; k++) {
      if (v.getUint32(p, true) !== 0x02014b50) break;
      const method = v.getUint16(p + 10, true), csize = v.getUint32(p + 20, true);
      const nlen = v.getUint16(p + 28, true), xlen = v.getUint16(p + 30, true), clen = v.getUint16(p + 32, true), loff = v.getUint32(p + 42, true);
      const name = dec.decode(b.subarray(p + 46, p + 46 + nlen));
      const start = loff + 30 + v.getUint16(loff + 26, true) + v.getUint16(loff + 28, true);
      const raw = b.subarray(start, start + csize);
      out[name] = { method, raw };
      p += 46 + nlen + xlen + clen;
    }
    return {
      has: n => n in out,
      text: async n => { const f = out[n]; if (!f) return null; const d = f.method === 8 ? await inflate(f.raw) : f.raw; return dec.decode(d); },
    };
  }
  const parseXml = s => new DOMParser().parseFromString(s, 'application/xml');
  const byTag = (node, tag) => [...node.getElementsByTagName('*')].filter(x => x.localName === tag);
  const relTarget = t => t.startsWith('/') ? t.slice(1) : 'xl/' + t.replace(/^\.\//, '');
  // نص الخانة بدون النطق الصوتي (<rPh>) الذي يضيفه Excel أحيانًا
  const cellText = node => byTag(node, 't').filter(t => !(t.parentNode && t.parentNode.localName === 'rPh')).map(t => t.textContent).join('');

  async function read(buf) {
    const z = await unzip(buf);
    const wb = parseXml(await z.text('xl/workbook.xml') || '');
    const rels = parseXml(await z.text('xl/_rels/workbook.xml.rels') || '<r/>');
    const relMap = Object.fromEntries(byTag(rels, 'Relationship').map(r => [r.getAttribute('Id'), r.getAttribute('Target')]));
    const ssXml = await z.text('xl/sharedStrings.xml');
    const shared = ssXml ? byTag(parseXml(ssXml), 'si').map(cellText) : [];
    const sheets = [];
    for (const s of byTag(wb, 'sheet')) {
      const rid = s.getAttribute('r:id') || [...s.attributes].find(a => a.localName === 'id')?.value;
      const path = relTarget(relMap[rid] || '');
      const x = await z.text(path);
      if (!x) continue;
      const rows = [];
      for (const row of byTag(parseXml(x), 'row')) {
        const ri = Number(row.getAttribute('r') || rows.length + 1) - 1, arr = [];
        let ci = 0;
        for (const c of byTag(row, 'c')) {
          const ref = c.getAttribute('r'); if (ref) ci = colIndex(ref.replace(/\d+/g, ''));
          const t = c.getAttribute('t'), vEl = byTag(c, 'v')[0];
          let val = '';
          if (t === 's') val = shared[Number(vEl && vEl.textContent)] ?? '';
          else if (t === 'inlineStr') val = cellText(c);
          else if (t === 'b') val = vEl && vEl.textContent === '1' ? 'TRUE' : 'FALSE';
          else if (vEl) { const n = Number(vEl.textContent); val = t === 'str' || t === 'e' || isNaN(n) ? vEl.textContent : n; }
          arr[ci++] = val;
        }
        rows[ri] = arr;
      }
      sheets.push({ name: s.getAttribute('name'), rows: Array.from(rows, r => Array.from(r || [], c => c ?? '')) });
    }
    return sheets;
  }

  /* CSV ← نص (يفهم الفاصلة والفاصلة المنقوطة والتاب، والخانات بين علامتي تنصيص) */
  function parseCsv(text) {
    text = text.replace(/^﻿/, '');
    const first = text.split(/\r?\n/)[0] || '';
    const d = [',', ';', '\t'].sort((a, b) => first.split(b).length - first.split(a).length)[0];
    const rows = []; let row = [], cell = '', q = false;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (q) { if (ch === '"') { if (text[i + 1] === '"') { cell += '"'; i++; } else q = false; } else cell += ch; }
      else if (ch === '"') q = true;
      else if (ch === d) { row.push(cell); cell = ''; }
      else if (ch === '\n' || ch === '\r') { if (ch === '\r' && text[i + 1] === '\n') i++; row.push(cell); rows.push(row); row = []; cell = ''; }
      else cell += ch;
    }
    if (cell !== '' || row.length) { row.push(cell); rows.push(row); }
    return rows;
  }

  return { write, read, parseCsv };
})();
