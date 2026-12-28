// ينسخ ملفات الواجهة من مجلد المشروع إلى public/ ليخدمها Cloudflare (نفس قائمة STATIC في server.py).
import { cpSync, mkdirSync, rmSync } from 'node:fs';
const files = ['index.html', 'app.js', 'auth.js', 'style.css', 'logo.js', 'logo.png',
  'theme.js', 'pwa-install.js', 'sw.js', 'manifest.webmanifest', 'xlsx.js', 'extras.js', 'qr.js',
  'icons/icon-192.png', 'icons/icon-512.png', 'icons/maskable-512.png', 'icons/apple-touch-icon.png'];
rmSync('public', { recursive: true, force: true });
mkdirSync('public/icons', { recursive: true });
for (const f of files) cpSync(`../${f}`, `public/${f}`);
console.log('public/ جاهز:', files.join(', '));
