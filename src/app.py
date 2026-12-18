"""Magifier – Oberfläche (Tkinter + Sun-Valley-Theme)."""
from __future__ import annotations

import json
import os
import re
import sys
import time
import tempfile
import threading
import traceback
import webbrowser
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

from PIL import Image, ImageDraw, ImageGrab, ImageTk

import core
from core import CardEntry

try:
    import sv_ttk
except Exception:  # noqa: BLE001
    sv_ttk = None
try:
    from tkinterdnd2 import TkinterDnD, DND_FILES, DND_TEXT
    BaseTk = TkinterDnD.Tk
except Exception:  # noqa: BLE001
    TkinterDnD = None
    BaseTk = tk.Tk

IMG_TYPES = [("Images", "*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff"), ("All files", "*.*")]
BG = "#0f1a29"
STAGE_BG = (11, 20, 33)
ACCENT = "#86aed6"
MUTED = "#8899ad"
THUMB_W = 36


# Windows-Schriften und ihre Gegenstücke auf macOS/Linux (fehlende Familien ersetzt Tk sonst stillschweigend)
_FONT_SUB = {
    "darwin": {"Segoe UI": ("Helvetica Neue", "normal"), "Segoe UI Semibold": ("Helvetica Neue", "bold"),
               "Segoe UI Symbol": ("Apple Symbols", "normal"),
               "Bahnschrift SemiBold": ("Avenir Next Condensed", "bold"), "Consolas": ("Menlo", "normal")},
    "linux": {"Segoe UI": ("DejaVu Sans", "normal"), "Segoe UI Semibold": ("DejaVu Sans", "bold"),
              "Segoe UI Symbol": ("DejaVu Sans", "normal"),
              "Bahnschrift SemiBold": ("DejaVu Sans Condensed", "bold"), "Consolas": ("DejaVu Sans Mono", "normal")},
}
# macOS rechnet Punktgrößen mit 72 dpi statt 96: Schriften entsprechend größer wählen
FONT_K = 96 / 72 if sys.platform == "darwin" else 1.0


def uf(family: str, size: int) -> tuple:
    """Schrift-Tupel für Tk, auf macOS/Linux mit passender Ersatzschrift."""
    sub = _FONT_SUB.get("darwin" if sys.platform == "darwin" else "linux" if sys.platform != "win32" else "")
    if not sub or family not in sub:
        return (family, size)
    fam, weight = sub[family]
    return (fam, max(1, round(size * FONT_K)), weight)


