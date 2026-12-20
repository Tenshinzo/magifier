"""Kernlogik: Scryfall-Abruf, Karten-Rendering mit eigenem Artwork, PDF-Export."""
from __future__ import annotations

import io
import json
import math
import os
import re
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, fields

import numpy as np

import frame
import requests
from PIL import Image, ImageChops, ImageDraw
from reportlab.lib.pagesizes import A4, LETTER
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as pdfcanvas

APP_NAME = "Magifier"
APP_TITLE = "Magifier"
APP_VERSION = "1.2.4"
GITHUB_REPO = "Tenshinzo/magifier"
USER_AGENT = "Magifier/1.2"
API = "https://api.scryfall.com"

CARD_W_MM = 63.0
CARD_H_MM = 88.0
MPC_BLEED_MM = 3.175  # 1/8 Zoll, üblicher Beschnitt bei Druckdiensten wie MakePlayingCards
ART_BOX_GROW = 2  # Pixel, um die die Box erweitert wird, falls keine Rahmenkante gefunden wird

if sys.platform == "win32":
    _LOCAL = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
elif sys.platform == "darwin":
    _LOCAL = os.path.expanduser("~/Library/Application Support")
else:
    _LOCAL = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
APP_DIR = os.path.join(_LOCAL, APP_NAME)
OLD_APP_DIR = os.path.join(_LOCAL, "MTGProxyBuilder")  # Datenordner vor der Umbenennung


def _migrate_old_dir():
    """Sitzungen, Einstellungen und Cache aus dem alten Ordner übernehmen (einmalig)."""
    if os.path.isdir(APP_DIR) or not os.path.isdir(OLD_APP_DIR):
        return
    try:
        os.rename(OLD_APP_DIR, APP_DIR)
    except OSError:  # z. B. alte Version läuft noch: kopieren statt verschieben
        import shutil
        try:
            shutil.copytree(OLD_APP_DIR, APP_DIR, dirs_exist_ok=True)
        except (OSError, shutil.Error):
            pass


def migrate_path(p):
    """Pfade aus gespeicherten Sitzungen auf den neuen Ordner umbiegen."""
    if isinstance(p, str) and p[:len(OLD_APP_DIR) + 1].lower() == (OLD_APP_DIR + os.sep).lower():
        return APP_DIR + p[len(OLD_APP_DIR):]
    return p


_migrate_old_dir()
CACHE_DIR = os.path.join(APP_DIR, "cache")
os.makedirs(CACHE_DIR, exist_ok=True)

def _retrying_adapter() -> requests.adapters.HTTPAdapter:
    """Abgebrochene Verbindungen (z. B. „Remote end closed connection without response“, wenn der Server eine
    ruhende Keep-alive-Verbindung schließt) automatisch mit kurzer Pause neu versuchen. HTTP-Statuscodes
    wie 429 behandeln die Aufrufer selbst."""
    from urllib3.util.retry import Retry
    retry = Retry(total=4, connect=4, read=4, other=2, status=0, backoff_factor=0.4,
                  allowed_methods=None, raise_on_status=False)
    return requests.adapters.HTTPAdapter(max_retries=retry, pool_maxsize=16)


_session = requests.Session()
_session.mount("https://", _retrying_adapter())
_session.mount("http://", _retrying_adapter())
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
        raise ScryfallError("Could not reach Scryfall, even after several attempts. Please check your internet "
                            f"connection and try again.\n\nDetails: {e}") from e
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

    if "gatherer.wizards.com" in q.lower():
        return _resolve_gatherer(q)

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


# Alte Gatherer-Setkürzel, die bei Scryfall anders heißen
_GATHERER_SETS = {"1e": "lea", "2e": "leb", "2u": "2ed", "3e": "3ed", "4e": "4ed", "5e": "5ed", "6e": "6ed",
                  "7e": "7ed", "an": "arn", "aq": "atq", "lg": "leg", "dk": "drk", "fe": "fem", "ia": "ice",
                  "hm": "hml", "al": "all", "mi": "mir", "vi": "vis", "wl": "wth", "te": "tmp", "st": "sth",
                  "ex": "exo", "uz": "usg", "gu": "ulg", "cg": "uds", "mm": "mmq", "ne": "nem", "pr": "pcy",
                  "in": "inv", "ps": "pls", "ap": "apc", "od": "ody", "po": "por", "p2": "p02", "pk": "ptk",
                  "ch": "chr", "ug": "ugl"}


