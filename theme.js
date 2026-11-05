/* الوضع الليلي (من Soft UI — مستودع fetuare).
   - أي زر عليه data-theme-toggle يبدّل الوضع، ويُحفظ الاختيار في هذا الجهاز.
   - بدون اختيار يتبع الثيم إعداد الجهاز تلقائيًا.
   يُحمَّل في <head> حتى لا يومض الوضع الخطأ عند فتح الصفحة. */
(function () {
  var KEY = 'amanah-theme';
  function stored() { try { return localStorage.getItem(KEY); } catch (e) { return null; } }
  function current() {
    return document.documentElement.dataset.theme ||
      (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  }
  function paint() {
    var t = current();
    document.querySelectorAll('[data-theme-toggle]').forEach(function (b) {
      b.textContent = t === 'dark' ? '☀' : '☾';
      b.setAttribute('aria-pressed', String(t === 'dark'));
      b.title = t === 'dark' ? 'الوضع الفاتح' : 'الوضع الليلي';
    });
    var m = document.querySelector('meta[name=theme-color]');
    if (m) m.content = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim() || m.content;
  }
  function setTheme(t) {
    document.documentElement.dataset.theme = t;
    try { localStorage.setItem(KEY, t); } catch (e) {}
    paint();
  }
  function toggleTheme() { setTheme(current() === 'dark' ? 'light' : 'dark'); }

  var s = stored();
  if (s === 'dark' || s === 'light') document.documentElement.dataset.theme = s;

  document.addEventListener('click', function (e) { if (e.target.closest('[data-theme-toggle]')) toggleTheme(); });
  document.addEventListener('DOMContentLoaded', paint);
  try { matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function () { if (!stored()) paint(); }); } catch (e) {}

  window.Theme = { toggle: toggleTheme, set: setTheme, current: current, paint: paint };
})();
