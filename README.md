# Magifier

Windows app to load Magic cards from Scryfall, replace the artwork with your own image and export everything
print-ready at real card size (63 × 88 mm) as a PDF.

## Download

Get the file for your system from **Releases** (on the right of the GitHub page). No installation needed.

| System | File |
| --- | --- |
| Windows 10/11 | `Magifier.exe` – just start it |
| Mac with Apple chip (M1 or newer) | `Magifier-macOS-AppleSilicon.zip` |
| Mac with Intel chip | `Magifier-macOS-Intel.zip` |
| Linux (x86-64) | `Magifier-Linux-x86_64.tar.gz` |

**Mac:** unzip, move `Magifier.app` to *Applications*. Magifier is not signed by Apple, so the first start is
blocked (“Apple could not verify…”). Open *System Settings → Privacy & Security*, scroll down and click
**Open Anyway** next to Magifier (on older macOS: right-click the app → *Open* → *Open*). Needed once per version.

**Linux:** unpack and start `./Magifier`. Pasting the bug-report screenshot needs `wl-copy` or `xclip`.

### “Windows protected your PC”?

Magifier is new and not code-signed yet, so Windows SmartScreen may show a blue warning the first time you
start it. This only means Windows hasn't seen the file often enough yet. To start it anyway:

1. Click **More info** (small link below the text).
2. Click **Run anyway**.

Windows remembers this, the warning only appears once per downloaded version. If your browser blocks the
download itself, choose *Keep* (Edge: “…” → *Keep* → *Show more* → *Keep anyway*).
If you want to be sure: the whole source is in this repository, and every exe is built from it by the
**Build** workflow under *Actions*. You can also build it yourself (see below).

## How to use

1. **Add cards:** paste a Scryfall or Gatherer link (e.g. `https://scryfall.com/card/khm/9/doomskar`) and press Enter.
   Card names (`Lightning Bolt`) and `set number` (`lea 232`) work too.
   **Import deck…** loads a public deck from **Moxfield**, **Archidekt**, **TappedOut**, **Deckstats** or an
   **EDHREC** average deck (commander, main deck, sideboard and maybeboard selectable; basic lands optional;
   *Include tokens* adds the tokens the deck creates). A deck link in the input field opens the dialog directly.
   **Paste list…** takes a whole deck list, e.g. `4 Lightning Bolt` or `1 Sol Ring (C21) 263` – exports from
   MTG Arena, MTGO and MTGGoldfish work, including Commander/Sideboard sections.
   *Change printing…* picks another printing of a card, *Generate Token…* creates your own token.
   Double-faced cards are added as two entries (front and back).
2. **Your artwork:** select a card, then **drop an image onto the card**, click the image area, use
   *Choose image…* or press **Ctrl+V**.
   The image area is detected automatically; drag the white handles to adjust it, *Reset* restores the default.
   **Drag** = move (the whole image is shown semi-transparently), **mouse wheel** = zoom towards the cursor,
   **arrow keys** = fine-tune (Shift for bigger steps), **double-click** = fit. Flip and rotate are in the toolbar.
   If the card is a full-art, borderless, showcase or extended-art printing, “Replace image area only”
   automatically uses a regular printing of the same card so the image area fits.
   *Full art with card text* puts the image over the whole card and rebuilds name, mana cost, type line, rules
   text and power/toughness or loyalty in an ornate frame on top (dark or light text panels, adjustable opacity,
   optional black border). The texts come from Scryfall (English Oracle text).
   *Complete image* uses your image unchanged as the whole card (for finished custom card designs).
3. Set the **number of copies** per card. Reorder cards by **drag & drop** in the list.
4. **Export PDF:** choose paper (A4/Letter/A3), bleed, spacing, crop marks and optional cut lines over the cards
   (color and solid/dashed/dotted). A4 fits 3 × 3 cards. *PDF preview* shows the pages before exporting.

**When printing, always choose “Actual size” or 100 %**, not “Fit to page”.

- *Bleed* extends the card border by x mm on all sides so no white edges remain after cutting (1 mm at home,
  3 mm for print services). The crop marks at the page edge show the exact card edge (63 × 88 mm).
- *Double-sided* adds mirrored back pages (flip on long edge): real back faces for double-faced cards, your own
  *Card back…* image for the rest.
- **Help → Print calibration…** creates a test page in Downloads; enter the measured lengths and every export is
  corrected for your printer.
- **Updates:** the app checks GitHub Releases on start and can update itself (Help → Check for updates…).
- **Undo / Redo** (Ctrl+Z / Ctrl+Y) covers image edits, the image area and changes to the card list.
- **Sessions:** everything is saved automatically (card list, placement, custom names, settings and copies of
  your images) in `%LOCALAPPDATA%\Magifier\sessions`. The last session opens on start.
  *File → Sessions…* (Ctrl+O) lists all sessions to open, rename and delete; *New session* with Ctrl+N.
  *Export as file* creates a `.mtgproxy` file including images (for backups or sharing).
- **Rename a card:** “Custom card name” field on the right. The new name appears in the title bar,
  the original name in a small crest below it.
- **View → Font size** for high-resolution screens.
- Every card carries the note “PROXY – NOT FOR SALE” in the bottom right border (can be turned off under *View*).
- **Help → Report a bug…** opens a pre-filled GitHub issue (a free GitHub account is needed).
- Scryfall images are cached in `%LOCALAPPDATA%\Magifier\cache`.

## Building from source

Requirements: Python 3.12 (with Tkinter). Windows:

```powershell
git clone https://github.com/Tenshinzo/magifier.git
cd magifier
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

macOS / Linux: `python3 -m venv .venv && ./build.sh` (result: `dist/Magifier.app` or `dist/Magifier`).

Result on Windows: `dist\Magifier.exe`. Headless test: `"dist\Magifier.exe" --selftest <folder>`
writes `selftest.log` and `selftest.pdf` to the folder. Run without building: `.\.venv\Scripts\python.exe src\app.py`.
The same build runs on every push in GitHub Actions (`.github/workflows/build.yml`) for Windows, macOS and
Linux; the files are attached to each run as artifacts.

Source: `src\app.py` (UI, Tkinter), `src\core.py` (Scryfall, rendering, PDF), `src\frame.py` (card frame / texts).
The fonts in `src\fonts` are licensed under the SIL Open Font License (see the license files there).

Card images come from Scryfall / Wizards of the Coast. Proxies are for personal use (playtesting) only.

## License

Magifier is free software under the [GNU General Public License v3.0](LICENSE): you may use, change and share it,
and modified versions you distribute must stay open source under the same license.
Bundled third-party parts keep their own licenses: the fonts in `src\fonts` (SIL Open Font License 1.1) and the
Python libraries packed into the exe (requests, Pillow, ReportLab, NumPy, sv-ttk, tkinterdnd2 and their
dependencies; all permissive licenses compatible with the GPL).
Magic: The Gathering, card images and mana symbols are © Wizards of the Coast; Magifier is unofficial fan content
and not affiliated with Wizards of the Coast or Scryfall.