def _resolve_gatherer(q: str) -> dict:
    """Gatherer-Links: neues Format …/SET/en-us/NUMMER/name, altes …Details.aspx?multiverseid=… oder ?name=…"""
    u = urllib.parse.urlparse(q if "://" in q else "https://" + q)
    params = {k.lower(): v for k, v in urllib.parse.parse_qsl(u.query)}
    if params.get("multiverseid", "").isdigit():
        return _api_get(f"{API}/cards/multiverse/{params['multiverseid']}")
    if params.get("name"):
        return _api_get(f"{API}/cards/named", {"fuzzy": params["name"].strip("+[]\" ")})
    parts = [urllib.parse.unquote(p) for p in u.path.split("/") if p]
    if len(parts) >= 3 and re.fullmatch(r"[a-z]{2}(-[a-z]{2})?", parts[1].lower()):
        set_code, lang, number = parts[0].lower(), parts[1].lower()[:2], parts[2]
        set_code = _GATHERER_SETS.get(set_code, set_code)
        name = parts[3].replace("-", " ") if len(parts) >= 4 else ""
        if number not in ("", "0"):
            for path in ([f"{set_code}/{number}/{lang}"] if lang != "en" else []) + [f"{set_code}/{number}"]:
                try:
                    return _api_get(f"{API}/cards/{urllib.parse.quote(path, safe='/')}")
                except ScryfallError:
                    pass
        if name:  # Gatherer-Setkürzel weichen manchmal von Scryfall ab: dann über den Namen
            try:
                return _api_get(f"{API}/cards/named", {"fuzzy": name, "set": set_code})
            except ScryfallError:
                return _api_get(f"{API}/cards/named", {"fuzzy": name})
    raise ScryfallError("Gatherer link not recognized. Open the card on gatherer.wizards.com and copy its link.")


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
    rotate: float = 0  # Grad im Uhrzeigersinn, wird vor dem Spiegeln angewendet (siehe art_angle)
    board: str = ""
    art_windows: list = field(default_factory=list)  # Split-Karten: einzelne Bildfenster im Bildfeld
    custom_name: str = ""  # eigener Kartenname (Originalname erscheint klein darunter)
    custom_artist: str = ""  # Künstler des eigenen Bildes (ersetzt den Namen unten auf der Karte)
    overlay: str | None = None  # transparentes Bild über dem Original- oder eigenen Bild
    ov_zoom: float = 1.0
    ov_x: float = 0.0
    ov_y: float = 0.0
    ov_flip: bool = False
    ov_rotate: float = 0
    ov_alpha: int = 255
    ov_clip: bool = True  # auf das Bildfeld beschränken
    info: dict = field(default_factory=dict)  # Kartendaten für den Full-Art-Rahmen
    frame_style: str = "dark"  # "dark" | "light"
    plate_alpha: int = 170
    border: bool = True
    auto_box: list = field(default_factory=list)  # automatisch erkanntes Bildfeld (für „Zurücksetzen“)
    auto_windows: list = field(default_factory=list)
    _base_cache: Image.Image | None = field(default=None, repr=False, compare=False)
    _base_scaled: dict | None = field(default=None, repr=False, compare=False)
    _art_cache: dict | None = field(default=None, repr=False, compare=False)
    _ov_cache: dict | None = field(default=None, repr=False, compare=False)

    def label(self) -> str:
        star = "  ★" if self.custom_art or self.overlay else ""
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
        if 0.999 <= scale <= 1.001:
            return self.base()
        if scale > 1:  # nur beim Einzelbild-Export, nicht im Speicher behalten
            b = self.base()
            return b.resize((round(b.width * scale), round(b.height * scale)), Image.LANCZOS)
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

    # Sichtbarer Winkel (im Uhrzeigersinn). Gespeichert wird der Winkel vor dem Spiegeln, deshalb dreht er sich
    # bei gespiegelten Bildern um: so bleibt das Bild beim Spiegeln ein echtes Spiegelbild.
    @property
    def art_angle(self) -> float:
        return (-self.rotate if self.flip_h else self.rotate) % 360

    @art_angle.setter
    def art_angle(self, deg: float):
        self.rotate = (-deg if self.flip_h else deg) % 360

    @property
    def ov_angle(self) -> float:
        return (-self.ov_rotate if self.ov_flip else self.ov_rotate) % 360

    @ov_angle.setter
    def ov_angle(self, deg: float):
        self.ov_rotate = (-deg if self.ov_flip else deg) % 360

    @staticmethod
    def _turned(cache: dict | None, src_key: tuple, load, angle: float, small: bool) -> tuple:
        """(Cache, gedrehtes Bild). Das Original wird nur einmal geladen, beim Drehen nur neu gedreht."""
        if cache is None or cache["key"] != src_key:
            full = load()
            sm = full
            if max(full.size) > 1400:
                sm = full.copy()
                sm.thumbnail((1400, 1400), Image.LANCZOS)
            cache = {"key": src_key, "src": (full, sm), "rot": {}}
        hit = cache["rot"].get(small)
        if hit is None or hit[0] != angle:
            img = cache["src"][1 if small else 0]
            if angle:
                img = img.rotate(-angle, resample=Image.BILINEAR if small else Image.BICUBIC, expand=True)
            cache["rot"][small] = hit = (angle, img)
        return cache, hit[1]

    def art(self, small: bool = False) -> Image.Image | None:
        if not self.custom_art:
            return None

        def load():
            img = Image.open(self.custom_art).convert("RGB")
            return img.transpose(Image.FLIP_LEFT_RIGHT) if self.flip_h else img

        self._art_cache, img = self._turned(self._art_cache, (self.custom_art, self.flip_h), load,
                                            self.art_angle, small)
        return img

    def art_size(self) -> tuple:
        """Größe des ungedrehten Artworks in voller Auflösung."""
        self.art(small=True)
        return self._art_cache["src"][0].size

    def overlay_image(self, small: bool = False) -> Image.Image | None:
        if not self.overlay:
            return None

        def load():
            img = Image.open(self.overlay).convert("RGBA")
            if self.ov_flip:
                img = img.transpose(Image.FLIP_LEFT_RIGHT)
            if self.ov_alpha < 255:
                a = int(self.ov_alpha)
                img.putalpha(img.getchannel("A").point(lambda v: v * a // 255))
            return img

        self._ov_cache, img = self._turned(self._ov_cache, (self.overlay, self.ov_flip, int(self.ov_alpha)), load,
                                           self.ov_angle, small)
        return img

    def to_json(self) -> dict:
        d = {f.name: getattr(self, f.name) for f in fields(self) if not f.name.startswith("_")}
        d["art_box"] = list(self.art_box)
        return d

    @classmethod
    def from_json(cls, d: dict) -> "CardEntry":
        known = {f.name for f in fields(cls) if not f.name.startswith("_")}
        d = {k: migrate_path(v) for k, v in d.items() if k in known}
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
              "custom_name", "frame_style", "plate_alpha", "border", "custom_artist", "overlay", "ov_zoom",
              "ov_x", "ov_y", "ov_flip", "ov_rotate", "ov_alpha", "ov_clip"):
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
def _trig(deg: float) -> tuple:
    """(cos, sin), bei Vielfachen von 90° exakt."""
    r = math.radians(deg)
    return round(math.cos(r), 12), round(math.sin(r), 12)


def clamp_offsets(entry: CardEntry, box_w: int, box_h: int, art_w: int, art_h: int):
    """Begrenzt Zoom und Verschiebung so, dass das (auch schräg gedrehte) Artwork die Box immer füllt."""
    entry.zoom = min(MAX_ZOOM, max(1.0, entry.zoom))
    c, sn = _trig(entry.art_angle)
    need_w = box_w * abs(c) + box_h * abs(sn)  # die Box aus Sicht des gedrehten Bildes
    need_h = box_w * abs(sn) + box_h * abs(c)
    if entry.art_angle % 90:  # die weiche Kante des gedrehten Bildes bleibt außerhalb der Box
        need_w, need_h = need_w + 6, need_h + 6
    s = max(need_w / art_w, need_h / art_h) * entry.zoom
    dx, dy = entry.off_x * box_w, entry.off_y * box_h
    u, v = dx * c + dy * sn, -dx * sn + dy * c  # Verschiebung entlang der Bildachsen
    mu, mv = max(0.0, (art_w * s - need_w) / 2), max(0.0, (art_h * s - need_h) / 2)
    u, v = min(mu, max(-mu, u)), min(mv, max(-mv, v))
    entry.off_x, entry.off_y = (u * c - v * sn) / box_w, (u * sn + v * c) / box_h
    return s


def turned_corners(cx: float, cy: float, w: float, h: float, deg: float) -> list:
    """Eckpunkte eines um seine Mitte gedrehten Rechtecks (für Umrisse in der Vorschau)."""
    c, sn = _trig(deg)
    return [(cx + x * c - y * sn, cy + x * sn + y * c)
            for x, y in ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2))]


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
    bx, by, bw, bh = target_box(entry)
    fw, fh = entry.art_size()
    s = clamp_offsets(entry, bw, bh, fw, fh) * fw / (entry._art_cache["src"][1 if small else 0].width)
    left = bx + bw / 2 - art.width * s / 2 + entry.off_x * bw
    top = by + bh / 2 - art.height * s / 2 + entry.off_y * bh
    return art, s, left, top, (bx, by, bw, bh)


def overlay_placement(entry: CardEntry, small: bool = False):
    """(Bild, Maßstab, links, oben, Bezugsfeld) des Overlays in Kartenpixeln. Zoom 1 = passt ganz ins Feld."""
    img = entry.overlay_image(small)
    if img is None:
        return None
    bx, by, bw, bh = target_box(entry)
    entry.ov_zoom = min(MAX_ZOOM, max(0.1, entry.ov_zoom))
    entry.ov_x = min(1.5, max(-1.5, entry.ov_x))
    entry.ov_y = min(1.5, max(-1.5, entry.ov_y))
    src = entry._ov_cache["src"][1 if small else 0]  # ungedreht: die Größe bleibt beim Drehen gleich
    s = min(bw / src.width, bh / src.height) * entry.ov_zoom
    left = bx + bw / 2 - img.width * s / 2 + entry.ov_x * bw
    top = by + bh / 2 - img.height * s / 2 + entry.ov_y * bh
    return img, s, left, top, (bx, by, bw, bh)


