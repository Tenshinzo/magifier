# Baut "Magifier.exe" in .\dist
# Voraussetzung: .venv mit den Paketen aus requirements.txt (wird sonst angelegt)
param([string]$Name = "Magifier")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    $sys = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
    if (-not (Test-Path $sys)) { $sys = "python" }
    & $sys -m venv .venv
    & $py -m pip install --upgrade pip
    & $py -m pip install -r requirements.txt
}
& $py tools\make_icon.py
& $py tools\make_version_info.py
# --noupx: UPX-gepackte exe-Dateien lösen deutlich öfter Fehlalarme bei Virenscannern aus
& $py -m PyInstaller --noconfirm --clean --onefile --windowed --noupx `
    --name $Name `
    --icon src\icon.ico `
    --version-file build\version_info.txt `
    --add-data "src\icon.ico;." `
    --add-data "src\fonts;fonts" `
    --add-data "src\theme_bp;theme_bp" `
    --paths src `
    --collect-data sv_ttk `
    --collect-all tkinterdnd2 `
    --exclude-module matplotlib --exclude-module scipy --exclude-module pandas `
    --exclude-module pypdfium2 --exclude-module IPython `
    src\app.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed ($LASTEXITCODE)" }
Write-Host "Fertig: $PSScriptRoot\dist\$Name.exe"
