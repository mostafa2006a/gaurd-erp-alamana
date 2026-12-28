// عامل الخدمة (Service Worker): يجعل التطبيق قابلًا للتثبيت ويفتحه بسرعة وحتى عند انقطاع الإنترنت.
// - الشبكة أولًا: أي تحديث للواجهة يظهر فورًا، والنسخة المخزنة تُستخدم فقط عند انقطاع الاتصال.
// - روابط /api لا تُخزَّن أبدًا: البيانات تأتي دائمًا من الخادم.
// عند كل تحديث للواجهة غيّر رقم الإصدار هنا حتى تُحذف النسخ القديمة.
const CACHE = 'amanah-shell-v10';
const SHELL = [
  '/',
  '/style.css',
  '/theme.js',
  '/logo.js',
  '/auth.js',
  '/app.js',
  '/pwa-install.js',
  '/xlsx.js',
  '/extras.js',
  '/qr.js',
  '/logo.png',
  '/manifest.webmanifest',
  '/icons/icon-192.png',
  '/icons/icon-512.png',
];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', e => {
  const req = e.request;
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin || url.pathname.startsWith('/api')) return;
  e.respondWith(fetch(req).then(res => {
    if (res.ok) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(req, copy)); }
    return res;
  }).catch(() => caches.match(req, { ignoreSearch: true })
    .then(r => r || (req.mode === 'navigate' ? caches.match('/') : Response.error()))));
});