def has_transparency(path: str) -> bool:
    """Hat das Bild nennenswert durchsichtige Stellen (also eher ein Overlay als ein Artwork)?"""
    try:
        with Image.open(path) as im:
            if "A" not in im.getbands() and "transparency" not in im.info:
                return False
            im = im.convert("RGBA")
            im.thumbnail((200, 200))
            return float((np.asarray(im)[..., 3] < 128).mean()) > 0.05
    except Exception:  # noqa: BLE001
        return False


def _window_mask(entry: CardEntry, size: tuple, k: float, ox: int, oy: int) -> Image.Image:
    """Maske der einzelnen Bildfenster (Split-Karten) für einen Ausschnitt ab (ox, oy)."""
    mask = Image.new("L", size, 0)
    md = ImageDraw.Draw(mask)
    for wx, wy, ww, wh in entry.art_windows:
        md.rectangle((round(wx * k) - ox, round(wy * k) - oy,
                      round((wx + ww) * k) - ox - 1, round((wy + wh) * k) - oy - 1), fill=255)
    return mask


def _paste_art(entry: CardEntry, result: Image.Image, k: float, fast: bool):
    pl = art_placement(entry, small=fast)
    if pl is None:
        return
    art, s, left, top, (bx, by, bw, bh) = pl
    if bw <= 0 or bh <= 0:
        return
    # Zielbox in Ausgabepixeln
    ox0, oy0 = round(bx * k), round(by * k)
    ox1, oy1 = round((bx + bw) * k), round((by + bh) * k)
    if ox1 - ox0 < 1 or oy1 - oy0 < 1:
        return
    # Entsprechender Ausschnitt im Quellbild
    src = ((ox0 / k - left) / s, (oy0 / k - top) / s, (ox1 / k - left) / s, (oy1 / k - top) / s)
    src = (max(0.0, src[0]), max(0.0, src[1]), min(float(art.width), src[2]), min(float(art.height), src[3]))
    piece = art.resize((ox1 - ox0, oy1 - oy0), resample=Image.BILINEAR if fast else Image.LANCZOS, box=src)
    if entry.mode == "box" and entry.art_windows:
        result.paste(piece, (ox0, oy0), _window_mask(entry, piece.size, k, ox0, oy0))
    else:
        result.paste(piece, (ox0, oy0))


def _paste_overlay(entry: CardEntry, result: Image.Image, k: float, fast: bool):
    pl = overlay_placement(entry, small=fast)
    if pl is None:
        return
    img, s, left, top, (bx, by, bw, bh) = pl
    cx0, cy0, cx1, cy1 = 0, 0, result.width, result.height
    if entry.ov_clip:
        cx0, cy0 = max(0, round(bx * k)), max(0, round(by * k))
        cx1, cy1 = min(cx1, round((bx + bw) * k)), min(cy1, round((by + bh) * k))
    S = s * k
    X0, Y0 = left * k, top * k
    ox0, oy0 = max(cx0, int(np.floor(X0))), max(cy0, int(np.floor(Y0)))
    ox1 = min(cx1, int(np.ceil(X0 + img.width * S)))
    oy1 = min(cy1, int(np.ceil(Y0 + img.height * S)))
    if ox1 - ox0 < 1 or oy1 - oy0 < 1:
        return
    src = (max(0.0, (ox0 - X0) / S), max(0.0, (oy0 - Y0) / S),
           min(float(img.width), (ox1 - X0) / S), min(float(img.height), (oy1 - Y0) / S))
    if src[2] - src[0] <= 0 or src[3] - src[1] <= 0:
        return
    piece = img.resize((ox1 - ox0, oy1 - oy0), resample=Image.BILINEAR if fast else Image.LANCZOS, box=src)
    mask = piece.getchannel("A")
    if entry.ov_clip and entry.mode == "box" and entry.art_windows:
        mask = ImageChops.multiply(mask, _window_mask(entry, piece.size, k, ox0, oy0))
    result.paste(piece.convert("RGB"), (ox0, oy0), mask)


def render_card(entry: CardEntry, fast: bool = False, scale: float = 1.0) -> Image.Image:
    """Fertiges Kartenbild (RGB). scale < 1 rendert direkt verkleinert (für die Vorschau)."""
    base = entry.base_scaled(scale)
    result = base.convert("RGB")
    k = base.width / entry.base().width
    _paste_art(entry, result, k, fast)
    _paste_overlay(entry, result, k, fast)
    if entry.mode == "frame" and entry.custom_art:
        result = Image.alpha_composite(result.convert("RGBA"), frame_overlay(entry, result.size)).convert("RGB")
    return _finish(entry, result)


PROXY_MARK = True  # Hinweis „PROXY – NOT FOR SALE“ unten rechts im Rand


def _finish(entry: CardEntry, img: Image.Image) -> Image.Image:
    """Neuer Name (Modus Bildfeld / ohne eigenes Bild) und Proxy-Hinweis."""
    if entry.custom_name and entry.mode != "frame" and not (entry.custom_art and entry.mode == "full"):
        ov = rename_overlay(entry, img.size)
        if ov is not None:
            img = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    on_art = bool(entry.custom_art and (entry.mode == "full" or (entry.mode == "frame" and not entry.border)))
    if entry.custom_artist and not (entry.custom_art and entry.mode == "frame"):
        ov = None if on_art else artist_overlay(entry, img.size)
        if ov is not None:
            img = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
        else:
            frame.draw_credit_mark(img, entry.custom_artist, on_art=on_art)
    if PROXY_MARK:
        frame.draw_proxy_mark(img, on_art=on_art)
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


def artist_overlay(entry: CardEntry, size: tuple) -> Image.Image | None:
    """Künstlername im Original ersetzt; None, wenn die Stelle bei diesem Rahmen nicht gefunden wird."""
    if entry.info.get("custom_token"):
        return None
    key = ("artist", entry.image_path, entry.custom_artist, entry.info.get("frame"), entry.info.get("artist"))
    with _overlay_lock:
        if key not in _overlay_cache:
            if len(_overlay_cache) > 40:
                _overlay_cache.clear()
            _overlay_cache[key] = frame.artist_line(entry.base(), entry.info, entry.custom_artist)
        full = _overlay_cache[key]
        if full is None or full.size == tuple(size):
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
    if entry.custom_artist:
        info["credit"] = entry.custom_artist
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


def duplex_items(entries: list[CardEntry]) -> list[tuple]:
    """(Vorderseite, Rückseite oder None) je gedruckter Karte. Die zweite Seite einer doppelseitigen Karte
    wird zur Rückseite ihrer Vorderseite und nicht mehr als eigene Karte gedruckt."""
    used, out = set(), []
    for i, e in enumerate(entries):
        if id(e) in used:
            continue
        back = None
        if e.set_code and not (e.info.get("face_index") or 0):
            for f in entries[i + 1:]:
                if (id(f) not in used and f.set_code == e.set_code and f.number == e.number
                        and (f.info.get("face_index") or 0) == 1):
                    back = f
                    used.add(id(f))
                    break
        out += [(e, back)] * max(0, int(e.copies))
    return out


