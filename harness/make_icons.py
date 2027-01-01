#!/usr/bin/env python3
"""Erzeugt die PWA-/App-Icons aus einem 1024er-Master (rein lokal, PIL).

Master-Design = web/public/favicon.svg (Radar-Glyph auf dunklem Grund).
Ausgabe:
  web/public/icons/icon-192.png
  web/public/icons/icon-512.png
  web/public/icons/icon-maskable-512.png   (Vollflächig, Glyph in 80-%-Safe-Zone)
  web/public/icons/apple-touch-icon-180.png
  web/public/favicon-32.png

Aufruf: python3 harness/make_icons.py
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT_ICONS = ROOT / "web" / "public" / "icons"
OUT_PUBLIC = ROOT / "web" / "public"

BG = (17, 21, 28, 255)
BG_DARK = (15, 17, 21, 255)
LINE = (42, 47, 58, 255)
ACCENT = (125, 211, 160, 255)
CROSS = (58, 107, 84, 160)
SWEEP_START = (125, 211, 160, 185)
SWEEP_END = (125, 211, 160, 10)


def draw_master(scale: float = 1.0, full_bleed: bool = False) -> Image.Image:
    """Zeichnet das Icon in 2048x2048 (2x-Master) und gibt es zurück."""
    s = 2048
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    k = s / 1024.0

    if full_bleed:
        d.rectangle([0, 0, s, s], fill=BG_DARK)
    else:
        d.rounded_rectangle([0, 0, s - 1, s - 1], radius=220 * k, fill=BG)
        d.rounded_rectangle(
            [10 * k, 10 * k, s - 10 * k, s - 10 * k],
            radius=212 * k,
            outline=LINE,
            width=int(12 * k),
        )

    cx = cy = 512 * k
    g = scale  # Glyph-Skalierung (maskable: 0.8)
    r_outer, r_mid, r_inner = 300 * k * g, 200 * k * g, 100 * k * g

    # Ringe
    for r, w, alpha in ((r_outer, 26, 242), (r_mid, 14, 140), (r_inner, 12, 90)):
        d.ellipse(
            [cx - r, cy - r, cx + r, cy + r],
            outline=(125, 211, 160, alpha),
            width=max(1, int(w * k * g)),
        )
    # Fadenkreuz
    for x1, y1, x2, y2 in (
        (cx, cy - r_outer, cx, cy + r_outer),
        (cx - r_outer, cy, cx + r_outer, cy),
    ):
        d.line([x1, y1, x2, y2], fill=CROSS, width=max(1, int(8 * k * g)))

    # Sweep-Fläche (von 0° bis -60°, y nach unten) mit Verlauf
    steps = 40
    pts = [(cx, cy)]
    for i in range(steps + 1):
        ang = math.radians(-60.0 * i / steps)
        pts.append((cx + r_outer * math.cos(ang), cy + r_outer * math.sin(ang)))
    wedge = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    wd = ImageDraw.Draw(wedge)
    wd.polygon(pts, fill=(125, 211, 160, 70))
    # Verlauf per Maske: von links-oben (stark) nach rechts-unten (schwach)
    mask = Image.new("L", (s, s), 0)
    md = ImageDraw.Draw(mask)
    for i in range(s):
        v = int(185 * (1 - i / s) + 10)
        md.line([(0, i), (s, i)], fill=v)
    wedge.putalpha(
        Image.composite(
            Image.new("L", (s, s), 255),
            mask,
            wedge.getchannel("A"),
        )
    )
    img.alpha_composite(wedge)

    # Sweep-Linie + Blip + Zentrum
    ang = math.radians(-60.0)
    ex, ey = cx + r_outer * math.cos(ang), cy + r_outer * math.sin(ang)
    d = ImageDraw.Draw(img, "RGBA")
    d.line([cx, cy, ex, ey], fill=ACCENT, width=max(2, int(18 * k * g)))
    bx, by = cx + 168 * k * g, cy - 112 * k * g
    br = 26 * k * g
    d.ellipse([bx - br, by - br, bx + br, by + br], fill=ACCENT)
    cr = 34 * k * g
    d.ellipse([cx - cr, cy - cr, cx + cr, cy + cr], fill=ACCENT)
    ir = 14 * k * g
    d.ellipse([cx - ir, cy - ir, cx + ir, cy + ir], fill=BG_DARK if full_bleed else BG)
    return img


def save(img: Image.Image, size: int, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    out = img.resize((size, size), Image.Resampling.LANCZOS)
    out.save(path, "PNG", optimize=True)
    print(f"  {path.relative_to(ROOT)} ({size}x{size})")


def main() -> None:
    print("DomainRadar-Icons aus 1024er-Master:")
    regular = draw_master(scale=1.0, full_bleed=False)
    maskable = draw_master(scale=0.8, full_bleed=True)
    apple = draw_master(scale=0.88, full_bleed=True)
    save(regular, 192, OUT_ICONS / "icon-192.png")
    save(regular, 512, OUT_ICONS / "icon-512.png")
    save(maskable, 512, OUT_ICONS / "icon-maskable-512.png")
    save(apple, 180, OUT_ICONS / "apple-touch-icon-180.png")
    save(regular, 32, OUT_PUBLIC / "favicon-32.png")
    # 1024er-Master für Nachvollziehbarkeit mit ablegen
    save(regular, 1024, OUT_ICONS / "icon-master-1024.png")


if __name__ == "__main__":
    main()
