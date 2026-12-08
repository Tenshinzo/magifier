"""Erzeugt src/icon.ico und src/icon.png: Magifier-Symbol.
Eigenes Design: eine schräg gestellte, leuchtende Zauberkarte mit Stern und Funken
(bewusst ohne Rahmen, Rückseite oder Symbole echter Sammelkartenspiele)."""
import math
import os

from PIL import Image, ImageChops, ImageDraw, ImageFilter

S = 1024  # Arbeitsgröße, wird am Ende verkleinert


def lerp(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def star(cx, cy, r_out, r_in, n=4, rot=-90):
    pts = []
    for i in range(n * 2):
        r = r_out if i % 2 == 0 else r_in
        a = math.radians(rot + i * 180 / n)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def card_layer():
    w, h = 560, 780
    card = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    # Verlauf Violett → Nachtblau
    grad = Image.new("RGBA", (w, h))
    gd = ImageDraw.Draw(grad)
    for y in range(h):
        gd.line((0, y, w, y), fill=lerp((126, 58, 214), (28, 24, 92), y / h) + (255,))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=70, fill=255)
    card.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(card)
    # leuchtende Kante
    d.rounded_rectangle((10, 10, w - 11, h - 11), radius=62, outline=(150, 235, 255, 255), width=18)
    d.rounded_rectangle((44, 44, w - 45, h - 45), radius=40, outline=(150, 235, 255, 110), width=6)
    # Mondsichel
    cx, cy = w / 2, h / 2 - 10
    moon = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(moon)
    md.ellipse((cx - 190, cy - 190, cx + 190, cy + 190), fill=255)
    md.ellipse((cx - 120, cy - 230, cx + 250, cy + 140), fill=0)
    card.paste((255, 214, 120, 255), (0, 0), moon)
    # großer vierzackiger Stern
    d.polygon(star(cx + 40, cy + 40, 170, 38), fill=(255, 250, 230, 255))
    d.polygon(star(cx + 40, cy + 40, 90, 22, rot=-45), fill=(255, 250, 230, 255))
    for (x, y, r) in ((140, 170, 34), (420, 600, 40), (150, 620, 24), (430, 180, 22)):
        d.polygon(star(x, y, r, r * 0.25), fill=(200, 245, 255, 255))
    return card


def build():
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    card = card_layer()
    card = card.resize((round(card.width * 1.12), round(card.height * 1.12)), Image.LANCZOS)
    card = card.rotate(-14, resample=Image.BICUBIC, expand=True)
    x, y = (S - card.width) // 2, (S - card.height) // 2
    # Glühen um die Karte
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    a = card.split()[3].point(lambda v: 255 if v > 0 else 0)
    glow.paste((120, 220, 255, 255), (x, y), a)
    glow = glow.filter(ImageFilter.GaussianBlur(40))
    glow.putalpha(glow.split()[3].point(lambda v: int(v * 0.85)))
    img.alpha_composite(glow)
    img.alpha_composite(card, (x, y))
    # Funken außerhalb der Karte
    d = ImageDraw.Draw(img)
    for (sx, sy, r) in ((150, 190, 70), (880, 300, 52), (850, 850, 62), (170, 820, 40)):
        d.polygon(star(sx, sy, r, r * 0.22), fill=(255, 236, 150, 255))
    return img


def main():
    big = build()
    here = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(here, "..", "src")
    sizes = [16, 24, 32, 48, 64, 128, 256]
    frames = [big.resize((s, s), Image.LANCZOS) for s in sizes]
    frames[-1].save(os.path.join(src, "icon.ico"), sizes=[(s, s) for s in sizes], append_images=frames[:-1])
    big.resize((256, 256), Image.LANCZOS).save(os.path.join(src, "icon.png"))
    print("ok", os.path.abspath(os.path.join(src, "icon.ico")))


if __name__ == "__main__":
    main()