def page_plan(entries: list[CardEntry], page: str, bleed_mm: float, gap_mm: float, duplex: bool = False) -> dict:
    """Seitenaufteilung: je Seite eine Liste (Karte, x_mm, y_mm von oben) der Kartenecke inkl. Beschnitt.
    duplex: Rückseiten doppelseitiger Karten nicht als eigene Karten (plan["backs"] je Karte)."""
    cols, rows, pw_mm, ph_mm, cw, ch = layout(page, bleed_mm, gap_mm)
    if cols < 1 or rows < 1:
        raise ValueError("With these settings no card fits on the page.")
    per = cols * rows
    x0 = (pw_mm - (cols * cw + (cols - 1) * gap_mm)) / 2
    y0 = (ph_mm - (rows * ch + (rows - 1) * gap_mm)) / 2
    if duplex:
        pairs = duplex_items(entries)
        items, backs = [f for f, _ in pairs], [b for _, b in pairs]
    else:
        items, backs = [e for e in entries for _ in range(max(0, int(e.copies)))], []
    pages = []
    for p in range(0, len(items), per):
        pages.append([(e, x0 + (i % cols) * (cw + gap_mm), y0 + (i // cols) * (ch + gap_mm))
                      for i, e in enumerate(items[p:p + per])])
    return {"cols": cols, "rows": rows, "pw": pw_mm, "ph": ph_mm, "cw": cw, "ch": ch, "x0": x0, "y0": y0,
            "gap": gap_mm, "bleed": bleed_mm, "pages": pages, "backs": backs, "per": per}


def card_back_image(path: str) -> Image.Image:
    """Eigene Kartenrückseite: auf Kartenformat zugeschnitten (füllend, mittig)."""
    img = Image.open(path).convert("RGB")
    tw, th = frame.W, frame.H
    s = max(tw / img.width, th / img.height)
    img = img.resize((max(tw, round(img.width * s)), max(th, round(img.height * s))), Image.LANCZOS)
    l, t = (img.width - tw) // 2, (img.height - th) // 2
    return img.crop((l, t, l + tw, t + th))


def cut_segments(plan: dict, n: int, marks: bool, lines):
    """Schnittmarken bis zum Blattrand (schwarz) und Schnittlinien über die Karten, als Strecken in mm (y von oben).
    lines: False = keine, True = quer über die Seite, Zahl > 0 = nur an den Kartenecken, so viele mm in die
    Karte hinein (plus Beschnitt nach außen); beim Abrunden der Ecken fallen sie mit weg."""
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
        tl, bl = gt - 0.5, ph - gb - 0.5  # bis zum Blattrand
        ll, rl = gl - 0.5, pw - gr - 0.5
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
    if lines and not isinstance(lines, bool):  # nur an den Ecken jeder Karte
        L = min(float(lines), CARD_W_MM / 2)
        for i in range(n):
            left = x0 + (i % cols) * (cw + gap) + bleed
            top = y0 + (i // cols) * (ch + gap) + bleed
            r, b = left + CARD_W_MM, top + CARD_H_MM
            for y in (top, b):
                ln += [(left - bleed, y, left + L, y), (r - L, y, r + bleed, y)]
            for x in (left, r):
                ln += [(x, top - bleed, x, top + L), (x, b - L, x, b + bleed)]
    elif lines:  # nur so weit, wie Karten liegen (letzte Reihe kann kürzer sein)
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
               cut_style: str = "dashed", duplex: bool = False, back_image: str | None = None,
               scale: tuple = (1.0, 1.0)) -> int:
    """duplex: nach jeder Seite eine gespiegelte Rückseite (Wenden an der langen Kante) mit den Rückseiten
    doppelseitiger Karten bzw. back_image. scale: Korrektur aus der Druckkalibrierung (x, y)."""
    plan = page_plan(entries, page, bleed_mm, gap_mm, duplex)
    if not plan["pages"]:
        raise ValueError("No cards to export.")
    pw_mm, ph_mm, cw, ch = plan["pw"], plan["ph"], plan["cw"], plan["ch"]
    total = sum(len(p) for p in plan["pages"])
    back_img = None
    if duplex and back_image and os.path.exists(back_image):
        back_img = card_back_image(back_image)

    c = pdfcanvas.Canvas(path, pagesize=PAGE_SIZES[page])
    c.setTitle("MTG Proxies")
    c.setCreator(APP_NAME)
    rendered: dict = {}
    done = 0
    sx, sy = scale if scale else (1.0, 1.0)

    def begin_page():  # Kalibrierung: um die Seitenmitte skalieren
        if abs(sx - 1) > 1e-4 or abs(sy - 1) > 1e-4:
            c.translate(pw_mm * mm / 2, ph_mm * mm / 2)
            c.scale(sx, sy)
            c.translate(-pw_mm * mm / 2, -ph_mm * mm / 2)

    def stroke(segs):
        for x1, y1, x2, y2 in segs:
            c.line(x1 * mm, (ph_mm - y1) * mm, x2 * mm, (ph_mm - y2) * mm)

    def reader(key, make):
        if key not in rendered:
            img = make()
            img = add_bleed(img, round(bleed_mm / CARD_W_MM * img.width))
            buf = io.BytesIO()
            if lossless:
                img.save(buf, "PNG", optimize=False)
            else:
                img.save(buf, "JPEG", quality=95, subsampling=0, dpi=(300, 300))
            buf.seek(0)
            rendered[key] = ImageReader(buf)
        return rendered[key]

    for pi, chunk in enumerate(plan["pages"]):
        begin_page()
        for e, x, y_top in chunk:
            c.drawImage(reader(id(e), lambda: render_card(e)), x * mm, (ph_mm - y_top - ch) * mm, cw * mm, ch * mm)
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
        if duplex:  # Rückseite: Spalten gespiegelt, damit jede Rückseite hinter ihrer Vorderseite liegt
            begin_page()
            for i, (e, x, y_top) in enumerate(chunk):
                b = plan["backs"][pi * plan["per"] + i]
                if b is not None:
                    r = reader(id(b), lambda: render_card(b))
                elif back_img is not None:
                    r = reader("back", lambda: back_img.copy())
                else:
                    continue
                c.drawImage(r, (pw_mm - x - cw) * mm, (ph_mm - y_top - ch) * mm, cw * mm, ch * mm)
            c.showPage()
    c.save()
    return len(plan["pages"]) * (2 if duplex else 1)


def image_export_names(entries: list[CardEntry], ext: str, per_copy: bool) -> list[tuple]:
    """(Karte, Dateiname) für den Einzelbild-Export. Karten mit Anzahl 0 werden ausgelassen."""
    out, n = [], 0
    for e in entries:
        if e.copies < 1:
            continue
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", e.custom_name or e.name)
        name = " ".join(name.split())[:80].strip(" .") or "card"
        for i in range(e.copies if per_copy else 1):
            n += 1
            extra = f" ({e.copies}x)" if not per_copy and e.copies > 1 else ""
            out.append((e, f"{n:03d} {name}{extra}.{ext}"))
    return out


def export_images(entries: list[CardEntry], folder: str, fmt: str = "png", bleed_mm: float = MPC_BLEED_MM,
                  dpi: int = 600, per_copy: bool = False, progress=None) -> int:
    """Jede Karte als eigene Bilddatei mit Beschnitt (für Druckdienste)."""
    ext = "png" if fmt == "png" else "jpg"
    names = image_export_names(entries, ext, per_copy)
    if not names:
        raise ValueError("No cards to export.")
    os.makedirs(folder, exist_ok=True)
    last, img = None, None
    for i, (e, name) in enumerate(names):
        if e is not last:
            target_w = round(CARD_W_MM / 25.4 * dpi)
            target = (target_w, round(CARD_H_MM / 25.4 * dpi))
            W, H = e.base().size
            img = render_card(e, scale=target_w / W)
            if H < W:  # Querformat kommt bei Scryfall nicht vor, sicherheitshalber nicht verzerren
                target = img.size
            if img.size != target:
                img = img.resize(target, Image.LANCZOS)
            img = add_bleed(img, round(bleed_mm / 25.4 * dpi))
            last = e
        path = os.path.join(folder, name)
        if ext == "png":
            img.save(path, "PNG", dpi=(dpi, dpi))
        else:
            img.save(path, "JPEG", quality=95, subsampling=0, dpi=(dpi, dpi))
        if progress:
            progress(i + 1, len(names))
    return len(names)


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
                        card_image, duplex: bool = False):
    """Druckvorschau einer PDF-Seite (Vorderseiten). card_image(entry, w_px, h_px) liefert das Kartenbild
    inkl. Beschnitt. Rückgabe: (Bild, [(Karte, x, y, w, h) in Pixeln], Seitenzahl)."""
    plan = page_plan(entries, page, bleed_mm, gap_mm, duplex)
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


DECK_SITES = "Moxfield, Archidekt, TappedOut, Deckstats, EDHREC"
_DECK_URL_RE = re.compile(r"(moxfield\.com/decks/|archidekt\.com/decks/|tappedout\.net/mtg-decks/|"
                          r"deckstats\.net/decks/|edhrec\.com/(?:average-decks|commanders|deckpreview)/|"
                          r"mtggoldfish\.com/(?:deck|archetype)/)", re.I)


_CARD_SITES = ("scryfall.com", "gatherer.wizards.com")
_IMG_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".avif")


