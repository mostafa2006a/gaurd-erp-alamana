/* تشغيل الموقع على https فقط. */

/** هل وصل الطلب من المتصفح عبر https؟ (الترويسة تغطي وجود نفق أو وسيط أمام الخادم، فلا يحدث تحويل بلا نهاية) */
export const isSecure = (url, h) =>
  url.protocol === 'https:' || (h.get('x-forwarded-proto') || '').split(',')[0].trim() === 'https';

/** عنوان https البديل لو وصل الطلب بـ http على دومين حقيقي، وإلا null.
    التجربة المحلية (localhost أو رقم IP) مستثناة لأن wrangler dev يعمل بـ http. */
export function httpsUrl(url, h) {
  if (isSecure(url, h) || url.hostname === 'localhost' || /^[\d.]+$|^\[/.test(url.hostname)) return null;
  const to = new URL(url);
  to.protocol = 'https:';
  return to.href;
}