def resource_path(name: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


HANDLE = 7  # half edge length of the resize handles (pixels)


class Tooltip:
    """Erklärung, die erscheint, wenn die Maus kurz über einem Element ruht."""

    def __init__(self, widget, text, delay=450):
        self.w, self.text, self.delay = widget, text, delay
        self.job = self.tip = None
        widget.bind("<Enter>", self._enter, add="+")
        widget.bind("<Leave>", self._leave, add="+")
        widget.bind("<ButtonPress>", self._leave, add="+")

    def _enter(self, _e=None):
        self._cancel()
        self.job = self.w.after(self.delay, self._show)

    def _cancel(self):
        if self.job:
            self.w.after_cancel(self.job)
            self.job = None

    def _show(self):
        self.job = None
        if self.tip or not self.w.winfo_exists():
            return
        f = self.w.winfo_fpixels("1i") / 96.0
        tw = tk.Toplevel(self.w)
        tw.wm_overrideredirect(True)
        tw.attributes("-topmost", True)
        fr = tk.Frame(tw, bg="#34506f", bd=0)
        fr.pack()
        tk.Label(fr, text=self.text, justify="left", wraplength=int(320 * f), bg="#172840", fg="#e3eaf3",
                 font=uf("Segoe UI", 10), padx=int(10 * f), pady=int(7 * f)).pack(padx=1, pady=1)
        tw.update_idletasks()
        x = self.w.winfo_rootx() + int(8 * f)
        y = self.w.winfo_rooty() - tw.winfo_reqheight() - int(6 * f)
        if y < 0:
            y = self.w.winfo_rooty() + self.w.winfo_height() + int(6 * f)
        x = min(x, self.w.winfo_screenwidth() - tw.winfo_reqwidth() - 4)
        tw.geometry(f"+{x}+{y}")
        self.tip = tw

    def _leave(self, _e=None):
        self._cancel()
        if self.tip:
            self.tip.destroy()
            self.tip = None


class App(BaseTk):
    def __init__(self):
        super().__init__()
        self.title(core.APP_TITLE)
        # macOS meldet immer 72 dpi (Retina skaliert das System selbst): dort Faktor 1
        self.f = 1.0 if sys.platform == "darwin" else self.winfo_fpixels("1i") / 96.0
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = int(min(1400 * self.f, sw * 0.95)), int(min(900 * self.f, sh * 0.9))
        self.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 3)}")
        self.minsize(int(min(1100 * self.f, sw * 0.8)), int(min(680 * self.f, sh * 0.7)))
        try:
            if sys.platform == "win32":
                self.iconbitmap(resource_path("icon.ico"))
            else:  # gilt auch für alle Dialogfenster
                self._icon_img = tk.PhotoImage(file=resource_path("icon.png"))
                self.iconphoto(True, self._icon_img)
        except Exception:  # noqa: BLE001
            pass
        if sv_ttk:
            # Sun-Valley-Theme in gedecktem Blaupausen-Blau (erzeugt von tools/make_blueprint_theme.py)
            bp = resource_path(os.path.join("theme_bp", "sv.tcl"))
            if os.path.exists(bp):
                sv_ttk.TCL_THEME_FILE_PATH = bp
            sv_ttk.set_theme("dark")
        self._dark_titlebar()

        self.entries: list[CardEntry] = []
        self.project_path: str | None = None
        self._thumbs: dict[int, ImageTk.PhotoImage] = {}
        self._stage_img = None
        self._view = None  # (card_x0, card_y0, k) Position/Maßstab der Karte auf der Bühne
        self._drag = None
        self._ghost_until = 0
        self._render_job = None
        self._undo, self._redo, self._snaps = [], [], {}  # Bildbearbeitung rückgängig/wiederholen
        self._lundo, self._lredo = [], []  # Kartenliste (Hinzufügen, Löschen, Reihenfolge, Anzahl)
        self._area = "art"  # zuletzt benutzter Bereich: Strg+Z/Y wirkt dort
        self._busy = 0
        self._ignore_select = False
        self._setting_name = False
        self._rename_job = None
        self.session_id: str | None = None
        self.session_name = self._default_session_name()
        self._saved_sig = ""
        self._loading = False
        core.PROXY_MARK = bool(core.load_settings().get("proxy_mark", True))

        self._styles()
        self._build_menu()
        self._build_ui()
        self._setup_dnd()
        self._update_layout_info()
        self._refresh_list()
        self._update_title()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(150, self._restore_last_session)
        self.after(3000, self._autosave)
        if getattr(sys, "frozen", False):
            self.after(2500, lambda: self.check_updates(manual=False))

    # ================================================================== Design
    def _dark_titlebar(self):
        if sys.platform != "win32":
            return
        try:
            import ctypes
            self.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            val = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
            cap = ctypes.c_int(0x29 << 16 | 0x1A << 8 | 0x0F)  # BGR von #0f1a29
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(cap), ctypes.sizeof(cap))
        except Exception:  # noqa: BLE001
            pass

    # Schriften (Punktgrößen bei Faktor 1.0); werden mit der gewählten Schriftgröße skaliert
    FONT_SPECS = {
        "title": ("Bahnschrift SemiBold", 20), "sub": ("Segoe UI", 10), "section": ("Bahnschrift SemiBold", 12),
        "muted": ("Segoe UI", 10), "cardname": ("Bahnschrift SemiBold", 15), "big": ("Segoe UI Semibold", 13),
        "body": ("Segoe UI", 11), "bodybig": ("Segoe UI", 12), "heading": ("Bahnschrift SemiBold", 10),
        "stage": ("Segoe UI Semibold", 15), "stagesmall": ("Segoe UI", 11), "mono": ("Consolas", 11),
    }
    # Pixelgrößen der Sun-Valley-Schriften (werden sonst nicht mit der Bildschirmskalierung vergrößert)
    SV_FONTS = {"SunValleyCaptionFont": 12, "SunValleyBodyFont": 14, "SunValleyBodyStrongFont": 14,
                "SunValleyBodyLargeFont": 18, "SunValleySubtitleFont": 20, "SunValleyTitleFont": 28,
                "SunValleyTitleLargeFont": 40, "SunValleyDisplayFont": 68}
    UI_SCALES = {"Small": 0.9, "Normal": 1.0, "Large": 1.15, "Very large": 1.3}

    def _styles(self):
        from tkinter import font as tkfont
        self.ui_scale = float(core.load_settings().get("ui_scale", 1.0))
        self.F = {k: tkfont.Font(self, font=uf(fam, size)) for k, (fam, size) in self.FONT_SPECS.items()}
        self._apply_scale(self.ui_scale, rerender=False)

    def _apply_scale(self, scale: float, rerender=True):
        from tkinter import font as tkfont
        self.ui_scale = scale
        for k, (fam, size) in self.FONT_SPECS.items():
            self.F[k].configure(size=max(7, round(size * scale * FONT_K)))
        for name, px in self.SV_FONTS.items():
            try:
                tkfont.nametofont(name).configure(size=-max(8, round(px * self.f * scale)))
            except tk.TclError:
                pass
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont",
                     "TkTooltipFont", "TkSmallCaptionFont", "TkIconFont"):
            try:
                tkfont.nametofont(name).configure(size=max(7, round(10 * scale * FONT_K)))
            except tk.TclError:
                pass
        s = ttk.Style(self)
        s.configure("Title.TLabel", font=self.F["title"])
        s.configure("Sub.TLabel", font=self.F["sub"], foreground=MUTED)
        s.configure("Section.TLabel", font=self.F["section"])
        s.configure("Muted.TLabel", font=self.F["muted"], foreground=MUTED)
        s.configure("CardName.TLabel", font=self.F["cardname"])
        s.configure("Big.TLabel", font=self.F["big"])
        s.configure("Treeview", rowheight=int((THUMB_W * 1.4 + 6) * self.f * scale), font=self.F["body"])
        s.configure("Treeview.Heading", font=self.F["heading"])
        s.configure("Plain.Treeview", rowheight=int(30 * self.f * scale), font=self.F["body"])
        if rerender and hasattr(self, "tree"):
            for col, wdt in (("#0", 240), ("set", 66), ("qty", 72)):
                self.tree.column(col, width=int(wdt * self.f * scale))
            self.right_panel.configure(width=int(310 * self.f * scale))
            for lbl in (self.i_name, self.art_lbl, self.rename_hint):
                lbl.configure(wraplength=int(270 * self.f * scale))
            self._refresh_list()
            core.save_settings(ui_scale=scale)

    @property
    def thumb_w(self):
        return int(THUMB_W * self.f * self.ui_scale)

    def _blueprint(self, cw, ch):
        """Hintergrund der Vorschau: dunkles Blaupausen-Blau mit feinem Raster (zwischengespeichert)."""
        key = (cw, ch)
        if getattr(self, "_bp_key", None) != key:
            img = Image.new("RGB", (cw, ch), STAGE_BG)
            d = ImageDraw.Draw(img)
            step = max(8, int(16 * self.f))
            minor, major = (16, 28, 44), (22, 38, 58)
            for i, x in enumerate(range(0, cw, step)):
                d.line((x, 0, x, ch), fill=major if i % 5 == 0 else minor)
            for i, y in enumerate(range(0, ch, step)):
                d.line((0, y, cw, y), fill=major if i % 5 == 0 else minor)
            self._bp_img, self._bp_key = img, key
        return self._bp_img.copy()

    def _scrollable(self, parent):
        """Senkrecht scrollbarer Bereich (Scrollleiste nur, wenn der Inhalt nicht passt)."""
        bg = ttk.Style(self).lookup("Card.TFrame", "background") or BG
        cv = tk.Canvas(parent, highlightthickness=0, bd=0, bg=bg)
        sb = ttk.Scrollbar(parent, orient="vertical", command=cv.yview)
        inner = ttk.Frame(cv, style="Card.TFrame")
        win = cv.create_window(0, 0, window=inner, anchor="nw")
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)

        def sync(_e=None):
            cv.itemconfigure(win, width=cv.winfo_width())
            cv.configure(scrollregion=(0, 0, cv.winfo_width(), inner.winfo_reqheight()))
            need = inner.winfo_reqheight() > cv.winfo_height() + 1
            if need and not sb.winfo_manager():
                sb.pack(side="right", fill="y", padx=(4, 0), before=cv)
            elif not need and sb.winfo_manager():
                sb.pack_forget()
                cv.yview_moveto(0)

        def wheel(e):
            w = self.winfo_containing(e.x_root, e.y_root)
            if w is not None and str(w).startswith(str(cv)) and inner.winfo_reqheight() > cv.winfo_height():
                cv.yview_scroll(int(-e.delta / 120) * 2, "units")

        inner.bind("<Configure>", sync)
        cv.bind("<Configure>", sync)
        self.bind_all("<MouseWheel>", wheel, add="+")
        return inner

    def _hscrollable(self, parent):
        """Waagerecht scrollbarer Streifen (für die Exportleiste bei schmalem Fenster)."""
        bg = ttk.Style(self).lookup("Card.TFrame", "background") or BG
        box = ttk.Frame(parent, style="Card.TFrame")
        box.pack(side="left", fill="x", expand=True)
        cv = tk.Canvas(box, highlightthickness=0, bd=0, bg=bg, height=1)
        sb = ttk.Scrollbar(box, orient="horizontal", command=cv.xview)
        inner = ttk.Frame(cv, style="Card.TFrame")
        cv.create_window(0, 0, window=inner, anchor="nw")
        cv.configure(xscrollcommand=sb.set)
        cv.pack(side="top", fill="x", expand=True)

        def sync(_e=None):
            h = inner.winfo_reqheight()
            if int(float(cv.cget("height"))) != h:
                cv.configure(height=h)
            cv.configure(scrollregion=(0, 0, inner.winfo_reqwidth(), h))
            need = inner.winfo_reqwidth() > cv.winfo_width() + 1
            if need and not sb.winfo_manager():
                sb.pack(side="top", fill="x", pady=(4, 0))
            elif not need and sb.winfo_manager():
                sb.pack_forget()
                cv.xview_moveto(0)

        def wheel(e):
            w = self.winfo_containing(e.x_root, e.y_root)
            if w is not None and str(w).startswith(str(box)) and sb.winfo_manager():
                cv.xview_scroll(int(-e.delta / 120) * 3, "units")

        inner.bind("<Configure>", sync)
        cv.bind("<Configure>", sync)
        self.bind_all("<Shift-MouseWheel>", wheel, add="+")
        self.bind_all("<MouseWheel>", wheel, add="+")
        return inner

    def _card(self, parent, **kw):
        """Ein Panel mit leicht abgesetztem Hintergrund."""
        return ttk.Frame(parent, style="Card.TFrame", padding=kw.pop("padding", 12), **kw)

    # ================================================================== Menü
    def _build_menu(self):
        m = tk.Menu(self)
        f = tk.Menu(m, tearoff=False)
        f.add_command(label="New session", command=self.new_project, accelerator="Ctrl+N")
        f.add_command(label="Sessions…", command=self.sessions_dialog, accelerator="Ctrl+O")
        f.add_command(label="Rename session…", command=self.rename_current_session)
        f.add_separator()
        f.add_command(label="Export as file (.mtgproxy)…", command=self.save_project, accelerator="Ctrl+S")
        f.add_command(label="Open file (.mtgproxy)…", command=self.open_project)
        f.add_separator()
        f.add_command(label="Import deck from link…", command=self.deck_dialog)
        f.add_command(label="Paste card list…", command=self.bulk_dialog)
        f.add_command(label="Export card list (.txt)…", command=self.export_card_list)
        f.add_command(label="Copy card list", command=lambda: self.export_card_list(clipboard=True))
        f.add_separator()
        f.add_command(label="Export PDF…", command=self.export_pdf, accelerator="Ctrl+P")
        f.add_command(label="Export single images…", command=self.export_images_dialog, accelerator="Ctrl+E")
        f.add_separator()
        f.add_command(label="Exit", command=self.destroy)
        m.add_cascade(label="File", menu=f)
        v = tk.Menu(m, tearoff=False)
        cur = next((k for k, sc in self.UI_SCALES.items() if abs(sc - self.ui_scale) < 1e-3), "Normal")
        self.scale_var = tk.StringVar(value=cur)
        for label, sc in self.UI_SCALES.items():
            v.add_radiobutton(label=f"Font size: {label}", variable=self.scale_var, value=label,
                              command=lambda sc=sc: self._apply_scale(sc))
        v.add_separator()
        self.proxy_var = tk.BooleanVar(value=core.PROXY_MARK)
        v.add_checkbutton(label="Show “PROXY – NOT FOR SALE” on the cards", variable=self.proxy_var,
                          command=self._proxy_changed)
        m.add_cascade(label="View", menu=v)
        h = tk.Menu(m, tearoff=False)
        h.add_command(label="User guide", command=self.show_help)
        h.add_command(label="Print calibration…", command=self.calibration_dialog)
        h.add_command(label="Check for updates…", command=lambda: self.check_updates(manual=True))
        h.add_command(label="Report a bug…", command=self.report_bug)
        h.add_separator()
        h.add_command(label=f"Version {core.APP_VERSION}", state="disabled")
        m.add_cascade(label="Help", menu=h)
        self.config(menu=m)
        self.bind("<Control-o>", lambda e: self.sessions_dialog())
        self.bind("<Control-n>", lambda e: self.new_project())
        self.bind("<Control-s>", lambda e: self.save_project())
        self.bind("<Control-p>", lambda e: self.export_pdf())
        self.bind("<Control-e>", lambda e: self.export_images_dialog())
        self.bind("<Control-v>", self._paste)
        for seq in ("<Control-z>", "<Control-Z>"):
            self.bind(seq, lambda e: self._key_step(True))
        for seq in ("<Control-y>", "<Control-Y>", "<Control-Shift-z>", "<Control-Shift-Z>"):
            self.bind(seq, lambda e: self._key_step(False))
        self.bind_all("<ButtonPress>", self._note_area, add="+")

    # ================================================================== Aufbau
    def _build_ui(self):
        root = ttk.Frame(self, padding=(16, 12, 16, 8))
        root.pack(fill="both", expand=True)

        # ---- Kopfzeile
        head = ttk.Frame(root)
        head.pack(fill="x")
        tbox = ttk.Frame(head)
        tbox.pack(side="left")
        ttk.Label(tbox, text=core.APP_TITLE, style="Title.TLabel").pack(anchor="w")
        ttk.Label(tbox, text="Scryfall cards · your own artwork · print-ready PDF at 63 × 88 mm",
                  style="Sub.TLabel").pack(anchor="w")

        imp = ttk.Frame(head)
        imp.pack(side="right", fill="x", expand=True, padx=(40, 0))
        ttk.Button(imp, text="Paste list…", command=self.bulk_dialog).pack(side="right")
        ttk.Button(imp, text="Import deck…", command=self.deck_dialog).pack(side="right", padx=6)
        ttk.Button(imp, text="Add", style="Accent.TButton",
                   command=self._add_from_entry).pack(side="right", padx=(6, 0))
        self.query = tk.StringVar()
        self.q_entry = ttk.Entry(imp, textvariable=self.query, font=self.F["bodybig"])
        self.q_entry.pack(side="right", fill="x", expand=True, ipady=3)
        self.q_entry.bind("<Return>", lambda e: self._add_from_entry())
        self._placeholder(self.q_entry, self.query, "Scryfall link, Moxfield/Archidekt deck or card name …")

        # ---- Hauptbereich
        body = ttk.Frame(root)
        body.pack(fill="both", expand=True, pady=(12, 10))

        # Links: Kartenliste
        left = self._card(body, padding=10)
        self._left_path = str(left)
        left.pack(side="left", fill="y")
        lh = ttk.Frame(left)
        lh.pack(fill="x")
        ttk.Label(lh, text="Cards", style="Section.TLabel").pack(side="left")
        self.count_lbl = ttk.Label(lh, text="", style="Muted.TLabel")
        self.count_lbl.pack(side="right")

        tf = ttk.Frame(left)
        tf.pack(fill="both", expand=True, pady=(8, 8))
        self.tree = ttk.Treeview(tf, columns=("set", "qty"), show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="Name", anchor="w")
        self.tree.heading("set", text="Set", anchor="w")
        self.tree.heading("qty", text="Qty", anchor="center")
        self.tree.column("#0", width=int(240 * self.f * self.ui_scale), stretch=True)
        self.tree.column("set", width=int(66 * self.f * self.ui_scale), stretch=False)
        self.tree.column("qty", width=int(72 * self.f * self.ui_scale), stretch=False, anchor="center")
        sb = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Delete>", lambda e: self.remove_card())
        # Reihenfolge per Drag & Drop
        self.tree.bind("<ButtonPress-1>", self._row_press, add="+")
        self.tree.bind("<B1-Motion>", self._row_drag, add="+")
        self.tree.bind("<ButtonRelease-1>", self._row_drop, add="+")
        self.tree.bind("<Motion>", self._row_hover, add="+")
        self.tree.bind("<MouseWheel>", lambda e: self._close_qty(), add="+")
        self._qty_edit = None
        self.tree.bind("<plus>", lambda e: self.change_copies(1))
        self.tree.bind("<minus>", lambda e: self.change_copies(-1))

        lb = ttk.Frame(left)
        ttk.Button(lb, text="▲", width=3, command=lambda: self.move(-1)).pack(side="left")
        ttk.Button(lb, text="▼", width=3, command=lambda: self.move(1)).pack(side="left", padx=4)
        ttk.Button(lb, text="Duplicate", command=self.duplicate).pack(side="left")
        ttk.Button(lb, text="Remove", command=self.remove_card).pack(side="left", padx=4)
        self.w_lundo = ttk.Button(lb, text="↶", width=3, command=self.list_undo)
        self.w_lundo.pack(side="left")
        self.w_lredo = ttk.Button(lb, text="↷", width=3, command=self.list_redo)
        self.w_lredo.pack(side="left", padx=4)
        Tooltip(self.w_lundo, "Undo a change to the card list, e.g. bring back a removed card (Ctrl+Z after "
                              "clicking the list)")
        Tooltip(self.w_lredo, "Redo a change to the card list (Ctrl+Y after clicking the list)")
        self._list_panel = left
        w = ttk.Button(lb, text="Clear", command=self.clear_all)
        w.pack(side="right")
        Tooltip(w, "Remove all cards from the list (↶ brings them back)")
        tb = ttk.Button(left, text="Generate Token…", command=self.token_dialog)
        # unten verankert (vor der Liste gepackt), damit sie bei kleinem Fenster sichtbar bleiben
        tb.pack(side="bottom", fill="x", pady=(6, 0), before=tf)
        lb.pack(side="bottom", fill="x", before=tf)
        Tooltip(tb, "Create your own token card: name, colors, type, power/toughness and rules text.")

        # Rechts: Inspektor
        right = self._card(body, padding=14)
        right.pack(side="right", fill="y")
        right.configure(width=int(310 * self.f * self.ui_scale))
        self.right_panel = right
        right.pack_propagate(False)
        self._build_inspector(self._scrollable(right))

        # Mitte: Bühne
        mid = ttk.Frame(body)
        mid.pack(side="left", fill="both", expand=True, padx=12)
        tbar = ttk.Frame(mid)
        tbar.pack(fill="x", pady=(0, 6))
        # Umschalter Bearbeiten / PDF-Vorschau
        self.preview = tk.BooleanVar(value=False)
        seg = ttk.Frame(tbar)
        seg.pack(side="left", padx=(0, 16))
        b1 = ttk.Radiobutton(seg, text="✎  Edit", value=0, variable=self.preview,
                             style="Toolbutton", command=self._preview_toggled)
        b1.pack(side="left")
        b2 = ttk.Radiobutton(seg, text="▤  PDF preview", value=1, variable=self.preview,
                             style="Toolbutton", command=self._preview_toggled)
        b2.pack(side="left", padx=(2, 0))
        Tooltip(b1, "Place and edit the artwork of the selected card.")
        Tooltip(b2, "Shows the pages exactly as they will appear in the PDF: paper size, bleed, spacing, "
                    "crop marks and cut lines. Click a card to edit it.")
        self.pv_page = 0
        self.pv_bar = ttk.Frame(tbar)
        ttk.Button(self.pv_bar, text="◀", width=3, command=lambda: self._pv_turn(-1)).pack(side="left")
        self.pv_lbl = ttk.Label(self.pv_bar, text="", style="Big.TLabel", width=14, anchor="center")
        self.pv_lbl.pack(side="left", padx=6)
        ttk.Button(self.pv_bar, text="▶", width=3, command=lambda: self._pv_turn(1)).pack(side="left")
        tb = self.edit_bar = ttk.Frame(tbar)
        tb.pack(side="left", fill="x", expand=True)
        self.w_fit = ttk.Button(tb, text="⤢  Fit", command=self.reset_art_pos)
        self.w_fit.pack(side="left")
        self.w_flip = ttk.Button(tb, text="⇋  Flip", command=self.flip_art)
        self.w_flip.pack(side="left", padx=(6, 0))
        self.w_undo = ttk.Button(tb, text="↶  Undo", command=self.undo)
        self.w_undo.pack(side="left", padx=(16, 0))
        self.w_redo = ttk.Button(tb, text="↷  Redo", command=self.redo)
        self.w_redo.pack(side="left", padx=6)
        # zweite Zeile: Zoom und Drehung (wirken auf Artwork oder Overlay, je nach „Move“)
        self.tbar = tbar
        tr = self.edit_row = ttk.Frame(mid)
        tr.pack(fill="x", pady=(0, 6), after=tbar)
        tr.columnconfigure((0, 1), weight=1, uniform="tools")
        zf = ttk.Frame(tr)
        self.zoom_row = zf
        for w, tip in ((self.w_fit, "Fit: the image fills the area completely again."),
                       (self.w_flip, "Flip: mirror the image horizontally."), (self.w_undo, "Undo (Ctrl+Z)"),
                       (self.w_redo, "Redo (Ctrl+Y)")):
            Tooltip(w, tip)
        ttk.Label(zf, text="Zoom", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        self.zoom_lbl = ttk.Label(zf, text="", style="Muted.TLabel", width=6, anchor="e")
        self.zoom_lbl.pack(side="right")
        self.w_zoom_out = ttk.Button(zf, text="−", width=2, command=lambda: self.zoom_by(1 / 1.15))
        self.w_zoom_out.pack(side="left")
        self.w_zoom_in = ttk.Button(zf, text="+", width=2, command=lambda: self.zoom_by(1.15))
        self.w_zoom_in.pack(side="right")
        self.zoom = tk.DoubleVar(value=1.0)
        self.w_zoom = ttk.Scale(zf, from_=1.0, to=core.MAX_ZOOM, variable=self.zoom, command=self._zoom_slider,
                                length=int(40 * self.f))
        self.w_zoom.pack(side="left", fill="x", expand=True, padx=6)
        self.rot = self._rotation_row(tr)
        self._tools_narrow = None
        self._fit_tools(mid.winfo_reqwidth())
        mid.bind("<Configure>", lambda e: self._fit_tools(e.width) if e.widget is mid else None, add="+")

        self.canvas = tk.Canvas(mid, bg="#0b1421", highlightthickness=0, takefocus=1)
        self.canvas.pack(fill="both", expand=True)
        self.hint = ttk.Label(mid, text="", style="Muted.TLabel", anchor="center")
        self.hint.pack(fill="x", pady=(6, 0))
        c = self.canvas
        c.bind("<Configure>", lambda e: self._schedule_render(fast=False))
        c.bind("<ButtonPress-1>", self._press)
        c.bind("<B1-Motion>", self._motion)
        c.bind("<ButtonRelease-1>", self._release)
        c.bind("<Motion>", self._hover)
        c.bind("<MouseWheel>", self._wheel)
        c.bind("<Double-Button-1>", lambda e: None if self.preview.get() else self.reset_art_pos())
        for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            c.bind(f"<{key}>", lambda e, dx=dx, dy=dy: self.nudge(dx, dy, 0.01))
            c.bind(f"<Shift-{key}>", lambda e, dx=dx, dy=dy: self.nudge(dx, dy, 0.05))
        c.bind("<plus>", lambda e: self.zoom_by(1.1))
        c.bind("<minus>", lambda e: self.zoom_by(1 / 1.1))

        # ---- Exportleiste
        foot = self._card(root, padding=(14, 10))
        foot_title = ttk.Label(foot, text="PDF export", style="Section.TLabel")
        foot_title.pack(side="left", padx=(0, 16), anchor="n")
        flow = self._hscrollable(foot)

        def field(label, widget, tip):
            fr = ttk.Frame(flow)
            fr.pack(side="left", padx=(0, 16))
            lbl = ttk.Label(fr, text=label, style="Muted.TLabel")
            lbl.pack(anchor="w")
            w = widget(fr)
            w.pack(anchor="w")
            Tooltip(lbl, tip)
            Tooltip(w, tip)

        self.page = tk.StringVar(value="A4")
        self.bleed = tk.DoubleVar(value=1.0)
        self.gap = tk.DoubleVar(value=0.0)
        self.cutmarks = tk.BooleanVar(value=True)
        self.lossless = tk.BooleanVar(value=False)
        self.cutlines = tk.BooleanVar(value=False)
        self.cutcolor = tk.StringVar(value="#ffffff")
        self.cutstyle = tk.StringVar(value="dashed")
        self.cutcorners = tk.BooleanVar(value=False)
        self.cornerlen = tk.DoubleVar(value=2.0)

        def page_w(p):
            cb = ttk.Combobox(p, textvariable=self.page, values=list(core.PAGE_SIZES), width=7, state="readonly")
            cb.bind("<<ComboboxSelected>>", lambda e: self._update_layout_info())
            return cb

        def spin(var, to):
            def mk(p):
                sp = ttk.Spinbox(p, from_=0, to=to, increment=0.5, width=6, textvariable=var,
                                 command=self._update_layout_info)
                sp.bind("<FocusOut>", lambda e: self._update_layout_info())
                sp.bind("<Return>", lambda e: self._update_layout_info())
                return sp
            return mk

        field("Paper", page_w, "Paper size of the PDF. A4 fits 3 × 3 cards, A3 considerably more.")
        field("Bleed (mm)", spin(self.bleed, 5),
              "Extends every card by this amount on all sides (the card border is continued outwards). "
              "That way no white slivers remain if you cut slightly off. The cut edge stays exactly 63 × 88 mm.\n"
              "Home printing: 1 mm. Print services such as MakePlayingCards usually want 3 mm (1/8 inch).")
        field("Spacing (mm)", spin(self.gap, 10),
              "Gap between the cards. 0 mm = cards touch each other (one cut separates two "
              "cards). With spacing you need two cuts per card but have more tolerance.")
        opt = ttk.Frame(flow)
        opt.pack(side="left")
        w = ttk.Checkbutton(opt, text="Crop marks", variable=self.cutmarks, command=self._export_opts_changed)
        w.pack(anchor="w")
        Tooltip(w, "Black lines from the card edges to the edge of the paper that show where to cut. "
                   "They are outside the cards and are not visible after cutting.")
        w = ttk.Checkbutton(opt, text="Lossless", variable=self.lossless)
        w.pack(anchor="w")
        Tooltip(w, "Stores the card images as PNG instead of JPEG (quality 95). Slightly sharper, "
                   "but the PDF file becomes many times larger. Not needed for normal printing.")
        self.duplex = tk.BooleanVar(value=False)
        self.back_image = tk.StringVar(value="")
        row = ttk.Frame(opt)
        row.pack(anchor="w")
        w = ttk.Checkbutton(row, text="Double-sided", variable=self.duplex, command=self._export_opts_changed)
        w.pack(side="left")
        Tooltip(w, "Adds a back page after every page, mirrored so each back lands behind its card when "
                   "you print double-sided (flip on long edge).\nDouble-faced cards get their real back face "
                   "(import them with back faces). All other cards get your card back image, or stay blank.")
        self.w_backimg = ttk.Button(row, text="Card back…", width=10, command=self._choose_back_image)
        self.w_backimg.pack(side="left", padx=(6, 0))
        self._backimg_tip = Tooltip(self.w_backimg, "")
        self._update_back_tip()
        opt2 = ttk.Frame(flow)
        opt2.pack(side="left", padx=(16, 0))
        w = ttk.Checkbutton(opt2, text="Cut lines over cards", variable=self.cutlines,
                            command=self._export_opts_changed)
        w.pack(anchor="w")
        Tooltip(w, "Draws the cut lines across the whole page, including over the images. "
                   "Helpful when cutting with scissors or a ruler. Color and line style can be chosen.")
        row = ttk.Frame(opt2)
        row.pack(anchor="w", pady=(2, 0))
        self.w_cutcolor = tk.Label(row, text="", width=3, bg=self.cutcolor.get(), relief="solid", bd=1,
                                   cursor="hand2")
        self.w_cutcolor.pack(side="left", padx=(2, 6), ipady=1)
        self.w_cutcolor.bind("<Button-1>", lambda e: self._pick_cut_color())
        Tooltip(self.w_cutcolor, "Color of the cut lines over the cards (click to change). "
                                 "White or grey stands out on dark images and is the least distracting.")
        self.w_cutstyle = ttk.Combobox(row, values=list(core.CUT_STYLES.values()), width=11, state="readonly")
        self.w_cutstyle.set(core.CUT_STYLES[self.cutstyle.get()])
        self.w_cutstyle.pack(side="left")
        self.w_cutstyle.bind("<<ComboboxSelected>>", lambda e: self._cutstyle_changed())
        Tooltip(self.w_cutstyle, "Line style of the cut lines: solid, dashed or dotted.")
        row = ttk.Frame(opt2)
        row.pack(anchor="w", pady=(2, 0))
        w = ttk.Checkbutton(row, text="Corners only", variable=self.cutcorners, command=self._corners_changed)
        w.pack(side="left")
        tip = ("Draws the cut lines only at the corners of each card, this many mm into the card. If you round "
               "the corners with a corner punch afterwards, the lines are cut away with them. Choose a bit less "
               "than the radius of your punch, e.g. 2 to 2.8 mm for a 3 mm punch.")
        Tooltip(w, tip)
        sp = ttk.Spinbox(row, from_=0.5, to=20, increment=0.1, width=5, textvariable=self.cornerlen,
                         command=self._corners_changed)
        sp.pack(side="left", padx=(6, 3))
        sp.bind("<FocusOut>", lambda e: self._corners_changed())
        sp.bind("<Return>", lambda e: self._corners_changed())
        Tooltip(sp, tip)
        ttk.Label(row, text="mm", style="Muted.TLabel").pack(side="left")

        ex = ttk.Frame(foot)
        ex.pack(side="right", before=foot_title)
        w = ttk.Button(ex, text="Images…", command=self.export_images_dialog)
        w.pack(side="bottom", fill="x", pady=(6, 0))
        Tooltip(w, "Saves every card as its own image file with bleed, for print services such as "
                   "MakePlayingCards (Ctrl+E).")
        w = ttk.Button(ex, text="Export PDF", style="Accent.TButton", command=self.export_pdf)
        w.pack(side="top", fill="x", ipadx=10, ipady=4)
        Tooltip(w, "Creates the print-ready PDF (Ctrl+P). When printing, always choose “Actual size” "
                   "or 100 %.")
        self.layout_lbl = ttk.Label(foot, text="", style="Muted.TLabel", justify="right")
        self.layout_lbl.pack(side="right", padx=16, before=foot_title)
        Tooltip(self.layout_lbl, "This many cards fit on one page with the current settings.")

        # ---- Statusleiste
        sbar = ttk.Frame(root)
        # Statuszeile und Exportleiste vor dem Hauptbereich packen: sie behalten ihren Platz, der Hauptbereich schrumpft
        sbar.pack(side="bottom", fill="x", pady=(6, 0), before=body)
        foot.pack(side="bottom", fill="x", before=body)

        self.status = ttk.Label(sbar, text="Ready.", style="Muted.TLabel")
        self.status.pack(side="left")
        self.progress = ttk.Progressbar(sbar, mode="indeterminate", length=int(220 * self.f))

    def _build_inspector(self, p):
        self.i_name = ttk.Label(p, text="No card selected", style="CardName.TLabel",
                                wraplength=int(270 * self.f * self.ui_scale), justify="left")
        self.i_name.pack(anchor="w")
        self.i_sub = ttk.Label(p, text="", style="Muted.TLabel")
        self.i_sub.pack(anchor="w", pady=(2, 0))
        self.i_link = ttk.Label(p, text="", style="Muted.TLabel", cursor="hand2", foreground=ACCENT)
        self.i_link.pack(anchor="w")
        self.i_link.bind("<Button-1>", lambda e: self.cur and self.cur.scryfall_uri and
                         webbrowser.open(self.cur.scryfall_uri))
        self.w_prints = ttk.Button(p, text="Change printing…", command=self.printing_dialog)
        self.w_prints.pack(fill="x", pady=(8, 0))
        Tooltip(self.w_prints, "Pick another printing (set / artwork) of this card as the base.\n"
                               "Your artwork and settings are kept.")
        self.rename_hint = ttk.Label(p, text="Custom card name (the original is shown small below)",
                                     style="Muted.TLabel", wraplength=int(270 * self.f * self.ui_scale))
        self.rename_hint.pack(anchor="w", pady=(10, 2))
        self.rename_var = tk.StringVar()
        self.w_rename = ttk.Entry(p, textvariable=self.rename_var, font=self.F["body"])
        self.w_rename.pack(fill="x")
        self.rename_var.trace_add("write", lambda *_: self._rename_changed())

        ttk.Separator(p).pack(fill="x", pady=12)
        ttk.Label(p, text="Your artwork", style="Section.TLabel").pack(anchor="w")
        self.w_art_btn = ttk.Button(p, text="Choose image…", style="Accent.TButton", command=self.choose_art)
        self.w_art_btn.pack(fill="x", pady=(8, 4))
        row = ttk.Frame(p)
        row.pack(fill="x")
        self.w_paste = ttk.Button(row, text="Paste (Ctrl+V)", command=self._paste)
        self.w_paste.pack(side="left", fill="x", expand=True)
        self.w_art_rm = ttk.Button(row, text="Remove", command=self.remove_art)
        self.w_art_rm.pack(side="left", padx=(4, 0))
        self.art_lbl = ttk.Label(p, text="", style="Muted.TLabel", wraplength=int(270 * self.f * self.ui_scale))
        self.art_lbl.pack(anchor="w", pady=(6, 8))
        ttk.Label(p, text="Artist of your image (replaces the name at the bottom)", style="Muted.TLabel",
                  wraplength=int(270 * self.f * self.ui_scale)).pack(anchor="w", pady=(0, 2))
        self._artist_job = None
        self._info_tried = set()
        self.artist_var = tk.StringVar()
        self.w_artist = ttk.Entry(p, textvariable=self.artist_var, font=self.F["body"])
        self.w_artist.pack(fill="x", pady=(0, 10))
        self.artist_var.trace_add("write", lambda *_: self._artist_changed())

        self.mode = tk.StringVar(value="box")
        self.w_mode1 = ttk.Radiobutton(p, text="Replace image area only", value="box",
                                       variable=self.mode, command=self._mode_changed)
        self.w_mode1.pack(anchor="w")
        self.w_mode2 = ttk.Radiobutton(p, text="Full art with card text", value="frame",
                                       variable=self.mode, command=self._mode_changed)
        self.w_mode2.pack(anchor="w", pady=(2, 0))
        self.w_mode3 = ttk.Radiobutton(p, text="Complete image (custom card design)", value="full",
                                       variable=self.mode, command=self._mode_changed)
        self.w_mode3.pack(anchor="w", pady=(2, 0))

        # Optionen für Full Art mit Text
        anchor = ttk.Frame(p)
        anchor.pack(fill="x")
        self.frame_opts = ttk.Frame(anchor)
        self.frame_style = tk.StringVar(value="dark")
        fo1 = ttk.Frame(self.frame_opts)
        fo1.pack(fill="x", pady=(8, 0))
        ttk.Label(fo1, text="Text panels", style="Muted.TLabel").pack(side="left")
        ttk.Radiobutton(fo1, text="Dark", value="dark", variable=self.frame_style,
                        command=self._frame_changed).pack(side="left", padx=(10, 0))
        ttk.Radiobutton(fo1, text="Light", value="light", variable=self.frame_style,
                        command=self._frame_changed).pack(side="left", padx=(8, 0))
        fo2 = ttk.Frame(self.frame_opts)
        fo2.pack(fill="x", pady=(6, 0))
        ttk.Label(fo2, text="Opacity", style="Muted.TLabel").pack(side="left")
        self.plate_alpha = tk.DoubleVar(value=170)
        ttk.Scale(fo2, from_=40, to=255, variable=self.plate_alpha,
                  command=lambda v: self._frame_changed(delay=150)).pack(side="left", fill="x", expand=True, padx=8)
        self.border = tk.BooleanVar(value=True)
        ttk.Checkbutton(self.frame_opts, text="Black border", variable=self.border,
                        command=self._frame_changed).pack(anchor="w", pady=(6, 0))

        ttk.Separator(p).pack(fill="x", pady=12)
        ttk.Label(p, text="Overlay", style="Section.TLabel").pack(anchor="w")
        ttk.Label(p, text="Transparent image (PNG) on top of the artwork, for a small extra on the original card",
                  style="Muted.TLabel", wraplength=int(270 * self.f * self.ui_scale)).pack(anchor="w", pady=(2, 6))
        row = ttk.Frame(p)
        row.pack(fill="x")
        self.w_ov_btn = ttk.Button(row, text="Choose overlay…", command=self.choose_overlay)
        self.w_ov_btn.pack(side="left", fill="x", expand=True)
        self.w_ov_rm = ttk.Button(row, text="Remove", command=self.remove_overlay)
        self.w_ov_rm.pack(side="left", padx=(4, 0))
        ov_anchor = ttk.Frame(p)
        ov_anchor.pack(fill="x")
        self.ov_opts = ttk.Frame(ov_anchor)
        o1 = ttk.Frame(self.ov_opts)
        o1.pack(fill="x", pady=(8, 0))
        ttk.Label(o1, text="Move", style="Muted.TLabel").pack(side="left")
        self.layer = tk.StringVar(value="art")
        self.w_layer_art = ttk.Radiobutton(o1, text="Artwork", value="art", variable=self.layer,
                                           command=self._layer_changed)
        self.w_layer_art.pack(side="left", padx=(10, 0))
        w = ttk.Radiobutton(o1, text="Overlay", value="overlay", variable=self.layer, command=self._layer_changed)
        w.pack(side="left", padx=(8, 0))
        Tooltip(w, "Which image the mouse, the arrow keys and Fit, Flip, Zoom and Rotation act on.")
        o2 = ttk.Frame(self.ov_opts)
        o2.pack(fill="x", pady=(6, 0))
        ttk.Label(o2, text="Opacity", style="Muted.TLabel").pack(side="left")
        self.ov_alpha = tk.DoubleVar(value=255)
        ttk.Scale(o2, from_=20, to=255, variable=self.ov_alpha,
                  command=lambda v: self._overlay_changed(delay=60)).pack(side="left", fill="x", expand=True, padx=8)
        self.ov_clip = tk.BooleanVar(value=True)
        ttk.Checkbutton(self.ov_opts, text="Keep inside the image area", variable=self.ov_clip,
                        command=self._overlay_changed).pack(anchor="w", pady=(6, 0))

        ttk.Separator(p).pack(fill="x", pady=12)
        bh = ttk.Frame(p)
        bh.pack(fill="x")
        ttk.Label(bh, text="Image area", style="Section.TLabel").pack(side="left")
        self.w_resetbox = ttk.Button(bh, text="Reset", command=self.reset_box)
        self.w_resetbox.pack(side="right")
        Tooltip(self.w_resetbox, "Resets the image area to the automatically detected default for this card.")
        ttk.Label(p, text="Drag the white handles in the preview to adjust it", style="Muted.TLabel",
                  wraplength=int(270 * self.f * self.ui_scale)).pack(anchor="w", pady=(2, 0))


    def _fit_tools(self, width):
        """Schmales Fenster: Zoom und Drehung untereinander, Knöpfe nur als Symbol."""
        narrow = width < 470 * self.f * self.ui_scale
        if narrow == self._tools_narrow:
            return
        self._tools_narrow = narrow
        for w, icon, name in ((self.w_fit, "⤢", "Fit"), (self.w_flip, "⇋", "Flip"), (self.w_undo, "↶", "Undo"),
                              (self.w_redo, "↷", "Redo")):
            w.config(text=icon if narrow else f"{icon}  {name}", width=3 if narrow else 0)
        if narrow:
            self.zoom_row.grid(row=0, column=0, columnspan=2, sticky="ew", padx=0)
            self.rot["row"].grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        else:
            self.zoom_row.grid(row=0, column=0, columnspan=1, sticky="ew", padx=(0, 18))
            self.rot["row"].grid(row=0, column=1, columnspan=1, sticky="ew", pady=0)

    def _angle_attr(self, e) -> str:
        return "ov_angle" if self._on_overlay(e) else "art_angle"

    def _rotation_row(self, parent) -> dict:
        """Schieberegler und Textfeld (−180 bis 180°, gerade = Mitte) für das Artwork bzw. das gewählte Overlay."""
        row = ttk.Frame(parent)
        ttk.Label(row, text="Rotation", style="Muted.TLabel").pack(side="left")
        r = {"row": row, "num": tk.DoubleVar(value=0), "txt": tk.StringVar(value="0"), "busy": False}
        ttk.Label(row, text="°", style="Muted.TLabel").pack(side="right")
        r["entry"] = ttk.Entry(row, textvariable=r["txt"], width=5, font=self.F["body"], justify="right")
        r["entry"].pack(side="right", padx=(0, 3))
        r["scale"] = ttk.Scale(row, from_=-180, to=180, variable=r["num"], length=int(40 * self.f),
                               command=lambda v: self._turn(r, self._snap_angle(float(v))))
        r["scale"].pack(side="left", fill="x", expand=True, padx=8)
        r["scale"].bind("<ButtonPress-1>", lambda ev: self._rot_press(r, ev))
        for key, step in (("Left", -1), ("Down", -1), ("Right", 1), ("Up", 1)):  # einzelne Grade, ohne Einrasten
            r["scale"].bind(f"<{key}>", lambda ev, step=step: self._rot_step(r, step))
        Tooltip(r["scale"], "The middle is 0° (straight): left turns left, right turns right. Snaps gently to 0, 45, "
                            "90, 135 and 180°. Arrow keys turn by exactly 1°.")
        r["txt"].trace_add("write", lambda *_: self._turn_typed(r))
        for seq in ("<Return>", "<FocusOut>"):
            r["entry"].bind(seq, lambda ev: self._show_angle(r))
        Tooltip(r["entry"], "Angle in degrees, -180 to 180 (decimals allowed). Negative turns left, positive turns right, "
                            "0 is the original position.")
        return r

    @staticmethod
    def _signed(deg: float) -> float:
        """Winkel als −180 bis 180° (gespeichert wird 0 bis 360°)."""
        return 180 - (180 - deg) % 360

    @staticmethod
    def _snap_angle(deg: float) -> float:
        """Zieht den Regler sanft zu Vielfachen von 45°: innerhalb von 4° rastet er ein. Bis 12° wird der Weg
        gedehnt statt übersprungen, so bleibt jeder Winkel erreichbar und es gibt keinen Sprung."""
        hold, reach = 4.0, 12.0
        target = round(deg / 45) * 45
        d = deg - target
        if abs(d) <= hold:
            return float(target)
        if abs(d) < reach:
            d = (abs(d) - hold) * reach / (reach - hold) * (1 if d > 0 else -1)
        return target + d

    def _rot_press(self, r, ev):
        """Klick neben den Griff: direkt dorthin springen (sonst geht es nur in 1°-Schritten)."""
        sc = r["scale"]
        sc.focus_set()
        if "disabled" in sc.state() or "slider" in str(sc.identify(ev.x, ev.y)):
            return None
        self._turn(r, self._snap_angle(float(sc.get(ev.x, ev.y))))
        sc.update_idletasks()
        return None if "slider" in str(sc.identify(ev.x, ev.y)) else "break"

    def _rot_step(self, r, step):
        e = self.cur
        if e and "disabled" not in r["scale"].state():
            self._turn(r, self._signed(round(getattr(e, self._angle_attr(e))) + step))
        return "break"

    def _show_angle(self, r, text=True):
        """Regler und Textfeld an die gewählte Karte angleichen, ohne eine Änderung auszulösen."""
        e = self.cur
        deg = self._signed(round(getattr(e, self._angle_attr(e)), 1)) if e else 0.0
        r["busy"] = True
        if abs(r["num"].get() % 360 - deg % 360) > 0.05:  # −180° darf am linken Anschlag stehen bleiben
            r["num"].set(deg)
        if text:
            r["txt"].set(f"{round(deg, 1):g}")
        r["busy"] = False

    def _turn(self, r, deg, typed=False):
        e = self.cur
        if r["busy"] or not e or not (e.custom_art or e.overlay):
            return
        attr = self._angle_attr(e)
        deg = round(deg, 1) if typed else round(deg)
        if abs(deg % 360 - getattr(e, attr)) < 0.01:
            return
        setattr(e, attr, deg)
        self._show_angle(r, text=False)
        if not typed:
            r["busy"] = True
            r["txt"].set(f"{deg:g}")
            r["busy"] = False
        self._schedule_render(fast=True)
        self._schedule_final()

    def _turn_typed(self, r):
        if r["busy"]:
            return
        try:
            deg = float(r["txt"].get().strip().rstrip("°").replace(",", "."))
        except ValueError:
            return  # noch nicht fertig getippt
        if -360 <= deg <= 360:  # auch 270 statt -90 verstehen
            self._turn(r, deg, typed=True)

    def _placeholder(self, entry, var, text):
        def show(_e=None):
            if not var.get():
                entry.configure(foreground=MUTED)
                var.set(text)
                entry._ph = True

        def hide(_e=None):
            if getattr(entry, "_ph", False):
                var.set("")
                entry.configure(foreground="")
                entry._ph = False

        entry.bind("<FocusIn>", hide, add="+")
        entry.bind("<FocusOut>", show, add="+")
        entry._ph_show, entry._ph_hide = show, hide
        show()

    def _entry_value(self) -> str:
        return "" if getattr(self.q_entry, "_ph", False) else self.query.get().strip()

    # ================================================================== Drag & Drop
    def _setup_dnd(self):
        if not TkinterDnD:
            return
        try:
            for w in (self.canvas, self.tree, self.q_entry):
                w.drop_target_register(DND_FILES, DND_TEXT)
                w.dnd_bind("<<Drop>>", self._on_drop)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def _on_drop(self, ev):
        data = ev.data or ""
        files = [f for f in self.tk.splitlist(data) if os.path.isfile(f)]
        if files:
            imgs = [f for f in files if os.path.splitext(f)[1].lower() in
                    (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff")]
            projects = [f for f in files if f.lower().endswith(".mtgproxy")]
            if projects:
                self._load_project_path(projects[0])
            elif imgs:
                if not self.cur:
                    messagebox.showinfo("Artwork", "Select a card on the left first.")
                else:
                    self.set_art(imgs[0])
            return ev.action
        text = data.strip()
        url = core.dropped_image_url(text)
        if url:  # Bild aus dem Browser
            if not self.cur:
                messagebox.showinfo("Artwork", "Select a card on the left first.")
                return ev.action
            e = self.cur

            def done(path, err):
                self._busy_off("")
                if err:
                    messagebox.showerror("Image from the web", str(err))
                elif path and self.cur is e:
                    self.set_art(path)
                    self.set_status("Image from the web set.")
            self.run_bg(lambda: core.download_dropped_image(url), done, "Downloading image…")
        elif text:
            self._handle_input(text)
        return ev.action

    def _paste(self, _ev=None):
        # Bild in der Zwischenablage → als Artwork; Text → als Import
        focus = self.focus_get()
        if isinstance(focus, (ttk.Entry, tk.Entry, tk.Text, ttk.Spinbox)) and _ev is not None:
            return None
        try:
            clip = ImageGrab.grabclipboard()
        except Exception:  # noqa: BLE001
            clip = None
        if isinstance(clip, Image.Image):
            if not self.cur:
                messagebox.showinfo("Artwork", "Select a card on the left first.")
                return "break"
            d = os.path.join(core.CACHE_DIR, "..", "pasted")
            os.makedirs(d, exist_ok=True)
            fd, path = tempfile.mkstemp(suffix=".png", dir=d)
            os.close(fd)
            clip.convert("RGB").save(path)
            self.set_art(os.path.abspath(path))
            return "break"
        if isinstance(clip, list) and clip and os.path.isfile(clip[0]):
            if self.cur:
                self.set_art(clip[0])
            return "break"
        if _ev is None:
            messagebox.showinfo("Paste", "There is no image in the clipboard.")
        return "break"

    # ================================================================== Hilfen
    def set_status(self, text: str):
        self.status.config(text=text)

    def _busy_on(self, text, determinate=False):
        self._busy += 1
        self.set_status(text)
        self.progress.pack(side="right")
        if determinate:
            self.progress.configure(mode="determinate", value=0, maximum=100)
        else:
            self.progress.configure(mode="indeterminate")
            self.progress.start(12)
        self.config(cursor="watch")

    def _busy_off(self, text=None):
        self._busy = max(0, self._busy - 1)
        if self._busy == 0:
            self.progress.stop()
            self.progress.pack_forget()
            self.config(cursor="")
        if text:
            self.set_status(text)

    def _progress(self, done, total, label):
        def upd():
            self.progress.configure(value=100 * done / max(1, total))
            self.set_status(f"{label} {done}/{total}")
        self.after(0, upd)

    def run_bg(self, func, done, busy_text, determinate=False):
        self._busy_on(busy_text, determinate)

        def worker():
            try:
                res, err = func(), None
            except Exception as e:  # noqa: BLE001
                res, err = None, e
                traceback.print_exc()
            self.after(0, lambda: done(res, err))

        threading.Thread(target=worker, daemon=True).start()

    @property
    def cur(self) -> CardEntry | None:
        sel = self.tree.selection() if hasattr(self, "tree") else ()
        if not sel:
            return None
        i = self.tree.index(sel[0])
        return self.entries[i] if 0 <= i < len(self.entries) else None

    @property
    def cur_index(self) -> int | None:
        sel = self.tree.selection()
        return self.tree.index(sel[0]) if sel else None

    @staticmethod
    def _f(var, default):
        try:
            return float(var.get())
        except (tk.TclError, ValueError):
            return default

    # ================================================================== Liste
    def _thumb(self, e: CardEntry) -> ImageTk.PhotoImage:
        w = self.thumb_w
        try:
            img = core.render_card(e, fast=True, scale=w / e.base().width)
        except Exception:  # noqa: BLE001
            img = Image.new("RGB", (w, int(w * 1.4)), (60, 60, 60))
        mask = Image.new("L", img.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, img.width - 1, img.height - 1), radius=max(2, w // 12),
                                               fill=255)
        out = Image.new("RGBA", img.size)
        out.paste(img, (0, 0), mask)
        return ImageTk.PhotoImage(out)

    def _row_values(self, e: CardEntry):
        board = core.BOARD_LABELS.get(e.board, "")
        star = "  ★" if e.custom_art or e.overlay else ""
        name = f"  {e.custom_name} ({e.name}){star}" if e.custom_name else f"  {e.name}{star}"
        setinfo = f"{e.set_code.upper()} {e.number}" if e.set_code else ""
        return name, (setinfo, f"−  {e.copies}  +"), board

    def _refresh_list(self, select: int | None = None):
        self._close_qty()
        keep = self.cur_index if select is None else select
        self._ignore_select = True
        self.tree.delete(*self.tree.get_children())
        self._thumbs = {}
        for i, e in enumerate(self.entries):
            th = self._thumb(e)
            self._thumbs[id(e)] = th
            name, vals, _ = self._row_values(e)
            self.tree.insert("", "end", iid=str(id(e)), text=name, image=th, values=vals)
        if self.entries and keep is not None:
            keep = max(0, min(keep, len(self.entries) - 1))
            iid = str(id(self.entries[keep]))
            self.tree.selection_set(iid)
            self.tree.see(iid)
        self._ignore_select = False
        self._update_counts()
        self._refresh_controls()

    def _refresh_row(self, e: CardEntry, thumb=True):
        iid = str(id(e))
        if not self.tree.exists(iid):
            return
        name, vals, _ = self._row_values(e)
        if thumb:
            self._thumbs[id(e)] = self._thumb(e)
        self.tree.item(iid, text=name, values=vals, image=self._thumbs.get(id(e)))
        self._update_counts()

    def _update_counts(self):
        duplex = bool(self.duplex.get()) if hasattr(self, "duplex") else False
        total = len(core.duplex_items(self.entries)) if duplex else sum(max(0, e.copies) for e in self.entries)
        cols, rows, *_ = core.layout(self.page.get(), self._f(self.bleed, 1.0), self._f(self.gap, 0.0))
        per = max(1, cols * rows)
        pages = (total + per - 1) // per if total else 0
        if duplex:
            self.count_lbl.config(text=f"{total} cards · {pages} sheet{'s' if pages != 1 else ''} double-sided")
        else:
            self.count_lbl.config(text=f"{total} cards · {pages} page{'s' if pages != 1 else ''}")
        if hasattr(self, "preview") and self.preview.get():
            self._schedule_render(fast=False, delay=60)

    def _update_layout_info(self):
        cols, rows, *_ = core.layout(self.page.get(), self._f(self.bleed, 1.0), self._f(self.gap, 0.0))
        if cols < 1 or rows < 1:
            self.layout_lbl.config(text="Does not fit on the page!", foreground="#ff6b6b")
        else:
            self.layout_lbl.config(text=f"{cols} × {rows} cards per page\n63 × 88 mm each", foreground=MUTED)
        if hasattr(self, "tree"):
            self._update_counts()

    def _refresh_controls(self):
        e = self.cur
        if e is not None and id(e) not in self._snaps:
            self._snaps[id(e)] = self._state(e)
        self._update_undo_buttons()
        has = e is not None
        has_art = bool(e and e.custom_art)
        if not (e and e.overlay):
            self.layer.set("art")
        elif not has_art:
            self.layer.set("overlay")
        movable = has_art or bool(e and e.overlay)
        for w in (self.w_art_btn, self.w_paste, self.w_resetbox, self.w_rename,
                  self.w_artist, self.w_ov_btn):
            w.state(["!disabled"] if has else ["disabled"])
        for w in (self.w_art_rm, self.w_mode1, self.w_mode2, self.w_mode3, self.w_layer_art):
            w.state(["!disabled"] if has_art else ["disabled"])
        for w in (self.w_fit, self.w_flip, self.w_zoom_in, self.w_zoom_out, self.w_zoom, self.rot["scale"],
                  self.rot["entry"]):
            w.state(["!disabled"] if movable else ["disabled"])
        self.w_ov_rm.state(["!disabled"] if e and e.overlay else ["disabled"])
        if e:
            self.i_name.config(text=e.custom_name or e.name)
            if self.rename_var.get() != e.custom_name:
                self._setting_name = True
                self.rename_var.set(e.custom_name)
                self._setting_name = False
            if self.artist_var.get() != e.custom_artist:
                self._setting_name = True
                self.artist_var.set(e.custom_artist)
                self._setting_name = False
            self.ov_alpha.set(e.ov_alpha)
            self.ov_clip.set(e.ov_clip)
            board = core.BOARD_LABELS.get(e.board, "")
            self.i_sub.config(text=" · ".join(x for x in (f"{e.set_code.upper()} #{e.number}" if e.set_code else "",
                                                           board) if x))
            self.i_link.config(text="View on Scryfall ↗" if e.scryfall_uri else "")
            is_tok = bool(e.info.get("custom_token"))
            self.w_prints.config(text="Edit token…" if is_tok else "Change printing…")
            self.w_prints.state(["!disabled"] if is_tok or e.set_code else ["disabled"])
            self.art_lbl.config(text=os.path.basename(e.custom_art) if e.custom_art
                                else "No custom image yet. Tip: drop an image directly onto the card.")
            self.mode.set(e.mode)
            self.frame_style.set(e.frame_style)
            self.plate_alpha.set(e.plate_alpha)
            self.border.set(e.border)
            self._update_zoom_label()
        else:
            self.i_name.config(text="No card selected")
            self._setting_name = True
            self.rename_var.set("")
            self.artist_var.set("")
            self._update_zoom_label()
            self._setting_name = False
            self.i_sub.config(text="")
            self.i_link.config(text="")
            self.w_prints.config(text="Change printing…")
            self.w_prints.state(["disabled"])
            self.art_lbl.config(text="")
        if e and e.custom_art and e.mode == "frame":
            self.frame_opts.pack(fill="x")
        else:
            self.frame_opts.pack_forget()
        if e and e.overlay:
            self.ov_opts.pack(fill="x")
        else:
            self.ov_opts.pack_forget()
        self._render_stage()

    def _update_zoom_label(self):
        e = self.cur
        z = None if not e else e.ov_zoom if self._on_overlay(e) else e.zoom if e.custom_art else None
        self.zoom_lbl.config(text=f"{z * 100:.0f} %" if z else "")
        self.w_zoom.configure(from_=0.1 if self._on_overlay(e) else 1.0)  # ein Overlay darf kleiner werden
        self.zoom.set(z or 1.0)
        self._show_angle(self.rot)

    # ================================================================== Bühne / Vorschau
    def _schedule_render(self, fast=True, delay=12):
        if self._render_job:
            self.after_cancel(self._render_job)
        self._render_job = self.after(delay, lambda: self._render_stage(fast))

    # ---- PDF-Vorschau
    def _preview_toggled(self):
        on = bool(self.preview.get())
        if on:
            self.edit_bar.pack_forget()
            self.edit_row.pack_forget()
            self.pv_bar.pack(side="left")
            self.canvas.configure(cursor="")
        else:
            self.pv_bar.pack_forget()
            self.edit_bar.pack(side="left", fill="x", expand=True)
            self.edit_row.pack(fill="x", pady=(0, 6), after=self.tbar)
        self._render_stage()

    def _pv_turn(self, d):
        self.pv_page += d
        self._render_stage()

    def _choose_back_image(self):
        p = filedialog.askopenfilename(title="Card back image (for double-sided printing)", parent=self,
                                       filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp"), ("All files", "*.*")])
        if not p:
            if self.back_image.get() and messagebox.askyesno("Card back", "Remove the current card back image?"):
                self.back_image.set("")
                self._update_back_tip()
            return
        try:
            Image.open(p).verify()
        except Exception as ex:  # noqa: BLE001
            messagebox.showerror("Card back", f"This image cannot be opened:\n{ex}")
            return
        # Kopie im App-Ordner, damit sie erhalten bleibt
        import shutil
        d = os.path.join(core.APP_DIR, "backs")
        os.makedirs(d, exist_ok=True)
        dst = os.path.join(d, core._file_hash(p) + os.path.splitext(p)[1].lower())
        if not os.path.exists(dst):
            shutil.copy2(p, dst)
        self.back_image.set(dst)
        self.duplex.set(True)
        self._update_back_tip()
        self._export_opts_changed()

    def _update_back_tip(self):
        p = self.back_image.get()
        self._backimg_tip.text = ("Card back image for double-sided printing: " + os.path.basename(p) +
                                  "\nClick to change, cancel the dialog to remove it." if p else
                                  "Choose an image for the back of all single-faced cards "
                                  "(e.g. a custom card back). Without one, those backs stay blank.")

    def _export_opts_changed(self):
        self._update_layout_info()

    def _pick_cut_color(self):
        from tkinter import colorchooser
        col = colorchooser.askcolor(color=self.cutcolor.get(), title="Cut line color", parent=self)[1]
        if col:
            self.cutcolor.set(col)
            self.w_cutcolor.configure(bg=col)
            if not self.cutlines.get():
                self.cutlines.set(True)
            self._export_opts_changed()

    def _corners_changed(self):
        if self.cutcorners.get() and not self.cutlines.get():
            self.cutlines.set(True)
        self._export_opts_changed()

    def _cutstyle_changed(self):
        label = self.w_cutstyle.get()
        self.cutstyle.set(next((k for k, v in core.CUT_STYLES.items() if v == label), "dashed"))
        if not self.cutlines.get():
            self.cutlines.set(True)
        self._export_opts_changed()

    def _pv_card(self, e: CardEntry, w: int, h: int) -> Image.Image:
        """Kartenbild inkl. Beschnitt für die Vorschau (zwischengespeichert, solange sich nichts ändert)."""
        cache = self.__dict__.setdefault("_pv_cache", {})
        key = (id(e), json.dumps(e.to_json(), sort_keys=True, default=str), core.PROXY_MARK, w, h,
               self._f(self.bleed, 1.0))
        img = cache.get(key)
        if img is None:
            if len(cache) > 300:
                cache.clear()
            bleed = self._f(self.bleed, 1.0)
            inner_w = max(4, round(w * core.CARD_W_MM / (core.CARD_W_MM + 2 * bleed)))
            try:
                card = core.render_card(e, fast=True, scale=inner_w / e.base().width).convert("RGB")
            except Exception:  # noqa: BLE001
                card = Image.new("RGB", (inner_w, round(inner_w * 88 / 63)), (90, 90, 90))
            card = core.add_bleed(card, max(0, round((w - card.width) / 2)))
            img = cache[key] = card.resize((w, h), Image.LANCZOS)
        return img

    def _render_preview(self):
        c = self.canvas
        cw, ch = max(50, c.winfo_width()), max(50, c.winfo_height())
        s = self._settings()
        stage = self._blueprint(cw, ch)
        self._pv_rects = []
        cols, rows, pw, ph, *_ = core.layout(s["page"], s["bleed"], s["gap"])
        pad = int(24 * self.f)
        k = max(0.2, min((cw - 2 * pad) / pw, (ch - 2 * pad) / ph))
        try:
            page, rects, n = core.render_page_preview(
                self.entries, s["page"], s["bleed"], s["gap"], s["cutmarks"], s["cutlines"], s["cutcolor"],
                s["cutstyle"], self.pv_page, k, self._pv_card, s["duplex"])
        except ValueError as ex:
            c.create_image(0, 0, image=self._keep(ImageTk.PhotoImage(stage)), anchor="nw")
            c.create_text(cw // 2, ch // 2, text=str(ex), fill="#ff8080", font=self.F["stagesmall"])
            self.pv_lbl.config(text="–")
            return
        self.pv_page = max(0, min(self.pv_page, max(0, n - 1)))
        x0, y0 = (cw - page.width) // 2, (ch - page.height) // 2
        sh = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(sh).rectangle((x0 + 5, y0 + 8, x0 + page.width + 5, y0 + page.height + 8), fill=120)
        stage.paste((6, 6, 8), (0, 0), sh)
        stage.paste(page, (x0, y0))
        self._pv_rects = [(e, x0 + x, y0 + y, w, h) for e, x, y, w, h in rects]
        c.create_image(0, 0, image=self._keep(ImageTk.PhotoImage(stage)), anchor="nw")
        cur = self.cur
        for e, x, y, w, h in self._pv_rects:
            if e is cur:
                c.create_rectangle(x - 2, y - 2, x + w + 2, y + h + 2, outline=ACCENT, width=2)
        self.pv_lbl.config(text=f"Page {self.pv_page + 1} / {n}" if n else "No cards")
        self.hint.config(text=f"{s['page']} · {cols} × {rows} cards per page  ·  Mouse wheel/arrow keys = turn pages"
                              "  ·  Click a card = edit")

    def _keep(self, photo):
        self._stage_img = photo
        return photo

    def _render_stage(self, fast=False):
        self._render_job = None
        c = self.canvas
        c.delete("all")
        if self.preview.get():
            self._render_preview()
            return
        cw, ch = max(50, c.winfo_width()), max(50, c.winfo_height())
        e = self.cur
        if not e:
            self._view = None
            c.create_text(cw // 2, ch // 2 - 14, text="No card selected yet", fill="#c8d3e0",
                          font=self.F["stage"])
            c.create_text(cw // 2, ch // 2 + 14, fill=MUTED, font=self.F["stagesmall"],
                          text="Paste a Scryfall link or a Moxfield/Archidekt deck at the top.")
            self.hint.config(text="")
            return
        W, H = e.base().size
        pad = int(28 * self.f)
        k = min((cw - 2 * pad) / W, (ch - 2 * pad) / H)
        k = max(0.05, k)
        dw, dh = round(W * k), round(H * k)
        x0, y0 = (cw - dw) // 2, (ch - dh) // 2
        self._view = (x0, y0, k)

        stage = self._blueprint(cw, ch)
        # Schatten
        sh = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(sh).rounded_rectangle((x0 + 4, y0 + 8, x0 + dw + 4, y0 + dh + 8), radius=int(dw * 0.045),
                                             fill=110)
        stage.paste((8, 8, 10), (0, 0), sh)
        try:
            card = core.render_card(e, fast=fast, scale=k)
        except Exception as ex:  # noqa: BLE001
            c.create_text(cw // 2, ch // 2, text=f"Error: {ex}", fill="#ff8080", width=cw - 40)
            return
        if card.size != (dw, dh):  # großes Fenster: Karte (max. Originalauflösung) auf die Bühne hochskalieren
            card = card.resize((dw, dh), Image.BILINEAR if fast else Image.LANCZOS)
        mask = Image.new("L", card.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, card.width - 1, card.height - 1),
                                               radius=int(card.width * 0.045), fill=255)
        stage.paste(card, (x0, y0), mask)

        show_ghost = e.custom_art and (self._drag is not None and self._drag[0] == "art"
                                        or self._ghost_until > self._now())
        if show_ghost:
            self._paint_ghost(stage, e, x0, y0, k)
        if not e.custom_art and not e.overlay:
            bx, by, bw, bh = e.art_box
            cx, cy = x0 + (bx + bw / 2) * k, y0 + (by + bh / 2) * k
            hw, hh = min(160 * self.f, bw * k / 2 - 6), 32 * self.f
            ov = Image.new("L", stage.size, 0)
            ImageDraw.Draw(ov).rounded_rectangle((cx - hw, cy - hh, cx + hw, cy + hh), radius=int(10 * self.f),
                                                 fill=170)
            stage.paste((12, 12, 14), (0, 0), ov)

        self._stage_img = ImageTk.PhotoImage(stage)
        c.create_image(0, 0, image=self._stage_img, anchor="nw")

        # Bildfeld mit Anfassern
        if self._box_editable(e):
            bx, by, bw, bh = e.art_box
            X0, Y0, X1, Y1 = x0 + bx * k, y0 + by * k, x0 + (bx + bw) * k, y0 + (by + bh) * k
            c.create_rectangle(X0, Y0, X1, Y1, outline=ACCENT, width=1, dash=(5, 3))
            hs = HANDLE * self.f
            for hx, hy in self._handle_points(X0, Y0, X1, Y1).values():
                c.create_rectangle(hx - hs / 2, hy - hs / 2, hx + hs / 2, hy + hs / 2, fill="#ffffff",
                                   outline=ACCENT)
            if not e.custom_art and not e.overlay:
                cx, cy = (X0 + X1) / 2, (Y0 + Y1) / 2
                c.create_text(cx, cy - 9 * self.f, text="Click or drop an image here",
                              fill="#ffffff", font=self.F["section"])
                c.create_text(cx, cy + 11 * self.f, text="to replace the artwork", fill="#d3dce8",
                              font=self.F["muted"])
        if self._on_overlay(e):
            img, s, left, top, _ = core.overlay_placement(e, small=True)
            src = e._ov_cache["src"][1]
            pts = core.turned_corners(x0 + (left + img.width * s / 2) * k, y0 + (top + img.height * s / 2) * k,
                                      src.width * s * k, src.height * s * k, e.ov_angle)
            c.create_polygon([v for pt in pts for v in pt], outline="#e0b060", fill="", width=1, dash=(3, 3))
        if e.custom_art or e.overlay:
            self.hint.config(text="Drag = move  ·  Mouse wheel = zoom (towards cursor)  ·  Arrow keys = "
                                  "fine-tune  ·  Double-click = fit  ·  White handles = resize image area")
        else:
            self.hint.config(text="Drop or click to add an image  ·  Ctrl+V pastes an image from the clipboard"
                                  "  ·  White handles = resize image area")

    @staticmethod
    def _box_editable(e) -> bool:
        return not (e.custom_art and e.mode in ("full", "frame"))

    @staticmethod
    def _handle_points(X0, Y0, X1, Y1):
        mx, my = (X0 + X1) / 2, (Y0 + Y1) / 2
        return {"nw": (X0, Y0), "n": (mx, Y0), "ne": (X1, Y0), "e": (X1, my),
                "se": (X1, Y1), "s": (mx, Y1), "sw": (X0, Y1), "w": (X0, my)}

    @staticmethod
    def _now():
        import time
        return time.time()

    def _paint_ghost(self, stage: Image.Image, e: CardEntry, x0, y0, k):
        """Zeigt das ganze Artwork halbtransparent, auch den Teil außerhalb des Bildfelds."""
        pl = core.art_placement(e, small=True)
        if not pl:
            return
        art, s, left, top, (bx, by, bw, bh) = pl
        S = s * k
        AX0, AY0 = x0 + left * k, y0 + top * k
        AX1, AY1 = AX0 + art.width * S, AY0 + art.height * S
        cx0, cy0 = max(0, int(AX0)), max(0, int(AY0))
        cx1, cy1 = min(stage.width, int(AX1) + 1), min(stage.height, int(AY1) + 1)
        if cx1 - cx0 < 2 or cy1 - cy0 < 2:
            return
        src = ((cx0 - AX0) / S, (cy0 - AY0) / S, (cx1 - AX0) / S, (cy1 - AY0) / S)
        src = (max(0, src[0]), max(0, src[1]), min(art.width, src[2]), min(art.height, src[3]))
        piece = art.resize((cx1 - cx0, cy1 - cy0), Image.BILINEAR, box=src)
        src_img = e._art_cache["src"][1]
        pts = core.turned_corners((AX0 + AX1) / 2, (AY0 + AY1) / 2, src_img.width * S, src_img.height * S, e.art_angle)
        mask = Image.new("L", piece.size, 0)
        d = ImageDraw.Draw(mask)
        d.polygon([(px - cx0, py - cy0) for px, py in pts], fill=80)
        d.rectangle((x0 + bx * k - cx0, y0 + by * k - cy0, x0 + (bx + bw) * k - cx0 - 1,
                     y0 + (by + bh) * k - cy0 - 1), fill=0)
        stage.paste(piece, (cx0, cy0), mask)
        ImageDraw.Draw(stage).polygon(pts, outline=(255, 255, 255))

    def _to_card(self, x, y):
        x0, y0, k = self._view
        return (x - x0) / k, (y - y0) / k

    def _hit(self, x, y):
        """Was liegt unter der Maus? ('art',) | ('box',) | None"""
        e = self.cur
        if not e or not self._view or self.preview.get():
            return None
        x0, y0, k = self._view
        over = self._on_overlay(e)
        if self._box_editable(e):
            bx, by, bw, bh = e.art_box
            X0, Y0, X1, Y1 = x0 + bx * k, y0 + by * k, x0 + (bx + bw) * k, y0 + (by + bh) * k
            r = HANDLE * self.f
            for name, (hx, hy) in self._handle_points(X0, Y0, X1, Y1).items():
                if abs(x - hx) <= r and abs(y - hy) <= r:
                    return ("handle", name)
            if over:  # neben dem Overlay: nichts verschieben und keinen Dateidialog öffnen
                return ("overlay",) if self._over_overlay(e, x, y) else None
            if X0 <= x <= X1 and Y0 <= y <= Y1:
                return ("art",) if e.custom_art else ("box",)
        elif over:
            return ("overlay",) if self._over_overlay(e, x, y) else None
        elif e.custom_art:
            W, H = e.base().size
            if x0 <= x <= x0 + W * k and y0 <= y <= y0 + H * k:
                return ("art",)
        return None

    def _on_overlay(self, e) -> bool:
        """Wirken Maus und Werkzeugleiste auf das Overlay?"""
        return bool(e and e.overlay and (self.layer.get() == "overlay" or not e.custom_art))

    def _over_overlay(self, e, x, y) -> bool:
        img, s, left, top, _ = core.overlay_placement(e, small=True)
        cx, cy = self._to_card(x, y)
        return left <= cx <= left + img.width * s and top <= cy <= top + img.height * s

    _CURSORS = {"nw": "size_nw_se", "se": "size_nw_se", "ne": "size_ne_sw", "sw": "size_ne_sw",
                "n": "sb_v_double_arrow", "s": "sb_v_double_arrow", "e": "sb_h_double_arrow",
                "w": "sb_h_double_arrow"}

    def _hover(self, ev):
        if self._drag:
            return
        h = self._hit(ev.x, ev.y)
        cur = ""
        if h:
            cur = self._CURSORS[h[1]] if h[0] == "handle" else {"art": "fleur", "overlay": "fleur", "box": "hand2"}.get(h[0], "")
        if self.canvas.cget("cursor") != cur:
            self.canvas.configure(cursor=cur)

    def _press(self, ev):
        self.canvas.focus_set()
        if self.preview.get():
            for pe, x, y, w, h in getattr(self, "_pv_rects", []):
                if x <= ev.x <= x + w and y <= ev.y <= y + h:
                    self.tree.selection_set(str(id(pe)))
                    self.tree.see(str(id(pe)))
                    self.preview.set(False)
                    self._preview_toggled()
                    break
            return
        e = self.cur
        h = self._hit(ev.x, ev.y)
        if not (e and h):
            return
        if h[0] == "box":
            self.choose_art()
            return
        if h[0] == "handle":
            self._drag = ("handle", h[1], tuple(e.art_box))
        elif h[0] == "overlay":
            self._drag = ("overlay", ev.x, ev.y, e.ov_x, e.ov_y)
        else:
            self._drag = ("art", ev.x, ev.y, e.off_x, e.off_y)
        self._schedule_render(fast=True, delay=0)

    def _motion(self, ev):
        e = self.cur
        if not (self._drag and e and self._view):
            return
        k = self._view[2]
        if self._drag[0] == "overlay":
            _, sx, sy, ox, oy = self._drag
            bx, by, bw, bh = core.target_box(e)
            e.ov_x = ox + (ev.x - sx) / k / bw
            e.ov_y = oy + (ev.y - sy) / k / bh
        elif self._drag[0] == "art":
            _, sx, sy, ox, oy = self._drag
            bx, by, bw, bh = core.target_box(e)
            e.off_x = ox + (ev.x - sx) / k / bw
            e.off_y = oy + (ev.y - sy) / k / bh
        else:  # Bildfeld an einer Ecke/Kante vergrößern oder verkleinern
            _, name, (bx, by, bw, bh) = self._drag
            W, H = e.base().size
            px, py = self._to_card(ev.x, ev.y)
            x1, y1, x2, y2 = bx, by, bx + bw, by + bh
            if "w" in name:
                x1 = min(max(0, px), x2 - 20)
            if "e" in name:
                x2 = max(min(W, px), x1 + 20)
            if "n" in name:
                y1 = min(max(0, py), y2 - 20)
            if "s" in name:
                y2 = max(min(H, py), y1 + 20)
            e.art_box = (round(x1), round(y1), round(x2 - x1), round(y2 - y1))
            e.art_windows = []
        self._schedule_render(fast=True)

    def _release(self, _ev):
        if self._drag:
            self._drag = None
            self._schedule_render(fast=False, delay=0)
            if self.cur:
                self._refresh_row(self.cur)
                self._commit()

    def _wheel(self, ev):
        if self.preview.get():
            self._pv_turn(-1 if ev.delta > 0 else 1)
            return
        e = self.cur
        if not (e and (e.custom_art or e.overlay) and self._view):
            return
        self.zoom_by(1.1 if ev.delta > 0 else 1 / 1.1, at=(ev.x, ev.y))

    def _zoom_overlay(self, e, factor, at=None):
        img, s, left, top, (bx, by, bw, bh) = core.overlay_placement(e, small=True)
        new_zoom = min(core.MAX_ZOOM, max(0.1, e.ov_zoom * factor))
        if at and self._view:
            px, py = self._to_card(*at)
        else:
            px, py = left + img.width * s / 2, top + img.height * s / 2
        r = new_zoom / e.ov_zoom
        nl, nt = px - (px - left) * r, py - (py - top) * r
        e.ov_zoom = new_zoom
        e.ov_x = (nl - bx - bw / 2 + img.width * s * r / 2) / bw
        e.ov_y = (nt - by - bh / 2 + img.height * s * r / 2) / bh
        self._update_zoom_label()
        self._schedule_render(fast=True)
        self._schedule_final()

    def zoom_by(self, factor, at=None):
        e = self.cur
        if self._on_overlay(e) and not self.preview.get():
            self._zoom_overlay(e, factor, at)
            return
        if not (e and e.custom_art) or self.preview.get():
            return
        pl = core.art_placement(e, small=True)
        art, s, left, top, (bx, by, bw, bh) = pl
        new_zoom = min(core.MAX_ZOOM, max(1.0, e.zoom * factor))
        if at and self._view:
            px, py = self._to_card(*at)
        else:
            px, py = bx + bw / 2, by + bh / 2
        # Punkt unter der Maus soll an derselben Stelle im Artwork bleiben
        u, v = (px - left) / s, (py - top) / s
        s2 = s * new_zoom / e.zoom
        nl, nt = px - u * s2, py - v * s2
        e.zoom = new_zoom
        e.off_x = (nl - bx - bw / 2 + art.width * s2 / 2) / bw
        e.off_y = (nt - by - bh / 2 + art.height * s2 / 2) / bh
        self.zoom.set(e.zoom)
        self._update_zoom_label()
        self._ghost_until = self._now() + 0.7
        self._schedule_render(fast=True)
        self._schedule_final()

    def _schedule_final(self):
        if hasattr(self, "_final_job") and self._final_job:
            self.after_cancel(self._final_job)

        def fin():
            self._final_job = None
            self._render_stage(False)
            if self.cur:
                self._refresh_row(self.cur)
                self._commit()
        self._final_job = self.after(750, fin)

    def nudge(self, dx, dy, step):
        if self.preview.get():
            self._pv_turn(dx + dy)
            return
        e = self.cur
        if self._on_overlay(e):
            e.ov_x += dx * step
            e.ov_y += dy * step
            self._schedule_render(fast=True)
            self._schedule_final()
            return
        if not (e and e.custom_art):
            return
        e.off_x += dx * step
        e.off_y += dy * step
        self._ghost_until = self._now() + 0.6
        self._schedule_render(fast=True)
        self._schedule_final()

    # ================================================================== Inspektor-Events
    def _on_select(self, _ev=None):
        if self._ignore_select:
            return
        self._refresh_controls()

    def _mode_changed(self):
        e = self.cur
        if e:
            e.mode = self.mode.get()
            e.off_x = e.off_y = 0.0
            e.zoom = 1.0
            self._commit(e)
            self._refresh_controls()
            self._refresh_row(e)
            if e.mode == "frame" and not e.info.get("type_line"):
                self._load_info(e)
            self._ensure_regular(e)

    def _ensure_regular(self, e):
        """Full-Art-/randlose Drucke im Modus „Nur Bildfeld“ gegen einen normalen Druck tauschen."""
        if not (e.custom_art and e.mode == "box" and e.info.get("special")) or e.info.get("user_print"):
            return
        old = f"{e.set_code.upper()} #{e.number}"

        def done(res, err):
            if err or not res:
                self._busy_off("No regular printing found – please check the image area manually." if not err
                               else f"Error: {err}")
                e.info["special"] = False
                return
            core.apply_replacement(e, res)
            self._busy_off(f"{old} is a full-art printing: using regular printing {e.set_code.upper()} #{e.number} "
                           f"instead.")
            self._refresh_controls()
            self._refresh_row(e)

        self.run_bg(lambda: core.regular_replacement(e), done, "Looking for a regular printing (no full art)…")

    def _load_info(self, e):
        """Ältere Projekte: Kartentext für den Full-Art-Rahmen von Scryfall nachladen."""
        def done(res, err):
            if err:
                self._busy_off("Card text could not be loaded.")
                messagebox.showerror("Error", str(err))
                return
            e.info = {**e.info, **res}
            self._busy_off("Card text loaded.")
            self._render_stage()
            self._refresh_row(e)
        self.run_bg(lambda: core.fetch_info(e), done, "Loading card text…")

    def _rename_changed(self):
        e = self.cur
        if self._setting_name or not e:
            return
        new = self.rename_var.get().strip()
        if new == e.custom_name:
            return
        e.custom_name = new
        self.i_name.config(text=new or e.name)
        if new and not (e.info or {}).get("type_line"):
            self._load_info(e)
        if self._rename_job:
            self.after_cancel(self._rename_job)

        def apply():
            self._rename_job = None
            self._commit(e)
            self._render_stage()
            self._refresh_row(e)
        self._rename_job = self.after(250, apply)

    def _artist_changed(self):
        e = self.cur
        if self._setting_name or not e:
            return
        new = self.artist_var.get().strip()
        if new == e.custom_artist:
            return
        e.custom_artist = new
        self._need_frame_info(e)
        if self._artist_job:
            self.after_cancel(self._artist_job)

        def apply():
            self._artist_job = None
            self._commit(e)
            self._render_stage()
            self._refresh_row(e)
        self._artist_job = self.after(300, apply)

    def _need_frame_info(self, e):
        """Karten aus älteren Sitzungen: Rahmentyp nachladen, damit die Künstlerzeile gefunden wird."""
        if e.custom_artist and e.set_code and not e.info.get("custom_token") and "frame" not in e.info \
                and id(e) not in self._info_tried:
            self._info_tried.add(id(e))
            self._load_info(e)

    def _proxy_changed(self):
        core.PROXY_MARK = bool(self.proxy_var.get())
        core.save_settings(proxy_mark=core.PROXY_MARK)
        self._refresh_list()

    def _frame_changed(self, delay=0):
        e = self.cur
        if not e:
            return
        e.frame_style = self.frame_style.get()
        e.plate_alpha = int(float(self.plate_alpha.get()))
        e.border = bool(self.border.get())
        if delay:
            self._schedule_render(fast=True, delay=delay)
            self._schedule_final()
        else:
            self._commit(e)
            self._render_stage()
            self._refresh_row(e)

    def _zoom_slider(self, _v=None):
        e = self.cur
        if not e or not (e.custom_art or e.overlay):
            return
        now, target = e.ov_zoom if self._on_overlay(e) else e.zoom, float(self.zoom.get())
        if abs(target - now) > 1e-3:
            self.zoom_by(target / now)

    def change_copies(self, d, e=None):
        e = e or self.cur
        if not e:
            return
        n = max(0, min(99, e.copies + d))
        if n == e.copies:
            return
        self._push_list()
        if n == 0:  # Anzahl 0 = Karte entfernen (mit Rückgängig wiederherstellbar)
            i = next(k for k, x in enumerate(self.entries) if x is e)
            del self.entries[i]
            sel = self.cur_index if self.cur is not e else min(i, len(self.entries) - 1)
            self._refresh_list(sel if self.entries else None)
            self.set_status(f"Removed {e.name} (undo with ↶ below the list).")
            return
        e.copies = n
        self._refresh_row(e, thumb=False)
        self._update_counts()

    # ================================================================== Artwork-Aktionen
    def choose_art(self):
        if not self.cur:
            return
        path = filedialog.askopenfilename(title="Choose artwork", filetypes=IMG_TYPES)
        if path:
            self.set_art(path)

    def set_art(self, path):
        e = self.cur
        if not e:
            return
        if core.has_transparency(path) and messagebox.askyesno(
                "Transparent image", "This image has transparent areas.\n\nUse it as an overlay on top of the "
                                     "current artwork?\n\n(No = replace the artwork)"):
            self.set_overlay(path)
            return
        try:
            with Image.open(path) as im:
                im.verify()
        except Exception as ex:  # noqa: BLE001
            messagebox.showerror("Error", f"Cannot open the image:\n{ex}")
            return
        if e.custom_art:  # der eingetragene Künstler gehört zum bisherigen Bild
            e.custom_artist = ""
        e.custom_art = path
        self.layer.set("art")
        e.zoom, e.off_x, e.off_y, e.flip_h, e.rotate = 1.0, 0.0, 0.0, False, 0
        self._commit(e)
        self._ghost_until = self._now() + 1.2
        self._refresh_controls()
        self._refresh_row(e)
        self._schedule_final()
        self.set_status(f"Artwork set: {os.path.basename(path)}")
        self._ensure_regular(e)
        self._need_frame_info(e)

    def choose_overlay(self):
        if not self.cur:
            return
        path = filedialog.askopenfilename(title="Choose overlay (transparent image)", filetypes=IMG_TYPES)
        if path:
            self.set_overlay(path)

    def set_overlay(self, path):
        e = self.cur
        if not e:
            return
        try:
            with Image.open(path) as im:
                im.verify()
        except Exception as ex:  # noqa: BLE001
            messagebox.showerror("Error", f"Cannot open the image:\n{ex}")
            return
        e.overlay = path
        e.ov_zoom, e.ov_x, e.ov_y, e.ov_flip, e.ov_rotate = 1.0, 0.0, 0.0, False, 0
        self.layer.set("overlay")
        self._commit(e)
        self._refresh_controls()
        self._refresh_row(e)
        self.set_status(f"Overlay set: {os.path.basename(path)}" if core.has_transparency(path) else
                        "Overlay set. Note: this image has no transparent areas, so it covers what is below it.")

    def remove_overlay(self):
        e = self.cur
        if e:
            e.overlay = None
            self._commit(e)
            self._refresh_controls()
            self._refresh_row(e)

    def _layer_changed(self):
        self._update_zoom_label()
        self._render_stage()

    def _overlay_changed(self, delay=0):
        e = self.cur
        if not (e and e.overlay):
            return
        e.ov_alpha, e.ov_clip = int(self.ov_alpha.get()), bool(self.ov_clip.get())
        self._schedule_render(fast=True, delay=delay)
        self._schedule_final()

    def remove_art(self):
        e = self.cur
        if e:
            e.custom_art = None
            e.custom_artist = ""
            e.mode = "box"
            self._commit(e)
            self._refresh_controls()
            self._refresh_row(e)

    def _overlay_edited(self, e):
        self._commit(e)
        self._update_zoom_label()
        self._render_stage()
        self._refresh_row(e)

    def reset_art_pos(self):
        e = self.cur
        if self._on_overlay(e):
            e.ov_zoom, e.ov_x, e.ov_y = 1.0, 0.0, 0.0
            self._overlay_edited(e)
            return
        if e and e.custom_art:
            e.zoom, e.off_x, e.off_y = 1.0, 0.0, 0.0
            self._commit(e)
            self.zoom.set(1.0)
            self._update_zoom_label()
            self._render_stage()
            self._refresh_row(e)

    def flip_art(self):
        e = self.cur
        if self._on_overlay(e):
            e.ov_flip = not e.ov_flip
            self._show_angle(self.rot)
            self._overlay_edited(e)
            return
        if e and e.custom_art:
            e.flip_h = not e.flip_h
            e.off_x = -e.off_x
            self._show_angle(self.rot)
            self._commit(e)
            self._render_stage()
            self._refresh_row(e)

    def reset_box(self):
        """Image area back to the automatically detected default (detects again for older projects)."""
        e = self.cur
        if not e:
            return

        def apply(box, windows):
            e.art_box, e.art_windows = tuple(box), [tuple(w) for w in windows]
            e.auto_box, e.auto_windows = list(e.art_box), [list(w) for w in e.art_windows]
            self._commit(e)
            self._refresh_controls()
            self._refresh_row(e)

        if e.auto_box:
            apply(e.auto_box, e.auto_windows)
            return

        def job():
            card = core.resolve_card(f"https://scryfall.com/card/{e.set_code}/{e.number}")
            faces = core.card_faces(card)
            face = next((f for f in faces if f["name"] == e.name), faces[0])
            crop = core.download_image(face["image_uris"]["art_crop"],
                                       core._cache_name(card, face["face"], "artcrop"))
            return core.detect_art_box(e.image_path, crop, split=card.get("layout") == "split")

        def done(res, err):
            if err:
                self._busy_off("Detection failed, using the standard image area.")
                res = ((57, 118, 631, 462), [])
            else:
                self._busy_off("Image area reset.")
            apply(*res)

        self.run_bg(job, done, "Detecting image area…")

    # ================================================================== Rückgängig / Wiederholen
    # Zwei Stapelpaare: _undo/_redo mit ("entry", Karte, Stand) für die Bildbearbeitung (Knöpfe über der Karte),
    # _lundo/_lredo mit (Kartenliste, Auswahl, Anzahlen) für die Liste (Knöpfe unter der Liste).
    _UNDO_FIELDS = ("custom_art", "mode", "zoom", "off_x", "off_y", "flip_h", "rotate", "frame_style",
                    "plate_alpha", "border", "custom_name", "art_box", "art_windows", "custom_artist",
                    "overlay", "ov_zoom", "ov_x", "ov_y", "ov_flip", "ov_rotate", "ov_alpha", "ov_clip")

    def _state(self, e: CardEntry) -> tuple:
        return tuple(getattr(e, f) for f in self._UNDO_FIELDS)

    def _push_undo(self, item):
        self._undo.append(item)
        del self._undo[:-200]
        self._redo.clear()
        self._update_undo_buttons()

    def _commit(self, e: CardEntry | None = None):
        """Merkt sich den Stand der Karte; hat er sich seit dem letzten Mal geändert, kommt der alte auf den
        Rückgängig-Stapel. Fortlaufende Änderungen (Ziehen, Mausrad) werden so zu einem Schritt."""
        e = e or self.cur
        if not e:
            return
        s, prev = self._state(e), self._snaps.get(id(e))
        self._snaps[id(e)] = s
        if prev is not None and prev != s:
            self._push_undo(("entry", e, prev))
        else:
            self._update_undo_buttons()

    def _list_state(self) -> tuple:
        return list(self.entries), self.cur_index, {id(x): x.copies for x in self.entries}

    def _push_list(self):
        """Vor einer Änderung der Kartenliste aufrufen (eigener Rückgängig-Stapel)."""
        self._commit()
        self._lundo.append(self._list_state())
        del self._lundo[:-200]
        self._lredo.clear()
        self._area = "list"
        self._update_undo_buttons()

    def _list_step(self, src: list, dst: list):
        self._close_qty()
        if not src:
            return
        lst, idx, copies = src.pop()
        dst.append(self._list_state())
        self.entries = list(lst)
        for x in self.entries:
            x.copies = copies.get(id(x), x.copies)
        self._refresh_list(idx if idx is not None and self.entries else (0 if self.entries else None))
        self._update_counts()
        self._area = "list"
        self._update_undo_buttons()

    def list_undo(self):
        self._list_step(self._lundo, self._lredo)

    def list_redo(self):
        self._list_step(self._lredo, self._lundo)

    def _note_area(self, ev):
        """Merkt sich, ob zuletzt in der Kartenliste oder bei Bild/Inspektor geklickt wurde."""
        w = str(ev.widget)
        if w.startswith(self._left_path + ".") or w == self._left_path:
            self._area = "list"
        elif w.startswith(str(self)) and not w.startswith(".!toplevel") and "toplevel" not in w:
            self._area = "art"

    def _key_step(self, back: bool):
        if self._area == "list":
            self.list_undo() if back else self.list_redo()
        else:
            self.undo() if back else self.redo()
        return "break"

    def _clear_undo(self):
        self._undo.clear()
        self._redo.clear()
        self._lundo.clear()
        self._lredo.clear()
        self._snaps.clear()
        self._update_undo_buttons()

    def _usable(self, item, alive) -> bool:
        return id(item[1]) in alive

    def _update_undo_buttons(self):
        if hasattr(self, "w_undo"):
            alive = {id(x) for x in self.entries}
            for btn, stack in ((self.w_undo, self._undo), (self.w_redo, self._redo)):
                btn.state(["!disabled"] if any(self._usable(i, alive) for i in stack) else ["disabled"])
        if hasattr(self, "w_lundo"):
            for btn, stack in ((self.w_lundo, self._lundo), (self.w_lredo, self._lredo)):
                btn.state(["!disabled"] if stack else ["disabled"])

    def _step(self, src: list, dst: list):
        self._commit()  # noch ausstehende Änderung zuerst festhalten
        alive = {id(x) for x in self.entries}
        # Schritte entfernter Karten bleiben liegen: kommt die Karte über die Liste zurück, gelten sie wieder
        k = next((k for k in range(len(src) - 1, -1, -1) if self._usable(src[k], alive)), None)
        if k is None:
            self._update_undo_buttons()
            return
        item = src.pop(k)
        _, e, st = item
        dst.append(("entry", e, self._state(e)))
        for f, v in zip(self._UNDO_FIELDS, st):
            setattr(e, f, v)
        self._snaps[id(e)] = st
        if self.cur is not e:
            self._ignore_select = True
            self.tree.selection_set(str(id(e)))
            self.tree.see(str(id(e)))
            self._ignore_select = False
        self._refresh_controls()
        self._refresh_row(e)
        self._update_undo_buttons()

    def undo(self):
        self._step(self._undo, self._redo)

    def redo(self):
        self._step(self._redo, self._undo)
    # ================================================================== Listen-Aktionen
    def _qty_hit(self, ev) -> tuple | None:
        """(Karte, -1 | 0 | +1), wenn die Maus in der Spalte „Qty“ über −, der Zahl oder + steht."""
        iid = self.tree.identify_row(ev.y)
        if not iid or self.tree.identify_column(ev.x) != "#2":
            return None
        box = self.tree.bbox(iid, "#2")
        e = next((x for x in self.entries if str(id(x)) == iid), None)
        if not box or e is None:
            return None
        t = (ev.x - box[0]) / max(1, box[2])
        return e, -1 if t < 0.36 else 1 if t > 0.64 else 0

    def _row_hover(self, ev):
        st = getattr(self, "_row_dnd", None)
        if st and st["moved"]:
            return
        hit = self._qty_hit(ev)
        cur = "" if not hit else "xterm" if hit[1] == 0 else "hand2"
        if str(self.tree.cget("cursor")) != cur:
            self.tree.configure(cursor=cur)

    def _edit_qty(self, e):
        """Anzahl direkt in der Zeile eintippen."""
        self._close_qty()
        iid = str(id(e))
        box = self.tree.bbox(iid, "#2") if self.tree.exists(iid) else None
        if not box:
            return
        var = tk.StringVar(value=str(e.copies))
        ent = tk.Entry(self.tree, textvariable=var, justify="center", font=self.F["body"], bg="#172840", fg="#e3eaf3",
                       insertbackground="#e3eaf3", relief="flat", highlightthickness=1, highlightbackground="#34506f",
                       highlightcolor=ACCENT)
        h = min(box[3], ent.winfo_reqheight())
        ent.place(x=box[0] + 4, y=box[1] + (box[3] - h) // 2, width=box[2] - 8, height=h)
        self._qty_edit = (ent, var, e)
        ent.focus_set()
        ent.select_range(0, "end")
        ent.bind("<Return>", lambda ev: (self._close_qty(), self.tree.focus_set()))
        ent.bind("<Escape>", lambda ev: (self._close_qty(False), self.tree.focus_set()))
        ent.bind("<FocusOut>", lambda ev: self._close_qty())

    def _close_qty(self, apply=True):
        if not self._qty_edit:
            return
        (ent, var, e), self._qty_edit = self._qty_edit, None
        text = var.get().strip()
        ent.destroy()
        if apply and text.isdecimal() and int(text) != e.copies:
            self.change_copies(int(text) - e.copies, e)

    def _row_press(self, ev):
        self._close_qty()
        hit = self._qty_hit(ev)
        if hit:
            self._row_dnd = None
            if hit[1]:
                self.change_copies(hit[1], hit[0])
            else:  # erst nach dem Auswählen der Zeile, sonst nimmt die Liste den Fokus zurück
                self.after(1, lambda: self._edit_qty(hit[0]))
            return
        iid = self.tree.identify_row(ev.y)
        self._row_dnd = {"iid": iid, "y": ev.y, "moved": False} if iid else None

    def _row_drag(self, ev):
        st = getattr(self, "_row_dnd", None)
        if not st or (not st["moved"] and abs(ev.y - st["y"]) < 6):
            return
        target = self.tree.identify_row(ev.y)
        if not st["moved"]:
            st["moved"] = True
            self._push_list()
            self.tree.configure(cursor="sb_v_double_arrow")
        if target and target != st["iid"]:
            self.tree.move(st["iid"], "", self.tree.index(target))
            self.tree.see(st["iid"])

    def _row_drop(self, ev):
        st, self._row_dnd = getattr(self, "_row_dnd", None), None
        if st and not st["moved"] and self.tree.identify_column(ev.x) == "#0" \
                and self.tree.identify_row(ev.y) == st["iid"]:
            self._copy_name(st["iid"])
        if not st or not st["moved"]:
            return
        self.tree.configure(cursor="")
        by_id = {str(id(e)): e for e in self.entries}
        new = [by_id[i] for i in self.tree.get_children() if i in by_id]
        if [id(e) for e in new] == [id(e) for e in self.entries]:
            self._lundo.pop()  # nichts verändert
            self._update_undo_buttons()
            return
        self.entries = new
        self.tree.selection_set(st["iid"])
        self._update_counts()

    def export_card_list(self, clipboard=False):
        """Kartenliste als Text speichern oder kopieren; lässt sich mit „Paste list…“ wieder einlesen."""
        text, skipped = core.card_list_text(self.entries)
        if not text:
            messagebox.showinfo("Export card list", "The card list is empty.")
            return
        note = f" {skipped} own token(s) left out (they can't be looked up)." if skipped else ""
        if clipboard:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.set_status("Card list copied to the clipboard." + note)
            return
        name = re.sub(r'[\\/:*?"<>|]+', "_", getattr(self, "session_name", "") or "Card list").strip() or "Card list"
        path = filedialog.asksaveasfilename(title="Export card list", defaultextension=".txt",
                                            initialfile=f"{name}.txt", filetypes=[("Text file", "*.txt")])
        if path:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
            self.set_status(f"Card list saved: {os.path.basename(path)}." + note)

    def _copy_name(self, iid):
        e = next((x for x in self.entries if str(id(x)) == iid), None)
        if e and e.name:
            self.clipboard_clear()
            self.clipboard_append(e.name)
            self.set_status(f"Copied “{e.name}” to the clipboard.")

    def move(self, d):
        i = self.cur_index
        if i is None or not (0 <= i + d < len(self.entries)):
            return
        self._push_list()
        self.entries[i], self.entries[i + d] = self.entries[i + d], self.entries[i]
        self.tree.move(str(id(self.entries[i + d])), "", i + d)
        self.tree.see(str(id(self.entries[i + d])))

    def duplicate(self):
        e, i = self.cur, self.cur_index
        if not e:
            return
        self._push_list()
        c = CardEntry.from_json(e.to_json())
        self.entries.insert(i + 1, c)
        self._refresh_list(i + 1)

    def remove_card(self):
        i = self.cur_index
        if i is None:
            return
        self._push_list()
        del self.entries[i]
        self._refresh_list(min(i, len(self.entries) - 1) if self.entries else None)

    def clear_all(self):
        if self.entries and messagebox.askyesno("Remove all", "Remove all cards from the list?"):
            self._push_list()
            self.entries.clear()
            self._refresh_list()

    def _replace_entry(self, old: CardEntry, new: CardEntry) -> bool:
        i = next((k for k, x in enumerate(self.entries) if x is old), None)
        if i is None:
            return False
        self._push_list()
        self.entries[i] = new
        self._refresh_list(i)
        return True

    # ---- Anderer Druck
    def printing_dialog(self):
        e = self.cur
        if not e:
            return
        if e.info.get("custom_token"):
            self.token_dialog(e)
            return
        if not e.set_code:
            return

        def done(res, err):
            if err or not res:
                self._busy_off("Could not load printings.")
                messagebox.showerror("Change printing", str(err or "No printings found."))
                return
            self._busy_off(f"{len(res)} printings of {e.name}.")
            self._show_prints(e, res)

        self.run_bg(lambda: core.fetch_prints(e), done, f"Loading printings of {e.name}…")

    def _show_prints(self, e: CardEntry, cards: list):
        d, fr = self._dialog("Change printing", 900, 680)
        ttk.Label(fr, text=f"Printings of {e.name}", style="Section.TLabel").pack(anchor="w")
        ttk.Label(fr, text=f"{len(cards)} printings, newest first. Click one to use it as the base – "
                           "your artwork and settings are kept.", style="Muted.TLabel").pack(anchor="w", pady=(4, 8))
        fv = tk.StringVar()
        frow = ttk.Frame(fr)
        frow.pack(fill="x")
        ttk.Label(frow, text="Filter:", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        fent = ttk.Entry(frow, textvariable=fv, font=self.F["body"])
        fent.pack(side="left", fill="x", expand=True)
        fent.focus_set()

        outer = ttk.Frame(fr)
        outer.pack(fill="both", expand=True, pady=(10, 0))
        cv = tk.Canvas(outer, highlightthickness=0, bg=BG)
        sb = ttk.Scrollbar(outer, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        cv.pack(side="left", fill="both", expand=True)
        grid = tk.Frame(cv, bg=BG)
        cv.create_window((0, 0), window=grid, anchor="nw")
        grid.bind("<Configure>", lambda ev: cv.configure(scrollregion=cv.bbox("all")))
        d.bind("<MouseWheel>", lambda ev: cv.yview_scroll(int(-ev.delta / 120) * 2, "units"))

        tw, th = int(146 * self.f), int(204 * self.f)
        blank = ImageTk.PhotoImage(Image.new("RGB", (tw, th), (40, 40, 40)))
        d._imgs = [blank]
        face = e.info.get("face_index", 0) or 0
        cur_key = (e.set_code.lower(), e.number)
        cells = []

        def tag(c):
            fe = set(c.get("frame_effects") or [])
            for cond, t in ((c.get("border_color") == "borderless", "Borderless"), (c.get("full_art"), "Full art"),
                            ("extendedart" in fe, "Extended art"), ("showcase" in fe, "Showcase"),
                            (c.get("promo"), "Promo")):
                if cond:
                    return t
            return ""

        def pick(card):
            d.destroy()

            def done(res, err):
                if err:
                    self._busy_off("Could not load this printing.")
                    messagebox.showerror("Change printing", str(err))
                    return
                if self._replace_entry(e, res):
                    self._busy_off(f"Now using {res.set_code.upper()} #{res.number}.")
                else:
                    self._busy_off()

            self.run_bg(lambda: core.entry_from_print(card, e), done, "Loading printing…")

        for c in cards:
            is_cur = (c.get("set", ""), c.get("collector_number", "")) == cur_key
            cell = tk.Frame(grid, bg=ACCENT if is_cur else BG, padx=3, pady=3, cursor="hand2")
            img = tk.Label(cell, image=blank, bg=BG, bd=0)
            img.pack()
            t = tag(c)
            txt = f"{c.get('set', '').upper()} #{c.get('collector_number', '')} · {c.get('released_at', '')[:4]}"
            sub = (c.get("set_name", "")[:24] + (f"\n{t}" if t else ""))
            tk.Label(cell, text=txt, bg=BG, fg="#e3eaf3", font=self.F["muted"]).pack(fill="x")
            tk.Label(cell, text=sub, bg=BG, fg=MUTED, font=self.F["muted"], justify="center",
                     wraplength=tw).pack(fill="x")
            for w in (cell, *cell.winfo_children()):
                w.bind("<Button-1>", lambda ev, c=c: pick(c))
            key = " ".join((c.get("set", ""), c.get("set_name", ""), c.get("collector_number", ""),
                            c.get("released_at", ""), t)).lower()
            cells.append((cell, img, c, key))

        cols = 5

        def layout(*_):
            q = fv.get().strip().lower()
            n = 0
            for cell, _, _, key in cells:
                if q and q not in key:
                    cell.grid_remove()
                else:
                    cell.grid(row=n // cols, column=n % cols, padx=4, pady=4, sticky="n")
                    n += 1
            cv.yview_moveto(0)

        fv.trace_add("write", layout)
        layout()

        def load(card, lbl):
            try:
                p = core.print_thumb(card, face)
                im = Image.open(p).convert("RGB").resize((tw, th), Image.LANCZOS)
            except Exception:  # noqa: BLE001
                return

            def put():
                if lbl.winfo_exists():
                    ph = ImageTk.PhotoImage(im)
                    d._imgs.append(ph)
                    lbl.config(image=ph)
            self.after(0, put)

        from concurrent.futures import ThreadPoolExecutor
        pool = ThreadPoolExecutor(max_workers=6)
        for _, lbl, c, _ in cells:
            pool.submit(load, c, lbl)
        pool.shutdown(wait=False)
        ttk.Button(fr, text="Cancel", command=d.destroy).pack(side="right", pady=(10, 0))

    # ---- Eigener Token
    def token_dialog(self, old: CardEntry | None = None):
        inf = old.info if old else {}
        d, fr = self._dialog("Edit token" if old else "Generate token", 560, 560)
        ttk.Label(fr, text="Edit token" if old else "Generate token", style="Section.TLabel").pack(anchor="w")
        ttk.Label(fr, text="Your own token card. Add artwork afterwards like on any other card.",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 10))
        g = ttk.Frame(fr)
        g.pack(fill="x")
        g.columnconfigure(1, weight=1)
        name = tk.StringVar(value=inf.get("name", "Soldier"))
        tline = tk.StringVar(value=inf.get("type_line", "Token Creature — Soldier"))
        pw = tk.StringVar(value=inf.get("power") or ("" if old else "1"))
        tg = tk.StringVar(value=inf.get("toughness") or ("" if old else "1"))
        ttk.Label(g, text="Name").grid(row=0, column=0, sticky="w", pady=4)
        ent = ttk.Entry(g, textvariable=name, font=self.F["body"])
        ent.grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(g, text="Type line").grid(row=1, column=0, sticky="w", pady=4, padx=(0, 12))
        ttk.Entry(g, textvariable=tline, font=self.F["body"]).grid(row=1, column=1, sticky="ew", pady=4)
        ttk.Label(g, text="Colors").grid(row=2, column=0, sticky="w", pady=4)
        cf = ttk.Frame(g)
        cf.grid(row=2, column=1, sticky="w", pady=4)
        cols = {}
        for c, lbl in zip(core.TOKEN_COLORS, ("White", "Blue", "Black", "Red", "Green")):
            cols[c] = tk.BooleanVar(value=c in (inf.get("colors") or ([] if old else ["W"])))
            ttk.Checkbutton(cf, text=lbl, variable=cols[c]).pack(side="left", padx=(0, 8))
        ttk.Label(g, text="Power / Toughness").grid(row=3, column=0, sticky="w", pady=4, padx=(0, 12))
        pf = ttk.Frame(g)
        pf.grid(row=3, column=1, sticky="w", pady=4)
        ttk.Entry(pf, textvariable=pw, width=5, font=self.F["body"]).pack(side="left")
        ttk.Label(pf, text=" / ").pack(side="left")
        ttk.Entry(pf, textvariable=tg, width=5, font=self.F["body"]).pack(side="left")
        ttk.Label(pf, text="  (leave empty for non-creatures)", style="Muted.TLabel").pack(side="left")
        ttk.Label(fr, text="Rules text", style="Muted.TLabel").pack(anchor="w", pady=(10, 4))
        txt = tk.Text(fr, wrap="word", height=6, font=self.F["body"], bg="#14233a", fg="#e3eaf3",
                      insertbackground="#ffffff", relief="flat", padx=8, pady=8)
        txt.pack(fill="both", expand=True)
        txt.insert("1.0", inf.get("oracle_text", "" if old else "Vigilance"))
        ttk.Label(fr, text="Mana symbols like {T} or {W} are drawn as symbols.",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 0))
        ent.focus_set()
        bf = ttk.Frame(fr)
        bf.pack(fill="x", pady=(12, 0))

        def ok():
            args = (name.get(), [c for c, v in cols.items() if v.get()], tline.get(), pw.get(), tg.get(),
                    txt.get("1.0", "end"))
            d.destroy()

            def done(res, err):
                if err:
                    self._busy_off("Could not create the token.")
                    messagebox.showerror("Token", str(err))
                    return
                if old:
                    self._replace_entry(old, res)
                else:
                    self._add_entries([res])
                self._busy_off(f"Token “{res.name}” {'updated' if old else 'added'}.")

            self.run_bg(lambda: core.make_token(*args, old=old), done, "Creating token…")

        ttk.Button(bf, text="Save" if old else "Create", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(bf, text="Cancel", command=d.destroy).pack(side="right", padx=8)

    # ================================================================== Import
    def _add_from_entry(self):
        text = self._entry_value()
        if text:
            self._handle_input(text)

    def _handle_input(self, text: str):
        text = text.strip()
        if core.is_deck_url(text):
            self.deck_dialog(text)
            return
        lines = [l for l in text.splitlines() if l.strip()]
        if len(lines) > 1:
            self.import_text(lines)
        else:
            self.import_text(lines)

    def _clear_entry(self):
        self.query.set("")
        if self.focus_get() is not self.q_entry:
            self.q_entry._ph_show()

    def _add_entries(self, added: list[CardEntry], replace=False):
        self._push_list()
        start = 0 if replace else len(self.entries)
        if replace:
            self.entries = list(added)
        else:
            self.entries.extend(added)
        self._refresh_list(start if added else None)

    def import_text(self, lines: list[str]):
        parsed = core.parse_text_lines(lines)
        if not parsed:
            return

        def job():
            # Links und einzelne Namen einzeln (unscharfe Suche), Listen über die Sammel-Abfrage;
            # die Ergebnisse werden in der Reihenfolge der Eingabe einsortiert.
            single = len(parsed) == 1
            slots: list[list[CardEntry]] = [[] for _ in parsed]
            errors, batch = [], []
            for i, (q, n, s, num, b) in enumerate(parsed):
                if "://" in n or "scryfall.com" in n or "gatherer.wizards.com" in n.lower() or (single and not s):
                    try:
                        for e in core.entries_from_card(core.resolve_card(n)):
                            e.copies, e.board = q, b
                            slots[i].append(e)
                    except Exception as ex:  # noqa: BLE001
                        errors.append(f"{n}: {ex}")
                else:
                    line = core.DeckLine(q, n, b, None, s, num)
                    line.idx = i
                    batch.append(line)
            if batch:
                es, errs = core.entries_from_lines(batch, progress=lambda d, t: self._progress(d, t, "Loading cards"))
                errors += errs
                for e in es:
                    slots[e._src_idx].append(e)
            return [e for sl in slots for e in sl], errors

        def done(res, err):
            if err:
                self._busy_off("Import failed.")
                messagebox.showerror("Error", str(err))
                return
            added, errors = res
            if added:
                self._clear_entry()
            self._add_entries(added)
            self._busy_off(f"{len(added)} card(s) added." + (f" {len(errors)} errors." if errors else ""))
            if errors:
                messagebox.showwarning("Could not load" if any("Could not reach" in x for x in errors) else "Not found", "\n".join(errors[:25]))

        self.run_bg(job, done, "Loading cards from Scryfall…", determinate=len(parsed) > 1)

    def _dialog(self, title, w, h):
        d = tk.Toplevel(self)
        d.title(title)
        d.transient(self)
        d.geometry(f"{int(w * self.f)}x{int(h * self.f)}+{self.winfo_rootx() + 120}+{self.winfo_rooty() + 90}")
        try:
            d.iconbitmap(resource_path("icon.ico"))
        except Exception:  # noqa: BLE001
            pass
        fr = ttk.Frame(d, padding=18)
        fr.pack(fill="both", expand=True)
        d.grab_set()
        return d, fr

    def bulk_dialog(self):
        d, fr = self._dialog("Paste card list", 640, 480)
        ttk.Label(fr, text="Paste card list", style="Section.TLabel").pack(anchor="w")
        ttk.Label(fr, text="One card per line: Scryfall link, name or export format,\n"
                           "e.g. “4 Lightning Bolt”, “1 Sol Ring (C21) 263” or “2x Counterspell”.",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 10))
        # Knöpfe zuerst unten verankern, damit sie bei kleinem Fenster sichtbar bleiben; der Text scrollt
        bf = ttk.Frame(fr)
        bf.pack(fill="x", side="bottom", pady=(12, 0))
        tf = ttk.Frame(fr)
        tf.pack(fill="both", expand=True)
        tf.rowconfigure(0, weight=1)
        tf.columnconfigure(0, weight=1)
        txt = tk.Text(tf, wrap="none", font=self.F["mono"], bg="#14233a", fg="#e3eaf3", width=1, height=1,
                      insertbackground="#ffffff", relief="flat", padx=8, pady=8)
        ys = ttk.Scrollbar(tf, orient="vertical", command=txt.yview)
        xs = ttk.Scrollbar(tf, orient="horizontal", command=txt.xview)
        txt.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        txt.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        txt.focus_set()
        d.minsize(int(360 * self.f), int(260 * self.f))

        def ok():
            lines = txt.get("1.0", "end").splitlines()
            d.destroy()
            decks = [l for l in lines if core.is_deck_url(l)]
            if decks:
                self.deck_dialog(decks[0])
            rest = [l for l in lines if not core.is_deck_url(l)]
            if any(l.strip() for l in rest):
                self.import_text(rest)

        ttk.Button(bf, text="Add", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(bf, text="Cancel", command=d.destroy).pack(side="right", padx=8)

    def deck_dialog(self, url: str = ""):
        d, fr = self._dialog("Import deck", 620, 490)
        ttk.Label(fr, text="Import deck", style="Section.TLabel").pack(anchor="w")
        ttk.Label(fr, text=f"Link to a public deck on {core.DECK_SITES}.\n"
                           "MTGGoldfish, Arena or MTGO lists: copy them and use File → Paste card list.",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 10))
        uv = tk.StringVar(value=url)
        ent = ttk.Entry(fr, textvariable=uv, font=self.F["body"])
        ent.pack(fill="x", ipady=3)
        ent.focus_set()

        opts = ttk.Frame(fr)
        opts.pack(fill="x", pady=(14, 0))
        left, right = ttk.Frame(opts), ttk.Frame(opts)
        left.pack(side="left", anchor="n")
        right.pack(side="left", anchor="n", padx=(40, 0))
        ttk.Label(left, text="Sections", style="Muted.TLabel").pack(anchor="w", pady=(0, 4))
        boards = {"commander": tk.BooleanVar(value=True), "main": tk.BooleanVar(value=True),
                  "side": tk.BooleanVar(value=False), "maybe": tk.BooleanVar(value=False)}
        for k, v in boards.items():
            ttk.Checkbutton(left, text=core.BOARD_LABELS[k], variable=v).pack(anchor="w")
        ttk.Label(right, text="Options", style="Muted.TLabel").pack(anchor="w", pady=(0, 4))
        backs = tk.BooleanVar(value=True)
        nobasics = tk.BooleanVar(value=False)
        tokens = tk.BooleanVar(value=False)
        replace = tk.BooleanVar(value=False)
        ttk.Checkbutton(right, text="Back faces of double-faced cards", variable=backs).pack(anchor="w")
        ttk.Checkbutton(right, text="Skip basic lands", variable=nobasics).pack(anchor="w")
        tcb = ttk.Checkbutton(right, text="Include tokens", variable=tokens)
        tcb.pack(anchor="w")
        Tooltip(tcb, "Also adds the tokens the imported cards create (one of each, at the end of the list).")
        ttk.Checkbutton(right, text="Replace current list", variable=replace).pack(anchor="w")

        bf = ttk.Frame(fr)
        bf.pack(fill="x", side="bottom")

        def ok():
            link = uv.get().strip()
            if not core.is_deck_url(link):
                messagebox.showerror("Import deck", f"Please paste a deck link from {core.DECK_SITES}, "
                                                    "e.g.\nhttps://moxfield.com/decks/…", parent=d)
                return
            sel = {k for k, v in boards.items() if v.get()}
            d.destroy()
            self.import_deck(link, sel, backs.get(), nobasics.get(), replace.get(), tokens.get())

        ent.bind("<Return>", lambda e: ok())
        ttk.Button(bf, text="Import", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(bf, text="Cancel", command=d.destroy).pack(side="right", padx=8)

    def import_deck(self, url, boards, backs, nobasics, replace, tokens=False):
        def job():
            name, lines = core.fetch_deck(url)
            lines = [l for l in lines if l.board in boards]
            if nobasics:
                lines = [l for l in lines if l.name not in core.BASIC_LANDS]
            order = {"commander": 0, "main": 1, "side": 2, "maybe": 3}
            lines.sort(key=lambda l: order.get(l.board, 9))
            if not lines:
                raise core.ScryfallError("There are no cards in the selected sections.")
            self.after(0, lambda: self.set_status(f"“{name}”: loading {len(lines)} cards…"))
            es, errs = core.entries_from_lines(lines, include_backs=backs, include_tokens=tokens,
                                               progress=lambda dn, t: self._progress(dn, t, f"“{name}”: card"))
            return name, es, errs

        def done(res, err):
            if err:
                self._busy_off("Deck import failed.")
                messagebox.showerror("Import deck", str(err))
                return
            name, es, errs = res
            self._clear_entry()
            if replace:
                self._autosave(False)
                self.session_id, self.session_name = None, name
            elif not self.entries or self.session_name == self._default_name_at_start:
                self.session_name = name
            self._update_title()
            self._add_entries(es, replace=replace)
            total = sum(e.copies for e in es)
            self._busy_off(f"Deck “{name}” imported: {total} cards." + (f" {len(errs)} errors." if errs else ""))
            if errs:
                messagebox.showwarning("Not everything was found", "\n".join(errs[:25]))

        self.run_bg(job, done, "Loading deck…", determinate=True)

    # ================================================================== Projekt
    def _settings(self):
        return {"page": self.page.get(), "bleed": self._f(self.bleed, 1.0), "gap": self._f(self.gap, 0.0),
                "cutmarks": bool(self.cutmarks.get()), "lossless": bool(self.lossless.get()),
                "cutlines": (max(0.5, self._f(self.cornerlen, 2.0)) if self.cutcorners.get() else True)
                if self.cutlines.get() else False, "cutcolor": self.cutcolor.get(),
                "cutcorners": bool(self.cutcorners.get()), "cornerlen": self._f(self.cornerlen, 2.0),
                "cutstyle": self.cutstyle.get(), "duplex": bool(self.duplex.get()),
                "back_image": self.back_image.get()}

    def new_project(self):
        self._autosave(False)
        self.entries.clear()
        self._clear_undo()
        self.session_id = None
        self.session_name = self._default_session_name()
        self._saved_sig = ""
        self._refresh_list()
        self._update_title()
        self.set_status("New session. The previous one is saved under File → Sessions….")

    # ---- Sitzungen (werden automatisch gespeichert)
    def _default_session_name(self):
        self._default_name_at_start = "Session " + time.strftime("%d.%m.%Y %H:%M")
        return self._default_name_at_start

    def _update_title(self):
        self.title(f"{core.APP_TITLE} – {self.session_name}")

    def _session_sig(self):
        return json.dumps([e.to_json() for e in self.entries], sort_keys=True, default=str) + \
            json.dumps(self._settings(), sort_keys=True) + self.session_name

    def _autosave(self, reschedule=True):
        try:
            if self.entries and not self._loading:
                sig = self._session_sig()
                if sig != self._saved_sig:
                    if not self.session_id:
                        self.session_id = core.new_session_id()
                    core.save_session(self.session_id, self.session_name, self.entries, self._settings())
                    self._saved_sig = self._session_sig()
                    core.save_settings(last_session=self.session_id)
        except Exception as ex:  # noqa: BLE001
            self.set_status(f"Session could not be saved: {ex}")
        if reschedule:
            self.after(3000, self._autosave)

    def _on_close(self):
        self._autosave(False)
        self.destroy()

    def _restore_last_session(self):
        sid = core.load_settings().get("last_session")
        if sid and not self.entries and any(x["id"] == sid for x in core.list_sessions()):
            self.open_session(sid, quiet=True)

    def open_session(self, sid, quiet=False):
        self._autosave(False)
        self._loading = True

        def job():
            entries, settings, name = core.load_session(sid)
            core.ensure_card_images(entries)
            return entries, settings, name, self._missing_art(entries)

        def done(res, err):
            self._loading = False
            if err:
                self._busy_off("Session could not be loaded.")
                if not quiet:
                    messagebox.showerror("Error", str(err))
                return
            entries, settings, name, missing = res
            if quiet and self.entries:  # inzwischen wurde schon etwas hinzugefügt: nicht überschreiben
                self._busy_off()
                return
            self.session_id, self.session_name = sid, name
            self._apply_loaded(entries, settings, missing, f"Session “{name}” loaded ({len(entries)} entries).")
            self._saved_sig = self._session_sig()
            core.save_settings(last_session=sid)

        self.run_bg(job, done, "Loading session…")

    def rename_current_session(self):
        name = simpledialog.askstring("Rename session", "Session name:", initialvalue=self.session_name,
                                      parent=self)
        if name and name.strip():
            self.session_name = name.strip()
            self._update_title()
            self._autosave(False)

    def sessions_dialog(self):
        self._autosave(False)
        d, fr = self._dialog("Sessions", 680, 480)
        ttk.Label(fr, text="Saved sessions", style="Section.TLabel").pack(anchor="w")
        ttk.Label(fr, text="Every session is saved automatically: card list, placement, names, copies "
                           "and your images. Double-click opens a session.",
                  style="Muted.TLabel", wraplength=int(620 * self.f * self.ui_scale)).pack(anchor="w", pady=(4, 10))
        bf = ttk.Frame(fr)
        bf.pack(fill="x", side="bottom", pady=(12, 0))
        tf = ttk.Frame(fr)
        tf.pack(fill="both", expand=True)
        tv = ttk.Treeview(tf, columns=("name", "cards", "date"), show="headings", selectmode="browse",
                          style="Plain.Treeview")
        for col, txt, wd, anc in (("name", "Name", 320, "w"), ("cards", "Cards", 110, "center"),
                                  ("date", "Last modified", 160, "w")):
            tv.heading(col, text=txt, anchor=anc)
            tv.column(col, width=int(wd * self.f * self.ui_scale), anchor=anc, stretch=(col == "name"))
        sb = ttk.Scrollbar(tf, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")

        def fill():
            tv.delete(*tv.get_children())
            for x in core.list_sessions():
                cur = "  (current)" if x["id"] == self.session_id else ""
                art = f", {x['art']} images" if x["art"] else ""
                tv.insert("", "end", iid=x["id"], values=(x["name"] + cur, f"{x['cards']}{art}",
                                                          time.strftime("%d.%m.%Y %H:%M",
                                                                        time.localtime(x["updated"]))))
            kids = tv.get_children()
            if kids:
                tv.selection_set(kids[0])

        def sel():
            s_ = tv.selection()
            return s_[0] if s_ else None

        def do_open(_e=None):
            sid = sel()
            if sid:
                d.destroy()
                if sid != self.session_id:
                    self.open_session(sid)

        def do_rename():
            sid = sel()
            if not sid:
                return
            old = tv.set(sid, "name").replace("  (current)", "")
            name = simpledialog.askstring("Rename", "Session name:", initialvalue=old, parent=d)
            if name and name.strip():
                core.rename_session(sid, name.strip())
                if sid == self.session_id:
                    self.session_name = name.strip()
                    self._update_title()
                    self._saved_sig = self._session_sig()
                fill()
                tv.selection_set(sid)

        def do_delete():
            sid = sel()
            if not sid:
                return
            nm = tv.set(sid, "name")
            if messagebox.askyesno("Delete session", f"Delete “{nm}” permanently?\n"
                                   "The card list and the image copies stored with it will be removed. "
                                   "This cannot be undone.", parent=d):
                core.delete_session(sid)
                if sid == self.session_id:
                    self.session_id = None
                    self._saved_sig = ""
                fill()

        def do_new():
            d.destroy()
            self.new_project()

        def do_duplicate():
            sid = sel()
            if not sid:
                return
            if sid == self.session_id:
                self._autosave(False)
            try:
                nid = core.duplicate_session(sid)
            except (OSError, ValueError) as e:
                messagebox.showerror("Duplicate session", f"The session could not be copied:\n{e}", parent=d)
                return
            fill()
            tv.selection_set(nid)
            tv.see(nid)

        tv.bind("<Double-Button-1>", do_open)
        tv.bind("<Return>", do_open)
        ttk.Button(bf, text="Open", style="Accent.TButton", command=do_open).pack(side="right")
        ttk.Button(bf, text="Close", command=d.destroy).pack(side="right", padx=8)
        ttk.Button(bf, text="New session", command=do_new).pack(side="left")
        ttk.Button(bf, text="Duplicate", command=do_duplicate).pack(side="left", padx=(8, 0))
        ttk.Button(bf, text="Rename…", command=do_rename).pack(side="left", padx=8)
        ttk.Button(bf, text="Delete", command=do_delete).pack(side="left")
        d.update_idletasks()
        d.minsize(bf.winfo_reqwidth() + int(40 * self.f), int(300 * self.f))  # alle Knöpfe bleiben sichtbar
        fill()

    @staticmethod
    def _missing_art(entries):
        missing = []
        for e in entries:
            for attr in core.ART_FIELDS:
                p = getattr(e, attr)
                if p and not os.path.exists(p):
                    missing.append(p)
                    setattr(e, attr, None)
        return missing

    def _apply_loaded(self, entries, s, missing, msg):
        self.entries = entries
        self._clear_undo()
        self.page.set(s.get("page", "A4"))
        self.bleed.set(s.get("bleed", 1.0))
        self.gap.set(s.get("gap", 0.0))
        self.cutmarks.set(s.get("cutmarks", True))
        self.lossless.set(s.get("lossless", False))
        self.cutlines.set(bool(s.get("cutlines", False)))
        self.cutcorners.set(bool(s.get("cutcorners", False)))
        self.cornerlen.set(float(s.get("cornerlen", 2.0)))
        self.cutcolor.set(s.get("cutcolor", "#ffffff"))
        self.w_cutcolor.configure(bg=self.cutcolor.get())
        self.cutstyle.set(s.get("cutstyle", "dashed") if s.get("cutstyle") in core.CUT_STYLES else "dashed")
        self.w_cutstyle.set(core.CUT_STYLES[self.cutstyle.get()])
        self.duplex.set(bool(s.get("duplex", False)))
        self.back_image.set(core.migrate_path(s.get("back_image", "")))
        self._update_back_tip()
        self._update_layout_info()
        self._refresh_list(0)
        self._update_title()
        self._busy_off(msg)
        if missing:
            messagebox.showwarning("Artwork missing", "These images were not found:\n" + "\n".join(missing[:15]))

    # ---- Export/Import als Datei (zum Weitergeben oder Sichern)
    def save_project(self, save_as=True):
        if not self.entries:
            messagebox.showinfo("Export", "The card list is empty.")
            return
        path = filedialog.asksaveasfilename(title="Export session as file", defaultextension=".mtgproxy",
                                            initialfile=f"{self.session_name}.mtgproxy".replace(":", "-"),
                                            filetypes=[("MTG proxy project", "*.mtgproxy")])
        if not path:
            return
        core.save_project(self.entries, self._settings(), path)
        self.set_status(f"Exported (including images): {path}")

    def open_project(self):
        path = filedialog.askopenfilename(title="Open file",
                                          filetypes=[("MTG proxy project", "*.mtgproxy"), ("All", "*.*")])
        if path:
            self._load_project_path(path)

    def _load_project_path(self, path):
        self._autosave(False)
        self._loading = True

        def job():
            entries, settings = core.load_project(path)
            core.ensure_card_images(entries)
            return entries, settings, self._missing_art(entries)

        def done(res, err):
            self._loading = False
            if err:
                self._busy_off("Loading failed.")
                messagebox.showerror("Error", str(err))
                return
            entries, s_, missing = res
            self.session_id = None
            self.session_name = os.path.splitext(os.path.basename(path))[0]
            self._saved_sig = ""
            self._apply_loaded(entries, s_, missing, f"Loaded: {os.path.basename(path)} (as a new session)")

        self.run_bg(job, done, "Loading file…")

    # ================================================================== Export
    def export_pdf(self):
        if not self.entries:
            messagebox.showinfo("Export PDF", "Add some cards first.")
            return
        s = self._settings()
        cols, rows, *_ = core.layout(s["page"], s["bleed"], s["gap"])
        if cols < 1 or rows < 1:
            messagebox.showerror("Export PDF", "With these settings no card fits on the page.")
            return
        path = filedialog.asksaveasfilename(title="Save PDF", defaultextension=".pdf",
                                            initialfile="mtg_proxies.pdf", filetypes=[("PDF", "*.pdf")])
        if not path:
            return
        entries = list(self.entries)

        def job():
            return core.export_pdf(entries, path, page=s["page"], bleed_mm=s["bleed"], gap_mm=s["gap"],
                                   cut_marks=s["cutmarks"], lossless=s["lossless"], cut_lines=s["cutlines"],
                                   cut_color=s["cutcolor"], cut_style=s["cutstyle"], duplex=s["duplex"],
                                   back_image=s["back_image"] or None, scale=self._calib_scale(),
                                   progress=lambda d, t: self._progress(d, t, "PDF: card"))

        def done(res, err):
            if err:
                self._busy_off("Export failed.")
                messagebox.showerror("Error", str(err))
                return
            self._busy_off(f"PDF saved ({res} page(s)): {path}")
            extra = ("\n\nDouble-sided: print on both sides and choose “Flip on long edge”."
                     if s["duplex"] else "")
            if messagebox.askyesno("PDF exported",
                                   f"{res} page(s) saved.\n\nImportant: when printing, choose “Actual size” "
                                   f"or 100 % (not “Fit to page”).{extra}\n\nOpen the PDF now?"):
                try:
                    core.open_path(path)
                except Exception:  # noqa: BLE001
                    pass

        self.run_bg(job, done, "Creating PDF…", determinate=True)

    # ---- Einzelbilder (Druckdienste)
    def export_images_dialog(self):
        if not self.entries:
            messagebox.showinfo("Export images", "Add some cards first.")
            return
        d, fr = self._dialog("Export single images", 560, 430)
        ttk.Label(fr, text="One image file per card", style="Section.TLabel").pack(anchor="w")
        ttk.Label(fr, text="For print services such as MakePlayingCards. The default bleed is 3.175 mm (1/8 inch).",
                  style="Muted.TLabel", wraplength=int(510 * self.f)).pack(anchor="w", pady=(4, 12))
        which = tk.StringVar(value="all")
        ttk.Radiobutton(fr, text=f"All cards in the list ({len(self.entries)})", value="all",
                        variable=which).pack(anchor="w")
        w = ttk.Radiobutton(fr, text="Only the selected card", value="cur", variable=which)
        w.pack(anchor="w", pady=(2, 10))
        cur = self.cur
        if not cur:
            w.state(["disabled"])
        grid = ttk.Frame(fr)
        grid.pack(anchor="w")
        bleed = tk.StringVar(value=f"{core.MPC_BLEED_MM:g}")
        fmt = tk.StringVar(value="PNG")
        dpi = tk.StringVar(value="600")
        for i, (label, widget) in enumerate((
                ("Bleed (mm)", ttk.Entry(grid, textvariable=bleed, width=9, font=self.F["body"])),
                ("Format", ttk.Combobox(grid, textvariable=fmt, values=["PNG", "JPEG"], width=8, state="readonly")),
                ("Resolution (dpi)", ttk.Combobox(grid, textvariable=dpi, values=["300", "600", "800"], width=8,
                                                  state="readonly")))):
            ttk.Label(grid, text=label, style="Muted.TLabel").grid(row=0, column=i, sticky="w", padx=(0, 14))
            widget.grid(row=1, column=i, sticky="w", padx=(0, 14))
        per_copy = tk.BooleanVar(value=False)
        ttk.Checkbutton(fr, text="Separate file for every copy", variable=per_copy).pack(anchor="w", pady=(12, 0))
        ttk.Label(fr, text="Otherwise the number of copies is added to the file name, e.g. “Sol Ring (3x)”.",
                  style="Muted.TLabel", wraplength=int(510 * self.f)).pack(anchor="w")

        def ok():
            try:
                b = float(bleed.get().replace(",", "."))
            except ValueError:
                b = -1
            if not 0 <= b <= 10:
                messagebox.showerror("Export images", "Please enter a bleed between 0 and 10 mm.", parent=d)
                return
            entries = list(self.entries) if which.get() == "all" else [cur]
            ext = "png" if fmt.get() == "PNG" else "jpg"
            names = core.image_export_names(entries, ext, per_copy.get())
            if not names:
                messagebox.showinfo("Export images", "All cards are set to 0 copies.", parent=d)
                return
            folder = filedialog.askdirectory(title="Folder for the images", parent=d)
            if not folder:
                return
            old = sum(os.path.exists(os.path.join(folder, n)) for _, n in names)
            if old and not messagebox.askyesno("Export images", f"{old} file(s) with the same name already exist in "
                                                                "this folder. Overwrite them?", parent=d):
                return
            copies, res_dpi = per_copy.get(), int(dpi.get())
            d.destroy()

            def done(res, err):
                if err:
                    self._busy_off("Export failed.")
                    messagebox.showerror("Error", str(err))
                    return
                self._busy_off(f"{res} image(s) saved: {folder}")
                if messagebox.askyesno("Images exported", f"{res} image(s) saved.\n\nOpen the folder now?"):
                    try:
                        core.open_path(folder)
                    except Exception:  # noqa: BLE001
                        pass

            self.run_bg(lambda: core.export_images(entries, folder, ext, b, res_dpi, copies,
                                                   progress=lambda n, t: self._progress(n, t, "Image")),
                        done, "Saving images…", determinate=True)

        row = ttk.Frame(fr)
        row.pack(side="bottom", fill="x")
        ttk.Button(row, text="Choose folder and export…", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(row, text="Cancel", command=d.destroy).pack(side="right", padx=(0, 8))

    HELP = [
        ("Quick start", "★", [
            ("p", "Four steps to a print-ready proxy sheet:"),
            ("steps", ["Paste a card or deck into the input field at the top and press Enter.",
                       "Select a card in the list on the left and drop your own image onto the card.",
                       "Move and zoom the image with the mouse, pick a display mode on the right.",
                       "Check everything in “PDF preview” and click “Export PDF” at the bottom."]),
            ("tip", "Almost every control explains itself: hover the mouse over it for a moment to see a hint."),
        ]),
        ("Adding cards", "＋", [
            ("p", "The input field at the top understands several kinds of input:"),
            ("b", ["A Scryfall or Gatherer card link: exactly this printing (set and number) is used.",
                   "A card name, e.g. “Lightning Bolt”: Scryfall finds a matching printing.",
                   "A deck link from Moxfield, Archidekt, TappedOut, Deckstats or EDHREC (average decks): the "
                   "whole public deck is loaded, including quantities and commander/sideboard sections."]),
            ("h", "Paste list…"),
            ("p", "Takes a whole deck list as text, one card per line, e.g. “4 Lightning Bolt”. Works with "
                  "exports from MTG Arena, MTGO, MTGGoldfish (“Copy to clipboard”) and most other sites. "
                  "Section lines like “Commander”, “Deck” or “Sideboard” and “SB:” prefixes are recognized."),
            ("h", "Export card list"),
            ("p", "File → “Export card list (.txt)…” saves the cards of the session as a deck list, e.g. "
                  "“3 Doomskar (KHM) 9”; “Copy card list” puts it on the clipboard. Paste it into Moxfield, "
                  "Archidekt or MTG Arena, or load it again with “Paste list…”. Your artwork is not part of "
                  "it; for that, use File → “Export as file (.mtgproxy)”."),
            ("h", "Import deck…"),
            ("p", "Same as a deck link in the input field, but with its own dialog. With “Replace current "
                  "list” the list is replaced, otherwise the cards are added. “Include tokens” also adds "
                  "every token the deck's cards create, once each, at the end of the list (section “Tokens”)."),
            ("h", "Change printing…"),
            ("p", "Most cards exist in many printings. Select a card and click “Change printing…” under its "
                  "name to see all printings as pictures (filter by set name, code or year) and pick the one "
                  "you want as the base. Your artwork, name and settings are kept; ↶ below the card list undoes the change."),
            ("tip", "Double-faced cards are automatically added as two cards (front and back)."),
        ]),
        ("Card list", "☰", [
            ("p", "On the left you see all cards of the session with thumbnail, set and quantity. Cards with "
                  "your own artwork are marked with ★, renamed cards show the original name in brackets."),
            ("keys", [("Drag & drop", "Drag a card up or down to change the order (also the order in the PDF)"),
                      ("▲ / ▼", "Move the selected card up or down"),
                      ("Duplicate", "Copy of the card, e.g. for a second artwork"),
                      ("Remove / Del", "Delete the selected card"),
                      ("↶ / ↷", "Undo / redo changes to the list, e.g. bring back a removed card"),
                      ("Clear", "Remove all cards from the list"),
                      ("− 1 +", "Number of copies, at the end of each row: click − or +, or click the number "
                                "and type it. The + and − keys work too. 0 removes the card"),
                      ("Generate Token…", "Create your own token: name, colors, type line, power/toughness "
                                          "and rules text. Edit it later with “Edit token…” on the right")]),
            ("tip", "Click a card's name in the list to copy it to the clipboard."),
            ("tip", "A generated token uses the full-art frame. Drop your own image onto it like on any card."),
        ]),
        ("Your artwork", "🖼", [
            ("p", "How to put an image on a card:"),
            ("b", ["drag an image file from Explorer directly onto the card,",
                   "click the image area or use “Choose image…” on the right,",
                   "paste a copied image with Ctrl+V (e.g. from your browser),",
                   "drag an image straight from your web browser onto the card."]),
            ("tip", "From image searches such as Google, open the result first and drag the large preview: "
                    "the small thumbnails in the result list are low resolution."),
            ("p", "“Remove” restores the original artwork."),
            ("h", "Artist"),
            ("p", "The name in the “Artist” field replaces the original illustrator at the bottom of the card. "
                  "Leave it empty to keep the original line."),
            ("h", "Overlay"),
            ("p", "Puts a transparent image (PNG) on top of the artwork, e.g. a hat or an effect on the original "
                  "picture. “Move” selects whether the mouse moves the artwork or the overlay. Without “Keep inside "
                  "the image area” the overlay may also cover the card frame."),
            ("h", "Placing the image"),
            ("keys", [("Drag", "Move the image. While moving, the whole image is shown semi-transparently"),
                      ("Mouse wheel", "Zoom, the point under the cursor stays in place"),
                      ("Arrow keys", "Fine-tune, hold Shift for bigger steps"),
                      ("+ / −", "Zoom with the keyboard"),
                      ("Double-click", "Fit: the image fills the area completely again"),
                      ("⇋ Flip", "Mirror the image horizontally"),
                      ("Rotation", "Slider or text field above the card, -180 to 180° (middle = straight). The slider snaps "
                                   "gently to multiples of 45°, its arrow keys turn by exactly 1°. The image is "
                                   "enlarged just enough to fill the image area")]),
            ("h", "Image area"),
            ("p", "The image area is detected automatically for every card. If it is slightly off, drag the "
                  "white handles at its corners and edges. “Reset” on the right restores the detected "
                  "default, and Ctrl+Z undoes every change."),
            ("tip", "If the selected card is a borderless or full-art printing, the program automatically uses "
                    "a regular printing of the same card in “Replace image area only” mode."),
        ]),
        ("Display modes", "◧", [
            ("h", "Replace image area only"),
            ("p", "The original card frame stays, only the artwork in the image area is replaced. Looks like "
                  "the real card with a new picture."),
            ("h", "Full art with card text"),
            ("p", "The image fills the whole card. On top, the program builds its own ornate frame: title bar "
                  "with mana cost (with a crown on legendary cards), type line, text box with rules and flavor "
                  "text, and power/toughness or loyalty."),
            ("b", ["Text panels dark/light: light text on a dark background or the other way round.",
                   "Opacity: how much the image shows through the text box.",
                   "Black border: classic black card border around the edge."]),
            ("h", "Complete image"),
            ("p", "Your image is the whole card, with nothing on top. For fully custom card designs."),
        ]),
        ("Renaming", "✎", [
            ("p", "Below the card name on the right you can enter a custom name. It appears large in the title "
                  "bar; the original name is shown centered below it in a small crest so the card stays "
                  "identifiable. Clear the field to restore the original name."),
        ]),
        ("Undo", "↶", [
            ("p", "“Undo” and “Redo” above the card undo image edits: moving, zooming, flipping, rotating, "
                  "setting or removing the image, display mode, frame options, renaming and the image area. "
                  "A whole drag or zoom gesture counts as one step. If a step concerns another card, that card "
                  "is selected automatically."),
            ("p", "↶ and ↷ below the card list undo changes to the list: removed cards (also “All” and "
                  "quantity 0), added or imported cards, duplicates, order, quantities and changed printings."),
            ("keys", [("Ctrl+Z", "Undo where you last clicked: in the card list or on the card"),
                      ("Ctrl+Y / Ctrl+Shift+Z", "Redo, the same way")]),
        ]),
        ("PDF preview", "▤", [
            ("p", "The “Edit | PDF preview” switch above the card shows the printed pages exactly as they will "
                  "appear in the PDF: paper size, layout, bleed, spacing, crop marks and cut lines."),
            ("keys", [("◀ / ▶", "Change page (also mouse wheel or arrow keys)"),
                      ("Click on a card", "Select the card and go back to editing")]),
        ]),
        ("PDF export", "⎙", [
            ("keys", [("Paper", "A4, Letter or A3"),
                      ("Bleed", "Extends every card by a few millimeters on all sides so no white edges "
                                "remain after cutting. Home printing: 1 mm, print services (e.g. "
                                "MakePlayingCards): 3 mm"),
                      ("Spacing", "Gap between the cards. At 0 mm one cut separates two cards"),
                      ("Crop marks", "Black lines from the cards to the edge of the paper that show where to cut"),
                      ("Corners only", "Cut lines only at the card corners, e.g. 2 to 2.8 mm for a 3 mm corner punch: "
                                       "rounding the corners removes them"),
                      ("Cut lines", "Lines across the whole page, also over the images. Color "
                                    "(click the swatch) and line style are up to you"),
                      ("Lossless", "PNG instead of JPEG: slightly sharper, but a much bigger file"),
                      ("Double-sided", "Adds a mirrored back page after every page"),
                      ("Card back…", "Image for the back of all single-faced cards")]),
            ("tip", "The cards are exactly 63 × 88 mm. When printing, always choose “Actual size” or 100 %, "
                    "not “Fit to page”."),
            ("h", "Single images"),
            ("p", "“Images…” saves every card as its own PNG or JPEG file with bleed, ready to upload to print "
                  "services such as MakePlayingCards (Ctrl+E)."),
            ("h", "Double-sided printing"),
            ("p", "With “Double-sided” every page is followed by a back page. Double-faced cards (imported "
                  "with back faces) get their real back side, all other cards your “Card back…” image or "
                  "nothing. Print on both sides with “Flip on long edge”. The PDF preview shows the fronts."),
            ("h", "Print calibration"),
            ("p", "Help → Print calibration… creates a test page in your Downloads folder. Print it at 100 %, "
                  "measure the two 100 mm lines and enter the results: the app then corrects every PDF "
                  "export so your cards come out exactly 63 × 88 mm on your printer."),
        ]),
        ("Updates & bugs", "⟳", [
            ("p", "On start the app checks whether a new version is available and offers to install it. "
                  "“Update now” downloads it, saves your session and restarts the app. You can also check "
                  "manually under Help → Check for updates…"),
            ("p", "Found a problem? Help → Report a bug… opens a prefilled bug report."),
        ]),
        ("Sessions & files", "💾", [
            ("p", "Everything is saved automatically, including your images. The last session opens on start."),
            ("keys", [("Ctrl+N", "New session (the old one stays saved)"),
                      ("Ctrl+O", "Sessions: open, duplicate, rename, delete"),
                      ("Ctrl+S", "Export as .mtgproxy file (to share or back up, including images)"),
                      ("Open file", "Load a .mtgproxy file as a new session")]),
            ("h", "View"),
            ("p", "Under “View” you can change the font size of the interface and turn the "
                  "“PROXY – NOT FOR SALE” note on the cards on or off."),
        ]),
        ("Keyboard shortcuts", "⌨", [
            ("keys", [("Ctrl+V", "Paste an image (or link) from the clipboard"),
                      ("Ctrl+Z / Ctrl+Y", "Undo / Redo in the card list or on the card, wherever you clicked last"),
                      ("Ctrl+P / Ctrl+E", "Export PDF / single images"),
                      ("Ctrl+N / Ctrl+O / Ctrl+S", "New session / Sessions / Export as file"),
                      ("Arrow keys", "Fine-tune the image (Shift = bigger steps), turn pages in the preview"),
                      ("+ / −", "Zoom the image (on the card), change quantity (in the list)"),
                      ("Del", "Remove the card from the list")]),
        ]),
    ]

    def show_help(self):
        if getattr(self, "_help_win", None) and self._help_win.winfo_exists():
            self._help_win.lift()
            return
        f = self.f * self.ui_scale
        d = self._help_win = tk.Toplevel(self)
        d.title(f"User guide – {core.APP_TITLE}")
        d.configure(bg="#0f1a29")
        d.geometry(f"{int(900 * self.f)}x{int(640 * self.f)}")
        d.minsize(int(640 * self.f), int(420 * self.f))
        try:
            d.iconbitmap(resource_path("icon.ico"))
        except Exception:  # noqa: BLE001
            pass
        nav = tk.Frame(d, bg="#132238", width=int(220 * f))
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        tk.Label(nav, text="User guide", bg="#132238", fg="#ffffff", font=uf("Segoe UI Semibold", round(15 * self.ui_scale)),
                 anchor="w", padx=int(18 * f), pady=int(14 * f)).pack(fill="x")
        body = tk.Frame(d, bg="#0f1a29")
        body.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(body, orient="vertical")
        sb.pack(side="right", fill="y")
        t = tk.Text(body, wrap="word", bg="#0f1a29", fg="#d6dfea", bd=0, highlightthickness=0, cursor="arrow",
                    padx=int(34 * f), pady=int(22 * f), yscrollcommand=sb.set, spacing1=2, spacing3=2,
                    font=uf("Segoe UI", round(11 * self.ui_scale)))
        t.pack(side="left", fill="both", expand=True)
        sb.configure(command=t.yview)
        s = self.ui_scale
        t.tag_configure("title", font=uf("Segoe UI Semibold", round(19 * s)), foreground="#ffffff",
                        spacing1=int(18 * f), spacing3=int(6 * f))
        t.tag_configure("icon", font=uf("Segoe UI Symbol", round(17 * s)), foreground=ACCENT)
        t.tag_configure("h", font=uf("Segoe UI Semibold", round(12 * s)), foreground=ACCENT,
                        spacing1=int(12 * f), spacing3=int(2 * f))
        t.tag_configure("p", spacing3=int(6 * f), lmargin1=0, lmargin2=0)
        t.tag_configure("bullet", lmargin1=int(10 * f), lmargin2=int(28 * f), spacing3=int(3 * f))
        t.tag_configure("dot", foreground=ACCENT)
        t.tag_configure("num", foreground="#0f1a29", background=ACCENT, font=uf("Segoe UI Semibold", round(10 * s)))
        t.tag_configure("key", font=uf("Consolas", round(10 * s)), foreground="#ffffff", background="#1f3452")
        t.tag_configure("keyrow", lmargin1=int(10 * f), lmargin2=int(10 * f), spacing3=int(5 * f),
                        tabs=(int(210 * f),))
        t.tag_configure("tip", background="#18304a", foreground="#d3e3f3", lmargin1=int(10 * f),
                        lmargin2=int(10 * f), rmargin=int(10 * f), spacing1=int(8 * f), spacing3=int(10 * f))
        t.tag_configure("sep", font=uf("Segoe UI", 4), foreground="#2a3f5c")
        btns = []

        def go(i):
            t.see(f"sec{i}")
            t.yview(f"sec{i}")
            for j, b in enumerate(btns):
                b.configure(bg="#1f3452" if j == i else "#132238", fg="#ffffff" if j == i else "#9fb0c4")

        for i, (title, icon, blocks) in enumerate(self.HELP):
            b = tk.Label(nav, text=f"  {icon}   {title}", bg="#132238", fg="#9fb0c4", anchor="w", cursor="hand2",
                         font=uf("Segoe UI", round(11 * s)), padx=int(12 * f), pady=int(6 * f))
            b.pack(fill="x")
            b.bind("<Button-1>", lambda e, i=i: go(i))
            b.bind("<Enter>", lambda e, b=b: b.configure(fg="#ffffff"))
            btns.append(b)
            if i:
                t.insert("end", "\n" + "─" * 60 + "\n", "sep")
            t.mark_set(f"sec{i}", "end-1c")
            t.mark_gravity(f"sec{i}", "left")
            t.insert("end", icon + "  ", ("icon", "title"))
            t.insert("end", title + "\n", "title")
            for kind, val in blocks:
                if kind == "p":
                    t.insert("end", val + "\n", "p")
                elif kind == "h":
                    t.insert("end", val + "\n", "h")
                elif kind == "b":
                    for line in val:
                        t.insert("end", "•  ", ("bullet", "dot"))
                        t.insert("end", line + "\n", "bullet")
                elif kind == "steps":
                    for n, line in enumerate(val, 1):
                        t.insert("end", f" {n} ", ("bullet", "num"))
                        t.insert("end", "  " + line + "\n", "bullet")
                elif kind == "keys":
                    for k_, desc in val:
                        t.insert("end", f" {k_} ", ("keyrow", "key"))
                        t.insert("end", "\t" + desc + "\n", "keyrow")
                elif kind == "tip":
                    t.insert("end", "💡  " + val + "\n", "tip")
        t.configure(state="disabled")
        d.bind("<Escape>", lambda e: d.destroy())
        go(0)

    # ================================================================== Fehler melden
    def _grab_app(self) -> Image.Image | None:
        """Screenshot nur des Programmfensters (ohne andere Fenster daneben)."""
        try:
            self.update_idletasks()
            x, y = self.winfo_rootx(), self.winfo_rooty()
            return ImageGrab.grab(bbox=(x, y, x + self.winfo_width(), y + self.winfo_height()), all_screens=True)
        except Exception:  # noqa: BLE001
            return None

    # ================================================================== Druckkalibrierung
    def _calib_scale(self) -> tuple:
        c = core.load_settings().get("calib") or [1.0, 1.0]
        try:
            return float(c[0]), float(c[1])
        except (TypeError, ValueError, IndexError):
            return 1.0, 1.0

    def calibration_dialog(self):
        d, fr = self._dialog("Print calibration", 600, 560)
        ttk.Label(fr, text="Print calibration", style="Section.TLabel").pack(anchor="w")
        ttk.Label(fr, wraplength=int(540 * self.f), justify="left", style="Muted.TLabel", text=(
            "Many printers print slightly too large or too small even at 100 %. With a test page you can "
            "check your printer and let the app correct every PDF export.")).pack(anchor="w", pady=(4, 10))
        steps = ("1.  Create the test page (saved in your Downloads folder and opened).",
                 "2.  Print it with “Actual size” / 100 % – not “Fit to page”.",
                 "3.  Measure line A (horizontal) and line B (vertical) with a ruler.",
                 "4.  Enter both lengths below and click “Apply”.")
        for s in steps:
            ttk.Label(fr, text=s, wraplength=int(540 * self.f), justify="left").pack(anchor="w", pady=1)
        row = ttk.Frame(fr)
        row.pack(fill="x", pady=(10, 0))
        pg = tk.StringVar(value=self.page.get())
        ttk.Label(row, text="Paper").pack(side="left")
        ttk.Combobox(row, textvariable=pg, values=list(core.PAGE_SIZES), width=7,
                     state="readonly").pack(side="left", padx=(6, 10))

        def make():
            name = f"{core.APP_TITLE} - calibration ({pg.get()}).pdf"
            path = os.path.join(core.downloads_dir(), name)
            try:
                core.calibration_pdf(path, pg.get())
            except Exception as ex:  # noqa: BLE001
                messagebox.showerror("Print calibration", f"Could not create the test page:\n{ex}", parent=d)
                return
            self.set_status(f"Test page saved: {path}")
            try:
                core.open_path(path)
            except Exception:  # noqa: BLE001
                messagebox.showinfo("Print calibration", f"Test page saved:\n{path}", parent=d)

        ttk.Button(row, text="Create test page", style="Accent.TButton", command=make).pack(side="left")

        g = ttk.Frame(fr)
        g.pack(fill="x", pady=(16, 0))
        sx, sy = self._calib_scale()
        va = tk.StringVar(value=f"{100 / sx:.1f}")
        vb = tk.StringVar(value=f"{100 / sy:.1f}")
        ttk.Label(g, text="Measured line A (horizontal)").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(g, textvariable=va, width=8, font=self.F["body"]).grid(row=0, column=1, padx=8)
        ttk.Label(g, text="mm").grid(row=0, column=2, sticky="w")
        ttk.Label(g, text="Measured line B (vertical)").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(g, textvariable=vb, width=8, font=self.F["body"]).grid(row=1, column=1, padx=8)
        ttk.Label(g, text="mm").grid(row=1, column=2, sticky="w")
        cur = ttk.Label(fr, style="Muted.TLabel")
        cur.pack(anchor="w", pady=(10, 0))

        def show():
            x, y = self._calib_scale()
            cur.config(text="Current correction: none (100 %)" if (x, y) == (1.0, 1.0) else
                       f"Current correction: width {x * 100:.2f} %, height {y * 100:.2f} %")
        show()

        def apply():
            try:
                x, y = core.calibration_scale(float(va.get().replace(",", ".")), float(vb.get().replace(",", ".")))
            except ValueError as ex:
                messagebox.showerror("Print calibration", str(ex), parent=d)
                return
            core.save_settings(calib=[x, y])
            show()
            self.set_status("Print calibration saved. It is applied to every PDF export.")

        def reset():
            core.save_settings(calib=[1.0, 1.0])
            va.set("100.0")
            vb.set("100.0")
            show()

        bf = ttk.Frame(fr)
        bf.pack(fill="x", side="bottom")
        ttk.Button(bf, text="Close", command=d.destroy).pack(side="right")
        ttk.Button(bf, text="Apply", style="Accent.TButton", command=apply).pack(side="right", padx=8)
        ttk.Button(bf, text="Reset", command=reset).pack(side="left")

    # ================================================================== Updates
    def check_updates(self, manual=False):
        def worker():
            try:
                res, err = core.check_update(), None
            except Exception as ex:  # noqa: BLE001
                res, err = None, ex
            try:
                self.after(0, lambda: self._update_result(res, err, manual))
            except RuntimeError:
                pass  # Fenster schon geschlossen

        if manual:
            self.set_status("Checking for updates…")
        threading.Thread(target=worker, daemon=True).start()

    def _update_result(self, res, err, manual):
        if not manual:
            if not res or not res["newer"] or core.load_settings().get("skip_version") == res["version"]:
                return
        elif err:
            self.set_status("Update check failed.")
            messagebox.showwarning("Check for updates", f"Could not reach GitHub:\n{err}")
            return
        elif not res:
            self.set_status("No published version found.")
            messagebox.showinfo("Check for updates", "No published version was found yet.")
            return
        elif not res["newer"]:
            self.set_status("You are up to date.")
            messagebox.showinfo("Check for updates", f"You are using the latest version ({core.APP_VERSION}).")
            return
        self._update_dialog(res)

    def _update_dialog(self, res):
        d, fr = self._dialog("Update available", 560, 420)
        ttk.Label(fr, text=f"Version {res['version']} is available", style="Section.TLabel").pack(anchor="w")
        ttk.Label(fr, text=f"You are using version {core.APP_VERSION}.", style="Muted.TLabel").pack(anchor="w",
                                                                                                    pady=(4, 8))
        txt = tk.Text(fr, wrap="word", height=8, font=self.F["body"], bg="#14233a", fg="#e3eaf3", relief="flat",
                      padx=8, pady=8)
        txt.insert("1.0", res["notes"].strip() or "No release notes.")
        txt.config(state="disabled")
        txt.pack(fill="both", expand=True)
        can_install = bool(getattr(sys, "frozen", False) and res.get("url"))
        ttk.Label(fr, style="Muted.TLabel", wraplength=int(500 * self.f), justify="left", text=(
            "“Update now” downloads the new version, closes the app (your session is saved) and restarts it."
            if can_install else "Open the download page to get the new version.")).pack(anchor="w", pady=(8, 0))
        bf = ttk.Frame(fr)
        bf.pack(fill="x", pady=(12, 0))

        def skip():
            core.save_settings(skip_version=res["version"])
            d.destroy()

        def now():
            d.destroy()
            if can_install:
                self._install_update(res)
            else:
                webbrowser.open(res["page"])

        ttk.Button(bf, text="Update now" if can_install else "Open download page", style="Accent.TButton",
                   command=now).pack(side="right")
        ttk.Button(bf, text="Later", command=d.destroy).pack(side="right", padx=8)
        ttk.Button(bf, text="Skip this version", command=skip).pack(side="left")

    def _install_update(self, res):
        def done(path, err):
            if err:
                self._busy_off("Update failed.")
                if messagebox.askyesno("Update", f"The update could not be downloaded:\n{err}\n\n"
                                                 "Open the download page instead?"):
                    webbrowser.open(res["page"])
                return
            self._busy_off("Restarting with the new version…")
            try:
                core.install_update(path, sys.executable)
            except Exception as ex:  # noqa: BLE001
                messagebox.showerror("Update", f"The update could not be installed:\n{ex}")
                return
            self._on_close()

        self.run_bg(lambda: core.download_update(res["url"], lambda dn, t: self._progress(
            dn >> 20, max(1, t >> 20), "Downloading update, MB")), done, f"Downloading version {res['version']}…", determinate=True)

    def report_bug(self):
        if getattr(self, "_bug_win", None) and self._bug_win.winfo_exists():
            self._bug_win.lift()
            return
        shot = self._grab_app()  # vor dem Öffnen des Dialogs, damit er nicht mit drauf ist
        f, s = self.f * self.ui_scale, self.ui_scale
        d = self._bug_win = tk.Toplevel(self)
        d.title(f"Report a bug – {core.APP_TITLE}")
        d.configure(bg="#0f1a29")
        d.geometry(f"{int(760 * self.f)}x{int(620 * self.f)}")
        d.minsize(int(560 * self.f), int(480 * self.f))
        d.transient(self)
        try:
            d.iconbitmap(resource_path("icon.ico"))
        except Exception:  # noqa: BLE001
            pass
        side = tk.Frame(d, bg="#132238", width=int(220 * f))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Label(side, text="Report a bug", bg="#132238", fg="#ffffff", anchor="w",
                 font=uf("Segoe UI Semibold", round(15 * s)), padx=int(18 * f), pady=int(14 * f)).pack(fill="x")
        tk.Label(side, justify="left", anchor="nw", bg="#132238", fg="#9fb0c4", wraplength=int(185 * f),
                 font=uf("Segoe UI", round(10 * s)), padx=int(18 * f),
                 text="How it works:\n\n1. Describe the problem.\n\n2. “Report on GitHub” opens a "
                      "pre-filled issue in your browser.\n\n3. The screenshot is in your clipboard: "
                      "paste it into the issue with Ctrl+V.\n\n4. Click “Create”.\n\nYou need a "
                      "(free) GitHub account for this.").pack(fill="both", expand=True)
        tk.Label(side, text=f"Version {core.APP_VERSION}", bg="#132238", fg="#777777", anchor="w",
                 font=uf("Segoe UI", round(9 * s)), padx=int(18 * f), pady=int(10 * f)).pack(fill="x")

        body = ttk.Frame(d, padding=(int(26 * f), int(20 * f)))
        body.pack(side="left", fill="both", expand=True)
        ttk.Label(body, text="Title", style="Section.TLabel").pack(anchor="w")
        title_var = tk.StringVar()
        te = ttk.Entry(body, textvariable=title_var, font=self.F["bodybig"])
        te.pack(fill="x", pady=(4, 14), ipady=2)
        ttk.Label(body, text="Description", style="Section.TLabel").pack(anchor="w")
        ttk.Label(body, text="What did you do, what happened, what did you expect?",
                  style="Muted.TLabel").pack(anchor="w", pady=(0, 4))
        txt = tk.Text(body, height=10, wrap="word", bg="#172840", fg="#e3eaf3", insertbackground="#ffffff",
                      relief="flat", font=uf("Segoe UI", round(11 * s)), padx=10, pady=8,
                      highlightthickness=1, highlightbackground="#34506f", highlightcolor=ACCENT)
        txt.pack(fill="both", expand=True)
        shot_var = tk.BooleanVar(value=shot is not None)
        cb = ttk.Checkbutton(body, text="Attach a screenshot of the program window", variable=shot_var)
        cb.pack(anchor="w", pady=(12, 0))
        if shot is None:
            cb.state(["disabled"])
        else:
            Tooltip(cb, "An image of this program window only (not the rest of your screen). It is "
                        "saved and put into the clipboard so you can paste it into the issue with Ctrl+V.")
        info_var = tk.BooleanVar(value=True)
        w = ttk.Checkbutton(body, text="Attach technical info (version, system, number of cards)",
                            variable=info_var)
        w.pack(anchor="w", pady=(4, 0))
        Tooltip(w, "Helps to reproduce the bug. Contains no personal data.")
        bf = ttk.Frame(body)
        bf.pack(fill="x", pady=(16, 0))

        def send():
            title = title_var.get().strip()
            desc = txt.get("1.0", "end").strip()
            if not title or not desc:
                messagebox.showinfo("Report a bug", "Please fill in title and description.", parent=d)
                return
            parts = [desc]
            shot_path = None
            if shot is not None and shot_var.get():
                shot_path = self._save_bug_shot(shot)
                ok = copy_image_to_clipboard(shot)
                parts.append("### Screenshot\n" + ("_(Please paste it here with Ctrl+V – it is in your "
                                                    "clipboard.)_" if ok else
                                                    f"_(Please drag the file in here: {os.path.basename(shot_path)})_"))
            if info_var.get():
                import platform
                parts.append("### Technical info\n"
                             f"- Version: {core.APP_VERSION}\n- System: {platform.system()} {platform.release()} "
                             f"({platform.version()}, {platform.machine()})\n- Cards in the list: {len(self.entries)}\n"
                             f"- Mode of the selected card: {self.cur.mode if self.cur else '–'}")
            import urllib.parse
            body_txt = "\n\n".join(parts)
            q = urllib.parse.urlencode({"title": title, "body": body_txt[:6000], "labels": "bug"})
            webbrowser.open(f"https://github.com/{core.GITHUB_REPO}/issues/new?{q}")
            d.destroy()
            msg = "The issue is open in your browser. Check it and click “Create”."
            if shot_path:
                msg += ("\n\nThe screenshot is in your clipboard (Ctrl+V in the issue) and "
                        f"saved at:\n{shot_path}")
            messagebox.showinfo("Report a bug", msg, parent=self)

        ttk.Button(bf, text="Report on GitHub", style="Accent.TButton", command=send).pack(side="right",
                                                                                         ipadx=10, ipady=3)
        ttk.Button(bf, text="Cancel", command=d.destroy).pack(side="right", padx=8)
        d.bind("<Escape>", lambda e: d.destroy())
        te.focus_set()

    @staticmethod
    def _save_bug_shot(img: Image.Image) -> str:
        folder = os.path.join(core.APP_DIR, "bugreports")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, time.strftime("screenshot_%Y-%m-%d_%H-%M-%S.png"))
        img.save(path)
        return path


def copy_image_to_clipboard(img: Image.Image) -> bool:
    """Legt ein Bild in die Zwischenablage (zum Einfügen mit Strg+V bzw. Cmd+V)."""
    if sys.platform != "win32":
        return _copy_image_posix(img)
    try:
        import ctypes
        from ctypes import wintypes
        import io
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "BMP")
        data = buf.getvalue()[14:]  # ohne BMP-Dateikopf = CF_DIB
        k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
        k32.GlobalAlloc.restype = wintypes.HGLOBAL
        k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        h = k32.GlobalAlloc(0x0042, len(data))  # GMEM_MOVEABLE | GMEM_ZEROINIT
        p = k32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        k32.GlobalUnlock(h)
        if not u32.OpenClipboard(None):
            return False
        try:
            u32.EmptyClipboard()
            return bool(u32.SetClipboardData(8, h))  # CF_DIB
        finally:
            u32.CloseClipboard()
    except Exception:  # noqa: BLE001
        return False


def _copy_image_posix(img: Image.Image) -> bool:
    """macOS: über osascript, Linux: über wl-copy (Wayland) oder xclip (X11), falls installiert."""
    import shutil
    import subprocess
    try:
        fd, tmp = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        img.convert("RGB").save(tmp, "PNG")
        if sys.platform == "darwin":
            script = f'set the clipboard to (read (POSIX file "{tmp}") as «class PNGf»)'
            return subprocess.run(["osascript", "-e", script], capture_output=True, timeout=10).returncode == 0
        with open(tmp, "rb") as f:
            data = f.read()
        for cmd in (["wl-copy", "--type", "image/png"], ["xclip", "-selection", "clipboard", "-t", "image/png", "-i"]):
            if shutil.which(cmd[0]):
                # xclip/wl-copy bleiben im Hintergrund, bis etwas anderes kopiert wird
                p = subprocess.Popen(cmd, stdin=subprocess.PIPE, start_new_session=True)
                p.stdin.write(data)
                p.stdin.close()
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def selftest(out_dir: str):
    """Prüft Scryfall-Abruf, Deck-Import und PDF-Export ohne Oberfläche (für die Build-Kontrolle)."""
    log = []
    try:
        os.makedirs(out_dir, exist_ok=True)
    except OSError:
        return
    try:
        card = core.resolve_card("https://scryfall.com/card/khm/9/doomskar")
        es = core.entries_from_card(card)
        log.append(f"ok card {es[0].name} box={es[0].art_box}")
        name, lines = core.fetch_deck("https://archidekt.com/decks/1/")
        log.append(f"ok archidekt {name} lines={len(lines)}")
        art = Image.new("RGB", (800, 1100), (40, 90, 140))
        art_path = os.path.join(out_dir, "selftest_art.png")
        art.save(art_path)
        f = CardEntry.from_json(es[0].to_json())
        f.custom_art, f.mode = art_path, "frame"
        core.render_card(f).save(os.path.join(out_dir, "selftest_frame.png"))
        log.append("ok frame render")
        f.custom_name = "Selftest Name"
        core.render_card(f)
        r = CardEntry.from_json(es[0].to_json())
        r.custom_name = "Umbenannt"
        core.render_card(r).save(os.path.join(out_dir, "selftest_rename.png"))
        log.append(f"ok rename bar={core.title_bar(r)}")
        p = os.path.join(out_dir, "selftest.mtgproxy")
        core.save_project([f, r], {}, p)
        back, _ = core.load_project(p)
        log.append(f"ok project file cards={len(back)} art={'ok' if os.path.exists(back[0].custom_art) else 'missing'}")
        n = core.export_pdf(es + [f], os.path.join(out_dir, "selftest.pdf"))
        log.append(f"ok pdf pages={n}")
        tok = core.make_token("Selftest", ["G"], "Token Creature — Elf", "1", "1", "{T}: Add {G}.")
        log.append(f"ok token {core.render_card(tok).size}")
        n = core.export_pdf(es + [f], os.path.join(out_dir, "selftest_duplex.pdf"), duplex=True,
                            back_image=art_path, scale=(1.01, 0.99))
        log.append(f"ok duplex pages={n}")
        core.calibration_pdf(os.path.join(out_dir, "selftest_calibration.pdf"), "Letter")
        log.append("ok calibration")
        ov = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
        ImageDraw.Draw(ov).ellipse((60, 60, 240, 240), fill=(255, 0, 0, 255))
        ov_path = os.path.join(out_dir, "selftest_overlay.png")
        ov.save(ov_path)
        o = CardEntry.from_json(es[0].to_json())
        o.overlay, o.custom_artist, o.copies = ov_path, "Selftest Artist", 2
        n = core.export_images([o, f], os.path.join(out_dir, "images"), dpi=300, per_copy=True)
        with Image.open(os.path.join(out_dir, "images", "001 Doomskar.png")) as im:
            log.append(f"ok images n={n} size={im.size} artist={core.artist_overlay(o, o.base().size) is not None}")
        _, dl = core.fetch_deck("https://edhrec.com/average-decks/atraxa-praetors-voice")
        log.append(f"ok edhrec lines={len(dl)}")
        log.append(f"theme={'ok' if sv_ttk else 'missing'} dnd={'ok' if TkinterDnD else 'missing'}")
    except Exception:  # noqa: BLE001
        log.append(traceback.format_exc())
    try:  # nie ein Fehlerfenster: der Selbsttest läuft ohne Oberfläche
        with open(os.path.join(out_dir, "selftest.log"), "w", encoding="utf-8") as f:
            f.write("\n".join(log))
    except OSError:
        pass


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--selftest":
        selftest(sys.argv[2])
        return
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            pass
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
