param([switch]$Hud)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
& $python -m tools.prepare
if ($LASTEXITCODE -ne 0) { throw 'Local setup failed' }
& $python -m pytest -q
if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
$out = if ($Hud) { 'dist/HUD-0.4.1' } else { 'dist' }
& $python -m PyInstaller --distpath $out --noconfirm --windowed --onedir --name AuctionDesk --log-level WARN --add-data "data/auction-data-3.4.json:data" --add-data "config/settings.example.json:config" --add-data "config/rules.json:config" --collect-data rapidocr_onnxruntime --collect-binaries onnxruntime app.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }
Copy-Item -LiteralPath 'config/settings.example.json' -Destination (Join-Path $out 'AuctionDesk/_internal/config/settings.json')