def dropped_image_url(text: str) -> str | None:
    """Bild-Link aus Text, den ein Browser beim Hineinziehen liefert (Bildadresse, data:-Bild, HTML mit <img>
    oder Google-Bilder-Link). None, wenn es nach einer Karte oder einem Deck aussieht."""
    t = (text or "").strip()
    if not t:
        return None
    if t.startswith("data:image/"):
        return t.split()[0]
    m = re.search(r"<img[^>]+src=[\"']([^\"']+)", t, re.I)
    if m:
        t = m.group(1).replace("&amp;", "&")
    t = t.split()[0] if t.split() else ""
    if not re.match(r"https?://", t, re.I) or is_deck_url(t):
        return None
    u = urllib.parse.urlparse(t)
    q = urllib.parse.parse_qs(u.query)
    for key in ("imgurl", "mediaurl", "img_url"):  # Google/Bing-Bildersuche: Link auf die Ergebnisseite
        if q.get(key) and re.match(r"https?://", q[key][0]):
            return q[key][0]
    if any(s in u.netloc.lower() for s in _CARD_SITES) and not u.netloc.lower().startswith(("cards.", "c1.", "c2.")):
        return None  # Kartenlink → als Karte importieren
    return t


def download_dropped_image(url: str) -> str:
    """Lädt ein aus dem Browser gezogenes Bild in den Ordner „pasted“ und gibt den Pfad zurück. Ist der Link
    eine Webseite, wird ihr Vorschaubild (og:image) genommen."""
    import base64
    d = os.path.join(APP_DIR, "pasted")
    os.makedirs(d, exist_ok=True)
    if url.startswith("data:image/"):
        head, _, payload = url.partition(",")
        raw = base64.b64decode(payload) if ";base64" in head else urllib.parse.unquote_to_bytes(payload)
    else:
        hdr = {"Accept": "image/avif,image/webp,image/png,image/*;q=0.9,text/html;q=0.5,*/*;q=0.3"}
        raw, seen = b"", set()
        for _ in range(2):
            seen.add(url)
            try:
                r = _session.get(url, headers=hdr, timeout=30)
            except requests.RequestException as e:
                raise ScryfallError(f"The image could not be downloaded: {e}") from e
            if r.status_code != 200:
                raise ScryfallError(f"The image could not be downloaded (HTTP {r.status_code}).")
            if "html" not in r.headers.get("Content-Type", "").lower():
                raw = r.content
                break
            m = re.search(r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)',
                          r.text, re.I) or re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)='
                                                     r'["\'](?:og:image|twitter:image)["\']', r.text, re.I)
            if not m or m.group(1) in seen:
                break
            url = urllib.parse.urljoin(url, m.group(1).replace("&amp;", "&"))
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
    except Exception as e:  # noqa: BLE001
        raise ScryfallError("This link does not lead to an image. Open the image itself in the browser "
                            "(right-click → Open image in new tab) and drag it from there.") from e
    keep_alpha = im.mode in ("RGBA", "LA", "P") and "A" in im.convert("RGBA").getbands()
    im = im.convert("RGBA" if keep_alpha else "RGB")
    path = os.path.join(d, f"web_{int(time.time() * 1000)}.png")
    im.save(path)
    return path


def is_deck_url(text: str) -> bool:
    return bool(_DECK_URL_RE.search(text or ""))


def _text_get(url: str) -> str:
    try:
        r = _session.get(url, timeout=30)
    except requests.RequestException as e:
        raise ScryfallError(f"Network error: {e}") from e
    if r.status_code == 404:
        raise ScryfallError("Deck not found (private or deleted?).")
    if r.status_code != 200:
        raise ScryfallError(f"Deck could not be loaded (HTTP {r.status_code}).")
    return r.text


_SECTION_HEADS = {"commander": "commander", "commanders": "commander", "companion": "commander",
                  "deck": "main", "mainboard": "main", "main": "main", "sideboard": "side",
                  "maybeboard": "maybe", "maybe": "maybe", "tokens": "token"}


def card_list_text(entries: list[CardEntry]) -> tuple[str, int]:
    """Kartenliste als Text („3 Doomskar (KHM) 9“), wie ihn „Paste list…“, Moxfield, Archidekt und Arena lesen.
    Gleiche Drucke werden zusammengefasst; Vorder- und Rückseite einer Karte zählen einmal. Eigene Tokens
    (ohne Set) lassen sich nicht wieder laden und werden gezählt statt ausgegeben."""
    groups, skipped = {}, 0
    for e in entries:
        if e.copies <= 0:
            continue
        if not e.set_code:
            skipped += 1
            continue
        g = groups.setdefault((e.board or "main", e.set_code.lower(), e.number), {"names": {}, "first": e.name})
        g["names"][e.name] = g["names"].get(e.name, 0) + e.copies
    order = ["commander", "main", "side", "maybe", "token"]
    out = []
    for b in sorted({k[0] for k in groups}, key=lambda x: order.index(x) if x in order else 9):
        if len(groups) and any(k[0] != "main" for k in groups):
            out.append(("" if not out else "\n") + {"commander": "Commander", "main": "Deck", "side": "Sideboard",
                                                     "maybe": "Maybeboard", "token": "Tokens"}.get(b, "Deck"))
        for (bb, sc, num), g in groups.items():
            if bb == b:
                out.append(f"{max(g['names'].values())} {g['first']} ({sc.upper()}) {num}".rstrip())
    return "\n".join(out) + ("\n" if out else ""), skipped


