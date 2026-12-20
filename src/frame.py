"""Full-Art-Rahmen: baut Name, Manakosten, Typzeile, Regeltext usw. über einem Hintergrundbild nach."""
from __future__ import annotations

import json
import math
import os
import re
import sys
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 745, 1040

_BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
_FONT_DIR = os.path.join(_BASE, "fonts")
_WIN_FONTS = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")

with open(os.path.join(_FONT_DIR, "mana_map.json"), encoding="ascii") as _f:
    MANA = json.load(_f)

# Gebündelte freie Schriften (OFL); installierte Beleren/MPlantin haben Vorrang.
_BUNDLED = {
    "title": ("Spectral-Bold.ttf", None),
    "type": ("Spectral-SemiBold.ttf", None),
    "body": ("CrimsonPro-Variable.ttf", 430),
    "italic": ("CrimsonPro-Italic-Variable.ttf", 430),
    "bold": ("CrimsonPro-Variable.ttf", 700),
}
_SYS = {"sans": ["segoeui.ttf", "arial.ttf"], "sansbold": ["seguisb.ttf", "segoeuib.ttf", "arialbd.ttf"]}


def _installed_mtg_fonts() -> dict:
    """Sucht vom Nutzer installierte Originalschriften (Beleren, MPlantin)."""
    found = {}
    if sys.platform == "win32":
        dirs = [_WIN_FONTS, os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts")]
    elif sys.platform == "darwin":
        dirs = [os.path.expanduser("~/Library/Fonts"), "/Library/Fonts"]
    else:
        dirs = [os.path.expanduser("~/.local/share/fonts"), os.path.expanduser("~/.fonts"),
                "/usr/local/share/fonts", "/usr/share/fonts"]
    for top in dirs:
        for d, _sub, names in os.walk(top):
            for n in names:
                low = n.lower()
                if not low.endswith((".ttf", ".otf")):
                    continue
                path = os.path.join(d, n)
                if "beleren" in low and "bold" in low and "small" not in low:
                    found.setdefault("title", path)
                    found.setdefault("type", path)
                elif "plantin" in low:
                    if "it" in low.replace("plantin", ""):
                        found.setdefault("italic", path)
                    elif "bold" in low:
                        found.setdefault("bold", path)
                    else:
                        found.setdefault("body", path)
    return found


_MTG = _installed_mtg_fonts()


@lru_cache(maxsize=512)
def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    size = max(6, int(size))
    if kind == "mana":
        return ImageFont.truetype(os.path.join(_FONT_DIR, "mana.ttf"), size)
    if kind in _MTG:
        try:
            return ImageFont.truetype(_MTG[kind], size)
        except OSError:
            pass
    if kind in _BUNDLED:
        fn, wght = _BUNDLED[kind]
        try:
            f = ImageFont.truetype(os.path.join(_FONT_DIR, fn), size)
            if wght:
                try:
                    f.set_variation_by_axes([wght])
                except Exception:  # noqa: BLE001
                    pass
            return f
        except OSError:
            pass
    for name in _SYS.get(kind, []) + ["georgia.ttf", "arial.ttf", "DejaVuSans.ttf"]:
        p = os.path.join(_WIN_FONTS, name)
        try:  # außerhalb von Windows sucht Pillow den Dateinamen in den System-Schriftordnern
            return ImageFont.truetype(p if os.path.exists(p) else name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


# --------------------------------------------------------------------------- Farben
FRAME_COLORS = {
    "W": (232, 222, 190), "U": (40, 120, 200), "B": (90, 80, 76), "R": (210, 60, 45), "G": (40, 140, 80),
    "multi": (214, 176, 70), "artifact": (160, 172, 184), "land": (150, 120, 85), "colorless": (175, 175, 175),
}
SYMBOL_BG = {"W": (248, 246, 216), "U": (193, 215, 233), "B": (186, 177, 171), "R": (228, 153, 119),
             "G": (163, 192, 149), "C": (204, 194, 192), "generic": (204, 194, 192)}
RARITY = {"common": (230, 230, 230), "uncommon": (176, 198, 214), "rare": (222, 186, 90),
          "mythic": (238, 112, 50), "special": (190, 140, 220), "bonus": (190, 140, 220)}


def frame_color(info: dict) -> tuple:
    cols = info.get("colors") or []
    t = info.get("type_line", "")
    if len(cols) > 1:
        return FRAME_COLORS["multi"]
    if len(cols) == 1 and cols[0] in FRAME_COLORS:
        return FRAME_COLORS[cols[0]]
    if "Land" in t:
        return FRAME_COLORS["land"]
    if "Artifact" in t:
        return FRAME_COLORS["artifact"]
    return FRAME_COLORS["colorless"]


# --------------------------------------------------------------------------- Mana-Symbole
SS = 4  # Überabtastung für glatte Kanten


def _symbol_tile(sym: str, d: float, shadow: bool) -> Image.Image:
    """Ein Manasymbol als RGBA-Kachel (Kantenlänge ca. 1.25·d), glatt gerendert."""
    D = d * SS
    pad = D * 0.14
    size = int(round(D + 2 * pad))
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = cy = size / 2
    r = D / 2
    box = (cx - r, cy - r, cx + r, cy + r)
    if shadow:  # Original: schwarzer Schatten nach links unten
        sh = Image.new("L", (size, size), 0)
        ImageDraw.Draw(sh).ellipse((box[0] - D * 0.045, box[1] + D * 0.065, box[2] - D * 0.045, box[3] + D * 0.065),
                                   fill=235)
        img.paste((0, 0, 0, 255), (0, 0), sh)
    s = sym.upper()
    parts = s.split("/")

    def glyph(key, gx, gy, gsize):
        ch = MANA.get(key.lower())
        f = font("mana", gsize) if ch else font("title", gsize * 0.9)
        draw.text((gx, gy), ch or key, font=f, fill=(13, 13, 13, 255), anchor="mm")

    def disc(fill, start=None, end=None):
        if start is None:
            draw.ellipse(box, fill=fill + (255,))
        else:
            draw.pieslice(box, start, end, fill=fill + (255,))

    if len(parts) >= 2 and parts[-1] == "P":
        disc(SYMBOL_BG.get(parts[0], SYMBOL_BG["generic"]))
        glyph("p", cx, cy, D * 0.62)
    elif len(parts) == 2:
        a_, b_ = parts
        disc(SYMBOL_BG.get(a_, SYMBOL_BG["generic"]), 135, 315)
        disc(SYMBOL_BG.get(b_, SYMBOL_BG["generic"]), -45, 135)
        glyph(a_, cx - D * 0.2, cy - D * 0.2, D * 0.42)
        glyph(b_, cx + D * 0.2, cy + D * 0.2, D * 0.42)
    elif s in ("T", "Q"):
        disc(SYMBOL_BG["generic"])
        glyph("tap" if s == "T" else "untap", cx, cy + D * 0.02, D * 0.66)
    else:
        disc(SYMBOL_BG.get(s, SYMBOL_BG["generic"]))
        key = {"∞": "infinity", "CHAOS": "chaos"}.get(s, s.lower())
        glyph(key, cx, cy + D * 0.02, D * 0.64)
    # leichte Wölbung: oben heller, unten etwas dunkler
    shade = Image.new("L", (size, size), 0)
    sd = ImageDraw.Draw(shade)
    sd.ellipse((box[0] + D * 0.08, box[1] + D * 0.04, box[2] - D * 0.08, cy), fill=38)
    hl = Image.new("RGBA", (size, size), (255, 255, 255, 0))
    hl.putalpha(shade.filter(ImageFilter.GaussianBlur(D * 0.06)))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse(box, fill=255)
    hl.putalpha(Image.composite(hl.getchannel("A"), Image.new("L", (size, size), 0), mask))
    img = Image.alpha_composite(img, hl)
    out = size // SS
    return img.resize((out, out), Image.LANCZOS)


_tile_cache: dict = {}


def draw_symbol(img: Image.Image, sym: str, cx: float, cy: float, d: float, shadow: bool = False):
    """Zeichnet {sym} als runden Mana-Kreis mit Glyphe, Mittelpunkt (cx, cy), Durchmesser d."""
    key = (sym, round(d * 2) / 2, shadow)
    tile = _tile_cache.get(key)
    if tile is None:
        tile = _symbol_tile(sym, d, shadow)
        if len(_tile_cache) > 400:
            _tile_cache.clear()
        _tile_cache[key] = tile
    x, y = int(round(cx - tile.width / 2)), int(round(cy - tile.height / 2))
    if img.mode == "RGBA":
        img.alpha_composite(tile, (max(0, x), max(0, y)), (max(0, -x), max(0, -y)))
    else:
        img.paste(tile, (x, y), tile)


def symbols_in(cost: str) -> list[str]:
    return re.findall(r"\{([^}]+)\}", cost or "")


# --------------------------------------------------------------------------- Textsatz
class Tok:
    __slots__ = ("kind", "text", "font", "w")

    def __init__(self, kind, text, fnt, w):
        self.kind, self.text, self.font, self.w = kind, text, fnt, w


def _tokens(paragraph: str, size: int, italic_all=False) -> list[Tok]:
    out = []
    italic = italic_all
    # Loyalitäts-Fähigkeiten: "+1: ..." fett hervorheben
    m = re.match(r"^([+−\-]?[0-9X]+):\s*", paragraph)
    if m and not italic_all:
        fb = font("bold", size)
        out.append(Tok("word", m.group(1) + ":", fb, fb.getlength(m.group(1) + ":")))
        out.append(Tok("space", " ", fb, fb.getlength(" ")))
        paragraph = paragraph[m.end():]
    for part in re.split(r"(\{[^}]+\}|\s+)", paragraph):
        if not part:
            continue
        if part.startswith("{") and part.endswith("}"):
            d = size * 0.86
            out.append(Tok("sym", part[1:-1], None, d + size * 0.08))
            continue
        if part.isspace():
            f = font("italic" if italic else "body", size)
            out.append(Tok("space", " ", f, f.getlength(" ")))
            continue
        # Erinnerungstext in Klammern kursiv
        if "(" in part and not italic_all:
            italic = True
        f = font("italic" if italic else "body", size)
        out.append(Tok("word", part, f, f.getlength(part)))
        if ")" in part and not italic_all:
            italic = False
    return out


def _wrap(tokens: list[Tok], width: float) -> list[list[Tok]]:
    lines, line, lw = [], [], 0.0
    for t in tokens:
        if t.kind == "space":
            if line:
                line.append(t)
                lw += t.w
            continue
        if lw + t.w > width and line:
            while line and line[-1].kind == "space":
                lw -= line.pop().w
            lines.append(line)
            line, lw = [], 0.0
        line.append(t)
        lw += t.w
    while line and line[-1].kind == "space":
        line.pop()
    if line:
        lines.append(line)
    return lines


def layout_text(oracle: str, flavor: str, width: float, size: int):
    """Liefert (Blöcke, Gesamthöhe). Block = ('lines', [lines], lineheight) oder ('rule', höhe)."""
    lh = size * 1.18
    gap = size * 0.42
    blocks, total = [], 0.0
    paras = [p for p in (oracle or "").split("\n") if p.strip()]
    for i, p in enumerate(paras):
        lines = _wrap(_tokens(p, size), width)
        blocks.append(("lines", lines, lh))
        total += len(lines) * lh + (gap if i < len(paras) - 1 else 0)
    if flavor:
        if paras:
            blocks.append(("rule", size * 0.9))
            total += size * 0.9
        fparas = [p for p in flavor.split("\n") if p.strip()]
        for i, p in enumerate(fparas):
            lines = _wrap(_tokens(p, size, italic_all=True), width)
            blocks.append(("lines", lines, lh))
            total += len(lines) * lh + (gap * 0.5 if i < len(fparas) - 1 else 0)
    return blocks, total


def draw_text_blocks(img, blocks, x, y, size, color, rule_color):
    draw = ImageDraw.Draw(img)
    gap = size * 0.42
    for bi, b in enumerate(blocks):
        if b[0] == "rule":
            mid = y + b[1] / 2
            draw.line((x + 30, mid, x + 30 + 400, mid), fill=rule_color, width=2)
            y += b[1]
            continue
        _, lines, lh = b
        for line in lines:
            base = y + size * 0.92
            cx = x
            for t in line:
                if t.kind == "sym":
                    d = size * 0.86
                    draw_symbol(img, t.text, cx + d / 2, base - size * 0.32, d)
                else:
                    draw.text((cx, base), t.text, font=t.font, fill=color, anchor="ls")
                cx += t.w
            y += lh
        nxt = blocks[bi + 1] if bi + 1 < len(blocks) else None
        if nxt and nxt[0] == "lines":
            y += gap
    return y


def fit_text(text: str, fnt_kind: str, size: int, max_w: float, min_size: int = 14):
    while size > min_size and font(fnt_kind, size).getlength(text) > max_w:
        size -= 1
    return font(fnt_kind, size)


# --------------------------------------------------------------------------- Rahmen
def _mix(a, b, t):
    """Farbe a → b, t = 0..1."""
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def _lum(c):
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]


def _gradient(size, top, bottom, alpha=255, grain=7.0, seed=7):
    """Verlauf mit Körnung, feinen waagerechten Schlieren und leichter Fleckigkeit (wie gedruckte Rahmen)."""
    w, h = max(1, int(size[0])), max(1, int(size[1]))
    rng = np.random.default_rng(seed + w * 31 + h)
    t = np.linspace(0, 1, h)[:, None, None]
    arr = np.asarray(top, np.float32)[None, None] * (1 - t) + np.asarray(bottom, np.float32)[None, None] * t
    arr = np.broadcast_to(arr, (h, w, 3)).copy()
    if grain:
        fine = rng.normal(0, 1, (h, w)).astype(np.float32)
        streak = rng.normal(0, 1, (h, max(2, w // 40))).astype(np.float32)
        streak = np.asarray(Image.fromarray(streak).resize((w, h), Image.BICUBIC))
        mott = rng.normal(0, 1, (max(2, h // 10), max(2, w // 10))).astype(np.float32)
        mott = np.asarray(Image.fromarray(mott).resize((w, h), Image.BICUBIC))
        arr += (fine * 0.6 + streak * 0.25 + mott * 0.3)[..., None] * grain
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB").convert("RGBA")
    img.putalpha(alpha)
    return img


# --------------------------------------------------------------------------- verzierte Rahmen
SSO = 3  # Überabtastung der Rahmenformen


def _bump(x, c, w):
    v = 1 - ((x - c) / w) ** 2
    return v * v if v > 0 else 0.0


def _crown(u):
    """Oberkante der Legendären-Titelleiste: Bogen in der Mitte, kleine Schultern seitlich."""
    a = abs(u)
    return _bump(a, 0, 0.36) + 0.38 * _bump(a, 0.55, 0.13)


def _ornate_pts(box, r, p, k=0.0, wave=0.0, drop=0.0, n=10):
    """Umriss einer verzierten Fläche: eingezogene (konkave) Ecken, Spitzen links/rechts (p),
    optional Krone oben (wave) und Spitze unten (drop). k > 0 = nach innen versetzt."""
    x0, y0, x1, y1 = box
    ym = (y0 + y1) / 2
    rr = max(1.0, r + k)
    q = max(-1.0, min(1.0, k / rr))
    ta, tb = math.asin(q), math.acos(q)

    def arc(cx, cy, sx, sy, t0, t1):
        return [(cx + sx * rr * math.cos(t0 + (t1 - t0) * i / n), cy + sy * rr * math.sin(t0 + (t1 - t0) * i / n))
                for i in range(n + 1)]

    pts = arc(x0, y0, 1, 1, tb, ta)
    if wave:
        a, b = x0 + rr * math.cos(ta), x1 - rr * math.cos(ta)
        mid, half = (x0 + x1) / 2, (x1 - x0) / 2
        for i in range(1, 60):
            x = a + (b - a) * i / 60
            pts.append((x, y0 + k - wave * _crown((x - mid) / half)))
    pts += arc(x1, y0, -1, 1, ta, tb)
    if p:
        pts.append((x1 + p - k * 1.45, ym))
    pts += arc(x1, y1, -1, -1, tb, ta)
    if drop:
        pts.append(((x0 + x1) / 2, y1 + drop - k * 1.6))
    pts += arc(x0, y1, 1, -1, ta, tb)
    if p:
        pts.append((x0 - p + k * 1.45, ym))
    return pts


def _paste_at(img: Image.Image, layer: Image.Image, x: int, y: int):
    """alpha_composite, das auch mit negativen Koordinaten klarkommt."""
    img.alpha_composite(layer, (max(0, x), max(0, y)), (max(0, -x), max(0, -y)))


def _gem(draw, cx, cy, s, col):
    """Kleiner geschliffener Stein (Raute) mit Glanz."""
    draw.polygon([(cx, cy - s - 2), (cx + s + 2, cy), (cx, cy + s + 2), (cx - s - 2, cy)], fill=(8, 8, 8, 255))
    draw.polygon([(cx, cy - s), (cx + s, cy), (cx, cy + s), (cx - s, cy)], fill=_mix(col, (0, 0, 0), 0.25) + (255,))
    draw.polygon([(cx, cy - s), (cx + s, cy), (cx, cy), (cx - s, cy)], fill=_mix(col, (255, 255, 255), 0.35) + (255,))
    draw.polygon([(cx - s * 0.45, cy - s * 0.2), (cx, cy - s * 0.65), (cx + s * 0.1, cy - s * 0.3)],
                 fill=(255, 255, 255, 200))


def ornate_plate(img: Image.Image, box, top, bottom, alpha=255, rim=((230, 210, 160), (120, 90, 40)), r=12,
                 p=10, wave=0.0, drop=0.0, rim_w=5.0, shadow=True, grain=7.0, gloss=True, fill=None,
                 inner=None, gems=None):
    """Verzierte Fläche: dunkle Außenkante, Metallrand mit Fase, dunkle Linie, Füllung (Verlauf oder Textur),
    helle Innenlinie, Glanz und Schmucksteine an den Spitzen."""
    from PIL import ImageChops
    x0, y0, x1, y1 = box
    pad = int(p + 16)
    L, T = int(math.floor(x0 - pad)), int(math.floor(y0 - pad - wave))
    R, Bm = int(math.ceil(x1 + pad)) + 1, int(math.ceil(y1 + pad + drop)) + 1
    cw, ch = R - L, Bm - T

    def mask(k):
        m = Image.new("L", (cw * SSO, ch * SSO), 0)
        ImageDraw.Draw(m).polygon([((px - L) * SSO, (py - T) * SSO)
                                   for px, py in _ornate_pts(box, r, p, k, wave, drop)], fill=255)
        return m.resize((cw, ch), Image.LANCZOS)

    m_out, m_rim, m_line, m_in, m_hl = mask(-2.5), mask(0), mask(rim_w), mask(rim_w + 1.6), mask(rim_w + 3.4)
    if shadow:
        sh = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        sh.putalpha(m_out.point(lambda v: v * 150 // 255))
        _paste_at(img, sh.filter(ImageFilter.GaussianBlur(5)), L + 1, T + 5)
    layer = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    layer.paste((10, 10, 10, 255), (0, 0), m_out)
    layer.paste(_gradient((cw, ch), rim[0], rim[1], 255, grain=4.0, seed=3), (0, 0), m_rim)
    # Fase: heller Saum oben, dunkler unten am Metallrand
    ring = ImageChops.subtract(m_rim, m_line)
    up = ImageChops.multiply(ring, ImageChops.subtract(m_rim, ImageChops.offset(m_rim, 0, 2)))
    layer.paste((255, 255, 255, 255), (0, 0), up.point(lambda v: v * 110 // 255))
    dn = ImageChops.multiply(ring, ImageChops.subtract(m_rim, ImageChops.offset(m_rim, 0, -2)))
    layer.paste((0, 0, 0, 255), (0, 0), dn.point(lambda v: v * 90 // 255))
    layer.paste((10, 10, 10, 255), (0, 0), m_line)
    layer.putalpha(ImageChops.subtract(layer.getchannel("A"), m_in))
    if fill is not None:
        fimg = _tile(fill, cw, ch).convert("RGBA")
    else:
        fimg = _gradient((cw, ch), top, bottom, 255, grain=grain)
    fimg.putalpha(m_in.point(lambda v: v * alpha // 255))
    layer = Image.alpha_composite(layer, fimg)
    if inner:
        ln = Image.new("RGBA", (cw, ch), tuple(inner[:3]) + (0,))
        ln.putalpha(ImageChops.subtract(m_in, m_hl).point(lambda v: v * 190 // 255))
        layer = Image.alpha_composite(layer, ln)
    if gloss:
        gl = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(gl).rectangle((0, 0, cw, int(y0 + (y1 - y0) * 0.45) - T), fill=20)
        layer.paste((255, 255, 255, 255), (0, 0), ImageChops.multiply(gl, m_hl))
    if gems and p:
        d = ImageDraw.Draw(layer)
        ym = (y0 + y1) / 2 - T
        s = max(3.0, p * 0.32)
        for gx in (x0 - p * 0.42 - L, x1 + p * 0.42 - L):
            _gem(d, gx, ym, s, gems)
    _paste_at(img, layer, L, T)


def flourish(img: Image.Image, x, y, direction, length, col):
    """Zierranke: sich verjüngender Schwung mit eingerolltem Ende (direction ±1)."""
    s = SSO
    w, h = int(length + 30), 40
    m_d = Image.new("L", (w * s, h * s), 0)
    m_c = Image.new("L", (w * s, h * s), 0)
    pts = []
    for i in range(41):
        t = i / 40
        pts.append((6 + t * length, h / 2 - math.sin(t * math.pi) * 6, 4.2 * (1 - t) + 1.2))
    # Einrollung am Ende
    ex, ey = pts[-1][0], pts[-1][1]
    r0 = 6.0
    ccx, ccy = ex, ey + r0
    for i in range(1, 31):
        t = i / 30
        a = -math.pi / 2 + t * math.pi * 1.7
        rad = r0 * (1 - 0.6 * t)
        pts.append((ccx + math.cos(a) * rad, ccy + math.sin(a) * rad, 1.0 + 0.6 * t))
    for m, extra in ((m_d, 1.4), (m_c, 0.0)):
        d = ImageDraw.Draw(m)
        for (ax, ay, aw), (bx, by, bw) in zip(pts, pts[1:]):
            d.line((ax * s, ay * s, bx * s, by * s), fill=255, width=max(1, int((aw + extra) * s)))
            rr = (aw + extra) * s / 2
            d.ellipse((bx * s - rr, by * s - rr, bx * s + rr, by * s + rr), fill=255)
    m_d, m_c = m_d.resize((w, h), Image.LANCZOS), m_c.resize((w, h), Image.LANCZOS)
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    layer.paste((10, 10, 10, 255), (0, 0), m_d)
    layer.paste(tuple(col[:3]) + (255,), (0, 0), m_c)
    if direction < 0:
        layer = layer.transpose(Image.FLIP_LEFT_RIGHT)
        _paste_at(img, layer, int(round(x - w + 6)), int(round(y - h / 2)))
    else:
        _paste_at(img, layer, int(round(x - 6)), int(round(y - h / 2)))


def name_crest(img: Image.Image, cx: float, y: float, text: str, top, bottom, txt_col, rim, inner=None, fill=None):
    """Originalname als kleines Wappen: mittig, geschwungener Rahmen mit Spitze unten und Zierranken."""
    f = font("type", 21)
    tw = f.getlength(text)
    h, p = 32, 13
    w = tw + 40
    box = (cx - w / 2, y, cx + w / 2, y + h)
    lc = _mix(rim[0], rim[1], 0.3)
    flourish(img, box[0] - p + 2, y + h / 2, -1, 44, lc)
    flourish(img, box[2] + p - 2, y + h / 2, 1, 44, lc)
    ornate_plate(img, box, top, bottom, 255, rim=rim, r=7, p=p, drop=12, rim_w=3.5, fill=fill, inner=inner,
                 gloss=fill is None, grain=8.0)
    ImageDraw.Draw(img).text((cx, y + h / 2 + 1), text, font=f, fill=txt_col, anchor="mm")


def _shadow_text(draw, xy, text, fnt, fill, anchor, dark_text):
    if not dark_text:
        draw.text((xy[0] + 1, xy[1] + 2), text, font=fnt, fill=(0, 0, 0, 160), anchor=anchor)
    draw.text(xy, text, font=fnt, fill=fill, anchor=anchor)


def build_overlay(info: dict, style: str = "dark", alpha: int = 170, border: bool = True) -> Image.Image:
    """RGBA-Ebene (745×1040) mit Rand, Leisten, Textfeld und Text, die über das Artwork gelegt wird."""
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dark = style != "light"
    fc = frame_color(info)
    B = 26 if border else 0
    M = B + 16

    # Leisten (Titel, Typ, Stärke) in Rahmenfarbe – wie beim Original, metallischer Verlauf
    if dark:
        bar_top, bar_bot = _mix(fc, (0, 0, 0), 0.45), _mix(fc, (0, 0, 0), 0.72)
        bar_txt = (248, 246, 240, 255)
        box_top, box_bot = (22, 22, 26), (8, 8, 10)
        box_txt = (240, 240, 236, 255)
    else:
        bar_top, bar_bot = _mix(fc, (255, 255, 255), 0.72), _mix(fc, (255, 255, 255), 0.42)
        bar_txt = (18, 16, 14, 255) if _lum(bar_bot) > 120 else (250, 250, 250, 255)
        box_top, box_bot = (250, 247, 238), (232, 226, 212)
        box_txt = (20, 18, 16, 255)
    inner = _mix(fc, (255, 255, 255), 0.35)
    rim = (_mix(fc, (255, 255, 255), 0.6), _mix(fc, (0, 0, 0), 0.3))  # Metallrand in Rahmenfarbe
    gem = RARITY.get(info.get("rarity", "common"), RARITY["common"])
    bar_alpha = min(255, alpha + 60)
    dark_bar_text = bar_txt[0] < 128
    legendary = "Legendary" in info.get("type_line", "")

    display = info.get("display_name") or info.get("name", "")
    original = info.get("name", "") if info.get("display_name") else ""

    # ---- Titelleiste (geschwungen, bei legendären Karten mit Krone)
    tbox = (M + 6, M + (8 if legendary else 2), W - M - 6, M + 64)
    ornate_plate(out, tbox, bar_top, bar_bot, bar_alpha, rim=rim, r=14, p=13, wave=12 if legendary else 0,
                 inner=inner, gems=gem)
    cost = symbols_in(info.get("mana_cost", ""))
    sym_d = 36
    cost_w = len(cost) * (sym_d + 3)

    # ---- Textfeld (Höhe richtet sich nach dem Text)
    oracle = info.get("oracle_text", "") or ""
    flavor = info.get("flavor_text", "") or ""
    tb_bottom = H - B - (34 if border else 50)
    tb_w = W - 2 * M
    pad = 24
    max_h, min_h = 360, 120
    size = 30
    blocks, th = layout_text(oracle, flavor, tb_w - 2 * pad, size)
    while th + 2 * pad > max_h and size > 15:
        size -= 1
        blocks, th = layout_text(oracle, flavor, tb_w - 2 * pad, size)
    has_text = bool(oracle.strip() or flavor.strip())
    has_pt = info.get("power") is not None and info.get("toughness") is not None
    corner = info.get("loyalty") or info.get("defense")
    hint = info.get("mdfc_hint") or info.get("back_pt")  # Platz für den Hinweis auf die andere Seite
    tb_h = max(min_h, th + 2 * pad + (20 if (has_pt or corner or hint) else 0)) if has_text else 0
    tb_top = tb_bottom - tb_h
    if has_text:
        ornate_plate(out, (M + 8, tb_top, W - M - 8, tb_bottom), box_top, box_bot, alpha, rim=rim, r=12, p=0,
                     rim_w=4, inner=_mix(fc, (255, 255, 255), 0.2), gloss=False)
        # Zierlasche mit Stein unten mittig
        cx = W / 2
        ornate_plate(out, (cx - 34, tb_bottom - 7, cx + 34, tb_bottom + 7), rim[0], rim[1], 255, rim=rim, r=4,
                     p=10, drop=13, rim_w=3, gloss=False, shadow=False, grain=4.0)
        _gem(ImageDraw.Draw(out), cx, tb_bottom + 3, 7, gem)

    # ---- Typzeile
    ty_h = 52
    ty_bottom = (tb_top + 6) if has_text else tb_bottom
    ybox = (M + 6, ty_bottom - ty_h, W - M - 6, ty_bottom)
    ornate_plate(out, ybox, bar_top, bar_bot, bar_alpha, rim=rim, r=13, p=12, inner=inner, gems=gem)

    # ---- Stärke/Widerstand bzw. Loyalität
    pt_text = f"{info.get('power')}/{info.get('toughness')}" if has_pt else (str(corner) if corner else "")
    pbox = None
    if pt_text:
        pw = max(112, font("title", 36).getlength(pt_text) + 46)
        pbox = (W - M - 10 - pw, tb_bottom - 30, W - M - 10, tb_bottom + 24)
        ornate_plate(out, pbox, bar_top, bar_bot, 255, rim=rim, r=12, p=10, inner=inner)

    draw = ImageDraw.Draw(out)

    # Name + Manakosten
    cy = (tbox[1] + tbox[3]) / 2
    icon_w = 0
    if info.get("dfc_icon"):  # Symbol links im Titel: Art der doppelseitigen Karte und Vorder-/Rückseite
        draw_dfc_icon(out, info["dfc_icon"], tbox[0] + 40, cy, 40, bar_bot, bar_txt)
        draw = ImageDraw.Draw(out)
        icon_w = 42
    nf = fit_text(display, "title", 36, tbox[2] - tbox[0] - 56 - cost_w - icon_w, min_size=10)
    _shadow_text(draw, (tbox[0] + 26 + icon_w, cy + 1), display, nf, bar_txt, "lm", dark_bar_text)
    x = tbox[2] - 18 - sym_d / 2
    for s in reversed(cost):
        draw_symbol(out, s, x, cy, sym_d, shadow=True)
        x -= sym_d + 3
    if original:  # Originalname als Wappen mittig unter dem Titel
        name_crest(out, (tbox[0] + tbox[2]) / 2, tbox[3] - 5, original, bar_top, bar_bot, bar_txt, rim, inner)
        draw = ImageDraw.Draw(out)

    # Typzeile + Seltenheit/Set
    cy = (ybox[1] + ybox[3]) / 2
    setc = (info.get("set") or "").upper()
    sf = font("sansbold", 19)
    set_w = sf.getlength(setc) + 22 if setc else 0
    tf = fit_text(info.get("type_line", ""), "type", 29, ybox[2] - ybox[0] - 56 - set_w)
    _shadow_text(draw, (ybox[0] + 26, cy + 1), info.get("type_line", ""), tf, bar_txt, "lm", dark_bar_text)
    if setc:
        rc = RARITY.get(info.get("rarity", "common"), RARITY["common"])
        draw.text((ybox[2] - 22, cy), setc, font=sf, fill=rc + (255,), anchor="rm",
                  stroke_width=2, stroke_fill=(0, 0, 0, 255))

    # Regeltext
    if has_text:
        rule = (box_txt[0], box_txt[1], box_txt[2], 110)
        draw_text_blocks(out, blocks, M + 8 + pad, tb_top + pad + 6, size, box_txt, rule)

    # Stärke/Widerstand
    if pbox:
        _shadow_text(draw, ((pbox[0] + pbox[2]) / 2, (pbox[1] + pbox[3]) / 2 + 1), pt_text,
                     font("title", 36), bar_txt, "mm", dark_bar_text)

    # Doppelseitige Karten: Hinweis auf die andere Seite (wie auf dem Original unten)
    if info.get("back_pt"):
        grey = (150, 150, 150, 255) if dark else (110, 110, 110, 255)
        bx = (pbox[0] + pbox[2]) / 2 if pbox else W - M - 8 - 70
        by = (pbox[1] - 4) if pbox else (tb_bottom - 14)
        draw.text((bx, by), info["back_pt"], font=font("title", 26), fill=grey, anchor="mb")
    if info.get("mdfc_hint"):
        hint_y = tb_bottom if has_text else ty_bottom
        draw_mdfc_hint(out, info["mdfc_hint"], M + 2, hint_y, bar_top, bar_bot, bar_txt, rim)
        draw = ImageDraw.Draw(out)

    # Schwarzer Rand mit abgerundeter Innenkante
    if border:
        bl = Image.new("RGBA", (W, H), (12, 12, 12, 255))
        hole = Image.new("L", (W, H), 255)
        ImageDraw.Draw(hole).rounded_rectangle((B, B, W - B, H - B), radius=20, fill=0)
        bl.putalpha(hole)
        out = Image.alpha_composite(out, bl)
        draw = ImageDraw.Draw(out)

    # Info-Zeile (Sammlernummer, Set, Sprache, Illustrator)
    left = " · ".join(x for x in (info.get("collector_number", ""), setc, (info.get("lang") or "en").upper()) if x)
    # Originalillustrator nicht nennen (das Bild ist ersetzt), Markenhinweis behalten
    if info.get("credit"):
        left += f"   Illus. {info['credit']}"
    left += "   ™ & © Wizards of the Coast"
    lf = fit_text(left, "sans", 15 if border else 16, W - 2 * B - 18 - 190, 9)
    if border:
        draw.text((B + 18, H - B / 2), left, font=lf, fill=(205, 205, 205, 255), anchor="lm")
    else:
        draw.text((M + 6, H - 26), left, font=lf, fill=(240, 240, 240, 255), anchor="lm",
                  stroke_width=2, stroke_fill=(0, 0, 0, 255))
    return out


PROXY_TEXT = "PROXY – NOT FOR SALE"


def draw_proxy_mark(img: Image.Image, on_art: bool = False):
    """Dezenter Hinweis unten rechts im Rand (bzw. mit Kontur über dem Bild)."""
    w, h = img.size
    k = w / W
    draw = ImageDraw.Draw(img)
    f = font("sansbold", max(6, round(13 * k)))
    x, y = w - round(70 * k), h - round(13 * k)
    if on_art:
        draw.text((x, h - round(24 * k)), PROXY_TEXT, font=f, fill=(235, 235, 235), anchor="rm",
                  stroke_width=max(1, round(2 * k)), stroke_fill=(0, 0, 0))
        return
    bg = img.getpixel((x - round(20 * k), y))[:3]
    col = (75, 75, 75) if _lum(bg) > 140 else (185, 185, 185)
    draw.text((x, y), PROXY_TEXT, font=f, fill=col, anchor="rm")


def draw_credit_mark(img: Image.Image, artist: str, on_art: bool = False):
    """Künstlername unten links im Rand: Gegenstück zum Proxy-Hinweis, wenn die Karte keine Künstlerzeile hat."""
    w, h = img.size
    k = w / W
    draw = ImageDraw.Draw(img)
    f = fit_text(f"Illus. {artist}", "sansbold", max(6, round(13 * k)), 380 * k, 5)
    x, y = round(50 * k), h - round((24 if on_art else 13) * k)
    if on_art:
        draw.text((x, y), f"Illus. {artist}", font=f, fill=(235, 235, 235), anchor="lm",
                  stroke_width=max(1, round(2 * k)), stroke_fill=(0, 0, 0))
        return
    col = (75, 75, 75) if _lum(img.getpixel((x, y))[:3]) > 140 else (185, 185, 185)
    draw.text((x, y), f"Illus. {artist}", font=f, fill=col, anchor="lm")


def _heal(a: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Füllt maskierte Pixel aus der Umgebung auf und gibt ihnen die Körnung der restlichen Fläche."""
    out = a.copy()
    known = ~mask
    out[mask] = 0
    k = known.astype(np.float32)
    while not known.all():
        p = np.pad(out * k[..., None], ((1, 1), (1, 1), (0, 0)))
        q = np.pad(k, 1)
        tot = sum(p[1 + dy:p.shape[0] - 1 + dy, 1 + dx:p.shape[1] - 1 + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1))
        cnt = sum(q[1 + dy:q.shape[0] - 1 + dy, 1 + dx:q.shape[1] - 1 + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1))
        new = (~known) & (cnt > 0)
        if not new.any():
            break
        out[new] = tot[new] / cnt[new][:, None]
        known |= new
        k = known.astype(np.float32)
    lum = a.mean(-1)
    d = np.abs(np.diff(lum, axis=1))[~mask[:, 1:] & ~mask[:, :-1]]
    grain = min(8.0, float(np.median(d)) if d.size else 0.0)
    out[mask] += np.random.default_rng(3).normal(0, grain, int(mask.sum()))[:, None]
    return np.clip(out, 0, 255)


def _grow(m: np.ndarray, n: int) -> np.ndarray:
    im = Image.fromarray(m.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(2 * n + 1))
    return np.asarray(im) > 0


def _latin(text: str) -> bool:
    return all(ord(c) < 0x250 for c in text)


_NO_COPYRIGHT_LINE = {"lea", "leb", "2ed", "ced", "cei", "3ed", "sum", "arn", "atq", "leg", "drk"}
_LEFT_1997 = {"mir", "vis", "wth", "5ed", "tmp", "sth", "por", "p02"}  # danach steht die Zeile mittig


def artist_line(base: Image.Image, info: dict, artist: str) -> Image.Image | None:
    """Ersetzt den Künstlernamen in der Originalzeile der Karte. None, wenn sie nicht sicher gefunden wird."""
    W0, H0 = base.size
    artist = " ".join(artist.split())
    if H0 < W0 or not artist or abs(W0 - W) > 3 or abs(H0 - H) > 3:
        return None
    A = np.asarray(base.convert("RGB"), dtype=np.float32)
    kind = info.get("frame") or "2015"
    old = info.get("artist") or "Unknown Artist"
    serif = "title" if _latin(artist) else "sansbold"
    if kind == "2015":
        y0, y1 = 987, 1014
        lum = A[y0:y1, :440].mean(-1)
        bg = float(np.median(lum))
        cols = (np.abs(lum - bg) > 55).any(axis=0)
        cols[:40] = False
        runs, start = [], None
        for x, on in enumerate(list(cols) + [False]):
            if on and start is None:
                start = x
            elif not on and start is not None:
                runs.append((start, x))
                start = None
        # Pinselsymbol: breitestes Zeichen in der Zeile, danach beginnt der Name
        bi = next((i for i, (a, b) in enumerate(runs) if 17 <= b - a <= 30 and 110 <= a <= 220), None)
        if bi is None or bi + 1 >= len(runs):
            return None
        x0 = runs[bi][1] + 1
        x1 = runs[bi + 1][1]
        for a, b in runs[bi + 2:]:
            if a - x1 > 24:
                break
            x1 = b
        x1 = min(440, x1 + 4)
        reg = np.abs(A[y0:y1, x0:x1].mean(-1) - bg)
        rows = np.where((reg > 80).sum(axis=1) >= 2)[0]
        blocks = np.split(rows, np.where(np.diff(rows) > 1)[0] + 1)
        rows = max(blocks, key=len)  # ohne Unterlängen der Zeile darüber
        if len(rows) < 6:
            return None
        baseline = y0 + int(np.percentile(rows, 92)) + 1
        cap_top = max(y0 + int(rows[0]), baseline - 14)
        y0 = cap_top - 2
        mode, tx, max_w = "caps", x0 + 2, 436 - x0
    elif kind == "2003":
        y0, y1, x0 = 952, 980, 115
        mode, tx, max_w = "left", 116, 390
        x1 = min(530, x0 + int(font("title", 25).getlength(old) * 1.15) + 16)
    elif kind in ("1993", "1997"):
        sc = info.get("set", "")
        first = sc in _NO_COPYRIGHT_LINE  # ganz alte Sets: nur eine Zeile, Höhe schwankt je Set
        text_w = font("type", 27).getlength(("Illus. © 1994 " if first else "Illus. ") + old) * 1.1 + 16
        if kind == "1997" and sc not in _LEFT_1997:
            mode, tx, max_w = "center", 372, 400
            x0, x1 = max(60, int(372 - text_w / 2)), min(610, int(372 + text_w / 2))
        else:
            mode, max_w = "left", 440
            tx = 77 if kind == "1997" or first or sc == "fem" else 64
            x0, x1 = tx - 8, min(570, int(tx + text_w))
        g = np.abs(np.diff(A[:, x0:x1].mean(-1), axis=1)).mean(axis=1)
        cy = max(range(946, 976 if first else 960), key=lambda c: g[c - 10:c + 10].sum())
        y0, y1 = (cy - 21, cy + 21) if first else (cy - 15, cy + 14)
    else:
        return None

    reg = A[y0:y1, x0:x1]
    lum = reg.mean(-1)
    soft = np.asarray(Image.fromarray(lum.astype(np.uint8)).filter(ImageFilter.MedianFilter(21)), dtype=np.float32)
    diff = lum - soft if kind != "2015" else lum - bg
    thr = 22 if kind != "2015" else 14
    mask = _grow(np.abs(diff) > thr, 2 if kind != "2015" else 1)
    strip = None
    if kind in ("1993", "1997"):  # freie Rahmentextur daneben (gespiegelt) statt Pixel zu flicken
        l, r = (x1 + 6, 578), (62, x0 - 6)
        a, b = max((l, r) if mode == "center" else (l,), key=lambda t: t[1] - t[0])
        if b - a >= 24:
            strip = _tile(base.crop((a, y0, b, y1)).transpose(Image.FLIP_LEFT_RIGHT), x1 - x0, y1 - y0)
    if strip is None and mask.all():
        return None
    far = np.abs(diff) >= np.percentile(np.abs(diff), 97)
    ink = np.median(reg[far], axis=0)
    out = Image.new("RGBA", base.size, (0, 0, 0, 0))
    if strip is not None:
        soft_edge = Image.new("L", strip.size, 0)
        ImageDraw.Draw(soft_edge).rectangle((4, 2, strip.width - 5, strip.height - 3), fill=255)
        strip.putalpha(soft_edge.filter(ImageFilter.GaussianBlur(1.5)))
        out.paste(strip, (x0, y0))
    else:
        healed = _heal(reg, mask)
        out.paste(Image.fromarray(healed.astype(np.uint8)), (x0, y0),
                  Image.fromarray(mask.astype(np.uint8) * 255))
    S = 4  # feiner zeichnen, dann verkleinern
    ly = Image.new("RGBA", (W0 * S, 60 * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(ly)
    oy = y0 - 10
    col = tuple(int(v) for v in ink) + (255,)
    if mode == "caps":  # Kapitälchen wie auf modernen Karten
        cap = baseline - cap_top
        big = cap / 0.66
        parts = []
        for ch in artist:
            small = ch.islower()
            parts.append((ch.upper() if len(ch.upper()) == 1 else ch, small))

        def width(sz):
            return sum(font(serif, sz * S * (0.8 if sm else 1)).getlength(c) for c, sm in parts) / S
        while width(big) > max_w and big > 9:
            big -= 0.5
        x = tx * S
        for c, sm in parts:
            f = font(serif, big * S * (0.8 if sm else 1))
            d.text((x, (baseline - oy) * S), c, font=f, fill=col, anchor="ls")
            x += f.getlength(c)
    else:
        text = artist if kind == "2003" else f"Illus. {artist}"
        f = fit_text(text, serif if kind == "2003" else ("type" if _latin(artist) else "sansbold"),
                     (25 if kind == "2003" else 27) * S, max_w * S, 12 * S)
        pos = (tx * S, ((y0 + y1) / 2 - oy) * S)
        anchor = "mm" if mode == "center" else "lm"
        if kind != "2003":  # alte Rahmen: helle Schrift mit dunkler Kante
            light = min(235, np.percentile(lum, 97) + 10)
            col = (int(light),) * 3 + (255,)
            d.text((pos[0] + 1.5 * S, pos[1] + 1.5 * S), text, font=f, fill=(25, 22, 20, 230), anchor=anchor)
        d.text(pos, text, font=f, fill=col, anchor=anchor)
    out.alpha_composite(ly.resize((W0, 60), Image.LANCZOS), (0, oy))
    return out


def _tile(tex: Image.Image, w: int, h: int) -> Image.Image:
    """Füllt w×h mit einem (gespiegelt wiederholten) Texturstreifen."""
    tex = tex.convert("RGB")
    if tex.height != h:
        tex = tex.resize((tex.width, h), Image.BICUBIC)
    out = Image.new("RGB", (w, h))
    x, flip = 0, False
    while x < w:
        out.paste(tex.transpose(Image.FLIP_LEFT_RIGHT) if flip else tex, (x, 0))
        x += tex.width
        flip = not flip
    return out


def _textness(a: np.ndarray) -> np.ndarray:
    """Je Spalte: wie stark weicht sie von einer gleichmäßigen Fläche ab (Schrift/Symbole)."""
    lum = a[..., :3].astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
    rowmed = np.median(lum, axis=1, keepdims=True)
    return np.abs(lum - rowmed).mean(axis=0)


def rename_bar(base: Image.Image, bar: tuple, info: dict, display: str) -> Image.Image:
    """Ersetzt den Namen in der Original-Titelleiste (Textur der Leiste wird übernommen, Manakosten bleiben),
    darunter eine kleine Leiste mit dem Originalnamen."""
    out = Image.new("RGBA", base.size, (0, 0, 0, 0))
    rgb = base.convert("RGB")
    x0, y0, x1, y1 = [int(v) for v in bar]
    # Innenfläche der Leiste: von der Mitte aus bis zur ersten deutlichen Rahmenlinie
    full = np.asarray(rgb.crop((x0, y0, x1, y1))).astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
    colnoise = _textness(np.asarray(rgb.crop((x0, y0, x1, y1))))
    wq = colnoise[20:-20]
    quiet = np.argsort(wq)[:max(8, len(wq) // 6)] + 20  # Spalten ohne Schrift/Symbole
    rowlum = np.median(full[:, quiet], axis=1)
    c = len(rowlum) // 2
    top, bot = c, c
    while top > 0 and abs(rowlum[top - 1] - rowlum[c]) < 38:
        top -= 1
    while bot < len(rowlum) - 1 and abs(rowlum[bot + 1] - rowlum[c]) < 38:
        bot += 1
    iy0, iy1 = y0 + top + 1, y0 + bot  # innerhalb der Umrandung
    if iy1 - iy0 < 24:
        iy0, iy1 = y0 + 5, y1 - 5
    region = np.asarray(rgb.crop((x0, iy0, x1, iy1)))
    tx = _textness(region)
    n = len(tx)
    # Manakosten: rechts zusammenhängender Bereich mit Symbolen
    thr = max(6.0, float(np.percentile(tx, 30)) * 2.5)
    cost_left = n - 8
    if symbols_in(info.get("mana_cost", "")):
        i, last, gap = n - 10, None, 0
        while i > n * 0.35:
            if tx[i] > thr:
                last, gap = i, 0
            elif last is not None:
                gap += 1
                if gap > 12:
                    break
            i -= 1
        nsym = len(symbols_in(info["mana_cost"]))
        # Symbolbreite schwankt je nach Rahmen (ca. 36–42 px). Graue Symbole auf grauen Leisten (z. B. {4} bei
        # K'rrik) werden oft nicht erkannt, deshalb nie weiter rechts als für 40 px breite Symbole beginnen.
        hi = n - 14 - nsym * 40
        cost_left = int(np.clip(last if last is not None else hi, hi - nsym * 4 - 12, hi)) - 10
    # ruhigster Streifen links der Manakosten als Textur
    # etwas über die Innenfläche hinaus füllen (inkl. Umrandungslinie), damit keine Reste der alten Schrift bleiben
    fy0, fy1 = max(y0, iy0 - 3), min(y1, iy1 + 3)
    txf = _textness(np.asarray(rgb.crop((x0, fy0, x1, fy1))))
    sw = 28
    lo = max(30, (fy1 - fy0) // 2 + 8)  # abgerundete Enden der Leiste auslassen
    hi = max(lo + 1, cost_left - sw - 4)
    best = min(range(lo, hi, 2), key=lambda c: float(txf[c:c + sw].max()) * 4 + float(txf[c:c + sw].sum())) \
        if hi > lo else lo
    fill_w = cost_left - 6
    clean = float(txf[best:best + sw].max()) < 14
    if clean:  # echter Ausschnitt der Leiste ohne Schrift vorhanden
        strip = rgb.crop((x0 + best, iy0, x0 + best + sw, iy1))
        tex = _tile(rgb.crop((x0 + best, fy0, x0 + best + sw, fy1)), fill_w, fy1 - fy0)
    else:  # Name füllt die Leiste: Hintergrund je Zeile nachbilden, Körnung im Stil des Originals
        reg = np.asarray(rgb.crop((x0 + lo, fy0, x0 + max(lo + 10, cost_left - 10), fy1))).astype(np.float32)
        lum = reg @ np.array([0.299, 0.587, 0.114], np.float32)
        ref = rowlum[fy0 - y0:fy1 - y0][:, None]  # Hintergrundhelligkeit je Zeile (aus schriftfreien Spalten)
        bgpx = np.abs(lum - ref) < 28
        cnt = bgpx.sum(axis=1, keepdims=True)
        rowmed = np.where(cnt > 5, (reg * bgpx[..., None]).sum(axis=1) / np.maximum(cnt, 1),
                          np.median(reg, axis=1))
        rowmed = np.vstack([rowmed[:1], (rowmed[:-2] + 2 * rowmed[1:-1] + rowmed[2:]) / 4, rowmed[-1:]]) \
            if len(rowmed) > 2 else rowmed
        dev = reg - rowmed[:, None, :]
        quiet_px = np.abs(dev).sum(-1) < 45
        sd = float(dev[quiet_px].std()) if quiet_px.any() else 6.0
        rng = np.random.default_rng(len(display) + fill_w)
        hh = fy1 - fy0
        common = rng.normal(0, 1, (hh, fill_w)).astype(np.float32)
        common = (common * 2 + np.roll(common, 1, 0) + np.roll(common, 1, 1)) / 2.45  # leicht weichgezeichnet
        chan = rng.normal(0, 0.45, (hh, fill_w, 3)).astype(np.float32)
        arr = rowmed[:, None, :] + (common[..., None] + chan) * sd
        tex = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")
        strip = tex.crop((0, iy0 - fy0, min(40, fill_w), iy1 - fy0))
    # rechts weich auslaufen lassen
    alpha = Image.new("L", tex.size, 255)
    ad = ImageDraw.Draw(alpha)
    for k in range(10):
        ad.line((fill_w - 1 - k, 0, fill_w - 1 - k, tex.height), fill=int(255 * k / 10))
    mask = Image.new("L", tex.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, tex.width + 20, tex.height - 1), radius=max(2, (fy1 - fy0) // 2 - 4),
                                           fill=255)
    from PIL import ImageChops
    alpha = ImageChops.multiply(alpha, mask)
    t = tex.convert("RGBA")
    t.putalpha(alpha)
    out.alpha_composite(t, (x0 + 6, fy0))
    # Schriftfarbe wie im Original: dunkel auf hellen, hell auf dunklen Leisten
    bg = np.asarray(strip).reshape(-1, 3).mean(axis=0)
    dark_bar = _lum(bg) < 110
    txt = (248, 246, 240, 255) if dark_bar else (12, 11, 10, 255)
    d = ImageDraw.Draw(out)
    cy = (y0 + y1) / 2
    nf = fit_text(display, "title", min(37, int((y1 - y0) * 0.6)), cost_left - 36, min_size=9)
    d.text((x0 + 24, cy + 1), display, font=nf, fill=txt, anchor="lm")
    inner = tuple(int(v) for v in np.clip(bg * 1.25 + 20, 0, 255))
    bgc = tuple(int(v) for v in bg)
    rim = (_mix(bgc, (255, 255, 255), 0.5), _mix(bgc, (0, 0, 0), 0.35))
    name_crest(out, (x0 + x1) / 2, y1 - 4, info.get("name", ""), bgc, bgc, txt, rim, inner, fill=strip)
    return out


def face_info(card: dict, face: int | None) -> dict:
    """Die für den Rahmen nötigen Daten einer Kartenseite."""
    faces = card.get("card_faces") or []
    f = faces[face] if face is not None and face < len(faces) else card
    info = {
        "name": f.get("name") or card.get("name", ""),
        "mana_cost": f.get("mana_cost", card.get("mana_cost", "")) or "",
        "type_line": f.get("type_line", card.get("type_line", "")) or "",
        "oracle_text": f.get("oracle_text", "") or "",
        "flavor_text": f.get("flavor_text", "") or "",
        "power": f.get("power"),
        "toughness": f.get("toughness"),
        "loyalty": f.get("loyalty"),
        "defense": f.get("defense"),
        "colors": f.get("colors") if f.get("colors") is not None else card.get("colors", []),
        "artist": f.get("artist") or card.get("artist", ""),
        "set": card.get("set", ""),
        "collector_number": card.get("collector_number", ""),
        "rarity": card.get("rarity", "common"),
        "frame": card.get("frame", ""),
        "lang": card.get("lang", "en"),
    }
    # Split-/Abenteuer-/Flip-Karten: ein Bild, mehrere Hälften → Texte zusammenführen
    if face is None and faces and not card.get("oracle_text"):
        first = faces[0]
        info["name"] = card.get("name", first.get("name", "")).split(" // ")[0]
        info["mana_cost"] = first.get("mana_cost", "")
        info["type_line"] = first.get("type_line", "")
        parts = [first.get("oracle_text", "")]
        for other in faces[1:]:
            head = f"{other.get('name', '')} {other.get('mana_cost', '')} — {other.get('type_line', '')}".strip()
            parts.append(f"{head}\n{other.get('oracle_text', '')}")
        info["oracle_text"] = "\n".join(p for p in parts if p)
        info["power"], info["toughness"] = first.get("power"), first.get("toughness")
        info["colors"] = card.get("colors") or first.get("colors") or []
    info.update(dfc_hints(card, face))
    return info


def dfc_hints(card: dict, face: int | None) -> dict:
    """Hinweise auf die andere Seite doppelseitiger Karten, wie sie unten auf der Karte stehen:
    modal (MDFC): Lasche unten links mit Typ und Kosten/Manafähigkeit der anderen Seite;
    transformierend: Stärke/Widerstand der Rückseite klein über dem Stärkefeld der Vorderseite."""
    faces = card.get("card_faces") or []
    out = {"dfc_checked": 2, "mdfc_hint": None, "back_pt": None, "dfc_icon": None}
    if face is None or len(faces) < 2 or face > 1:
        return out
    other = faces[1 - face]
    layout = card.get("layout", "")
    fx = set(card.get("frame_effects") or [])
    if layout == "modal_dfc":
        out["dfc_icon"] = "mdfc_front" if face == 0 else "mdfc_back"
    elif layout == "transform":
        if "waxingandwaningmoondfc" in fx:
            out["dfc_icon"] = "full_moon" if face == 0 else "moon"
        elif fx & {"sunmoondfc", "mooneldrazidfc", "compasslanddfc", "originpwdfc"}:
            out["dfc_icon"] = "sun" if face == 0 else "moon"  # klassische Transform-Markierung
        else:  # neuere Transform-Karten: Dreieck im Kreis
            out["dfc_icon"] = "tri_up" if face == 0 else "tri_down"
    if layout == "modal_dfc":
        tl = other.get("type_line") or ""
        main, _, sub = tl.partition(" — ")
        kind = sub.strip() or (main.split()[-1] if main.split() else "")  # wie auf der Karte: Untertyp zuerst
        detail = other.get("mana_cost") or ""
        if not detail and "Land" in main:
            m = re.search(r"\{T\}: Add [^\n.]*\.", other.get("oracle_text") or "")
            detail = m.group(0) if m else ""
        out["mdfc_hint"] = {"up": face == 0, "type": kind, "detail": detail}
    elif layout == "transform" and face == 0 and other.get("power") is not None:
        out["back_pt"] = f"{other.get('power')}/{other.get('toughness')}"
    return out


def draw_dfc_icon(img: Image.Image, kind: str, cx: float, cy: float, d: float, bg, fg):
    """Symbol links im Titel doppelseitiger Karten: Tropfen mit ▲ bzw. ▲▼ (modal), Sonne/Mond (Transform)."""
    k = 4
    s = int(d * k)
    lay = Image.new("RGBA", (s + 4 * k, s + 4 * k), (0, 0, 0, 0))
    dr = ImageDraw.Draw(lay)
    o = 2 * k
    r = s / 2
    c = (o + r, o + r)
    fgc = tuple(fg[:3]) + (255,)
    bgc = tuple(int(v) for v in bg[:3]) + (255,)
    if kind.startswith("mdfc"):  # Tropfen mit Spitze nach links
        dr.polygon([(o - k, c[1]), (c[0] - r * 0.5, c[1] - r * 0.87), (c[0] - r * 0.5, c[1] + r * 0.87)], fill=fgc)
    dr.ellipse((o, o, o + s, o + s), fill=fgc)
    w = 2.6 * k
    if kind.startswith("mdfc"):
        dr.polygon([(o - k + w * 1.6, c[1]), (c[0] - r * 0.45, c[1] - r * 0.87 + w), (c[0] - r * 0.45, c[1] + r * 0.87 - w)],
                   fill=bgc)
    dr.ellipse((o + w, o + w, o + s - w, o + s - w), fill=bgc)
    t = r * 0.42
    if kind == "mdfc_front" or kind == "tri_up":
        dr.polygon([(c[0] - t, c[1] + t * 0.75), (c[0] + t, c[1] + t * 0.75), (c[0], c[1] - t * 0.95)], fill=fgc)
    elif kind == "tri_down":
        dr.polygon([(c[0] - t, c[1] - t * 0.75), (c[0] + t, c[1] - t * 0.75), (c[0], c[1] + t * 0.95)], fill=fgc)
    elif kind == "mdfc_back":
        u = t * 0.72
        a, b = c[0] - u * 1.05, c[0] + u * 1.05
        dr.polygon([(a - u, c[1] + u * 0.7), (a + u * 0.9, c[1] + u * 0.7), (a, c[1] - u * 0.9)], fill=fgc)
        dr.polygon([(b - u * 0.9, c[1] - u * 0.7), (b + u, c[1] - u * 0.7), (b, c[1] + u * 0.9)], fill=fgc)
    elif kind == "sun":
        import math
        rr = r * 0.34
        for i in range(12):
            ang = i * math.pi / 6
            x1, y1 = c[0] + math.cos(ang) * rr * 1.25, c[1] + math.sin(ang) * rr * 1.25
            x2, y2 = c[0] + math.cos(ang) * rr * 1.75, c[1] + math.sin(ang) * rr * 1.75
            dr.line((x1, y1, x2, y2), fill=fgc, width=int(1.6 * k))
        dr.ellipse((c[0] - rr, c[1] - rr, c[0] + rr, c[1] + rr), fill=fgc)
    elif kind in ("moon", "full_moon"):
        rr = r * 0.55
        dr.ellipse((c[0] - rr, c[1] - rr, c[0] + rr, c[1] + rr), fill=fgc)
        if kind == "moon":
            off = rr * 0.55
            dr.ellipse((c[0] - rr + off, c[1] - rr - off * 0.3, c[0] + rr + off, c[1] + rr - off * 0.3), fill=bgc)
    lay = lay.resize((lay.width // k, lay.height // k), Image.LANCZOS)
    _paste_at(img, lay, int(cx - lay.width / 2), int(cy - lay.height / 2))


def draw_mdfc_hint(img: Image.Image, hint: dict, x: float, y_bottom: float, tab_top, tab_bot, txt, rim):
    """Lasche wie bei modalen doppelseitigen Karten: Dreieck, Typ und Kosten der anderen Seite."""
    sf = font("sansbold", 22)
    parts = [p for p in re.split(r"(\{[^}]+\})", hint.get("detail") or "") if p]
    d = 23
    w = 36 + sf.getlength(hint.get("type", "")) + 14
    for p in parts:
        w += d + 2 if p.startswith("{") else sf.getlength(p)
    h = 34
    box = (x, y_bottom - h / 2, x + w + 12, y_bottom + h / 2)
    ornate_plate(img, box, tab_top, tab_bot, 255, rim=rim, r=8, p=0, rim_w=2, gloss=False, shadow=False)
    draw = ImageDraw.Draw(img)
    cy = (box[1] + box[3]) / 2
    ax = box[0] + 18
    tri = [(ax - 7, cy), (ax + 6, cy - 8), (ax + 6, cy + 8)]  # zeigt nach links, wie auf dem Original
    draw.polygon(tri, fill=txt)
    cx = box[0] + 34
    draw.text((cx, cy), hint.get("type", ""), font=sf, fill=txt, anchor="lm")
    cx += sf.getlength(hint.get("type", "")) + 14
    for p in parts:
        if p.startswith("{"):
            draw_symbol(img, p[1:-1], cx + d / 2, cy, d)
            cx += d + 2
        else:
            draw.text((cx, cy), p, font=sf, fill=txt, anchor="lm")
            cx += sf.getlength(p)
