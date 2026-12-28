# رفع تطبيق الأمانة على استضافة (v10 — SQLite)

> قبل نشر v10 اقرأ [docs/RELEASE-v10.md](docs/RELEASE-v10.md): ما يلزم ملؤه، وخطوات النشر، والتراجع.

قاعدة البيانات ملف واحد `amanah.db` (SQL). لا تحتاج MySQL ولا مكتبات إضافية — Python 3.8+ فقط.

## أي استضافة تناسب؟
| النوع | يناسب؟ |
|---|---|
| **VPS** (Hostinger/Contabo/DigitalOcean) | ✅ الأفضل — الطريقة (أ) |
| **cPanel فيه "Setup Python App"** | ✅ الطريقة (ب) |
| استضافة PHP عادية بدون Python | ❌ لا تعمل |
| **Cloudflare Workers + D1** (بدون سيرفر، رابط مجاني `workers.dev`) | ✅ الطريقة (ج) — مجلد `cloudflare/` |

> استخدم **دومين فرعي** (مثل `app.example.com`) وليس مسارًا فرعيًا (`example.com/app`).

---
## (أ) VPS — Ubuntu
```bash
# 1) الملفات
sudo apt update && sudo apt install -y python3 unzip caddy
sudo useradd -r -m amanah
sudo mkdir -p /opt/amanah /var/lib/amanah
# نزّل الكود من GitHub (Code ← Download ZIP) وانسخ محتوياته إلى /opt/amanah
sudo chown -R amanah:amanah /opt/amanah /var/lib/amanah

# 2) الخدمة
sudo cp /opt/amanah/deploy/amanah.service /etc/systemd/system/
sudo install -m 600 /dev/null /etc/amanah.env      # رابط التنبيهات فقط: AMANAH_ALERT_URL=https://...
sudo systemctl enable --now amanah

# 3) HTTPS: عدّل الدومين في الملف ثم
sudo cp /opt/amanah/deploy/Caddyfile /etc/caddy/Caddyfile
sudo systemctl restart caddy
```
وجّه سجل **A** للدومين الفرعي إلى IP السيرفر قبل الخطوة 3. افتح `https://app.example.com` وأنشئ المدير.

## (ب) cPanel — Setup Python App
1. **Setup Python App → Create Application**: إصدار Python 3.8+، **Application root** = `amanah` (خارج `public_html`)، **Application URL** = الدومين الفرعي.
2. **Application startup file**: `passenger_wsgi.py` — **Application entry point**: `application`
3. ارفع محتويات الـ ZIP إلى مجلد `amanah` (File Manager → Upload → Extract).
4. في قسم **Environment variables** أضف:
   - `AMANAH_DATA` = `/home/اسم_الحساب/amanah_data` (خارج مجلد التطبيق)
   - `AMANAH_TRUST_PROXY` = `1` (فقط إذا كان الدومين خلف Cloudflare)