def parse_text_lines(lines: list[str], default_board: str = "") -> list[tuple]:
    """Zeilen einer Textliste (Arena, MTGO, Moxfield-Export …) → (Anzahl, Name, Set, Nummer, Abschnitt).
    Abschnitte wie „Commander“, „Sideboard“ oder „SB: 1 Karte“ werden erkannt."""
    board, out = default_board, []
    for raw in lines:
        s = raw.strip()
        key = re.sub(r"\s*\(\d+\)$", "", s.rstrip(":")).strip().lower()
        if key in _SECTION_HEADS:
            board = _SECTION_HEADS[key]
            continue
        sb = re.match(r"^SB:\s*", s, re.I)
        p = parse_text_line(s[sb.end():] if sb else s)
        if p:
            out.append(p + ("side" if sb else board,))
    return out


def lines_from_text(text: str, default_board: str = "main") -> list[DeckLine]:
    import html as _html
    return [DeckLine(q, n, b, None, s, num) for q, n, s, num, b in
            parse_text_lines(_html.unescape(text).splitlines(), default_board) if "://" not in n]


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

    m = re.search(r"tappedout\.net/mtg-decks/([A-Za-z0-9_\-]+)", url)
    if m:
        import html as _html
        j = _plain_get(f"https://tappedout.net/api/deck/widget/?deck={m.group(1)}")
        lines = []
        for sec in re.split(r"<h3[^>]*>", j.get("board") or "")[1:]:
            head = sec.split("<", 1)[0].strip().lower()
            board = ("commander" if head.startswith(("commander", "companion")) else
                     "side" if head.startswith("sideboard") else
                     "maybe" if head.startswith(("maybeboard", "acquire")) else "main")
            for li in sec.split("<li")[1:]:
                q = re.search(r">\s*(\d+)x", li)
                n = re.search(r'class="card-link[^"]*"[^>]*>([^<]+)</a>', li)
                if n:
                    lines.append(DeckLine(int(q.group(1)) if q else 1, _html.unescape(n.group(1)).strip(), board))
        if not lines:
            lines = lines_from_text("\n".join((j.get("cards") or "").split("||")))
        if not lines:
            raise ScryfallError("This TappedOut deck is empty or private.")
        return _html.unescape(j.get("title") or "TappedOut deck"), lines

    m = re.search(r"edhrec\.com/(average-decks|commanders|deckpreview)/([^?#]+)", url)
    if m:
        kind = "deckpreview" if m.group(1) == "deckpreview" else "average-decks"
        j = _plain_get(f"https://json.edhrec.com/pages/{kind}/{m.group(2).strip('/')}.json")
        deck = j.get("deck") or {}
        lines = [DeckLine(1, n, "commander") for n in deck.get("commander") or []]
        cards = deck.get("cards")
        if isinstance(cards, dict):
            for group in cards.values():
                for item in group:
                    name, qty = (item[0], item[1]) if isinstance(item, (list, tuple)) else (item, 1)
                    lines.append(DeckLine(int(qty), name, "main"))
        elif isinstance(cards, list):
            lines += lines_from_text("\n".join(str(c) for c in cards))
        elif isinstance(j.get("cards"), list):
            lines += lines_from_text("\n".join(str(c) for c in j["cards"]))
        if len(lines) <= len(deck.get("commander") or []):
            raise ScryfallError("No deck list found on this EDHREC page. Use an “Average deck” page.")
        return j.get("header") or "EDHREC deck", lines

    if "deckstats.net/decks/" in url.lower():
        m = re.search(r"deckstats\.net/decks/(\d+)/(\d+)-([^/?#\s]*)", url, re.I)
        if not m:  # Kurzlink ohne Benutzer-ID: auf der Seite nach dem vollständigen Link suchen
            s = re.search(r"deckstats\.net/decks/(\d+)-", url, re.I)
            page = _text_get(url if "://" in url else "https://" + url) if s else ""
            m = s and re.search(rf"deckstats\.net/decks/(\d+)/({s.group(1)})-([^/?#\s\"']*)", page)
        if not m:
            raise ScryfallError("Deckstats link not recognized. Open the deck and copy the link from the "
                                "address bar (…/decks/<user>/<deck>-name/…).")
        txt = _text_get(f"https://deckstats.net/decks/{m.group(1)}/{m.group(2)}-{m.group(3)}/en"
                        f"?include_comments=0&export_txt=1")
        if "<html" in txt[:500].lower():
            raise ScryfallError("Deckstats did not return a list for this deck (private?).")
        rows = []
        for l in txt.splitlines():
            s = l.strip()
            if s.rstrip(":").lower() in _SECTION_HEADS:
                rows.append(s)
            elif re.match(r"\d", s):  # „1 [SLD] Name“ → „1 Name (SLD)“, Kategorie-Überschriften überspringen
                c = re.match(r"(\d+)\s*x?\s+\[([A-Za-z0-9]{2,6})(?:#([^\]]+))?\]\s*(.+)", s)
                rows.append(f"{c.group(1)} {c.group(4)} ({c.group(2)})" + (f" {c.group(3)}" if c.group(3) else "")
                            if c else s)
        lines = lines_from_text("\n".join(rows))
        if not lines:
            raise ScryfallError("This Deckstats deck is empty or private.")
        return m.group(3).replace("-", " ").strip().title() or "Deckstats deck", lines

    if "mtggoldfish.com" in url.lower():
        raise ScryfallError("MTGGoldfish does not allow apps to download decks. On the deck page click "
                            "“Copy to clipboard” (or Download → Arena), then use File → Paste card list.")

    raise ScryfallError(f"Supported deck links: {DECK_SITES}.")


_LINE_RE = re.compile(
    r"^\s*(?:(\d+)\s*[xX×]?\s+)?(.+?)(?:\s+[\(\[]([A-Za-z0-9]{2,6})[\)\]](?:\s+([0-9A-Za-z★\-]+))?)?"
    r"(?:\s+\*[A-Za-z]+\*)*\s*$")


def parse_text_line(line: str) -> tuple[int, str, str | None, str | None] | None:
    """'4 Lightning Bolt (2XM) 129' → (4, 'Lightning Bolt', '2xm', '129'). Links bleiben unverändert."""
    s = line.strip()
    if not s or s.startswith(("//", "#")) or s.rstrip(":").lower() in {
            "deck", "sideboard", "commander", "maybeboard", "companion", "mainboard"}:
        return None
    if "://" in s or "scryfall.com" in s or "gatherer.wizards.com" in s.lower():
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


