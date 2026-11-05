/* تثبيت الموقع كتطبيق (PWA): يسجّل عامل الخدمة ويدير زر «تثبيت التطبيق».
   الاستخدام:
     <button id="installBtn" hidden>تثبيت التطبيق</button>
     <script src="pwa/pwa-install.js"></script>
     <script>SoftPWA.init({ button: '#installBtn', sw: '/sw.js' })</script>
   - Chrome / Edge / Android: يظهر الزر عندما يسمح المتصفح بالتثبيت، ويفتح نافذة التثبيت.
   - iPhone: لا يوجد تثبيت تلقائي، فيعرض الزر تعليمات «إضافة إلى الشاشة الرئيسية».
   - يختفي الزر إذا كان التطبيق مثبتًا ومفتوحًا كتطبيق. */
(function () {
  var prompt = null, opts = {};
  var isStandalone = function () { return matchMedia('(display-mode: standalone)').matches || navigator.standalone === true; };
  var isIOS = /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);

  function btn() { return opts.button ? document.querySelector(opts.button) : null; }
  function show(v) { var b = btn(); if (b) b.hidden = !v || isStandalone(); }
  function say(msg, ms) {
    if (opts.notify) return opts.notify(msg, ms);
    if (window.SoftUI && SoftUI.toast) return SoftUI.toast(msg, ms);
    alert(msg);
  }

  async function install() {
    if (prompt) {
      prompt.prompt();
      var r = await prompt.userChoice;
      prompt = null;
      if (r.outcome !== 'accepted') show(false);
      return r.outcome;
    }
    if (isIOS) say(opts.iosText || 'للتثبيت على iPhone: اضغط زر المشاركة ⬆︎ ثم «إضافة إلى الشاشة الرئيسية»', 6000);
    return 'ios';
  }

  addEventListener('beforeinstallprompt', function (e) { e.preventDefault(); prompt = e; show(true); });
  addEventListener('appinstalled', function () { prompt = null; show(false); say(opts.installedText || 'تم تثبيت التطبيق ✓'); });

  function init(o) {
    opts = o || {};
    // عامل الخدمة يعمل فقط على https أو localhost
    if ('serviceWorker' in navigator && window.isSecureContext && opts.sw !== false) {
      navigator.serviceWorker.register(opts.sw || '/sw.js').catch(function (err) { console.warn('SW:', err); });
    }
    var ready = function () {
      var b = btn();
      if (b) b.addEventListener('click', install);
      if (isIOS && !isStandalone()) show(true);
    };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', ready); else ready();
  }

  window.SoftPWA = { init: init, install: install, isStandalone: isStandalone, isIOS: isIOS };
})();
