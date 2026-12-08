"""Erzeugt src/icon.ico (einfaches Karten-Symbol)."""
import os
from PIL import Image, ImageDraw

S = 256
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
# hintere Karte
d.rounded_rectangle((70, 22, 220, 232), radius=18, fill=(40, 40, 48), outline=(200, 160, 60), width=6)
# vordere Karte
d.rounded_rectangle((36, 30, 186, 240), radius=18, fill=(20, 20, 24), outline=(230, 190, 80), width=8)
d.rectangle((54, 62, 168, 150), fill=(70, 130, 220))
d.polygon([(54, 150), (95, 98), (125, 130), (145, 110), (168, 150)], fill=(60, 160, 90))
d.ellipse((132, 72, 156, 96), fill=(250, 220, 90))
for y in (168, 188, 208):
    d.rectangle((58, y, 164, y + 8), fill=(170, 170, 170))
out = os.path.join(os.path.dirname(__file__), "..", "src", "icon.ico")
img.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("ok", os.path.abspath(out))
