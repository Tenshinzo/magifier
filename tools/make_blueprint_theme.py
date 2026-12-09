"""Erzeugt src/theme_bp: das Sun-Valley-Theme (sv-ttk, MIT) in gedecktem Blaupausen-Dunkelblau.

Graue Flächen der Sprites werden blau eingefärbt, das grelle Akzentblau wird durch ein ruhiges Stahlblau ersetzt.
Aufruf: .venv\\Scripts\\python.exe tools\\make_blueprint_theme.py
"""
import os
import shutil

import numpy as np
from PIL import Image
import sv_ttk

SRC = os.path.dirname(sv_ttk.__file__)
DST = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "theme_bp")

# Palette (muss zu den Konstanten in app.py passen)
BG = "#0f1a29"
FG = "#dfe7f1"
SELBG = "#2a4568"
ACCENT = "#86aed6"
ACCENT_RGB = np.array([0x86, 0xAE, 0xD6], np.float32)

COLOR_MAP = {
    '"#1c1c1c"': f'"{BG}"', '"#fafafa"': f'"{FG}"', '"#2f60d8"': f'"{SELBG}"', '"#57c8ff"': f'"{ACCENT}"',
    '"#292929"': '"#1c3049"', '"#9e9e9e"': '"#3b5576"', '"#595959"': '"#4f6178"',
    '"#25536a"': '"#20364f"',
}


def tint(arr: np.ndarray) -> np.ndarray:
    rgb = arr[..., :3].astype(np.float32)
    lum = rgb @ np.array([0.299, 0.587, 0.114], np.float32)
    sat = rgb.max(-1) - rgb.min(-1)
    # Grautöne → Dunkelblau (je dunkler, desto blauer; helle Töne werden zu blassem Stahlblau)
    # Original-Hintergrund (28) wird exakt zu BG, hellere Töne laufen linear zu blassem Stahlblau
    bg = np.array([int(BG[i:i + 2], 16) for i in (1, 3, 5)], np.float32)
    pale = np.array([226, 234, 245], np.float32)
    t = np.clip((lum - 28) / (255 - 28), 0, 1)[..., None]
    dark = bg[None, None, :] * (lum / 28)[..., None]
    gray = np.where((lum <= 28)[..., None], dark, bg + t * (pale - bg))
    # Akzentfarbe (Sun-Valley-Hellblau) → gedämpftes Stahlblau, Helligkeitsverlauf bleibt erhalten
    acc_lum = 0.299 * 0x57 + 0.587 * 0xC8 + 0.114 * 0xFF
    accent = ACCENT_RGB[None, None, :] * (lum / acc_lum)[..., None]
    is_accent = (sat > 60) & (rgb[..., 2] > rgb[..., 0] + 40)
    out = np.where(is_accent[..., None], accent, np.where((sat < 40)[..., None], gray, rgb))
    res = arr.copy()
    res[..., :3] = np.clip(out, 0, 255).astype(np.uint8)
    return res


def main():
    if os.path.isdir(DST):
        shutil.rmtree(DST)
    os.makedirs(os.path.join(DST, "theme"))
    shutil.copy(os.path.join(SRC, "sv.tcl"), DST)
    for n in os.listdir(os.path.join(SRC, "theme")):
        p = os.path.join(SRC, "theme", n)
        if n == "spritesheet_dark.png":
            im = np.asarray(Image.open(p).convert("RGBA"))
            Image.fromarray(tint(im), "RGBA").save(os.path.join(DST, "theme", n))
        elif n == "dark.tcl":
            s = open(p, encoding="utf-8").read()
            for a, b in COLOR_MAP.items():
                s = s.replace(a, b)
            open(os.path.join(DST, "theme", n), "w", encoding="utf-8").write(s)
        else:
            shutil.copy(p, os.path.join(DST, "theme", n))
    with open(os.path.join(DST, "LICENSE-sv-ttk.txt"), "w", encoding="utf-8") as f:
        f.write("Based on sv-ttk (Sun Valley ttk theme) by rdbende, MIT License. Recolored for Magifier.\n")
    print("ok", DST)


if __name__ == "__main__":
    main()