5. اضغط **Restart** ثم افتح الرابط وأنشئ المدير.
6. فعّل **SSL** (AutoSSL / Let's Encrypt) للدومين الفرعي.

---
## نقل بياناتك من v5
ضع `state.json` و`users.json` في مجلد البيانات (`AMANAH_DATA`) **قبل أول تشغيل**.
عند أول تشغيل تُنقل تلقائيًا ويُتحقق أنها مطابقة 100% قبل اعتمادها، وتبقى كلمات المرور كما هي.
أو يدويًا: `python3 db_tools.py import-json /مسار/المجلد`

## الصيانة
```bash
python3 db_tools.py stats          # أعداد الصفوف
python3 db_tools.py backup         # نسخة الآن
python3 db_tools.py export-json    # تصدير JSON
python3 db_tools.py reset-mfa <المستخدم>   # ضاع الهاتف ورموز الاسترداد
python3 db_tools.py reset-admin    # نسيت كلمة مرور المدير الوحيد (البيانات تبقى)
python3 restore_test.py            # تجربة استعادة آخر نسخة في مجلد منفصل (كل شهر)
```
- نسخ تلقائية في `AMANAH_DATA/backups/` (كل 10 دقائق عند وجود تعديل، آخر 150 وبحد 2 جيجا). **حمّل نسخة دورية إلى جهازك.**
- ترقية التطبيق مستقبلًا: استبدل ملفات الكود فقط، **لا تلمس مجلد البيانات**.

## أمان — تأكد قبل الاستخدام
- HTTPS مفعّل (الكوكي يصبح Secure تلقائيًا).
- مجلد البيانات **خارج** مجلد الموقع العام.
- كلمات مرور المدير قوية وهاتفه مربوط، والمحاسبون بدور "محاسب"، وغيرهم "مشاهدة".
- `python3 release_check.py https://رابط-الموقع` بعد كل نشر: الشهادة، والتحويل إلى https، والترويسات، ورقم الإصدار.
- قفل تلقائي: 5 محاولات خاطئة لكل حساب، و20 لكل IP.

---
## (ج) Cloudflare Workers + D1 — بدون سيرفر
نسخة من الخادم بلغة JavaScript في `cloudflare/src/worker.js` بنفس واجهة `/api/`، وقاعدة البيانات **D1** (SQLite على Cloudflare). الواجهة نفسها بدون تعديل.
يلزم: حساب Cloudflare مجاني + Node.js 22.19 أو أحدث. **لا يلزم دومين**: الرابط يكون `https://amanah-guard.<حسابك>.workers.dev`.

```bash
cd cloudflare
npm install
npx wrangler login                 # يفتح المتصفح لتسمح بالدخول إلى حسابك
npx wrangler d1 create amanah      # انسخ database_id الناتج إلى wrangler.jsonc
python export_to_d1.py             # يحوّل ../data/amanah.db إلى migrate_data.sql
npm run db:import                  # يرفع البيانات إلى D1
python set_password.py mostafa     # كلمة مرور جديدة لكل حساب منقول (يطلبها السكربت)
npm run deploy                     # ينشر الموقع ويطبع الرابط
```
- للتجربة محليًا قبل النشر: `npm run dev` ثم افتح `http://127.0.0.1:8787`.
- **بيئة اختبار على الإنترنت منفصلة عن الإنتاج:** `npx wrangler d1 create amanah-staging`، ضع رقمها في `env.staging` داخل `wrangler.jsonc`، ثم `npm run deploy:staging`. لها رابط ومستخدمون وبيانات خاصة، ولا تضع فيها بيانات موظفين حقيقية.
- **لماذا كلمة مرور جديدة؟** Cloudflare لا يقبل أكثر من 100 ألف تكرار PBKDF2، والحسابات القديمة بـ 200 ألف. تُستخدم `set_password.py` أيضًا إذا نسي المدير كلمة المرور.
- **النسخ الاحتياطي:** D1 يحفظ تلقائيًا ويتيح الرجوع لأي لحظة خلال آخر 7 أيام في الخطة المجانية (30 يومًا في المدفوعة) (`npx wrangler d1 time-travel restore amanah --timestamp=...`). ولنسخة على جهازك: `npm run backup` (تُحفظ في `cloudflare/backups/`)، ثم `python ../restore_test.py` لتجربتها.
- **التحديث:** بعد تعديل ملفات الواجهة أو الخادم شغّل `npm run deploy` فقط، والبيانات لا تتأثر. **التراجع:** `npx wrangler rollback --env=`.
- **الخطة المجانية** تسمح بـ 100 ألف طلب يوميًا و5 جيجا لقاعدة D1، وهذا يكفي جدًا. إذا ظهر خطأ "exceeded CPU" عند الدخول فالحل خطة Workers Paid (5 دولار شهريًا).
- لربط دومين لاحقًا: Workers & Pages ← amanah-guard ← Settings ← Domains & Routes ← Add Custom Domain.