ART_FIELDS = ("custom_art", "overlay")  # Einträge mit eigenen Bilddateien


def _store_art(entries: list[CardEntry], art_dir: str):
    """Kopiert eigene Bilder in den Sitzungsordner, damit sie unabhängig vom Original erhalten bleiben."""
    import shutil
    os.makedirs(art_dir, exist_ok=True)
    art_dir_n = os.path.normcase(os.path.abspath(art_dir))
    for e in entries:
        for attr in ART_FIELDS:
            p = getattr(e, attr)
            if not p or not os.path.exists(p):
                continue
            if os.path.normcase(os.path.dirname(os.path.abspath(p))) == art_dir_n:
                continue
            dst = os.path.join(art_dir, _file_hash(p) + os.path.splitext(p)[1].lower())
            if not os.path.exists(dst):
                shutil.copy2(p, dst)
            setattr(e, attr, dst)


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


def duplicate_session(session_id: str) -> str:
    """Kopie einer Sitzung (mit eigenen Bildkopien) unter neuer ID; gibt die neue ID zurück."""
    entries, settings, name = load_session(session_id)
    nid = new_session_id()
    while os.path.exists(os.path.join(SESSIONS_DIR, nid)):
        time.sleep(0.002)
        nid = new_session_id()
    save_session(nid, f"{name} (copy)", entries, settings)
    return nid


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
        if e.mode == "frame" and (e.info.get("dfc_checked") or 0) < 2 and e.set_code and e.number:
            try:  # ältere Sitzungen: Hinweise auf die andere Seite doppelseitiger Karten nachladen
                card = resolve_card(f"https://scryfall.com/card/{e.set_code}/{e.number}")
                faces = card.get("card_faces") or []
                idx = next((i for i, f in enumerate(faces) if f.get("name") == e.name), e.info.get("face_index"))
                e.info.update(frame.dfc_hints(card, idx if faces else None))
                e._base_cache = None
            except Exception:  # noqa: BLE001
                pass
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
            for attr in ART_FIELDS:
                p = getattr(e, attr)
                if p and os.path.exists(p):
                    arc = "art/" + _file_hash(p) + os.path.splitext(p)[1].lower()
                    if arc not in z.namelist():
                        z.write(p, arc)
                    d[attr] = arc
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
            for attr in ART_FIELDS:
                if (d.get(attr) or "").startswith("art/"):
                    d[attr] = os.path.join(target, *d[attr].split("/"))
    else:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    return [CardEntry.from_json(d) for d in data.get("cards", [])], data.get("settings", {})


# --------------------------------------------------------------------------- #
# Druckkalibrierung
# --------------------------------------------------------------------------- #
def downloads_dir() -> str:
    """Downloads-Ordner des Benutzers (auch wenn er verschoben wurde)."""
    if sys.platform != "win32":
        d = os.path.join(os.path.expanduser("~"), "Downloads")
        try:  # Linux: xdg-user-dir kennt übersetzte/verschobene Ordner
            import subprocess
            x = subprocess.run(["xdg-user-dir", "DOWNLOAD"], capture_output=True, text=True, timeout=3).stdout.strip()
            if x and os.path.isdir(x) and x != os.path.expanduser("~"):
                d = x
        except (OSError, subprocess.SubprocessError):
            pass
        return d if os.path.isdir(d) else os.path.expanduser("~")
    try:
        import ctypes
        import uuid
        guid = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID("{374DE290-123F-4565-9164-39C4925E467B}").bytes_le)
        p = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(p)) == 0:
            path = p.value
            ctypes.windll.ole32.CoTaskMemFree(p)
            if path and os.path.isdir(path):
                return path
    except Exception:  # noqa: BLE001
        pass
    d = os.path.join(os.path.expanduser("~"), "Downloads")
    return d if os.path.isdir(d) else os.path.expanduser("~")


CALIB_LEN = 100.0  # gemessene Strecken A (waagerecht) und B (senkrecht) in mm


