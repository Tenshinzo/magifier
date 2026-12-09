#!/usr/bin/env bash
# Baut Magifier für macOS (dist/Magifier.app) oder Linux (dist/Magifier) – Gegenstück zu build.ps1.
# Voraussetzung: Python 3.12 mit Tkinter; die .venv wird bei Bedarf angelegt.
set -euo pipefail
cd "$(dirname "$0")"
NAME="${1:-Magifier}"
PY=.venv/bin/python
[ -x "$PY" ] || python3 -m venv .venv
if ! "$PY" -c "import PIL, PyInstaller" 2>/dev/null; then
    "$PY" -m pip install --upgrade pip
    "$PY" -m pip install -r requirements.txt
fi
"$PY" tools/make_icon.py

ARGS=(--noconfirm --clean --windowed --noupx --name "$NAME"
      --add-data "src/icon.png:." --add-data "src/fonts:fonts"
      --paths src --collect-data sv_ttk --collect-all tkinterdnd2
      --exclude-module matplotlib --exclude-module scipy --exclude-module pandas
      --exclude-module pypdfium2 --exclude-module IPython)
[ -d src/theme_bp ] && ARGS+=(--add-data "src/theme_bp:theme_bp")

if [ "$(uname)" = "Darwin" ]; then
    # macOS: App-Bundle (onedir); PyInstaller wandelt icon.png selbst in .icns um
    VER=$("$PY" -c "import sys; sys.path.insert(0, 'src'); import core; print(core.APP_VERSION)")
    "$PY" -m PyInstaller "${ARGS[@]}" --onedir --icon src/icon.png \
        --osx-bundle-identifier io.github.tenshinzo.magifier src/app.py
    /usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $VER" "dist/$NAME.app/Contents/Info.plist" || true
    echo "Fertig: dist/$NAME.app"
else
    "$PY" -m PyInstaller "${ARGS[@]}" --onefile src/app.py
    echo "Fertig: dist/$NAME"
fi
