#!/usr/bin/env python3
"""يصنع أيقونات التطبيق من شعارك (يحتاج مكتبة Pillow: pip install pillow).

  python pwa/make_icons.py logo.png            ← يكتب pwa/icons/
  python pwa/make_icons.py logo.png --bg "#FFFFFF"

ينتج:
  icon-192.png, icon-512.png   — الأيقونة العادية
  maskable-512.png             — بهامش أكبر؛ Android يقصّها دائرة أو مربعًا بزوايا
  apple-touch-icon.png (180)   — أيقونة iPhone
"""
import argparse
import sys
from pathlib import Path

from PIL import Image

SIZES = [('icon-192.png', 192, .06), ('icon-512.png', 512, .06), ('maskable-512.png', 512, .18), ('apple-touch-icon.png', 180, .08)]


def main():
    for s in (sys.stdout, sys.stderr):  # نافذة ويندوز قد لا تدعم العربية والرموز افتراضيًا
        try:
            s.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument('logo')
    ap.add_argument('--out', default=str(Path(__file__).parent / 'icons'))
    ap.add_argument('--bg', default='#FFFFFF', help='لون الخلفية خلف الشعار')
    a = ap.parse_args()
    src = Image.open(a.logo).convert('RGBA')
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, size, pad in SIZES:
        bg = Image.new('RGBA', (size, size), a.bg)
        w = int(size * (1 - 2 * pad))
        r = w / max(src.size)
        im = src.resize((max(1, int(src.width * r)), max(1, int(src.height * r))), Image.LANCZOS)
        bg.alpha_composite(im, ((size - im.width) // 2, (size - im.height) // 2))
        bg.convert('RGB').save(out / name, optimize=True)
        print('✓', out / name)


if __name__ == '__main__':
    main()
