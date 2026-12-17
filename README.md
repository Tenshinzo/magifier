# Magifier

Magifier puts your own artwork on Magic: The Gathering cards and exports them as print-ready PDFs at real card
size (63 × 88 mm). It runs on Windows, macOS and Linux and needs no installation.

## Features

- **Card import:** Scryfall and Gatherer links, card names, pasted deck lists (MTG Arena, MTGO, MTGGoldfish) and
  public decks from Moxfield, Archidekt, TappedOut, Deckstats and EDHREC
- **Custom artwork:** replace only the image area, create a full-art card with rebuilt card text, or use a finished
  design as the whole card
- **Image tools:** move, zoom, rotate and flip, with undo and redo
- **Overlays:** place a transparent PNG on top of the original or your own artwork
- **Card details:** custom card names, artist credit, choice of printing, and a token generator
- **PDF export:** A4, Letter and A3, with bleed, crop marks, cut lines and double-sided printing
- **Image export:** every card as PNG or JPEG with bleed, for print services
- **Print calibration** to correct your printer's scaling
- **Automatic saving** of sessions, and built-in updates

## Download

Get the latest version from the [Releases page](https://github.com/Tenshinzo/magifier/releases/latest).

| System | File |
| --- | --- |
| Windows 10/11 | `Magifier.exe` |
| macOS, Apple chip (M1 or newer) | `Magifier-macOS-AppleSilicon.zip` |
| macOS, Intel chip | `Magifier-macOS-Intel.zip` |
| Linux (x86-64) | `Magifier-Linux-x86_64.tar.gz` |

### First start

Magifier is not code-signed, so Windows and macOS may show a warning once per version.

- **Windows:** in the SmartScreen dialog, click **More info**, then **Run anyway**.
- **macOS:** unzip and move `Magifier.app` to *Applications*. Try to open it once, then go to
  *System Settings → Privacy & Security* and click **Open Anyway**. On older versions of macOS, right-click the
  app and choose *Open*.
- **Linux:** unpack the archive and run `./Magifier`.

All release files are built from this repository by [GitHub Actions](.github/workflows/build.yml).

## Quick start

1. **Add cards.** Paste a link or type a card name and press Enter, or use *Import deck…* or *Paste list…*.
   Set the quantity in the card list; 0 removes a card, and ↶ below the list brings it back.
2. **Add your artwork.** Select a card and drop an image file onto it, drag an image straight from your web
   browser, choose a file, or paste with Ctrl+V. Drag to
   move the image and use the mouse wheel to zoom. The rotation slider is above the card.
3. **Export.** Check the pages in *PDF preview*, then click **Export PDF**. For single image files, use *Images…*.

When printing, choose **Actual size** or **100 %**, not "Fit to page". A bleed of 1 mm works well at home; print
services usually ask for 3 mm.

The full guide is in the app under *Help*.

## Your data

Sessions, copies of your images and the card image cache stay on your computer:

| System | Folder |
| --- | --- |
| Windows | `%LOCALAPPDATA%\Magifier` |
| macOS | `~/Library/Application Support/Magifier` |
| Linux | `~/.local/share/Magifier` |

To back up or share a session, export it as a `.mtgproxy` file from the *File* menu.

## Building from source

Requires Python 3.12 with Tkinter.

**Windows**

```powershell
git clone https://github.com/Tenshinzo/magifier.git
cd magifier
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

**macOS and Linux**

```sh
git clone https://github.com/Tenshinzo/magifier.git
cd magifier
python3 -m venv .venv
./build.sh
```

The result is in `dist`. To run without building, start `src/app.py` with the Python from `.venv`.

## Feedback

Report bugs with *Help → Report a bug…* in the app or [open an issue](https://github.com/Tenshinzo/magifier/issues).
Changes in each version are listed in the [changelog](CHANGELOG.md).

## License

Magifier is free software under the [GNU General Public License v3.0](LICENSE). Bundled fonts and libraries keep
their own licenses; see `src/fonts` and `src/theme_bp`.

Magifier is unofficial fan content and is not affiliated with Wizards of the Coast or Scryfall. Magic: The
Gathering, card images and mana symbols are © Wizards of the Coast. Proxies are for personal use only.
