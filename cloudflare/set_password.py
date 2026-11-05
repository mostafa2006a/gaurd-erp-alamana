#!/usr/bin/env python3
"""يعيّن كلمة مرور جديدة لمستخدم في قاعدة D1 على Cloudflare (مثلًا بعد النقل من server.py،
لأن Cloudflare لا يقبل أكثر من 100 ألف تكرار PBKDF2، أو إذا نسي المدير كلمة المرور).

  python set_password.py <اسم_المستخدم>            ← قاعدة Cloudflare الحقيقية
  python set_password.py <اسم_المستخدم> --local    ← قاعدة wrangler dev المحلية
"""
import getpass, hashlib, os, secrets, subprocess, sys
from pathlib import Path

ITER, MIN_PW = 100_000, 6


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if len(args) != 1:
        sys.exit(__doc__)
    username = args[0].strip().lower()
    pw = getpass.getpass(f'كلمة المرور الجديدة لـ {username}: ')
    if len(pw) < MIN_PW:
        sys.exit(f'كلمة المرور لا تقل عن {MIN_PW} أحرف')
    if getpass.getpass('أعد كتابتها: ') != pw:
        sys.exit('كلمتا المرور غير متطابقتين')
    salt = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), salt, ITER).hex()
    u = username.replace("'", "''")
    sql = (f"UPDATE users SET salt='{salt.hex()}', hash='{h}', iter={ITER}, active=1 WHERE username='{u}'; "
           f"DELETE FROM sessions WHERE uid IN (SELECT id FROM users WHERE username='{u}'); "
           f"SELECT username, role FROM users WHERE username='{u}';")
    where = '--local' if '--local' in sys.argv else '--remote'
    npx = 'npx.cmd' if os.name == 'nt' else 'npx'
    r = subprocess.run([npx, 'wrangler', 'd1', 'execute', 'amanah', where, '--command', sql], cwd=Path(__file__).resolve().parent)
    sys.exit(r.returncode)


if __name__ == '__main__':
    main()
