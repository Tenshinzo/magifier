# Baut "MTG Proxy Builder.exe" in .\dist
# Voraussetzung: .venv mit requests, pillow, reportlab, numpy, pyinstaller, sv-ttk, tkinterdnd2
param([string]$Name = "MTG Proxy Builder")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    $sys = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
    & $sys -m venv .venv
    & $py -m pip install --upgrade pip
    & $py -m pip install requests pillow reportlab numpy pyinstaller sv-ttk tkinterdnd2
}
& $py tools\make_icon.py
& $py -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name $Name `
    --icon src\icon.ico `
    --add-data "src\icon.ico;." `
    --add-data "src\fonts;fonts" `
    --paths src `
    --collect-data sv_ttk `
    --collect-all tkinterdnd2 `
    --exclude-module matplotlib --exclude-module scipy --exclude-module pandas `
    --exclude-module pypdfium2 --exclude-module IPython `
    src\app.py
Write-Host "Fertig: $PSScriptRoot\dist\$Name.exe"
