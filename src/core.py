"""Kernlogik: Scryfall-Abruf, Karten-Rendering mit eigenem Artwork, PDF-Export."""
from __future__ import annotations

import io
import json
import os
import re
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, fields

import numpy as np

import frame
import requests
from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import A4, LETTER
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as pdfcanvas

APP_NAME = "MTGProxyBuilder"
APP_VERSION = "1.0.0"
GITHUB_REPO = "Tenshinzo/mtg-proxy-builder"
USER_AGENT = "MTGProxyBuilder/1.0"
API = "https://api.scryfall.com"

CARD_W_MM = 63.0
CARD_H_MM = 88.0
ART_BOX_GROW = 2  # Pixel, um die die Box erweitert wird, falls keine Rahmenkante gefunden wird

CACHE_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), APP_NAME, "cache"
)
os.makedirs(CACHE_DIR, exist_ok=True)

_session = requests.Session()
_session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json;q=0.9,*/*;q=0.8"})
_api_lock = threading.Lock()
_last_api_call = 0.0

LANG_CODES = {
    "en", "es", "fr", "de", "it", "pt", "ja", "ko", "ru", "zhs", "zht", "he",
    "la", "grc", "ar", "sa", "ph", "qya",
}


class ScryfallError(Exception):
    pass


# --------------------------------------------------------------------------- #
# Scryfall
# --------------------------------------------------------------------------- #
def _api_get(url: str, params: dict | None = None) -> dict:
    """GET gegen die Scryfall-API mit Rate-Limit (max. ~10 Anfragen/s)."""
    global _last_api_call
    with _api_lock:
        wait = 0.11 - (time.time() - _last_api_call)
        if wait > 0:
            time.sleep(wait)
        _last_api_call = time.time()
    try:
        r = _session.get(url, params=params, timeout=20)
    except requests.RequestException as e:
        raise ScryfallError(f"Network error: {e}") from e
    try:
        data = r.json()
    except ValueError:
        raise ScryfallError(f"Invalid response from Scryfall (HTTP {r.status_code})")
    if r.status_code != 200 or data.get("object") == "error":
        raise ScryfallError(data.get("details") or f"HTTP {r.status_code}")
    return data


def resolve_card(query: str) -> dict:
    """Akzeptiert Scryfall-Links, API-Links, 'set/nummer' oder Kartennamen."""
    q = query.strip()
    if not q:
        raise ScryfallError("Empty input")

    if "scryfall.com" in q:
        u = urllib.parse.urlparse(q if "://" in q else "https://" + q)
        parts = [urllib.parse.unquote(p) for p in u.path.split("/") if p]
        if u.netloc.startswith("api."):
            return _api_get(f"{API}{u.path}", dict(urllib.parse.parse_qsl(u.query)))
        if len(parts) >= 3 and parts[0] == "card":
            set_code, number = parts[1], parts[2]
            path = f"{API}/cards/{urllib.parse.quote(set_code)}/{urllib.parse.quote(number)}"
            if len(parts) >= 4 and parts[3].lower() in LANG_CODES:
                try:
                    return _api_get(f"{path}/{parts[3].lower()}")
                except ScryfallError:
                    pass
            return _api_get(path)
        raise ScryfallError("Link not recognized. Expected e.g. https://scryfall.com/card/m21/1/...")

    m = re.fullmatch(r"([A-Za-z0-9]{2,6})\s*[/ #]\s*([0-9A-Za-z★\-]+)", q)
    if m:
        try:
            return _api_get(f"{API}/cards/{m.group(1).lower()}/{urllib.parse.quote(m.group(2))}")
        except ScryfallError:
            pass
    return _api_get(f"{API}/cards/named", {"fuzzy": q})


def card_faces(card: dict) -> list[dict]:
    """Liefert die druckbaren Seiten einer Karte (1 oder 2 bei doppelseitigen Karten)."""
    if card.get("image_uris"):
        return [{"name": card["name"], "image_uris": card["image_uris"], "face": None}]
    faces = []
    for i, f in enumerate(card.get("card_faces") or []):
        if f.get("image_uris"):
            faces.append({"name": f.get("name", card["name"]), "image_uris": f["image_uris"], "face": i})
    if not faces:
        raise ScryfallError("Scryfall has no image for this card.")
    return faces


def _cache_name(card: dict, face, kind: str) -> str:
    raw = f"{card.get('set')}_{card.get('collector_number')}_{card.get('lang')}_{face if face is not None else 0}_{kind}"
    return os.path.join(CACHE_DIR, re.sub(r"[^A-Za-z0-9_.-]", "_", raw) + ".png")


def download_image(url: str, path: str) -> str:
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return path
    try:
        r = _session.get(url, timeout=60)
        r.raise_for_status()
    except requests.RequestException as e:
        raise ScryfallError(f"Image download failed: {e}") from e
    img = Image.open(io.BytesIO(r.content))
    img.save(path, "PNG")
    return path


# --------------------------------------------------------------------------- #
# Datenmodell
# --------------------------------------------------------------------------- #
@dataclass
class CardEntry:
    name: str
    set_code: str = ""
    number: str = ""
    scryfall_uri: str = ""
    image_path: str = ""
    art_box: tuple = (57, 118, 631, 462)  # x, y, w, h im Kartenbild
    custom_art: str | None = None
    mode: str = "box"  # "box" = Bildfeld ersetzen, "frame" = Full Art mit Text, "full" = komplettes Bild
    zoom: float = 1.0
    off_x: float = 0.0  # Verschiebung als Anteil der Box-Größe
    off_y: float = 0.0
    copies: int = 1
    flip_h: bool = False
    rotate: int = 0  # 0, 90, 180, 270 (im Uhrzeigersinn)
    board: str = ""
    art_windows: list = field(default_factory=list)  # Split-Karten: einzelne Bildfenster im Bildfeld
    custom_name: str = ""  # eigener Kartenname (Originalname erscheint klein darunter)
    info: dict = field(default_factory=dict)  # Kartendaten für den Full-Art-Rahmen
    frame_style: str = "dark"  # "dark" | "light"
    plate_alpha: int = 170
    border: bool = True
    auto_box: list = field(default_factory=list)  # automatisch erkanntes Bildfeld (für „Zurücksetzen“)
    auto_windows: list = field(default_factory=list)
    _base_cache: Image.Image | None = field(default=None, repr=False, compare=False)
    _base_scaled: dict | None = field(default=None, repr=False, compare=False)
    _art_cache: Image.Image | None = field(default=None, repr=False, compare=False)
    _art_small: Image.Image | None = field(default=None, repr=False, compare=False)
    _art_cache_key: tuple | None = field(default=None, repr=False, compare=False)

    def label(self) -> str:
        star = "  ★" if self.custom_art else ""
        setinfo = f" ({self.set_code.upper()} #{self.number})" if self.set_code else ""
        return f"{self.copies}×  {self.name}{setinfo}{star}"

    def base(self) -> Image.Image:
        if self._base_cache is None:
            img = Image.open(self.image_path).convert("RGBA")
            flat = Image.new("RGBA", img.size, _border_color(img) + (255,))
            flat.alpha_composite(img)  # abgerundete Ecken mit Randfarbe füllen
            self._base_cache = flat
        return self._base_cache

    def base_scaled(self, scale: float) -> Image.Image:
        if scale >= 0.999:
            return self.base()
        if self._base_scaled is None:
            self._base_scaled = {}
        key = round(scale, 4)
        if key not in self._base_scaled:
            b = self.base()
            if len(self._base_scaled) >= 3:
                self._base_scaled.pop(next(iter(self._base_scaled)))
            self._base_scaled[key] = b.resize((max(1, round(b.width * scale)), max(1, round(b.height * scale))),
                                              Image.LANCZOS)
        return self._base_scaled[key]

    def art(self, small: bool = False) -> Image.Image | None:
        if not self.custom_art:
            return None
        key = (self.custom_art, self.flip_h, self.rotate % 360)
        if self._art_cache is None or self._art_cache_key != key:
            img = Image.open(self.custom_art)
            img.load()
            img = img.convert("RGB")
            if self.rotate % 360:
                img = img.rotate(-(self.rotate % 360), expand=True)
            if self.flip_h:
                img = img.transpose(Image.FLIP_LEFT_RIGHT)
            self._art_cache = img
            sm = img.copy()
            sm.thumbnail((1400, 1400), Image.LANCZOS)
            self._art_small = sm
            self._art_cache_key = key
        return self._art_small if small else self._art_cache

    def to_json(self) -> dict:
        d = {f.name: getattr(self, f.name) for f in fields(self) if not f.name.startswith("_")}
        d["art_box"] = list(self.art_box)
        return d

    @classmethod
    def from_json(cls, d: dict) -> "CardEntry":
        known = {f.name for f in fields(cls) if not f.name.startswith("_")}
        d = {k: v for k, v in d.items() if k in known}
        d["art_box"] = tuple(d.get("art_box", (57, 118, 631, 462)))
        return cls(**d)


def _match_crop(full: Image.Image, crop: Image.Image):
    """Sucht crop (gleicher Maßstab) in full. Ergebnis: (Fehler, x, y)."""
    W, H = full.size
    cw, ch = crop.size
    f4 = np.asarray(full.resize((W // 4, H // 4)), dtype=np.float32)
    t4 = np.asarray(crop.resize((max(1, cw // 4), max(1, ch // 4))), dtype=np.float32)
    th, tw = t4.shape
    best = (1e9, 0, 0)
    for y in range(0, f4.shape[0] - th + 1):
        row = f4[y:y + th]
        for x in range(0, f4.shape[1] - tw + 1):
            d = float(np.mean(np.abs(row[:, x:x + tw] - t4)))
            if d < best[0]:
                best = (d, x, y)
    _, gx, gy = best
    F = np.asarray(full, dtype=np.float32)
    T = np.asarray(crop, dtype=np.float32)[::2, ::2]
    best = (1e9, gx * 4, gy * 4)
    for y in range(max(0, gy * 4 - 6), min(H - ch, gy * 4 + 6) + 1):
        for x in range(max(0, gx * 4 - 6), min(W - cw, gx * 4 + 6) + 1):
            d = float(np.mean(np.abs(F[y:y + ch:2, x:x + cw:2] - T)))
            if d < best[0]:
                best = (d, x, y)
    return best


def _line_score(A, axis, c, o, a, b):
    if axis == 1:
        return float(np.median(np.abs(A[a:b, c] - A[a:b, o]).sum(axis=1)))
    return float(np.median(np.abs(A[c, a:b] - A[o, a:b]).sum(axis=1)))


def _far_edge(A, axis, start, outward, span, reach=170) -> int | None:
    """Weite Suche (z. B. Raum-Karten, deren art_crop deutlich kleiner als das Bildfenster ist)."""
    n = A.shape[1] if axis == 1 else A.shape[0]
    for step in range(15, reach):
        c = start + outward * step
        o = c + outward
        if not (0 <= c < n and 0 <= o < n):
            return None
        if _line_score(A, axis, c, o, *span) >= 100:
            return c
    return None


def _split_windows(A, box) -> list:
    """Split-Karten: zwei Bildfenster übereinander, getrennt durch einen Rahmenstreifen."""
    x, y, w, h = box
    a, b = x + w // 10, x + w - w // 10
    scores = [(r, _line_score(A, 0, r, r + 1, a, b)) for r in range(y + int(h * 0.2), y + int(h * 0.8))]
    if not scores:
        return []
    r_max, s_max = max(scores, key=lambda t: t[1])
    if s_max < 80:
        return []
    strong = [r for r, s in scores if s >= max(60, 0.4 * s_max) and abs(r - r_max) <= 110]
    top_end, bot_start = min(strong), max(strong) + 1
    if not (8 <= bot_start - top_end <= 220):
        return []
    return [(x, y, w, top_end - y + 1), (x, bot_start, w, y + h - bot_start)]


def _edge(A: np.ndarray, axis: int, lo: int, hi: int, start: int, outward: int, span=(0, 0)) -> int | None:
    """Sucht ab der Crop-Kante nach außen die innerste deutliche Rahmenkante.

    A: Bild (H, W, 3). axis 1 = senkrechte Kante (links/rechts), 0 = waagrechte (oben/unten).
    start: Crop-Kante (erste/letzte Art-Zeile bzw. -Spalte), outward: -1 oder +1.
    Liefert die äußerste Zeile/Spalte, die noch zum Artwork gehört, oder None.
    """
    n = A.shape[1] if axis == 1 else A.shape[0]
    a, b = span
    cand = []
    for step in range(-2, 15):
        c = start + outward * step          # letzte Art-Linie (Kandidat)
        o = c + outward                      # erste Linie dahinter
        if not (0 <= c < n and 0 <= o < n):
            continue
        if axis == 1:
            diff = np.abs(A[a:b, c] - A[a:b, o]).sum(axis=1)
        else:
            diff = np.abs(A[c, a:b] - A[o, a:b]).sum(axis=1)
        cand.append((c, float(np.median(diff))))
    if not cand:
        return None
    top = max(s for _, s in cand)
    if top < 40:
        return None
    for c, s in cand:  # innerste deutliche Kante (Rahmen haben oft mehrere Linien hintereinander)
        if s >= max(60.0, 0.3 * top):
            return c
    return None


def detect_art_box(full_path: str, crop_path: str, split: bool = False) -> tuple:
    """(box, windows): Bildfeld und bei Split-Karten die einzelnen Bildfenster darin."""
    box = _detect_box(full_path, crop_path, split)
    windows = []
    if split:
        A = np.asarray(Image.open(full_path).convert("RGB"), dtype=np.float32)
        windows = _split_windows(A, box)
    return box, windows


def _detect_box(full_path: str, crop_path: str, split: bool = False) -> tuple:
    """Findet das Bildfenster der Karte pixelgenau.

    1. Scryfalls 'art_crop' (gleicher Maßstab, ggf. gedreht, z. B. bei Battles) im Kartenbild suchen.
    2. Von den Crop-Kanten aus die echte Kante des Bildfensters (Übergang zum Rahmen) suchen,
       denn der Crop liegt oft ein paar Pixel innerhalb des Fensters.
    """
    rgb = Image.open(full_path).convert("RGB")
    full = rgb.convert("L")
    crop0 = Image.open(crop_path).convert("L")
    W, H = full.size
    best = None
    for rot in (0, 90, 270):
        crop = crop0 if rot == 0 else crop0.rotate(rot, expand=True)
        if rot == 0 and crop.width >= W and crop.height < H:
            # Extended Art: der Crop ist so breit wie die ganze Karte → auf Kartenbreite bringen
            crop = crop.resize((W - 2, max(1, round(crop.height * (W - 2) / crop.width))), Image.LANCZOS)
        if crop.width >= W or crop.height >= H:
            continue
        err, x, y = _match_crop(full, crop)
        if best is None or err < best[0]:
            best = (err, x, y, crop.width, crop.height)
    # Ohne gute Übereinstimmung lieber das Standard-Bildfeld als ein falsches (z. B. gedrehter Zufallstreffer)
    if best is None or best[0] > 20:
        raise ValueError("art crop does not match the card image")
    _, x, y, cw, ch = best

    A = np.asarray(rgb, dtype=np.float32)
    vs = (y + ch // 10, y + ch - ch // 10)   # Zeilenbereich für senkrechte Kanten
    hs = (x + cw // 10, x + cw - cw // 10)   # Spaltenbereich für waagrechte Kanten
    g = ART_BOX_GROW
    left = _edge(A, 1, 0, W, x, -1, vs)
    right = _edge(A, 1, 0, W, x + cw - 1, +1, vs)
    top = _edge(A, 0, 0, H, y, -1, hs)
    bottom = _edge(A, 0, 0, H, y + ch - 1, +1, hs)
    if split:  # Raum-Karten: art_crop ist viel kleiner als das Bildfenster
        left = left if left is not None else _far_edge(A, 1, x, -1, vs)
        right = right if right is not None else _far_edge(A, 1, x + cw - 1, +1, vs)
        top = top if top is not None else _far_edge(A, 0, y, -1, hs)
        bottom = bottom if bottom is not None else _far_edge(A, 0, y + ch - 1, +1, hs)
    x0 = left if left is not None else max(0, x - g)
    y0 = top if top is not None else max(0, y - g)
    x1 = (right + 1) if right is not None else min(W, x + cw + g)
    y1 = (bottom + 1) if bottom is not None else min(H, y + ch + g)
    return (x0, y0, x1 - x0, y1 - y0)


SPECIAL_EFFECTS = {"extendedart", "showcase", "fullart", "inverted", "etched", "borderless"}


def is_special_print(card: dict) -> bool:
    """Full Art, randlos, Showcase oder Extended Art: das Bild reicht über das normale Bildfeld hinaus."""
    return bool(card.get("full_art") or card.get("border_color") == "borderless" or card.get("textless")
                or set(card.get("frame_effects") or []) & SPECIAL_EFFECTS)


def find_regular_print(card: dict) -> dict | None:
    """Sucht einen normalen Druck derselben Karte (modernes Bildfeld, schwarzer Rand)."""
    oid = card.get("oracle_id") or ((card.get("card_faces") or [{}])[0].get("oracle_id"))
    if not oid:
        return None
    q = (f"oracleid:{oid} -is:full -border:borderless -frame:extendedart -frame:showcase "
         f"-is:textless game:paper")
    try:
        data = _api_get(f"{API}/cards/search", {"q": q, "unique": "prints", "order": "released", "dir": "desc"})
    except ScryfallError:
        return None
    good_types = {"core", "expansion", "masters", "commander", "draft_innovation", "starter", "duel_deck"}

    def score(c):
        return ((c.get("frame") == "2015") * 4 + (c.get("set_type") in good_types) * 2
                + (not c.get("promo")) * 1 + (c.get("border_color") == "black") * 1
                + (c.get("layout") == card.get("layout")) * 2)

    cands = [c for c in data.get("data", []) if not is_special_print(c)]
    if not cands:
        return None
    return max(cands, key=score)  # bei Gleichstand der neueste (Liste ist absteigend sortiert)


def regular_replacement(entry: CardEntry) -> CardEntry | None:
    """Lädt für einen Full-Art-Druck einen normalen Druck (läuft im Hintergrund, ändert entry nicht)."""
    card = resolve_card(f"https://scryfall.com/card/{entry.set_code}/{entry.number}")
    if not is_special_print(card):
        return None
    reg = find_regular_print(card)
    if not reg:
        return None
    face_idx = entry.info.get("face_index", 0) or 0
    new = entries_from_card(reg)
    return new[min(face_idx, len(new) - 1)]


def apply_replacement(entry: CardEntry, n: CardEntry):
    """Übernimmt Kartenbild und -daten des normalen Drucks, eigenes Artwork bleibt."""
    entry.image_path, entry.set_code, entry.number = n.image_path, n.set_code, n.number
    entry.scryfall_uri, entry.art_box, entry.info = n.scryfall_uri, n.art_box, n.info
    entry.art_windows = n.art_windows
    entry.auto_box, entry.auto_windows = n.auto_box, n.auto_windows
    entry._base_cache = None
    entry._base_scaled = None


def fetch_info(entry: CardEntry) -> dict:
    """Kartendaten für ältere Einträge ohne gespeicherte Infos nachladen."""
    card = resolve_card(f"https://scryfall.com/card/{entry.set_code}/{entry.number}")
    faces = card_faces(card)
    face = next((f for f in faces if f["name"] == entry.name), faces[0])
    return frame.face_info(card, face["face"])


def entries_from_card(card: dict) -> list[CardEntry]:
    """Lädt die Bilder einer Scryfall-Karte und erzeugt Einträge (eine pro Seite)."""
    out = []
    for f in card_faces(card):
        png = download_image(f["image_uris"]["png"], _cache_name(card, f["face"], "png"))
        e = CardEntry(
            name=f["name"],
            set_code=card.get("set", ""),
            number=card.get("collector_number", ""),
            scryfall_uri=card.get("scryfall_uri", ""),
            image_path=png,
            info=frame.face_info(card, f["face"]),
        )
        e.info["special"] = is_special_print(card)
        e.info["face_index"] = f["face"] or 0
        try:
            crop = download_image(f["image_uris"]["art_crop"], _cache_name(card, f["face"], "artcrop"))
            e.art_box, e.art_windows = detect_art_box(png, crop, split=card.get("layout") == "split")
        except Exception:
            pass  # Standard-Box bleibt
        e.auto_box, e.auto_windows = list(e.art_box), [list(w) for w in e.art_windows]
        out.append(e)
    return out


# --------------------------------------------------------------------------- #
# Andere Drucke einer Karte, eigene Tokens
# --------------------------------------------------------------------------- #
def fetch_prints(entry: CardEntry, limit: int = 600) -> list[dict]:
    """Alle Drucke (Papier) derselben Karte, neueste zuerst."""
    card = resolve_card(f"https://scryfall.com/card/{entry.set_code}/{entry.number}")
    oid = card.get("oracle_id") or ((card.get("card_faces") or [{}])[0].get("oracle_id"))
    if oid:
        url, params = f"{API}/cards/search", {"q": f"oracleid:{oid} game:paper", "unique": "prints",
                                               "order": "released", "dir": "desc"}
    else:
        url, params = card["prints_search_uri"], None
    out = []
    while url and len(out) < limit:
        try:
            data = _api_get(url, params)
        except ScryfallError:
            if out:
                break
            if params:  # z. B. nur digital gedruckt: ohne Filter erneut
                url, params = card["prints_search_uri"], None
                continue
            raise
        out.extend(data.get("data", []))
        url, params = (data.get("next_page") if data.get("has_more") else None), None
    return out


def print_thumb(card: dict, face_index: int = 0) -> str:
    """Kleines Vorschaubild eines Drucks (gecacht)."""
    faces = card_faces(card)
    f = faces[min(face_index, len(faces) - 1)]
    return download_image(f["image_uris"]["small"], _cache_name(card, f["face"], "small"))


def entry_from_print(card: dict, old: CardEntry) -> CardEntry:
    """Neuer Eintrag aus einem anderen Druck; Einstellungen und eigenes Artwork bleiben erhalten."""
    es = entries_from_card(card)
    n = es[min(old.info.get("face_index", 0) or 0, len(es) - 1)]
    for f in ("custom_art", "mode", "zoom", "off_x", "off_y", "copies", "flip_h", "rotate", "board",
              "custom_name", "frame_style", "plate_alpha", "border"):
        setattr(n, f, getattr(old, f))
    n.info["user_print"] = True
    return n


TOKEN_COLORS = ["W", "U", "B", "R", "G"]


def token_base(info: dict) -> str:
    """Kartenbild eines eigenen Tokens: Platzhalter-Bild in Rahmenfarbe mit Full-Art-Rahmen."""
    import hashlib
    key = hashlib.sha1(json.dumps(info, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
    path = os.path.join(CACHE_DIR, f"token_{key}.png")
    if os.path.exists(path):
        return path
    fc = frame.frame_color(info)
    W, H = frame.W, frame.H
    img = frame._gradient((W, H), frame._mix(fc, (255, 255, 255), 0.25), frame._mix(fc, (0, 0, 0), 0.55))
    img = img.convert("RGBA")
    d = ImageDraw.Draw(img)
    f = frame.font("sans", 30)
    d.text((W / 2, H * 0.36), "Drop your artwork here", font=f, fill=(255, 255, 255, 150), anchor="mm")
    img.alpha_composite(frame.build_overlay(info, "dark", 170, True))
    img.convert("RGB").save(path, "PNG")
    return path


def make_token(name: str, colors: list, type_line: str, power: str, toughness: str, text: str,
               old: CardEntry | None = None) -> CardEntry:
    """Eigener Token (oder geänderter, wenn old übergeben wird)."""
    info = {"name": name.strip() or "Token", "type_line": type_line.strip() or "Token","oracle_text": text.strip(),
            "colors": [c for c in TOKEN_COLORS if c in colors], "mana_cost": "", "rarity": "common",
            "power": power.strip() or None, "toughness": toughness.strip() or None,
            "custom_token": True, "special": False, "face_index": 0}
    if info["power"] is None or info["toughness"] is None:
        info["power"] = info["toughness"] = None
    e = CardEntry.from_json(old.to_json()) if old else CardEntry(name="", mode="frame", board="token")
    e.name, e.info, e.set_code, e.number, e.scryfall_uri = info["name"], info, "", "", ""
    e.image_path = token_base(info)
    e.art_box = (0, 0, frame.W, frame.H)
    e.art_windows, e.auto_box, e.auto_windows = [], list(e.art_box), []
    return e


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #
def clamp_offsets(entry: CardEntry, box_w: int, box_h: int, art_w: int, art_h: int):
    """Begrenzt die Verschiebung so, dass das Artwork die Box immer füllt."""
    entry.zoom = min(MAX_ZOOM, max(1.0, entry.zoom))
    s = max(box_w / art_w, box_h / art_h) * entry.zoom
    sw, sh = art_w * s, art_h * s
    max_x = (sw - box_w) / 2 / box_w
    max_y = (sh - box_h) / 2 / box_h
    entry.off_x = min(max_x, max(-max_x, entry.off_x))
    entry.off_y = min(max_y, max(-max_y, entry.off_y))
    return s


def _border_color(base: Image.Image) -> tuple:
    W, H = base.size
    strip = np.asarray(base.crop((4, int(H * 0.3), 14, int(H * 0.7))).convert("RGBA"))
    opaque = strip[strip[..., 3] > 250][:, :3]
    if len(opaque) == 0:
        return (0, 0, 0)
    return tuple(int(v) for v in np.median(opaque, axis=0))


MAX_ZOOM = 6.0


def target_box(entry: CardEntry) -> tuple:
    """Bereich (x, y, w, h) im Kartenbild, den das eigene Artwork füllt."""
    if entry.mode in ("full", "frame"):
        W, H = entry.base().size
        return (0, 0, W, H)
    return tuple(int(v) for v in entry.art_box)


def art_placement(entry: CardEntry, small: bool = False):
    """Position des (skalierten) Artworks in Kartenpixeln: (art, scale, left, top, box)."""
    art = entry.art(small=small)
    if art is None:
        return None
    full = entry.art()
    bx, by, bw, bh = target_box(entry)
    s_full = clamp_offsets(entry, bw, bh, full.width, full.height)
    s = s_full * full.width / art.width  # Maßstab bezogen auf das verwendete Bild
    left = bx + bw / 2 - art.width * s / 2 + entry.off_x * bw
    top = by + bh / 2 - art.height * s / 2 + entry.off_y * bh
    return art, s, left, top, (bx, by, bw, bh)


def render_card(entry: CardEntry, fast: bool = False, scale: float = 1.0) -> Image.Image:
    """Fertiges Kartenbild (RGB). scale < 1 rendert direkt verkleinert (für die Vorschau)."""
    base = entry.base_scaled(scale)
    result = base.convert("RGB")
    pl = art_placement(entry, small=fast)
    if pl is None:
        return _finish(entry, result)
    art, s, left, top, (bx, by, bw, bh) = pl
    if bw <= 0 or bh <= 0:
        return _finish(entry, result)
    # Zielbox in Ausgabepixeln
    k = base.width / entry.base().width
    ox0, oy0 = round(bx * k), round(by * k)
    ox1, oy1 = round((bx + bw) * k), round((by + bh) * k)
    if ox1 - ox0 < 1 or oy1 - oy0 < 1:
        return _finish(entry, result)
    # Entsprechender Ausschnitt im Quellbild
    src = ((ox0 / k - left) / s, (oy0 / k - top) / s, (ox1 / k - left) / s, (oy1 / k - top) / s)
    src = (max(0.0, src[0]), max(0.0, src[1]), min(float(art.width), src[2]), min(float(art.height), src[3]))
    resample = Image.BILINEAR if fast else Image.LANCZOS
    piece = art.resize((ox1 - ox0, oy1 - oy0), resample=resample, box=src)
    if entry.mode == "box" and entry.art_windows:
        # nur durch die einzelnen Bildfenster sichtbar (Split-Karten)
        mask = Image.new("L", piece.size, 0)
        md = ImageDraw.Draw(mask)
        for wx, wy, ww, wh in entry.art_windows:
            md.rectangle((round(wx * k) - ox0, round(wy * k) - oy0,
                          round((wx + ww) * k) - ox0 - 1, round((wy + wh) * k) - oy0 - 1), fill=255)
        result.paste(piece, (ox0, oy0), mask)
    else:
        result.paste(piece, (ox0, oy0))
    if entry.mode == "frame":
        result = Image.alpha_composite(result.convert("RGBA"), frame_overlay(entry, result.size)).convert("RGB")
    return _finish(entry, result)


PROXY_MARK = True  # Hinweis „PROXY – NOT FOR SALE“ unten rechts im Rand


def _finish(entry: CardEntry, img: Image.Image) -> Image.Image:
    """Neuer Name (Modus Bildfeld / ohne eigenes Bild) und Proxy-Hinweis."""
    if entry.custom_name and entry.mode != "frame" and not (entry.custom_art and entry.mode == "full"):
        ov = rename_overlay(entry, img.size)
        if ov is not None:
            img = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    if PROXY_MARK:
        frame.draw_proxy_mark(img, on_art=bool(entry.custom_art and entry.mode == "full"
                                              or (entry.mode == "frame" and entry.custom_art
                                                  and not entry.border)))
    return img


def title_bar(entry: CardEntry) -> tuple | None:
    """Findet die Titelleiste über dem Bildfeld (für das Umbenennen im Modus „Nur Bildfeld“)."""
    if getattr(entry, "_title_bar_key", None) == (entry.image_path, tuple(entry.art_box)):
        return entry._title_bar
    base = entry.base()
    W, H = base.size
    res = None
    if H > W and not entry.art_windows:
        A = np.asarray(base.convert("RGB"), dtype=np.float32)
        ax, ay = int(entry.art_box[0]), int(entry.art_box[1])
        a, b = int(W * 0.25), int(W * 0.55)
        rows = [r for r in range(12, max(13, ay - 2)) if _line_score(A, 0, r, r + 1, a, b) >= 60]
        best = None
        for i, r1 in enumerate(rows):  # Paar aus Ober- und Unterkante mit passender Höhe, nah am Bildfeld
            for r2 in rows[i + 1:]:
                hgt = r2 - r1
                if 40 <= hgt <= 80 and ay - r2 < 45:
                    if best is None or r2 > best[1] or (r2 == best[1] and r1 < best[0]):
                        best = (r1, r2)
        if best:
            res = (round(W * 0.055), best[0] + 1, round(W * 0.945), best[1] + 1)
        else:
            res = (round(W * 0.055), max(20, ay - 74), round(W * 0.945), max(60, ay - 16))
    entry._title_bar = res
    entry._title_bar_key = (entry.image_path, tuple(entry.art_box))
    return res


def rename_overlay(entry: CardEntry, size: tuple) -> Image.Image | None:
    bar = title_bar(entry)
    if not bar:
        return None
    base = entry.base()
    key = ("rename", entry.image_path, entry.custom_name, bar, json.dumps(entry.info, sort_keys=True))
    with _overlay_lock:
        full = _overlay_cache.get(key)
        if full is None:
            full = frame.rename_bar(base, bar, entry.info or {"name": entry.name}, entry.custom_name)
            if len(_overlay_cache) > 40:
                _overlay_cache.clear()
            _overlay_cache[key] = full
        if full.size == tuple(size):
            return full
        skey = key + tuple(size)
        sc = _scaled_cache.get(skey)
        if sc is None:
            sc = full.resize(size, Image.LANCZOS)
            _scaled_put(skey, sc)
        return sc


_overlay_cache: dict = {}
_scaled_cache: dict = {}  # verkleinerte Fassungen; beim Ändern der Fenstergröße nur wenige behalten


def _scaled_put(key, img):
    while len(_scaled_cache) >= 12:
        _scaled_cache.pop(next(iter(_scaled_cache)))
    _scaled_cache[key] = img
_overlay_lock = threading.Lock()


def frame_overlay(entry: CardEntry, size: tuple) -> Image.Image:
    """Nachgebauter Full-Art-Rahmen (Text, Flächen, Rand) in der gewünschten Größe, gecacht."""
    info = dict(entry.info or {"name": entry.name})
    if entry.custom_name:
        info["display_name"] = entry.custom_name
    info_key = json.dumps(info, sort_keys=True, ensure_ascii=False)
    key = (info_key, entry.frame_style, int(entry.plate_alpha), bool(entry.border))
    with _overlay_lock:
        full = _overlay_cache.get(key)
        if full is None:
            full = frame.build_overlay(info, entry.frame_style,
                                       int(entry.plate_alpha), bool(entry.border))
            if len(_overlay_cache) > 40:
                _overlay_cache.clear()
            _overlay_cache[key] = full
        if full.size == tuple(size):
            return full
        skey = key + tuple(size)
        sc = _scaled_cache.get(skey)
        if sc is None:
            sc = full.resize(size, Image.LANCZOS)
            _scaled_put(skey, sc)
        return sc


def add_bleed(img: Image.Image, px: int) -> Image.Image:
    if px <= 0:
        return img
    arr = np.asarray(img)
    return Image.fromarray(np.pad(arr, ((px, px), (px, px), (0, 0)), mode="edge"))


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #
PAGE_SIZES = {"A4": A4, "Letter": LETTER, "A3": (297 * mm, 420 * mm)}
MIN_MARGIN_MM = 3.0


def layout(page: str, bleed_mm: float, gap_mm: float):
    pw, ph = PAGE_SIZES[page]
    pw_mm, ph_mm = pw / mm, ph / mm
    cw, ch = CARD_W_MM + 2 * bleed_mm, CARD_H_MM + 2 * bleed_mm
    cols = int((pw_mm - 2 * MIN_MARGIN_MM + gap_mm) // (cw + gap_mm))
    rows = int((ph_mm - 2 * MIN_MARGIN_MM + gap_mm) // (ch + gap_mm))
    return max(cols, 0), max(rows, 0), pw_mm, ph_mm, cw, ch


CUT_STYLES = {"solid": "Solid", "dashed": "Dashed", "dotted": "Dotted"}


def page_plan(entries: list[CardEntry], page: str, bleed_mm: float, gap_mm: float) -> dict:
    """Seitenaufteilung: je Seite eine Liste (Karte, x_mm, y_mm von oben) der Kartenecke inkl. Beschnitt."""
    cols, rows, pw_mm, ph_mm, cw, ch = layout(page, bleed_mm, gap_mm)
    if cols < 1 or rows < 1:
        raise ValueError("With these settings no card fits on the page.")
    per = cols * rows
    x0 = (pw_mm - (cols * cw + (cols - 1) * gap_mm)) / 2
    y0 = (ph_mm - (rows * ch + (rows - 1) * gap_mm)) / 2
    items = [e for e in entries for _ in range(max(0, int(e.copies)))]
    pages = []
    for p in range(0, len(items), per):
        pages.append([(e, x0 + (i % cols) * (cw + gap_mm), y0 + (i // cols) * (ch + gap_mm))
                      for i, e in enumerate(items[p:p + per])])
    return {"cols": cols, "rows": rows, "pw": pw_mm, "ph": ph_mm, "cw": cw, "ch": ch, "x0": x0, "y0": y0,
            "gap": gap_mm, "bleed": bleed_mm, "pages": pages}


def cut_segments(plan: dict, n: int, marks: bool, lines: bool):
    """Schnittmarken am Rand (schwarz) und Schnittlinien quer über die Karten, als Strecken in mm (y von oben)."""
    cols, cw, ch, gap, bleed = plan["cols"], plan["cw"], plan["ch"], plan["gap"], plan["bleed"]
    x0, y0, pw, ph = plan["x0"], plan["y0"], plan["pw"], plan["ph"]
    used_rows, used_cols = (n + cols - 1) // cols, min(cols, n)
    gl, gt = x0, y0
    gr = x0 + used_cols * cw + (used_cols - 1) * gap
    gb = y0 + used_rows * ch + (used_rows - 1) * gap
    xs, ys = set(), set()
    for col in range(used_cols):
        left = x0 + col * (cw + gap) + bleed
        xs.update({round(left, 4), round(left + CARD_W_MM, 4)})
    for row in range(used_rows):
        top = y0 + row * (ch + gap) + bleed
        ys.update({round(top, 4), round(top + CARD_H_MM, 4)})
    mk, ln = [], []
    if marks:
        tl, bl = min(6.0, gt - 0.5), min(6.0, ph - gb - 0.5)
        ll, rl = min(6.0, gl - 0.5), min(6.0, pw - gr - 0.5)
        for x in sorted(xs):
            if tl > 0.5:
                mk.append((x, gt - 0.5 - tl, x, gt - 0.5))
            if bl > 0.5:
                mk.append((x, gb + 0.5, x, gb + 0.5 + bl))
        for y in sorted(ys):
            if ll > 0.5:
                mk.append((gl - 0.5 - ll, y, gl - 0.5, y))
            if rl > 0.5:
                mk.append((gr + 0.5, y, gr + 0.5 + rl, y))
    if lines:  # nur so weit, wie Karten liegen (letzte Reihe kann kürzer sein)
        for row in range(used_rows):
            cnt = min(cols, n - row * cols)
            right = x0 + cnt * cw + (cnt - 1) * gap
            top = y0 + row * (ch + gap) + bleed
            ln += [(gl, top, right, top), (gl, top + CARD_H_MM, right, top + CARD_H_MM)]
        for col in range(used_cols):
            cnt = (n - col + cols - 1) // cols
            bottom = y0 + cnt * ch + (cnt - 1) * gap
            left = x0 + col * (cw + gap) + bleed
            ln += [(left, gt, left, bottom), (left + CARD_W_MM, gt, left + CARD_W_MM, bottom)]
    return mk, ln


def _hex_rgb(col: str) -> tuple:
    col = (col or "#ffffff").lstrip("#")
    try:
        return tuple(int(col[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return (255, 255, 255)


def export_pdf(entries: list[CardEntry], path: str, page: str = "A4", bleed_mm: float = 1.0,
               gap_mm: float = 0.0, cut_marks: bool = True, lossless: bool = False,
               progress=None, cut_lines: bool = False, cut_color: str = "#ffffff",
               cut_style: str = "dashed") -> int:
    plan = page_plan(entries, page, bleed_mm, gap_mm)
    if not plan["pages"]:
        raise ValueError("No cards to export.")
    ph_mm, cw, ch = plan["ph"], plan["cw"], plan["ch"]
    total = sum(len(p) for p in plan["pages"])

    c = pdfcanvas.Canvas(path, pagesize=PAGE_SIZES[page])
    c.setTitle("MTG Proxies")
    c.setCreator(APP_NAME)
    rendered: dict[int, ImageReader] = {}
    done = 0

    def stroke(segs):
        for x1, y1, x2, y2 in segs:
            c.line(x1 * mm, (ph_mm - y1) * mm, x2 * mm, (ph_mm - y2) * mm)

    for chunk in plan["pages"]:
        for e, x, y_top in chunk:
            key = id(e)
            if key not in rendered:
                img = render_card(e)
                bleed_px = round(bleed_mm / CARD_W_MM * img.width)
                img = add_bleed(img, bleed_px)
                buf = io.BytesIO()
                if lossless:
                    img.save(buf, "PNG", optimize=False)
                else:
                    img.save(buf, "JPEG", quality=95, subsampling=0, dpi=(300, 300))
                buf.seek(0)
                rendered[key] = ImageReader(buf)
            c.drawImage(rendered[key], x * mm, (ph_mm - y_top - ch) * mm, cw * mm, ch * mm)
            done += 1
            if progress:
                progress(done, total)

        mk, ln = cut_segments(plan, len(chunk), cut_marks, cut_lines)
        if ln:
            r, g, b = _hex_rgb(cut_color)
            c.saveState()
            c.setStrokeColorRGB(r / 255, g / 255, b / 255)
            if cut_style == "dotted":
                c.setLineWidth(0.9)
                c.setLineCap(1)
                c.setDash([0.01, 2.6])
            else:
                c.setLineWidth(0.5)
                c.setDash([4, 3] if cut_style == "dashed" else [])
            stroke(ln)
            c.restoreState()
        if mk:
            c.setLineWidth(0.25)
            c.setStrokeColorRGB(0, 0, 0)
            c.setDash([])
            stroke(mk)
        c.showPage()
    c.save()
    return len(plan["pages"])


def _pil_segment(draw, seg, k, col, style, width):
    """Strecke (mm) mit Linienart auf ein PIL-Bild zeichnen; k = Pixel pro mm."""
    x1, y1, x2, y2 = [v * k for v in seg]
    length = max(abs(x2 - x1), abs(y2 - y1))
    if style == "solid" or length < 1:
        draw.line((x1, y1, x2, y2), fill=col, width=width)
        return
    dx, dy = (x2 - x1) / length, (y2 - y1) / length
    if style == "dotted":
        step, r = 0.92 * k, max(0.6, width * 0.75)
        t = 0.0
        while t <= length:
            cx, cy = x1 + dx * t, y1 + dy * t
            draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col)
            t += max(2.0, step)
        return
    on, off = max(2.0, 1.41 * k), max(1.5, 1.06 * k)
    t = 0.0
    while t < length:
        e = min(length, t + on)
        draw.line((x1 + dx * t, y1 + dy * t, x1 + dx * e, y1 + dy * e), fill=col, width=width)
        t = e + off


def render_page_preview(entries: list[CardEntry], page: str, bleed_mm: float, gap_mm: float, cut_marks: bool,
                        cut_lines: bool, cut_color: str, cut_style: str, page_index: int, px_per_mm: float,
                        card_image):
    """Druckvorschau einer PDF-Seite. card_image(entry, w_px, h_px) liefert das Kartenbild inkl. Beschnitt.
    Rückgabe: (Bild, [(Karte, x, y, w, h) in Pixeln], Seitenzahl)."""
    plan = page_plan(entries, page, bleed_mm, gap_mm)
    k = px_per_mm
    img = Image.new("RGB", (max(1, round(plan["pw"] * k)), max(1, round(plan["ph"] * k))), (255, 255, 255))
    n_pages = len(plan["pages"])
    if not n_pages:
        return img, [], 0
    chunk = plan["pages"][max(0, min(page_index, n_pages - 1))]
    cw, ch = round(plan["cw"] * k), round(plan["ch"] * k)
    rects = []
    for e, x, y in chunk:
        px, py = round(x * k), round(y * k)
        img.paste(card_image(e, cw, ch), (px, py))
        rects.append((e, px, py, cw, ch))
    draw = ImageDraw.Draw(img)
    mk, ln = cut_segments(plan, len(chunk), cut_marks, cut_lines)
    lw = max(1, round(0.18 * k))
    for s in ln:
        _pil_segment(draw, s, k, _hex_rgb(cut_color), cut_style, lw + (1 if cut_style == "dotted" else 0))
    for s in mk:
        _pil_segment(draw, s, k, (0, 0, 0), "solid", max(1, round(0.09 * k)))
    return img, rects, n_pages


# --------------------------------------------------------------------------- #
# Deck-Import (Moxfield, Archidekt, Textlisten)
# --------------------------------------------------------------------------- #
BOARD_LABELS = {"commander": "Commander", "main": "Main deck", "side": "Sideboard", "maybe": "Maybeboard",
                "token": "Tokens"}
BASIC_LANDS = {"Plains", "Island", "Swamp", "Mountain", "Forest", "Wastes",
               "Snow-Covered Plains", "Snow-Covered Island", "Snow-Covered Swamp",
               "Snow-Covered Mountain", "Snow-Covered Forest"}


@dataclass
class DeckLine:
    qty: int
    name: str
    board: str  # commander | main | side | maybe
    scryfall_id: str | None = None
    set_code: str | None = None
    number: str | None = None


def is_deck_url(text: str) -> bool:
    return bool(re.search(r"(moxfield\.com/decks/|archidekt\.com/decks/)", text, re.I))


def _plain_get(url: str) -> dict:
    r = None
    for attempt in range(3):  # kurze Serverfehler (5xx) abfangen
        try:
            r = _session.get(url, timeout=30)
        except requests.RequestException as e:
            if attempt == 2:
                raise ScryfallError(f"Network error: {e}") from e
            time.sleep(1.5 * (attempt + 1))
            continue
        if r.status_code < 500:
            break
        time.sleep(1.5 * (attempt + 1))
    if r.status_code == 404:
        raise ScryfallError("Deck not found (private or deleted?).")
    if r.status_code != 200:
        raise ScryfallError(f"Deck could not be loaded (HTTP {r.status_code}).")
    return r.json()


def fetch_deck(url: str) -> tuple[str, list[DeckLine]]:
    """Lädt eine Deckliste von Moxfield oder Archidekt."""
    m = re.search(r"moxfield\.com/decks/([A-Za-z0-9_\-]+)", url)
    if m:
        j = _plain_get(f"https://api2.moxfield.com/v3/decks/all/{m.group(1)}")
        bmap = {"commanders": "commander", "companions": "commander", "mainboard": "main",
                "sideboard": "side", "maybeboard": "maybe", "signatureSpells": "main"}
        lines = []
        for bname, board in (j.get("boards") or {}).items():
            target = bmap.get(bname)
            if not target:
                continue
            for item in (board.get("cards") or {}).values():
                c = item.get("card") or {}
                lines.append(DeckLine(int(item.get("quantity", 1)), c.get("name", "?"), target,
                                      c.get("scryfall_id"), c.get("set"), c.get("cn")))
        return j.get("name", "Moxfield deck"), lines

    m = re.search(r"archidekt\.com/(?:api/)?decks/(\d+)", url)
    if m:
        j = _plain_get(f"https://archidekt.com/api/decks/{m.group(1)}/")
        included = {c["name"]: c.get("includedInDeck", True) for c in j.get("categories") or []}
        lines = []
        for item in j.get("cards") or []:
            if item.get("deletedAt"):
                continue
            cats = item.get("categories") or []
            if "Commander" in cats:
                board = "commander"
            elif "Sideboard" in cats:
                board = "side"
            elif "Maybeboard" in cats or (cats and not any(included.get(c, True) for c in cats)):
                board = "maybe"
            else:
                board = "main"
            c = item.get("card") or {}
            ed = c.get("edition") or {}
            name = (c.get("oracleCard") or {}).get("name") or c.get("displayName") or "?"
            lines.append(DeckLine(int(item.get("quantity", 1)), name, board, c.get("uid"),
                                  ed.get("editioncode"), c.get("collectorNumber")))
        return j.get("name", "Archidekt deck"), lines

    raise ScryfallError("Only links from moxfield.com/decks/… or archidekt.com/decks/… are supported.")


_LINE_RE = re.compile(
    r"^\s*(?:(\d+)\s*[xX×]?\s+)?(.+?)(?:\s+[\(\[]([A-Za-z0-9]{2,6})[\)\]](?:\s+([0-9A-Za-z★\-]+))?)?"
    r"(?:\s+\*[A-Za-z]+\*)*\s*$")


def parse_text_line(line: str) -> tuple[int, str, str | None, str | None] | None:
    """'4 Lightning Bolt (2XM) 129' → (4, 'Lightning Bolt', '2xm', '129'). Links bleiben unverändert."""
    s = line.strip()
    if not s or s.startswith(("//", "#")) or s.rstrip(":").lower() in {
            "deck", "sideboard", "commander", "maybeboard", "companion", "mainboard"}:
        return None
    if "://" in s or "scryfall.com" in s:
        return 1, s, None, None
    m = _LINE_RE.match(s)
    if not m:
        return 1, s, None, None
    qty = int(m.group(1)) if m.group(1) else 1
    return qty, m.group(2).strip(), (m.group(3) or "").lower() or None, m.group(4)


def fetch_collection(lines: list[DeckLine]) -> list[tuple[DeckLine, dict | None]]:
    """Holt Kartendaten in Blöcken zu 75 über /cards/collection."""
    def ident(l: DeckLine):
        if l.scryfall_id:
            return {"id": l.scryfall_id}
        if l.set_code and l.number:
            return {"set": l.set_code, "collector_number": l.number}
        return {"name": l.name}

    out = []
    for i in range(0, len(lines), 75):
        chunk = lines[i:i + 75]
        global _last_api_call
        with _api_lock:
            wait = 0.11 - (time.time() - _last_api_call)
            if wait > 0:
                time.sleep(wait)
            _last_api_call = time.time()
        try:
            r = _session.post(f"{API}/cards/collection", json={"identifiers": [ident(l) for l in chunk]},
                              timeout=60)
            data = r.json()
        except (requests.RequestException, ValueError) as e:
            raise ScryfallError(f"Scryfall error: {e}") from e
        if r.status_code != 200:
            raise ScryfallError(data.get("details", f"HTTP {r.status_code}"))
        found = data.get("data", [])
        # Zuordnung: Scryfall liefert gefundene Karten in Reihenfolge, nicht gefundene separat
        missing = data.get("not_found", [])
        fi = 0
        for l in chunk:
            if ident(l) in missing:
                out.append((l, None))
            else:
                out.append((l, found[fi] if fi < len(found) else None))
                fi += 1
    return out


def token_lines(cards: list[dict]) -> list[DeckLine]:
    """Tokens, die von den Karten erzeugt werden (Scryfall all_parts, component=token)."""
    own = {c.get("id") for c in cards}
    seen, out = set(), []
    for c in cards:
        for p in c.get("all_parts") or []:
            if p.get("component") == "token" and p.get("id") not in own and p.get("id") not in seen:
                seen.add(p["id"])
                out.append(DeckLine(1, p.get("name", "Token"), "token", p["id"]))
    return out


def entries_from_lines(lines: list[DeckLine], include_backs: bool = True, progress=None,
                       include_tokens: bool = False) -> tuple[list[CardEntry], list[str]]:
    """Lädt Bilder parallel und erzeugt Einträge in Deck-Reihenfolge (Tokens am Ende)."""
    resolved = fetch_collection(lines)
    errors = [f"{l.name}: not found" for l, c in resolved if c is None]
    jobs = [(l, c) for l, c in resolved if c is not None]
    if include_tokens:
        tl = token_lines([c for _, c in jobs])
        if tl:
            known = set()
            for l, c in fetch_collection(tl):
                key = (c or {}).get("oracle_id") or l.name
                if c is not None and key not in known:  # gleicher Token aus verschiedenen Sets nur einmal
                    known.add(key)
                    jobs.append((l, c))
            jobs[len(jobs) - len(known):] = sorted(jobs[len(jobs) - len(known):], key=lambda lc: lc[1]["name"])
    done = [0]
    lock = threading.Lock()

    def work(lc):
        l, c = lc
        try:
            es = entries_from_card(c)
        except Exception as e:  # noqa: BLE001
            return l, [], str(e)
        finally:
            with lock:
                done[0] += 1
                if progress:
                    progress(done[0], len(jobs))
        if not include_backs:
            es = es[:1]
        for e in es:
            e.copies = l.qty
            e.board = l.board
            e._src_idx = getattr(l, "idx", None)
        return l, es, None

    out = []
    with ThreadPoolExecutor(max_workers=6) as ex:
        for l, es, err in ex.map(work, jobs):
            if err:
                errors.append(f"{l.name}: {err}")
            out.extend(es)
    return out, errors


# --------------------------------------------------------------------------- #
# Projekt speichern / laden
# --------------------------------------------------------------------------- #
APP_DIR = os.path.dirname(CACHE_DIR)
SESSIONS_DIR = os.path.join(APP_DIR, "sessions")
SETTINGS_FILE = os.path.join(APP_DIR, "settings.json")
os.makedirs(SESSIONS_DIR, exist_ok=True)


def load_settings() -> dict:
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(**kw):
    s = load_settings()
    s.update(kw)
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SETTINGS_FILE)


def _file_hash(path: str) -> str:
    import hashlib
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _store_art(entries: list[CardEntry], art_dir: str):
    """Kopiert eigene Bilder in den Sitzungsordner, damit sie unabhängig vom Original erhalten bleiben."""
    import shutil
    os.makedirs(art_dir, exist_ok=True)
    art_dir_n = os.path.normcase(os.path.abspath(art_dir))
    for e in entries:
        p = e.custom_art
        if not p or not os.path.exists(p):
            continue
        if os.path.normcase(os.path.dirname(os.path.abspath(p))) == art_dir_n:
            continue
        dst = os.path.join(art_dir, _file_hash(p) + os.path.splitext(p)[1].lower())
        if not os.path.exists(dst):
            shutil.copy2(p, dst)
        e.custom_art = dst


def new_session_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"


def save_session(session_id: str, name: str, entries: list[CardEntry], settings: dict) -> str:
    """Speichert eine Sitzung (Kartenliste, Einstellungen, Kopien der eigenen Bilder)."""
    d = os.path.join(SESSIONS_DIR, session_id)
    _store_art(entries, os.path.join(d, "art"))
    data = {"version": 2, "name": name, "updated": time.time(), "settings": settings,
            "cards": [e.to_json() for e in entries]}
    tmp = os.path.join(d, "session.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(d, "session.json"))
    return d


def list_sessions() -> list[dict]:
    out = []
    for sid in os.listdir(SESSIONS_DIR):
        p = os.path.join(SESSIONS_DIR, sid, "session.json")
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        cards = data.get("cards", [])
        out.append({"id": sid, "name": data.get("name", sid), "updated": data.get("updated", 0),
                    "entries": len(cards), "cards": sum(int(c.get("copies", 1)) for c in cards),
                    "art": sum(1 for c in cards if c.get("custom_art"))})
    out.sort(key=lambda s: s["updated"], reverse=True)
    return out


def load_session(session_id: str) -> tuple[list[CardEntry], dict, str]:
    with open(os.path.join(SESSIONS_DIR, session_id, "session.json"), encoding="utf-8") as f:
        data = json.load(f)
    return ([CardEntry.from_json(d) for d in data.get("cards", [])], data.get("settings", {}),
            data.get("name", session_id))


def rename_session(session_id: str, name: str):
    p = os.path.join(SESSIONS_DIR, session_id, "session.json")
    with open(p, encoding="utf-8") as f:
        data = json.load(f)
    data["name"] = name
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def delete_session(session_id: str):
    import shutil
    shutil.rmtree(os.path.join(SESSIONS_DIR, session_id), ignore_errors=True)


def ensure_card_images(entries: list[CardEntry]):
    """Fehlende Scryfall-Bilder (z. B. nach Leeren des Caches) neu laden."""
    for e in entries:
        if e.info.get("custom_token"):
            if not os.path.exists(e.image_path):
                e.image_path = token_base(e.info)
            continue
        if not os.path.exists(e.image_path):
            card = resolve_card(f"https://scryfall.com/card/{e.set_code}/{e.number}")
            faces = card_faces(card)
            face = next((f for f in faces if f["name"] == e.name), faces[0])
            e.image_path = download_image(face["image_uris"]["png"], _cache_name(card, face["face"], "png"))


def save_project(entries: list[CardEntry], settings: dict, path: str):
    """Exportiert eine Sitzung als eine Datei (.mtgproxy = ZIP mit Kartenliste und eigenen Bildern)."""
    import zipfile
    cards = []
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for e in entries:
            d = e.to_json()
            if e.custom_art and os.path.exists(e.custom_art):
                arc = "art/" + _file_hash(e.custom_art) + os.path.splitext(e.custom_art)[1].lower()
                if arc not in z.namelist():
                    z.write(e.custom_art, arc)
                d["custom_art"] = arc
            d["image_path"] = ""
            cards.append(d)
        z.writestr("project.json", json.dumps({"version": 2, "settings": settings, "cards": cards},
                                              ensure_ascii=False, indent=1))


def load_project(path: str) -> tuple[list[CardEntry], dict]:
    """Lädt eine .mtgproxy-Datei (ZIP, oder ältere reine JSON-Datei)."""
    import zipfile
    if zipfile.is_zipfile(path):
        target = os.path.join(APP_DIR, "imported", _file_hash(path))
        with zipfile.ZipFile(path) as z:
            data = json.loads(z.read("project.json").decode("utf-8"))
            for n in z.namelist():
                if n.startswith("art/") and ".." not in n:
                    z.extract(n, target)
        for d in data.get("cards", []):
            if (d.get("custom_art") or "").startswith("art/"):
                d["custom_art"] = os.path.join(target, *d["custom_art"].split("/"))
    else:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    return [CardEntry.from_json(d) for d in data.get("cards", [])], data.get("settings", {})
