/* مؤسسة الأمانة — v9: الميزات الجديدة
   1) تصدير Excel حقيقي (.xlsx) بدل CSV              ← csvToXlsx / employeesXlsx
   2) استيراد الموظفين وحركات الخزينة من Excel أو CSV  ← openImport
   3) إيصال مرتب لكل حارس: طباعة + صورة + واتساب      ← slipReceipt
   4) السلف بين الشركات (سلف ويرد) مع السداد والأرصدة   ← interLoansPanel
   5) صلاحيات أدق: صفحات وشركات لكل مستخدم (واجهة)    ← scopeFields
   6) v10 إعدادات المدير: سجل الخادم والتنبيهات والخصوصية ← adminSettingsHtml
   يُحمَّل قبل app.js ويستخدم دواله وقت التشغيل فقط (state, esc, fmt, openModal …). */

function saveBlob(name, blob) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob); a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1500);
}
const isBlankRow = r => !r || r.every(c => c === '' || c === null || c === undefined);

/* ===================== 1) تصدير Excel ===================== */
function xlsxCell(v) {
  const s = String(v ?? '').trim();
  return /^-?\d+(\.\d+)?$/.test(s) && !/^-?0\d/.test(s) ? Math.round(Number(s) * 100) / 100 : s;
}
/* كل التقارير القديمة تبني نص CSV؛ هنا يتحول إلى ملف Excel بنفس الصفوف (العناوين والإجمالي بخط عريض) */
function csvToXlsx(filename, csvText) {
  const rows = XLSX.parseCsv(csvText).map(r => r.map(xlsxCell));
  while (rows.length && isBlankRow(rows[rows.length - 1])) rows.pop();
  const bold = [];
  rows.forEach((r, i) => {
    const first = String(r.find(c => c !== '') ?? '');
    if (i === 0 || (i > 0 && isBlankRow(rows[i - 1])) || (i === 1 && rows[0].filter(c => c !== '').length === 1) || /^(الإجمالي|الاجمالي|المجموع)/.test(first)) bold.push(i);
  });
  const name = filename.replace(/\.csv$/i, '');
  saveBlob(name + '.xlsx', XLSX.write([{ name, rows, bold }]));
}
function employeesXlsx() {
  const list = state.employees.filter(e => currentCompany === 'all' || e.companyId === currentCompany);
  const rows = [['الرقم الوظيفي', 'الاسم', 'الشركة', 'الوظيفة', 'قيمة اليوم', 'رقم الهاتف', 'الحالة'],
    ...list.map(e => [e.employeeNo || '', e.name, companyName(e.companyId), e.job || 'غفر', num(e.dailyRate), e.phone || '', e.active ? 'نشط' : 'غير نشط'])];
  saveBlob(`الموظفون_${today()}.xlsx`, XLSX.write([{ name: 'الموظفون', rows, bold: [0] }]));
}

/* ===================== 2) الاستيراد من Excel ===================== */
const IMPORT_KINDS = {
  employees: {
    title: 'استيراد الموظفين من Excel', file: 'الموظفين',
    help: 'اختر ملف Excel فيه عمود للاسم على الأقل. يتعرف البرنامج على الأعمدة من عناوينها، ويمكنك تغيير الربط يدويًا. الموظف الموجود مسبقًا (نفس الاسم أو الرقم الوظيفي في نفس الشركة) يُتخطى.',
    fields: [
      { k: 'name', label: 'الاسم', req: true, syn: ['الاسم', 'اسم الموظف', 'الموظف', 'اسم الحارس', 'الحارس', 'الاسم بالكامل', 'الاسم رباعي', 'name'], has: ['اسم'] },
      { k: 'employeeNo', label: 'الرقم الوظيفي', syn: ['الرقم الوظيفي', 'رقم الموظف', 'رقم وظيفي', 'الكود', 'كود', 'كود الموظف', 'id', 'code'], has: ['وظيفي', 'كود'] },
      { k: 'company', label: 'الشركة', syn: ['الشركة', 'شركة', 'اسم الشركة', 'company'], has: ['شركه'] },
      { k: 'job', label: 'الوظيفة', syn: ['الوظيفة', 'وظيفة', 'المهنة', 'job'], has: ['وظيفه', 'مهنه'] },
      { k: 'dailyRate', label: 'قيمة اليوم', syn: ['قيمة اليوم', 'اليومية', 'يومية', 'الأجر اليومي', 'اجر اليوم', 'daily', 'rate'], has: ['يوميه', 'اجر'] },
      { k: 'phone', label: 'رقم الهاتف', syn: ['الهاتف', 'رقم الهاتف', 'الموبايل', 'موبايل', 'تليفون', 'التليفون', 'واتساب', 'phone', 'mobile'], has: ['هاتف', 'موبايل', 'تليفون', 'جوال', 'واتس'] },
    ],
    template: [['الرقم الوظيفي', 'الاسم', 'الشركة', 'الوظيفة', 'قيمة اليوم', 'رقم الهاتف'], ['101', 'أحمد محمد علي', 'مايفين', 'غفر', 200, '01012345678']],
  },
  cash: {
    title: 'استيراد حركات الخزينة من Excel', file: 'الخزينة',
    help: 'اختر ملف Excel فيه التاريخ ومبلغ إيراد أو منصرف لكل حركة. يُفهم التاريخ بصيغة 2026-10-24 أو 24/10/2026 أو تاريخ Excel. الحركة الموجودة مسبقًا بنفس الشركة والتاريخ والمبلغ والبيان تُتخطى، فلا تتكرر لو استوردت الملف مرتين.',
    fields: [
      { k: 'date', label: 'التاريخ', req: true, syn: ['التاريخ', 'تاريخ', 'date'], has: ['تاريخ'] },
      { k: 'description', label: 'البيان', syn: ['البيان', 'بيان', 'الوصف', 'description'], has: ['بيان', 'وصف'] },
      { k: 'category', label: 'البند', syn: ['البند', 'بند', 'التصنيف', 'category'], has: ['بند'] },
      { k: 'income', label: 'الإيراد (وارد)', syn: ['الإيراد', 'إيراد', 'الايراد', 'ايراد', 'الإيرادات', 'إيرادات', 'الوارد', 'وارد', 'income'], has: ['ايراد', 'وارد'] },
      { k: 'expense', label: 'المنصرف (صادر)', syn: ['المنصرف', 'منصرف', 'المصروف', 'مصروف', 'المصروفات', 'مصروفات', 'الصادر', 'صادر', 'expense'], has: ['منصرف', 'مصروف', 'صادر'] },
      { k: 'holder', label: 'بيد من', syn: ['بيد من', 'بيد', 'المستلم', 'holder'], has: ['بيد'] },
      { k: 'note', label: 'ملاحظات', syn: ['ملاحظات', 'ملاحظة', 'ملحوظة', 'note', 'notes'], has: ['ملاحظ'] },
      { k: 'company', label: 'الشركة', syn: ['الشركة', 'شركة', 'اسم الشركة', 'company'], has: ['شركه'] },
    ],
    template: [['التاريخ', 'الشركة', 'البيان', 'البند', 'الإيراد', 'المنصرف', 'بيد من', 'ملاحظات'], ['2026-10-01', 'مايفين', 'رصيد افتتاحي', 'إيرادات', 10000, '', 'مصطفى', '']],
  },
};
const IMP = { kind: null, file: '', sheets: [], sheet: 0, hdr: 0, map: {}, recs: [] };
const normH = s => arNorm(s).replace(/[\s_\-:()\/.\\]+/g, '');
const digitsAr = s => String(s ?? '').replace(/[٠-٩]/g, d => '٠١٢٣٤٥٦٧٨٩'.indexOf(d)).replace(/[۰-۹]/g, d => '۰۱۲۳۴۵۶۷۸۹'.indexOf(d));
const cleanText = v => String(v ?? '').replace(/\s+/g, ' ').trim();