def calibration_pdf(path: str, page: str = "A4") -> str:
    """Testseite mit Linealen und einer Karte in Sollgröße (ohne Korrektur gedruckt)."""
    pw, ph = PAGE_SIZES[page]
    ph_mm = ph / mm
    c = pdfcanvas.Canvas(path, pagesize=(pw, ph))
    c.setTitle("Magifier – print calibration")
    c.setCreator(APP_NAME)

    def Y(y):  # mm von oben → PDF-Koordinate
        return (ph_mm - y) * mm

    c.setFont("Helvetica-Bold", 15)
    c.drawString(18 * mm, Y(20), f"Magifier – print calibration ({page})")
    c.setFont("Helvetica", 9.5)
    for i, t in enumerate((
            "1. Print this page with “Actual size” / 100 % (scaling and “Fit to page” off).",
            "2. Measure line A (horizontal) and line B (vertical) with a ruler. Both should be exactly 100 mm.",
            "3. Enter the measured lengths in the app (Help → Print calibration…). The app then corrects",
            "    every PDF export for your printer. If both are 100 mm, your printer is already exact.")):
        c.drawString(18 * mm, Y(29 + i * 5), t)

    def ruler(x, y, length, vertical):
        c.setLineWidth(0.25)
        for v in range(int(length) + 1):
            tl = 5 if v % 10 == 0 else 3 if v % 5 == 0 else 1.6
            if vertical:
                c.line(x * mm, Y(y + v), (x + tl) * mm, Y(y + v))
            else:
                c.line((x + v) * mm, Y(y), (x + v) * mm, Y(y + tl))
            if v % 10 == 0:
                c.setFont("Helvetica", 6.5)
                if vertical:
                    c.drawString((x + 6) * mm, Y(y + v) - 2.2, str(v // 10))
                else:
                    c.drawCentredString((x + v) * mm, Y(y + 8), str(v // 10))
        c.setFont("Helvetica", 6.5)
        if vertical:
            c.drawString((x + 6) * mm, Y(y + length + 4), "cm")
        else:
            c.drawString((x + length + 2) * mm, Y(y + 8), "cm")

    # Strecke A (waagerecht) mit Lineal
    c.setLineWidth(1.2)
    c.line(30 * mm, Y(58), (30 + CALIB_LEN) * mm, Y(58))
    c.setLineWidth(0.6)
    for xx in (30, 30 + CALIB_LEN):
        c.line(xx * mm, Y(54), xx * mm, Y(62))
    c.setFont("Helvetica-Bold", 11)
    c.drawString((30 + CALIB_LEN + 4) * mm, Y(59.5), "A = 100 mm")
    ruler(30, 66, 150, False)

    # Strecke B (senkrecht) mit Lineal
    c.setLineWidth(1.2)
    c.line(24 * mm, Y(90), 24 * mm, Y(90 + CALIB_LEN))
    c.setLineWidth(0.6)
    for yy in (90, 90 + CALIB_LEN):
        c.line(20 * mm, Y(yy), 28 * mm, Y(yy))
    c.saveState()
    c.translate(20 * mm, Y(90 + CALIB_LEN / 2))
    c.rotate(90)
    c.setFont("Helvetica-Bold", 11)
    c.drawCentredString(0, 0, "B = 100 mm")
    c.restoreState()
    ruler(32, 90, 170, True)

    # Karte in Sollgröße
    cx, cy = 70, 100
    c.setLineWidth(0.5)
    c.roundRect(cx * mm, Y(cy + CARD_H_MM), CARD_W_MM * mm, CARD_H_MM * mm, 3 * mm)
    c.setFont("Helvetica-Bold", 10)
    c.drawCentredString((cx + CARD_W_MM / 2) * mm, Y(cy + CARD_H_MM / 2 - 2), "63 × 88 mm")
    c.setFont("Helvetica", 8)
    c.drawCentredString((cx + CARD_W_MM / 2) * mm, Y(cy + CARD_H_MM / 2 + 3), "A real Magic card")
    c.drawCentredString((cx + CARD_W_MM / 2) * mm, Y(cy + CARD_H_MM / 2 + 7), "should fit this outline exactly.")
    c.setFont("Helvetica", 8)
    c.drawString(18 * mm, Y(ph_mm - 12), "Tip: measure from the middle of one end mark to the middle of the other. "
                                       "0.5 mm accuracy is enough.")
    c.showPage()
    c.save()
    return path


def calibration_scale(measured_a: float, measured_b: float) -> tuple:
    """Korrekturfaktoren aus den gemessenen Strecken (Soll 100 mm)."""
    def f(v):
        if not 80 <= v <= 120:
            raise ValueError("Please enter the measured length in millimetres (about 100).")
        return round(CALIB_LEN / v, 5)
    return f(measured_a), f(measured_b)


# --------------------------------------------------------------------------- #
# Updates (GitHub Releases)
# --------------------------------------------------------------------------- #
def _ver(s: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", s or "")[:3]) or (0,)


def update_asset_suffix() -> str:
    """Endung des Release-Assets für dieses System (Windows: Magifier.exe)."""
    if sys.platform == "win32":
        return ".exe"
    import platform
    if sys.platform == "darwin":
        return "-macos-intel.zip" if platform.machine().lower() in ("x86_64", "amd64") else "-macos-applesilicon.zip"
    return "-linux-x86_64.tar.gz"


def check_update(timeout: float = 8) -> dict | None:
    """Neueste Version auf GitHub. None, wenn es (noch) keine öffentliche Version gibt."""
    r = _session.get(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest", timeout=timeout,
                     headers={"Accept": "application/vnd.github+json"})
    if r.status_code != 200:
        return None
    j = r.json()
    tag = j.get("tag_name") or ""
    suf = update_asset_suffix()
    asset = next((a for a in j.get("assets") or [] if (a.get("name") or "").lower().endswith(suf)), None)
    return {"newer": _ver(tag) > _ver(APP_VERSION), "version": tag.lstrip("vV"), "notes": j.get("body") or "",
            "page": j.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases",
            "url": asset and asset.get("browser_download_url"), "size": (asset or {}).get("size") or 0}


UPDATE_DIR = os.path.join(APP_DIR, "update")


def download_update(url: str, progress=None) -> str:
    os.makedirs(UPDATE_DIR, exist_ok=True)
    path = os.path.join(UPDATE_DIR, "Magifier (update)" + update_asset_suffix())
    try:
        with _session.get(url, stream=True, timeout=60) as r:
            r.raise_for_status()
            total, done = int(r.headers.get("content-length") or 0), 0
            with open(path + ".part", "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
                    done += len(chunk)
                    if progress and total:
                        progress(done, total)
    except requests.RequestException as e:
        raise ScryfallError(f"Download failed: {e}") from e
    if total and done != total:
        raise ScryfallError("Download incomplete, please try again.")
    os.replace(path + ".part", path)
    return path


def _clean_env() -> dict:
    env = dict(os.environ)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # neue Version als eigenständige Instanz starten
    for k in [k for k in env if k.startswith("_MEI") or k.startswith("_PYI")]:
        env.pop(k, None)
    return env


def install_update(new_file: str, current_exe: str):
    """Ersetzt das laufende Programm nach dem Beenden durch die neue Version und startet sie neu."""
    import subprocess
    if sys.platform != "win32":
        return _install_update_posix(new_file, current_exe)
    bat = os.path.join(UPDATE_DIR, "update.bat")
    script = (
        "@echo off\r\n"
        "set n=0\r\n"
        ":retry\r\n"
        "timeout /t 1 /nobreak >nul\r\n"
        f'move /y "{new_file}" "{current_exe}" >nul 2>&1 && goto ok\r\n'
        "set /a n+=1\r\n"
        "if %n% lss 60 goto retry\r\n"
        f'start "" "{new_file}"\r\n'
        "goto end\r\n"
        ":ok\r\n"
        f'start "" "{current_exe}"\r\n'
        ":end\r\n"
        'del "%~f0"\r\n')
    with open(bat, "w", encoding="oem", errors="replace") as f:
        f.write(script)
    subprocess.Popen(["cmd", "/c", bat], env=_clean_env(), close_fds=True,
                     creationflags=0x08000000 | 0x00000200)  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP


def _install_update_posix(archive: str, current_exe: str):
    """macOS: Magifier.app austauschen, Linux: die Programmdatei austauschen (nach Ende dieses Prozesses)."""
    import shlex
    import shutil
    import subprocess
    new_dir = os.path.join(UPDATE_DIR, "new")
    shutil.rmtree(new_dir, ignore_errors=True)
    os.makedirs(new_dir)
    if sys.platform == "darwin":
        # ditto erhält Symlinks und Rechte im App-Bundle (zipfile nicht)
        subprocess.run(["ditto", "-x", "-k", archive, new_dir], check=True)
        new = next((os.path.join(new_dir, n) for n in os.listdir(new_dir) if n.endswith(".app")), None)
        marker = ".app/Contents/MacOS/"
        if marker not in current_exe or not new:
            raise ScryfallError("The downloaded update does not contain Magifier.app.")
        target = current_exe[:current_exe.index(marker) + 4]
        launch = f"open {shlex.quote(target)}"
    else:
        import tarfile
        with tarfile.open(archive) as t:
            t.extractall(new_dir, filter="data")
        new = os.path.join(new_dir, "Magifier")
        if not os.path.isfile(new):
            raise ScryfallError("The downloaded update does not contain the Magifier program.")
        os.chmod(new, 0o755)
        target = current_exe
        launch = f"nohup {shlex.quote(target)} >/dev/null 2>&1 &"
    q = shlex.quote
    script = (f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 1; done\n"
              f"rm -rf {q(target)}.old\n"
              f"if mv {q(target)} {q(target)}.old; then\n"
              f"  if mv {q(new)} {q(target)}; then rm -rf {q(target)}.old; else mv {q(target)}.old {q(target)}; fi\n"
              f"fi\n"
              f"rm -f {q(archive)}\n"
              f"{launch}\n")
    sh = os.path.join(UPDATE_DIR, "update.sh")
    with open(sh, "w", encoding="utf-8") as f:
        f.write(script)
    subprocess.Popen(["/bin/sh", sh], env=_clean_env(), close_fds=True, start_new_session=True)


def open_path(path: str):
    """Datei mit dem Standardprogramm des Systems öffnen."""
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606
    else:
        import subprocess
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path], close_fds=True,
                         start_new_session=True)