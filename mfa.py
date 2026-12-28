"""التحقق بخطوتين (TOTP — RFC 6238) بدون مكتبات خارجية، ويعمل بدون إنترنت.
النسخة المطابقة لـ Cloudflare: cloudflare/src/mfa.js

يُحفظ في عمود users.mfa كنص JSON:
  {"s": المفتاح Base32, "on": مفعّل؟, "last": آخر فترة استُخدم رمزها, "codes": [بصمات رموز الاسترداد]}"""
import base64, hashlib, hmac, json, secrets, struct, time
from urllib.parse import quote

STEP, WINDOW = 30, 1                         # الرمز 30 ثانية، ويُقبل السابق والتالي لفرق الساعات
RECOVERY = 8                                 # عدد رموز الاسترداد
_ALPHABET = '23456789abcdefghjkmnpqrstuvwxyz'  # بدون حروف متشابهة


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode('ascii')


def code_at(secret, step):
    mac = hmac.new(base64.b32decode(secret), struct.pack('>Q', step), hashlib.sha1).digest()
    o = mac[-1] & 15
    return f"{(struct.unpack('>I', mac[o:o + 4])[0] & 0x7fffffff) % 1_000_000:06d}"


def match(secret, code, last=0, now=None):
    """رقم الفترة لو الرمز صحيح ولم يُستخدم من قبل، وإلا None."""
    if not (len(code) == 6 and code.isascii() and code.isdigit()):
        return None
    cur = int((time.time() if now is None else now) // STEP)
    found = None
    for step in range(cur - WINDOW, cur + WINDOW + 1):  # بدون توقف مبكر
        if hmac.compare_digest(code_at(secret, step), code) and step > last:
            found = step
    return found


def new_recovery():
    """(الرموز للعرض مرة واحدة، بصماتها للحفظ)"""
    raw = [''.join(secrets.choice(_ALPHABET) for _ in range(10)) for _ in range(RECOVERY)]
    return [f'{r[:5]}-{r[5:]}' for r in raw], [recovery_hash(r) for r in raw]


def recovery_hash(code):
    return hashlib.sha256(code.encode('utf-8')).hexdigest()


def clean_code(v):
    """يوحّد ما يكتبه المستخدم: أرقام عربية، ومسافات، وشرطة رمز الاسترداد."""
    out = []
    for ch in str(v if v is not None else '')[:40]:
        i = '٠١٢٣٤٥٦٧٨٩'.find(ch)
        if i >= 0:
            out.append(str(i))
        elif not ch.isspace() and ch != '-':
            out.append(ch.lower())
    return ''.join(out)


def uri(secret, username, issuer):
    return (f'otpauth://totp/{quote(issuer)}:{quote(username)}?secret={secret}'
            f'&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period={STEP}')


def load(text):
    try:
        m = json.loads(text or 'null')
    except (ValueError, TypeError):
        return None
    return m if isinstance(m, dict) and isinstance(m.get('s'), str) else None


def dump(m):
    return json.dumps(m, separators=(',', ':'))