function parseNum(v) {
  if (typeof v === 'number') return isFinite(v) ? v : 0;
  let s = digitsAr(v).replace(/٫/g, '.').replace(/[٬,\s]/g, '');
  const neg = /^\(.*\)$/.test(s) || /^-/.test(s);
  s = s.replace(/[^\d.]/g, '');
  const n = parseFloat(s);
  return isFinite(n) ? (neg ? -n : n) : 0;
}
function parseDate(v) {
  if (typeof v === 'number') {
    if (v > 20000 && v < 80000) return new Date(Math.round((v - 25569) * 86400000)).toISOString().slice(0, 10);
    return '';
  }
  const s = digitsAr(v).trim();
  const ok = (y, m, d) => {
    y = +y; m = +m; d = +d;
    if (y < 100) y += 2000;
    if (y < 1990 || y > 2100 || m < 1 || m > 12 || d < 1 || d > daysInMonth(y, m)) return '';
    return `${y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
  };
  let m = s.match(/^(\d{4})[-\/.](\d{1,2})[-\/.](\d{1,2})/);
  if (m) return ok(m[1], m[2], m[3]);
  m = s.match(/^(\d{1,2})[-\/.](\d{1,2})[-\/.](\d{2,4})/);  // يوم/شهر/سنة (الصيغة المصرية)، ثم شهر/يوم/سنة لو لم تصلح
  if (m) return ok(m[3], m[2], m[1]) || ok(m[3], m[1], m[2]);
  return '';
}
function cleanPhone(v) {
  let s = digitsAr(typeof v === 'number' ? String(Math.round(v)) : v).replace(/[^\d+]/g, '');
  if (/^1\d{9}$/.test(s)) s = '0' + s;  // Excel يحذف الصفر الأول من رقم الموبايل
  return s;
}
function waPhone(p) {  // رقم واتساب دولي بدون + (مصر افتراضيًا)
  let s = String(p || '').replace(/\D/g, '');
  if (s.startsWith('00')) s = s.slice(2);
  if (/^0\d{10}$/.test(s)) s = '2' + s;
  else if (/^1\d{9}$/.test(s)) s = '20' + s;
  return s.length >= 10 ? s : '';
}
function findCompany(v) {
  const n = arNorm(v);
  return state.companies.find(c => arNorm(c.name) === n || c.id === String(v).trim());
}

function impGuess(K, rows) {
  let best = { i: 0, score: 0, map: {} };
  for (let i = 0; i < Math.min(rows.length, 25); i++) {
    const map = {};
    (rows[i] || []).forEach((h, ci) => {
      const n = normH(h);
      if (!n || n.length > 40) return;
      const free = K.fields.filter(f => !(f.k in map));
      const f = free.find(f => f.syn.some(s => normH(s) === n)) || free.find(f => (f.has || []).some(s => n.includes(normH(s))));
      if (f) map[f.k] = ci;
    });
    const score = Object.keys(map).length;
    if (score > best.score) best = { i, score, map };
  }
  return best;
}

const impTooBig = (texts, nums) => (texts.some(([t, n]) => [...t].length > n) ? 'نص أطول من المسموح' : nums.some(([v, n]) => v > n) ? 'رقم أكبر من المسموح' : '');
function impBuild(kind) {
  const rows = (IMP.sheets[IMP.sheet] || { rows: [] }).rows, map = IMP.map, defCo = IMP.defCo;
  const get = (r, k) => (map[k] === undefined || map[k] === '' ? '' : r[map[k]]);
  const out = [], seen = new Set();
  for (let i = IMP.hdr + 1; i < rows.length; i++) {
    const r = rows[i] || [];
    if (isBlankRow(r)) continue;
    let err = '', rec;
    const coCell = cleanText(get(r, 'company'));
    let companyId = defCo;
    if (coCell) { const co = findCompany(coCell); if (co) companyId = co.id; else err = `شركة غير معروفة: ${coCell}`; }
    if (!companyId && !err) err = 'اختر الشركة';
    if (kind === 'employees') {
      const name = cleanText(get(r, 'name')), no = cleanText(get(r, 'employeeNo')), rate = parseNum(get(r, 'dailyRate'));
      rec = { employeeNo: no, name, companyId, job: cleanText(get(r, 'job')) || 'غفر', dailyRate: rate > 0 ? rate : 200, phone: cleanPhone(get(r, 'phone')) };
      if (!err && !name) err = 'بدون اسم';
      if (!err) err = impTooBig([[name, 120], [no, 40], [rec.job, 80], [rec.phone, 20]], [[rec.dailyRate, 1e6]]);
      if (!err) {
        const sig = companyId + '|' + nameSig(name), sigNo = no ? companyId + '#' + no : '';
        if (dupEmployee(name, no, companyId)) err = 'موجود مسبقًا';
        else if (seen.has(sig) || (sigNo && seen.has(sigNo))) err = 'مكرر في الملف';
        seen.add(sig); if (sigNo) seen.add(sigNo);
      }
    } else {
      const date = parseDate(get(r, 'date')), income = Math.max(0, parseNum(get(r, 'income'))), expense = Math.max(0, parseNum(get(r, 'expense')));
      rec = { companyId, date, description: cleanText(get(r, 'description')), category: cleanText(get(r, 'category')) || 'أخرى', income, expense, holder: cleanText(get(r, 'holder')), note: cleanText(get(r, 'note')) };
      if (!err && !date) err = 'تاريخ غير صالح';
      if (!err && !(income > 0 || expense > 0)) err = 'بدون مبلغ';
      if (!err) err = impTooBig([[rec.description, 500], [rec.category, 80], [rec.holder, 120], [rec.note, 1000]], [[income, 1e9], [expense, 1e9]]);
      if (!err && state.cash.some(x => x.companyId === companyId && x.date === date && num(x.income) === income && num(x.expense) === expense && arNorm(x.description) === arNorm(rec.description))) err = 'موجودة مسبقًا';
    }
    out.push({ line: i + 1, rec, err });
  }
  return out;
}

function impRender(kind, wrap) {
  const K = IMPORT_KINDS[kind], rows = (IMP.sheets[IMP.sheet] || { rows: [] }).rows;
  const hdrRow = rows[IMP.hdr] || [];
  const width = Math.max(hdrRow.length, ...rows.slice(IMP.hdr, IMP.hdr + 50).map(r => (r || []).length), 0);
  const colOpts = sel => '<option value="">— لا يوجد —</option>' + Array.from({ length: width }, (_, c) => {
    const h = cleanText(hdrRow[c]) || `عمود ${c + 1}`;
    return `<option value="${c}" ${String(sel) === String(c) ? 'selected' : ''}>${esc(h)}</option>`;
  }).join('');
  wrap.querySelector('#impMap').innerHTML = `<div class="panel-head" style="margin:14px 0 6px"><h3>ربط الأعمدة</h3><span class="muted">صف العناوين: ${IMP.hdr + 1} — غيّر الربط لو أخطأ البرنامج</span></div>
    <div class="imp-map">${K.fields.map(f => `<div class="field"><label>${f.label}${f.req ? ' *' : ''}</label><select data-imp-field="${f.k}">${colOpts(IMP.map[f.k])}</select></div>`).join('')}
    <div class="field"><label>صف العناوين</label><input type="number" min="1" max="${rows.length}" id="impHdr" value="${IMP.hdr + 1}" /></div></div>`;
  wrap.querySelectorAll('[data-imp-field]').forEach(s => s.addEventListener('change', () => {
    if (s.value === '') delete IMP.map[s.dataset.impField]; else IMP.map[s.dataset.impField] = Number(s.value);
    impPreview(kind, wrap);
  }));
  wrap.querySelector('#impHdr').addEventListener('change', e => {
    IMP.hdr = Math.min(Math.max(0, (Number(e.target.value) || 1) - 1), Math.max(0, rows.length - 1));
    IMP.map = impGuessAt(K, rows, IMP.hdr); impRender(kind, wrap);
  });
  impPreview(kind, wrap);
}
function impGuessAt(K, rows, i) { return impGuess(K, [rows[i] || []]).map; }

function impPreview(kind, wrap) {
  const K = IMPORT_KINDS[kind];
  const missing = K.fields.filter(f => f.req && !(f.k in IMP.map));
  if (kind === 'cash' && !('income' in IMP.map) && !('expense' in IMP.map)) missing.push({ label: 'الإيراد أو المنصرف' });
  IMP.recs = missing.length ? [] : impBuild(kind);
  const ok = IMP.recs.filter(x => !x.err), bad = IMP.recs.filter(x => x.err);
  const reasons = {};
  bad.forEach(x => { const k = x.err.startsWith('شركة غير معروفة') ? 'شركة غير معروفة' : x.err; reasons[k] = (reasons[k] || 0) + 1; });
  const cols = kind === 'employees'
    ? [['الاسم', r => esc(r.name)], ['الرقم', r => esc(r.employeeNo)], ['الشركة', r => esc(companyName(r.companyId))], ['الوظيفة', r => esc(r.job)], ['اليومية', r => fmt(r.dailyRate)], ['الهاتف', r => `<span dir="ltr">${esc(r.phone)}</span>`]]
    : [['التاريخ', r => esc(r.date)], ['الشركة', r => esc(companyName(r.companyId))], ['البيان', r => esc(r.description)], ['البند', r => esc(r.category)], ['الإيراد', r => r.income ? fmt(r.income) : ''], ['المنصرف', r => r.expense ? fmt(r.expense) : '']];
  const shown = IMP.recs.slice(0, 40);
  wrap.querySelector('#impOut').innerHTML = missing.length
    ? `<div class="alert err" style="margin-top:12px">اربط هذه الأعمدة أولًا: ${missing.map(f => esc(f.label)).join('، ')}</div>`
    : `<div class="imp-sum"><span class="pill green">جاهز للاستيراد: ${ok.length}</span>${bad.length ? `<span class="pill orange">سيُتخطى: ${bad.length}</span>` : ''}${Object.entries(reasons).map(([k, n]) => `<span class="pill gray">${esc(k)}: ${n}</span>`).join('')}</div>
      <div class="table-wrap" style="max-height:340px"><table><thead><tr><th>الصف</th>${cols.map(c => `<th>${c[0]}</th>`).join('')}<th>الحالة</th></tr></thead><tbody>${shown.map(x => `<tr><td>${x.line}</td>${cols.map(c => `<td>${c[1](x.rec)}</td>`).join('')}<td>${x.err ? `<span class="pill orange">${esc(x.err)}</span>` : '<span class="pill green">✓</span>'}</td></tr>`).join('') || `<tr><td colspan="${cols.length + 2}" class="empty">لا توجد صفوف بيانات تحت صف العناوين.</td></tr>`}</tbody></table></div>
      ${IMP.recs.length > shown.length ? `<div class="muted" style="margin-top:6px">يظهر أول ${shown.length} صف من ${IMP.recs.length}.</div>` : ''}`;
  const save = wrap.querySelector('#modalSave');
  save.disabled = !ok.length;
  save.textContent = ok.length ? `استيراد ${ok.length}` : 'استيراد';
}

async function impReadFile(f) {
  const name = f.name.toLowerCase();
  if (/\.(csv|txt)$/.test(name)) {
    const buf = await f.arrayBuffer();
    let t = new TextDecoder('utf-8').decode(buf);
    if (t.includes('�')) { try { t = new TextDecoder('windows-1256').decode(buf); } catch (e) { /* يبقى UTF-8 */ } }
    return [{ name: 'CSV', rows: XLSX.parseCsv(t) }];
  }
  if (/\.xls$/.test(name)) throw new Error('صيغة .xls القديمة غير مدعومة. افتح الملف في Excel واحفظه باسم ← Excel Workbook (.xlsx)');
  return XLSX.read(await f.arrayBuffer());
}

function openImport(kind) {
  const K = IMPORT_KINDS[kind];
  if (!state.companies.length) return alert('أضف شركة أولًا');
  Object.assign(IMP, { kind, file: '', sheets: [], sheet: 0, hdr: 0, map: {}, recs: [], defCo: currentCompany !== 'all' ? currentCompany : state.companies[0].id });
  const coOpts = state.companies.map(c => `<option value="${esc(c.id)}" ${c.id === IMP.defCo ? 'selected' : ''}>${esc(c.name)}</option>`).join('');
  const body = `<div class="muted" style="margin-bottom:12px">${K.help}</div>
    <div class="field-grid">
      <div class="field span-2"><label>ملف Excel (.xlsx) أو CSV</label><input id="impFile" type="file" accept=".xlsx,.csv,.txt,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,text/csv" /></div>
      <div class="field"><label>الورقة</label><select id="impSheet" disabled><option>—</option></select></div>
      <div class="field"><label>الشركة (للصفوف بدون شركة)</label><select id="impCo">${coOpts}</select></div>
      ${kind === 'cash' ? '<div class="field full"><label class="chk"><input type="checkbox" id="impProfit" /> سجّل الإيرادات والمصروفات أيضًا في حسابات الأرباح والتسويات (عن شهر تاريخ كل حركة)</label></div>' : ''}
    </div>
    <div id="impMap"></div><div id="impOut"></div>
    <div class="btn-group" style="margin-top:12px"><button type="button" class="btn ghost small" id="impTpl">⤓ تنزيل نموذج Excel فارغ</button></div>`;
  const wrap = openModal(K.title, body, w => impApply(kind, w));
  if (!wrap) return;
  wrap.querySelector('.modal').style.width = 'min(980px,100%)';
  const save = wrap.querySelector('#modalSave');
  save.disabled = true; save.textContent = 'استيراد';
  wrap.querySelector('#impTpl').onclick = () => saveBlob(`نموذج_استيراد_${K.file}.xlsx`, XLSX.write([{ name: K.file, rows: K.template, bold: [0] }]));
  wrap.querySelector('#impCo').onchange = e => { IMP.defCo = e.target.value; if (IMP.sheets.length) impPreview(kind, wrap); };
  const pickSheet = i => {
    IMP.sheet = i;
    const g = impGuess(K, IMP.sheets[i].rows);
    IMP.hdr = g.i; IMP.map = g.map;
    impRender(kind, wrap);
  };
  wrap.querySelector('#impSheet').onchange = e => pickSheet(Number(e.target.value));
  wrap.querySelector('#impFile').onchange = async e => {
    const f = e.target.files && e.target.files[0];
    if (!f) return;
    wrap.querySelector('#impOut').innerHTML = '<div class="empty">جارٍ قراءة الملف…</div>';
    try {
      const sheets = (await impReadFile(f)).filter(s => s.rows.some(r => !isBlankRow(r)));
      if (!sheets.length) throw new Error('الملف فارغ');
      IMP.file = f.name; IMP.sheets = sheets;
      const ss = wrap.querySelector('#impSheet');
      ss.innerHTML = sheets.map((s, i) => `<option value="${i}">${esc(s.name)}</option>`).join('');
      ss.disabled = sheets.length < 2;
      // الورقة التي يتعرف فيها البرنامج على أكثر الأعمدة
      let bi = 0, bs = -1;
      sheets.forEach((s, i) => { const sc = impGuess(K, s.rows).score; if (sc > bs) { bs = sc; bi = i; } });
      ss.value = String(bi);
      pickSheet(bi);
    } catch (err) {
      IMP.sheets = []; IMP.recs = [];
      wrap.querySelector('#impMap').innerHTML = '';
      wrap.querySelector('#impOut').innerHTML = `<div class="alert err" style="margin-top:12px">تعذرت قراءة الملف: ${esc(err.message || err)}</div>`;
      save.disabled = true;
    }
  };
}

function impApply(kind, w) {
  const ok = IMP.recs.filter(x => !x.err);
  if (!ok.length) return false;
  if (kind === 'employees') {
    ok.forEach(({ rec }) => state.employees.push({ id: uid('EMP'), ...rec, active: true }));
    audit('استيراد موظفين من Excel', { count: ok.length, file: IMP.file });
  } else {
    const profit = Boolean(w.querySelector('#impProfit') && w.querySelector('#impProfit').checked), touched = new Set();
    ok.forEach(({ rec }) => {
      const x = { id: uid('CASH'), companyId: rec.companyId, date: rec.date, category: rec.category, income: rec.income, expense: rec.expense, balance: 0, holder: rec.holder, description: rec.description, note: rec.note };
      if (profit && rec.income > 0 && !rec.expense) {
        const r = { id: uid('REV'), companyId: rec.companyId, date: rec.date, month: rec.date.slice(0, 7), amount: rec.income, description: rec.description, note: rec.note };
        state.revenues.push(r); x.ref = r.id; x.category = 'إيرادات';
      } else if (profit && rec.expense > 0 && !rec.income) {
        const e = { id: uid('EXP'), companyId: rec.companyId, date: rec.date, month: rec.date.slice(0, 7), amount: rec.expense, description: rec.description, note: rec.note, holder: rec.holder };
        state.expenses.push(e); x.ref = e.id; x.category = 'مصاريف';
      }
      state.cash.push(x); touched.add(rec.companyId);
    });
    touched.forEach(c => recalcCashBalances(c));
    audit('استيراد حركات خزينة من Excel', { count: ok.length, file: IMP.file, profit });
  }
  saveState(); render();
  showToast(`تم استيراد ${ok.length} ${kind === 'employees' ? 'موظف' : 'حركة'} ✓`, 3000);
  return true;
}

/* ===================== 3) إيصال المرتب: طباعة + صورة + واتساب ===================== */
function loadImg(src) { return new Promise(res => { const i = new Image(); i.onload = () => res(i); i.onerror = () => res(null); i.src = src; }); }
function slipData(e, mk) {
  const p = calcPayroll(e, mk), row = (state.attendance[mk] || {})[e.id] || {}, cnt = {};
  Object.values(row).forEach(v => { cnt[v] = (cnt[v] || 0) + 1; });
  return { p, deducted: Math.max(0, p.loan - p.carry), att: Object.entries(cnt).map(([k, v]) => `${k}: ${v}`).join(' — ') || 'لا يوجد تسجيل' };
}
function slipText(e, mk) {
  const { p, deducted } = slipData(e, mk);
  return [`${state.settings.organization} — مفردات مرتب ${monthLabel(mk)}`, `الاسم: ${e.name}`, `الأيام المستحقة: ${p.days}`,
    `الإجمالي: ${rn(p.gross)} ج`, (p.deduction || deducted) ? `الخصومات والسلف: ${rn(p.deduction + deducted)} ج` : '', `الصافي المستحق: ${rn(p.net)} ج`,
    p.paid ? 'حالة الصرف: تم الصرف ✓' : ''].filter(Boolean).join('\n');
}
async function slipImage(e, mk) {
  const { p, deducted, att } = slipData(e, mk);
  const rows = [['الأيام المستحقة', String(p.days), ''], ['قيمة اليوم', rn(p.daily)], ['الأساسي', rn(p.basic)], ['بدلات', rn(p.allowance)], ['حوافز', rn(p.bonus)],
    ['الإجمالي', rn(p.gross), 'ج', 1], ['خصومات', rn(p.deduction)], ['سلف مخصومة', rn(deducted)], ['الصافي المستحق', rn(p.net), 'ج', 2]];
  if (p.carry > 0) rows.push(['سلف مرحّلة للشهر التالي', rn(p.carry)]);
  const W = 720, S = 2, rowH = 46, top = 214, H = top + rows.length * rowH + 210;
  const cv = document.createElement('canvas'); cv.width = W * S; cv.height = H * S;
  const x = cv.getContext('2d'); x.scale(S, S);
  try { await document.fonts.ready; } catch (err) { /* الخط الاحتياطي يكفي */ }
  const F = (w, s) => `${w} ${s}px "IBM Plex Sans Arabic", "Segoe UI", Tahoma, Arial, sans-serif`;
  const R = (t, xx, y, font, color, align = 'right', max = W - 56) => { x.font = font; x.fillStyle = color; x.textAlign = align; x.direction = 'rtl'; x.fillText(t, xx, y, max); };
  x.fillStyle = '#FFFFFF'; x.fillRect(0, 0, W, H);
  x.fillStyle = '#F4F4F1'; x.fillRect(0, 0, W, 152);
  x.fillStyle = '#3E9B67'; x.fillRect(0, 152, W, 4);
  const img = await loadImg(typeof LOGO !== 'undefined' ? LOGO : 'logo.png');
  if (img) { const h = 104, w = img.width * h / img.height; x.drawImage(img, 26, 24, Math.min(w, 170), h); }
  R(state.settings.organization, W - 28, 64, F(700, 30), '#9A6B0A');
  R(`مفردات مرتب ${monthLabel(mk)}`, W - 28, 104, F(600, 22), '#1C1C1A');
  R([companyName(e.companyId), e.job || 'غفر', e.employeeNo ? `رقم ${e.employeeNo}` : ''].filter(Boolean).join(' — '), W - 28, 134, F(400, 15), '#6F736E', 'right', W - 240);
  R(e.name, W - 28, 196, F(700, 25), '#1C1C1A');
  rows.forEach(([k, v, unit, b], i) => {
    const y = top + i * rowH;
    if (b === 2) { x.fillStyle = '#E8F3EC'; x.fillRect(20, y, W - 40, rowH); }
    else if (i % 2 === 0) { x.fillStyle = '#F8F8F6'; x.fillRect(20, y, W - 40, rowH); }
    const color = b === 2 ? '#2B7A4F' : '#1C1C1A', font = F(b ? 700 : 500, b === 2 ? 21 : 18);
    R(k, W - 40, y + 30, font, color);
    x.font = font; x.fillStyle = color; x.textAlign = 'left'; x.direction = 'ltr';
    x.fillText(unit === '' ? v : `${v} ج`, 40, y + 30);
  });
  const fy = top + rows.length * rowH + 40;
  R(`الحضور: ${att}`, W - 28, fy, F(400, 15), '#4A4A46');
  R(`حالة الصرف: ${p.paid ? 'تم الصرف ✓' : 'لم يُصرف بعد'}`, W - 28, fy + 28, F(500, 15), p.paid ? '#2B7A4F' : '#C77A2E');
  R('توقيع المستلم: ________________', W - 28, fy + 96, F(400, 16), '#1C1C1A', 'right', W / 2);
  R('المحاسب: ________________', 28 + W / 2 - 40, fy + 96, F(400, 16), '#1C1C1A', 'right', W / 2 - 40);
  R(`صدر في ${new Date().toLocaleDateString('ar-EG')}`, W - 28, H - 18, F(400, 12), '#B5B5AF');
  return new Promise(res => cv.toBlob(res, 'image/png'));
}
async function shareSlip(e, mk, blob) {
  const fname = `ايصال_${e.name}_${mk}.png`.replace(/[\\/:*?"<>|]/g, ' ');
  const text = slipText(e, mk);
  // الهاتف: قائمة المشاركة ترسل الصورة نفسها إلى واتساب
  const mobile = /Android|iPhone|iPad|iPod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  try {
    const file = new File([blob], fname, { type: 'image/png' });
    if (mobile && navigator.canShare && navigator.canShare({ files: [file] })) { await navigator.share({ files: [file], text, title: 'إيصال مرتب' }); return; }
  } catch (err) { if (err && err.name === 'AbortError') return; }
  // الكمبيوتر: تُحفظ الصورة ويُفتح واتساب برسالة للحارس، ثم تُرفق الصورة يدويًا
  saveBlob(fname, blob);
  const ph = waPhone(e.phone);
  window.open(`https://wa.me/${ph}?text=${encodeURIComponent(text)}`, '_blank', 'noopener');
  showToast(ph ? 'حُفظت صورة الإيصال — أرفقها في محادثة واتساب التي فُتحت' : 'حُفظت صورة الإيصال. لا يوجد رقم هاتف للحارس؛ أضفه من شاشة الموظفين', 5000);
}
async function slipReceipt(eid, mk) {
  const e = state.employees.find(x => x.id === eid);
  if (!e || !mk) return;
  const wrap = document.createElement('div');
  wrap.className = 'modal-backdrop';
  wrap.innerHTML = `<div class="modal" role="dialog" aria-modal="true" style="width:min(560px,100%)"><div class="modal-head"><h3>إيصال مرتب — ${esc(e.name)}</h3><button class="close-btn" aria-label="إغلاق">✕</button></div>
    <div class="modal-body"><div class="slip-preview"><div class="empty">جارٍ تجهيز الإيصال…</div></div>
    <div class="muted" style="margin-top:10px">${e.phone ? `واتساب: <span dir="ltr">${esc(e.phone)}</span>` : 'لا يوجد رقم هاتف لهذا الحارس — أضفه من شاشة الموظفين ليفتح واتساب على محادثته مباشرة.'}</div></div>
    <div class="modal-foot"><button class="btn success" id="slipWa" disabled>واتساب</button><button class="btn ghost" id="slipImg" disabled>حفظ صورة</button><button class="btn ghost" id="slipPrint">طباعة / PDF</button><button class="btn ghost" id="slipClose">إغلاق</button></div></div>`;
  document.body.appendChild(wrap);
  const close = () => wrap.remove();
  wrap.querySelector('.close-btn').onclick = close; wrap.querySelector('#slipClose').onclick = close;
  wrap.querySelector('#slipPrint').onclick = () => printHtml(payslipDoc([e], mk));
  const blob = await slipImage(e, mk);
  if (!blob || !wrap.isConnected) return;
  const url = URL.createObjectURL(blob);
  const img = new Image(); img.alt = 'إيصال المرتب'; img.src = url;
  const box = wrap.querySelector('.slip-preview'); box.innerHTML = ''; box.appendChild(img);
  const fname = `ايصال_${e.name}_${mk}.png`.replace(/[\\/:*?"<>|]/g, ' ');
  const bi = wrap.querySelector('#slipImg'), bw = wrap.querySelector('#slipWa');
  bi.disabled = bw.disabled = false;
  bi.onclick = () => saveBlob(fname, blob);
  bw.onclick = () => shareSlip(e, mk, blob);
  new MutationObserver((m, obs) => { if (!wrap.isConnected) { URL.revokeObjectURL(url); obs.disconnect(); } }).observe(document.body, { childList: true });
}

/* ===================== 4) السلف بين الشركات (سلف ويرد) ===================== */
const ilRepaid = l => state.interRepays.filter(r => r.loanId === l.id).reduce((t, r) => t + num(r.amount), 0);
const ilRest = l => Math.max(0, Math.round((num(l.amount) - ilRepaid(l)) * 100) / 100);
function interBalances() {  // صافي المديونية بين كل شركتين
  const m = {};
  state.interLoans.forEach(l => {
    const rest = ilRest(l);
    if (rest <= 0 || l.fromCompanyId === l.toCompanyId) return;
    const [a, b] = [l.fromCompanyId, l.toCompanyId].sort(), key = a + '|' + b;
    m[key] = (m[key] || 0) + (l.fromCompanyId === a ? rest : -rest);
  });
  return Object.entries(m).filter(([, v]) => Math.abs(v) >= 0.01).map(([k, v]) => {
    const [a, b] = k.split('|');
    return v > 0 ? { lender: a, borrower: b, amount: v } : { lender: b, borrower: a, amount: -v };
  });
}
function interLoansPanel() {
  const mine = l => currentCompany === 'all' || l.fromCompanyId === currentCompany || l.toCompanyId === currentCompany;
  const list = state.interLoans.filter(mine).sort((a, b) => String(b.date).localeCompare(String(a.date)));
  const bal = interBalances().filter(b => currentCompany === 'all' || b.lender === currentCompany || b.borrower === currentCompany);
  const sum = bal.length ? bal.map(b => `<span class="pill orange">${esc(companyName(b.borrower))} عليها لـ${esc(companyName(b.lender))}: ${fmt(b.amount)}</span>`).join('') : '<span class="pill green">لا توجد مديونيات قائمة بين الشركات</span>';
  const rows = list.map(l => {
    const paid = ilRepaid(l), rest = ilRest(l), n = state.interRepays.filter(r => r.loanId === l.id).length;
    return `<tr><td>${esc(l.date)}</td><td>${esc(companyName(l.fromCompanyId))}</td><td>${esc(companyName(l.toCompanyId))}</td><td>${fmt(l.amount)}</td><td>${fmt(paid)}</td><td><b>${fmt(rest)}</b></td><td>${esc(l.description || '')}</td><td>${rest > 0 ? '<span class="pill orange">قائمة</span>' : '<span class="pill green">مسددة</span>'}</td>
      <td><div class="btn-group" style="flex-wrap:nowrap">${rest > 0 ? `<button class="btn small success" data-action="repay-interloan" data-id="${esc(l.id)}">سداد</button>` : ''}${n ? `<button class="btn small ghost" data-action="report-interloan-repays" data-id="${esc(l.id)}">السدادات (${n})</button>` : ''}<button class="btn small danger" data-action="delete-interloan" data-id="${esc(l.id)}">حذف</button></div></td></tr>`;
  }).join('');
  return `<div class="panel section-gap"><div class="panel-head"><div><h3>السلف بين الشركات (سلف ويرد)</h3><div class="muted">شركة تُسلّف أخرى ثم تسترد المبلغ على دفعات، ويظهر المتبقي بين كل شركتين. الحركات تُسجَّل في خزينة الشركتين تلقائيًا.</div></div>
    <div class="btn-group"><button class="btn small ghost" data-action="report-interloans-print">طباعة</button><button class="btn small ghost" data-action="report-interloans-xlsx">Excel</button><button class="btn small primary" data-action="add-interloan">+ سلفة بين الشركات</button></div></div>
    <div class="il-sum">${sum}</div>
    <div class="table-wrap"><table><thead><tr><th>التاريخ</th><th>المُسلِّفة</th><th>المستلفة</th><th>المبلغ</th><th>المسترد</th><th>المتبقي</th><th>البيان</th><th>الحالة</th><th></th></tr></thead><tbody>${rows || '<tr><td colspan="9" class="empty">لا توجد سلف بين الشركات. لو سجلت سلفة قديمة كـ«تحويل»، اضغط «تحويل لسلفة» بجوارها في الجدول السابق.</td></tr>'}</tbody></table></div></div>`;
}
function ilCashRows(ref, payerId, receiverId, date, amount, outDesc, inDesc, note) {
  state.cash.push({ id: uid('CASH'), companyId: payerId, date, category: 'سلف بين الشركات', income: 0, expense: amount, balance: 0, holder: '', description: outDesc, ref, note: note || '' });
  state.cash.push({ id: uid('CASH'), companyId: receiverId, date, category: 'سلف بين الشركات', income: amount, expense: 0, balance: 0, holder: '', description: inDesc, ref, note: note || '' });
  recalcCashBalances(payerId); recalcCashBalances(receiverId);
}
function addInterLoan() {
  if (state.companies.length < 2) return alert('تحتاج شركتين على الأقل');
  const opts = sel => state.companies.map(c => `<option value="${esc(c.id)}" ${c.id === sel ? 'selected' : ''}>${esc(c.name)}</option>`).join('');
  const a = currentCompany !== 'all' ? currentCompany : state.companies[0].id, b = (state.companies.find(c => c.id !== a) || {}).id;
  openModal('سلفة بين الشركات', `<div class="muted" style="margin-bottom:12px">يخرج المبلغ من خزينة الشركة المُسلِّفة ويدخل خزينة المستلفة، ويبقى دينًا على المستلفة حتى تسدده.</div>
    <div class="field-grid"><div class="field"><label>المُسلِّفة (يخرج منها)</label><select id="fFrom">${opts(a)}</select></div><div class="field"><label>المستلفة (يدخل لها)</label><select id="fTo">${opts(b)}</select></div>
    <div class="field"><label>التاريخ</label><input id="fDate" type="date" value="${today()}" /></div><div class="field"><label>المبلغ</label><input id="fAmount" type="number" min="0" step="0.01" /></div>
    <div class="field full"><label>البيان</label><input id="fDesc" placeholder="مثال: سلفة لصرف مرتبات أكتوبر" /></div><div class="field full"><label>ملاحظات</label><textarea id="fNote"></textarea></div></div>`, w => {
    const g = s => w.querySelector(s), from = g('#fFrom').value, to = g('#fTo').value, amount = num(g('#fAmount').value), date = g('#fDate').value;
    if (from === to) { alert('اختر شركتين مختلفتين'); return false; }
    if (!(amount > 0) || !date) return false;
    const l = { id: uid('ILN'), date, fromCompanyId: from, toCompanyId: to, amount, description: g('#fDesc').value.trim(), note: g('#fNote').value.trim() };
    state.interLoans.push(l);
    const d = l.description ? ' — ' + l.description : '';
    ilCashRows(l.id, from, to, date, amount, `سلفة إلى ${companyName(to)}${d}`, `سلفة من ${companyName(from)}${d}`, l.note);
    audit('سلفة بين الشركات', { id: l.id, from, to, amount });
    saveState(); render(); showToast('تم تسجيل السلفة'); return true;
  });
}
function repayInterLoan(id) {
  const l = state.interLoans.find(x => x.id === id);
  if (!l) return;
  const rest = ilRest(l);
  if (rest <= 0) return showToast('هذه السلفة مسددة بالكامل');
  openModal(`سداد سلفة: ${esc(companyName(l.toCompanyId))} ← ${esc(companyName(l.fromCompanyId))}`, `<div class="kpi-grid" style="grid-template-columns:repeat(3,minmax(0,1fr))"><div class="kpi"><div class="label">أصل السلفة</div><div class="value">${fmt(l.amount)}</div></div><div class="kpi"><div class="label">المسترد</div><div class="value">${fmt(ilRepaid(l))}</div></div><div class="kpi"><div class="label">المتبقي</div><div class="value">${fmt(rest)}</div></div></div>
    <div class="field-grid"><div class="field"><label>المبلغ المسدد</label><input id="fAmount" type="number" min="0" step="0.01" value="${rest}" /></div><div class="field"><label>التاريخ</label><input id="fDate" type="date" value="${today()}" /></div><div class="field span-2"><label>ملاحظة</label><input id="fNote" /></div></div>`, w => {
    const amount = num(w.querySelector('#fAmount').value), date = w.querySelector('#fDate').value;
    if (!(amount > 0) || !date) return false;
    if (amount > rest + 0.005) { alert(`المبلغ أكبر من المتبقي (${fmt(rest)})`); return false; }
    const r = { id: uid('ILR'), loanId: l.id, date, fromCompanyId: l.toCompanyId, toCompanyId: l.fromCompanyId, amount, note: w.querySelector('#fNote').value.trim() };
    state.interRepays.push(r);
    const d = l.description ? ' — ' + l.description : '';
    ilCashRows(r.id, r.fromCompanyId, r.toCompanyId, date, amount, `سداد سلفة إلى ${companyName(r.toCompanyId)}${d}`, `استرداد سلفة من ${companyName(r.fromCompanyId)}${d}`, r.note);
    audit('سداد سلفة بين الشركات', { id: r.id, loanId: l.id, amount });
    saveState(); render(); showToast('تم تسجيل السداد'); return true;
  });
}
function deleteInterLoan(id) {
  if (!Auth.can('write')) return showToast('صلاحيتك للعرض فقط');
  const l = state.interLoans.find(x => x.id === id);
  if (!l) return false;
  const reps = state.interRepays.filter(r => r.loanId === id);
  if (!confirm(`حذف السلفة (${fmt(l.amount)}) من ${companyName(l.fromCompanyId)} إلى ${companyName(l.toCompanyId)}${reps.length ? ` ومعها ${reps.length} سداد` : ''}، وكل حركات الخزينة المرتبطة بها؟`)) return false;
  const refs = new Set([id, ...reps.map(r => r.id)]);
  state.cash = state.cash.filter(c => !refs.has(c.ref));
  state.interRepays = state.interRepays.filter(r => r.loanId !== id);
  state.interLoans = state.interLoans.filter(x => x.id !== id);
  recalcCashBalances(l.fromCompanyId); recalcCashBalances(l.toCompanyId);
  audit('حذف سلفة بين الشركات', { id, amount: l.amount, repays: reps.length });
  saveState(); render(); showToast('تم حذف السلفة'); return true;
}
function deleteInterRepay(id) {
  if (!Auth.can('write')) return showToast('صلاحيتك للعرض فقط');
  const r = state.interRepays.find(x => x.id === id);
  if (!r) return false;
  if (!confirm(`حذف سداد بمبلغ ${fmt(r.amount)} بتاريخ ${r.date} وحركتي الخزينة المرتبطتين به؟`)) return false;
  state.cash = state.cash.filter(c => c.ref !== id);
  state.interRepays = state.interRepays.filter(x => x.id !== id);
  recalcCashBalances(r.fromCompanyId); recalcCashBalances(r.toCompanyId);
  audit('حذف سداد سلفة بين الشركات', { id, loanId: r.loanId, amount: r.amount });
  saveState(); render(); showToast('تم حذف السداد'); return true;
}
function interRepaysModal(loanId) {
  const l = state.interLoans.find(x => x.id === loanId);
  if (!l) return;
  const wrap = document.createElement('div');
  wrap.className = 'modal-backdrop';
  const draw = () => {
    const reps = state.interRepays.filter(r => r.loanId === loanId).sort((a, b) => String(a.date).localeCompare(String(b.date)));
    wrap.innerHTML = `<div class="modal" role="dialog" aria-modal="true"><div class="modal-head"><h3>سدادات السلفة — ${esc(companyName(l.toCompanyId))} ← ${esc(companyName(l.fromCompanyId))}</h3><button class="close-btn" aria-label="إغلاق">✕</button></div>
      <div class="modal-body"><div class="muted" style="margin-bottom:10px">أصل السلفة ${fmt(l.amount)} — المسترد ${fmt(ilRepaid(l))} — المتبقي ${fmt(ilRest(l))}</div>
      <div class="table-wrap"><table><thead><tr><th>التاريخ</th><th>المبلغ</th><th>ملاحظة</th><th></th></tr></thead><tbody>${reps.map(r => `<tr><td>${esc(r.date)}</td><td>${fmt(r.amount)}</td><td>${esc(r.note || '')}</td><td>${Auth.can('write') ? `<button class="btn small danger" data-del="${esc(r.id)}">حذف</button>` : ''}</td></tr>`).join('') || '<tr><td colspan="4" class="empty">لا توجد سدادات.</td></tr>'}</tbody></table></div></div>
      <div class="modal-foot"><button class="btn ghost" data-close>إغلاق</button></div></div>`;
    wrap.querySelector('.close-btn').onclick = () => wrap.remove();
    wrap.querySelector('[data-close]').onclick = () => wrap.remove();
    wrap.querySelectorAll('[data-del]').forEach(b => { b.onclick = () => { if (deleteInterRepay(b.dataset.del) === true) draw(); }; });
  };
  draw();
  document.body.appendChild(wrap);
}
function transferToInterLoan(id) {
  const t = state.transfers.find(x => x.id === id);
  if (!t) return;
  if (!confirm(`اعتبار «${t.description || 'تحويل'}» (${fmt(t.amount)}) من ${companyName(t.fromCompanyId)} إلى ${companyName(t.toCompanyId)} سلفة تستردها ${companyName(t.fromCompanyId)}؟\nتبقى حركتا الخزينة كما هما، ويظهر المبلغ دينًا على ${companyName(t.toCompanyId)}.`)) return;
  const l = { id: uid('ILN'), date: t.date, fromCompanyId: t.fromCompanyId, toCompanyId: t.toCompanyId, amount: num(t.amount), description: t.description || '', note: 'محوّلة من تحويل بين الشركات' };
  state.interLoans.push(l);
  state.cash.forEach(c => { if (c.ref === t.id) { c.ref = l.id; c.category = 'سلف بين الشركات'; } });
  state.transfers = state.transfers.filter(x => x.id !== id);
  audit('تحويل إلى سلفة بين الشركات', { transferId: id, loanId: l.id, amount: l.amount });
  saveState(); render(); showToast('أصبح التحويل سلفة بين الشركات');
}
function interLoansOut(mode) {
  const byDate = (a, b) => String(a.date).localeCompare(String(b.date));
  const loans = [...state.interLoans].sort(byDate), reps = [...state.interRepays].sort(byDate), bal = interBalances();
  const loanRows = loans.map(l => [l.date, companyName(l.fromCompanyId), companyName(l.toCompanyId), num(l.amount), ilRepaid(l), ilRest(l), l.description || '']);
  const repRows = reps.map(r => { const l = state.interLoans.find(x => x.id === r.loanId); return [r.date, companyName(r.fromCompanyId), companyName(r.toCompanyId), num(r.amount), l ? (l.description || l.date) : '', r.note || '']; });
  if (mode === 'xlsx') {
    return saveBlob(`السلف_بين_الشركات_${today()}.xlsx`, XLSX.write([
      { name: 'السلف', rows: [['التاريخ', 'المُسلِّفة', 'المستلفة', 'المبلغ', 'المسترد', 'المتبقي', 'البيان'], ...loanRows], bold: [0] },
      { name: 'السدادات', rows: [['التاريخ', 'من (المستلفة)', 'إلى (المُسلِّفة)', 'المبلغ', 'السلفة', 'ملاحظة'], ...repRows], bold: [0] },
      { name: 'الأرصدة', rows: [['المدينة', 'الدائنة', 'المبلغ'], ...bal.map(b => [companyName(b.borrower), companyName(b.lender), b.amount])], bold: [0] },
    ]));
  }
  const t = (head, rows) => `<table><thead><tr>${head.map(h => `<th>${h}</th>`).join('')}</tr></thead><tbody>${rows.map(r => `<tr>${r.map(c => `<td>${typeof c === 'number' ? rn(c) : esc(c)}</td>`).join('')}</tr>`).join('') || `<tr><td colspan="${head.length}">لا يوجد</td></tr>`}</tbody></table>`;
  printHtml(reportShell('كشف السلف بين الشركات', `<h3>الأرصدة القائمة</h3>${t(['المدينة', 'الدائنة', 'المبلغ'], bal.map(b => [companyName(b.borrower), companyName(b.lender), b.amount]))}<h3>السلف</h3>${t(['التاريخ', 'المُسلِّفة', 'المستلفة', 'المبلغ', 'المسترد', 'المتبقي', 'البيان'], loanRows)}<h3>السدادات</h3>${t(['التاريخ', 'من', 'إلى', 'المبلغ', 'السلفة', 'ملاحظة'], repRows)}`));
}

/* ===================== 5) صلاحيات الصفحات والشركات (واجهة المدير) ===================== */
function scopeFields(s) {
  const P = (s && s.pages) || [], C = (s && s.companies) || [];
  return `<div class="field full"><label>الصفحات المسموحة <span class="muted">— بدون اختيار = كل الصفحات</span></label><div class="chk-grid">${navItems.map(([id, ic, l]) => `<label class="chk"><input type="checkbox" class="sc-page" value="${id}" ${P.includes(id) ? 'checked' : ''} /> ${ic} ${l}</label>`).join('')}</div></div>
    <div class="field full"><label>الشركات المسموحة <span class="muted">— بدون اختيار = كل الشركات</span></label><div class="chk-grid">${state.companies.map(c => `<label class="chk"><input type="checkbox" class="sc-co" value="${esc(c.id)}" ${C.includes(c.id) ? 'checked' : ''} /> ${esc(c.name)}</label>`).join('')}</div></div>
    <div class="field full"><div class="muted">لا تنطبق على المدير. المستخدم المقيّد بشركات لا تصله بيانات غيرها أصلًا، والخادم يرفض أي تعديل خارج صفحاته وشركاته. تغيير صلاحيات مستخدم يُخرجه ليدخل من جديد.</div></div>`;
}
function readScope(w) {
  const role = w.querySelector('#uRole');
  if (role && role.value === 'admin') return null;
  const pages = [...w.querySelectorAll('.sc-page:checked')].map(x => x.value), companies = [...w.querySelectorAll('.sc-co:checked')].map(x => x.value);
  return pages.length || companies.length ? { pages, companies } : null;
}
function scopeLabel(u) {
  if (u.role === 'admin') return '<span class="muted">كل شيء</span>';
  const s = u.scope;
  if (!s) return '<span class="muted">كل الصفحات والشركات</span>';
  const p = s.pages ? s.pages.map(id => (navItems.find(n => n[0] === id) || [id, '', id])[2]).join('، ') : 'كل الصفحات';
  const c = s.companies ? s.companies.map(id => companyName(id)).join('، ') : 'كل الشركات';
  return `<div style="white-space:normal;min-width:180px"><span class="pill blue" title="الصفحات">${esc(p)}</span> <span class="pill gray" title="الشركات">${esc(c)}</span></div>`;
}

/* ===================== 6) v10: إعدادات المدير — سجل الخادم، والتنبيهات، وبيانات الموظفين السابقين ===================== */
const LOG = { items: [], more: false };
/* يضيف اسم الموظف بجوار رقمه. السجل نفسه لا يحفظ الأسماء */
const logText = t => esc(t || '').replace(/EMP-[A-Za-z0-9_.:-]+/g, id => { const e = state.employees.find(x => x.id === id); return e ? `${id} (${esc(e.name)})` : id; });
const logRow = a => `<tr><td>${esc(String(a.at || '').replace('T', ' ').slice(0, 16))}</td><td>${esc(a.username || '—')}</td><td><b>${esc(a.event)}</b></td><td><div class="log-detail">${logText(a.detail)}</div></td><td dir="ltr">${esc(a.ip || '')}</td></tr>`;
async function loadLog(older) {
  const last = LOG.items[LOG.items.length - 1];
  const r = await Auth.api('GET', '/api/audit' + (older && last ? '/' + last.id : ''));
  const body = document.getElementById('logRows');
  if (!body) return;
  if (r.status !== 200) { body.innerHTML = `<tr><td colspan="5" class="empty">تعذر تحميل السجل.</td></tr>`; return; }
  LOG.items = older ? LOG.items.concat(r.data.items) : r.data.items;
  LOG.more = r.data.more;
  body.innerHTML = LOG.items.map(logRow).join('') || `<tr><td colspan="5" class="empty">لا توجد عمليات.</td></tr>`;
  document.getElementById('logMore').hidden = !LOG.more;
}
function logXlsx() {
  const rows = [['التاريخ', 'المستخدم', 'العملية', 'التفاصيل', 'عنوان IP'], ...LOG.items.map(a => [a.at, a.username || '', a.event, a.detail || '', a.ip || ''])];
  saveBlob(`سجل_العمليات_${today()}.xlsx`, XLSX.write([{ name: 'سجل العمليات', rows, bold: [0] }]));
}

/* مدة الاحتفاظ ببيانات الموظف السابق: 5 سنوات على الأقل (ملف العامل والدفاتر الضريبية)، وتُحسب من نهاية سنة آخر نشاط له */
const RETENTION = [60, 72, 84, 120];
const retentionMonths = () => (RETENTION.includes(state.settings.retentionMonths) ? state.settings.retentionMonths : 60);
function lastActivity(e) {
  let m = '';
  const add = k => { if (/^\d{4}-\d{2}$/.test(k) && k > m) m = k; };
  Object.entries(state.attendance).forEach(([k, v]) => { if (v && v[e.id] && Object.keys(v[e.id]).length) add(k); });
  Object.entries(state.payroll).forEach(([k, v]) => { const it = ((v && v.items) || {})[e.id]; if (it && it.paid) add(k); });
  state.loans.forEach(l => { if (l.employeeId === e.id) { add(String(l.month || '')); add(String(l.date || '').slice(0, 7)); } });
  if (!m) { const t = parseInt(String(e.id).split('-')[1], 36); if (t > 1.5e12 && t <= Date.now()) add(new Date(t).toISOString().slice(0, 7)); }
  return m;
}
const formerAlias = e => `موظف سابق ${String(e.id).slice(-5)}`;
function formerEmployees() {
  const now = new Date();
  return state.employees.filter(e => !e.active && e.name !== formerAlias(e)).map(e => {
    const last = lastActivity(e), due = state.loans.filter(l => l.employeeId === e.id).reduce((t, l) => t + Math.max(0, num(l.amount) - num(l.repaid)), 0);
    const end = last ? new Date(Number(last.slice(0, 4)), 12 + retentionMonths(), 1) : null;  // أول يوم بعد انتهاء المدة
    return { e, last, due, ready: Boolean(end && now >= end && !due) };
  });
}
function hideFormer(id) {
  const x = formerEmployees().find(f => f.e.id === id);
  if (!x || !x.ready) return;
  const e = x.e, alias = formerAlias(e), swap = t => String(t || '').split(e.name).join(alias);
  if (!confirm(`إخفاء بيانات «${e.name}» نهائيًا؟\nيُحذف الاسم والرقم الوظيفي ورقم الهاتف، وتبقى المبالغ كما هي. لا تفعل ذلك لو بينكما قضية قائمة.`)) return;
  const refs = new Set(state.loans.filter(l => l.employeeId === id).map(l => l.id));
  state.loans.forEach(l => { if (l.employeeId === id && l.note) l.note = swap(l.note); });
  state.cash.forEach(c => {
    if (!refs.has(c.ref) && !(String(c.ref || '').startsWith('PAY-') && String(c.ref).endsWith('-' + id))) return;
    c.description = swap(c.description); if (c.note) c.note = swap(c.note);
  });
  Object.assign(e, { name: alias, phone: '', employeeNo: '' });
  audit('إخفاء بيانات موظف سابق', { employeeId: id });
  saveState(); render(); showToast('أُخفيت البيانات الشخصية وبقيت المبالغ');
}
function adminSettingsHtml() {
  const former = formerEmployees(), ready = former.filter(f => f.ready);
  return `<div class="grid two-col section-gap"><div class="panel"><div class="panel-head"><h3>التنبيهات</h3><button class="btn small primary" data-action="alert-test">تجربة التنبيه</button></div>
    <div class="muted">يصل تنبيه إلى هاتف المسؤول عند قفل محاولات الدخول، أو خطأ في الخادم، أو استرجاع نسخة، أو ربط هاتف مدير. التنبيه لا يحمل أسماء ولا مبالغ.</div></div>
    <div class="panel"><div class="panel-head"><h3>بيانات الموظفين السابقين</h3><select id="retMonths" class="select compact" aria-label="مدة الاحتفاظ">${RETENTION.map(n => `<option value="${n}" ${n === retentionMonths() ? 'selected' : ''}>${n / 12} سنوات</option>`).join('')}</select></div>
    <div class="muted">بعد انتهاء المدة من نهاية سنة آخر نشاط، يمكنك إخفاء الاسم والهاتف والرقم الوظيفي مع بقاء المبالغ. غير النشطين الآن: ${former.length}، وانتهت مدتهم: ${ready.length}.</div>
    ${ready.map(f => `<div class="company-row"><span>${esc(f.e.name)} <span class="muted">آخر نشاط ${esc(f.last)}</span></span><button class="btn small danger" data-action="hide-former" data-id="${esc(f.e.id)}">إخفاء البيانات</button></div>`).join('')}</div></div>
    <div class="panel section-gap"><div class="panel-head"><div><h3>سجل العمليات</h3><div class="muted">يكتبه الخادم وحده: من، ومتى، وما الذي تغيّر فعلًا. لا يمكن تعديله أو حذفه من التطبيق.</div></div><button class="btn small ghost" data-action="log-xlsx">⤓ Excel</button></div>
    <div class="table-wrap"><table class="log-table"><thead><tr><th>التاريخ</th><th>المستخدم</th><th>العملية</th><th>التفاصيل</th><th>عنوان IP</th></tr></thead><tbody id="logRows"><tr><td colspan="5" class="empty">جارٍ التحميل…</td></tr></tbody></table></div>
    <button class="btn ghost small" id="logMore" data-action="log-more" style="margin-top:10px" hidden>عرض الأقدم</button></div>`;
}
function bindAdminSettings() {
  document.getElementById('retMonths').addEventListener('change', e => { state.settings.retentionMonths = Number(e.target.value); audit('تعديل مدة الاحتفاظ', { months: state.settings.retentionMonths }); saveState(); render(); });
  loadLog();
}
async function alertTest(b) {
  b.disabled = true;
  const r = await Auth.api('POST', '/api/alert-test', {});
  b.disabled = false;
  showToast(r.status === 200 ? 'أُرسل التنبيه ✓ تأكد أنه وصل إلى هاتف المسؤول' : (r.data && r.data.error) || 'تعذر الإرسال', 7000);
  loadLog();
}

/* ===================== أزرار الصفحات (يستدعيها handleClick في app.js) ===================== */
const EXTRA_ACTIONS = {
  'alert-test': b => alertTest(b),
  'log-more': () => loadLog(true),
  'log-xlsx': () => logXlsx(),
  'hide-former': b => hideFormer(b.dataset.id),
  'import-employees': () => openImport('employees'),
  'import-cash': () => openImport('cash'),
  'report-employees-xlsx': () => employeesXlsx(),
  'report-slip-one': b => slipReceipt(b.dataset.emp, b.dataset.month),
  'report-slip-image': () => reportPayslip('image'),
  'add-interloan': () => addInterLoan(),
  'repay-interloan': b => repayInterLoan(b.dataset.id),
  'delete-interloan': b => deleteInterLoan(b.dataset.id),
  'report-interloan-repays': b => interRepaysModal(b.dataset.id),
  'report-interloans-print': () => interLoansOut('print'),
  'report-interloans-xlsx': () => interLoansOut('xlsx'),
  'transfer-to-interloan': b => transferToInterLoan(b.dataset.id),
};
