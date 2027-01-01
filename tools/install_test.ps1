param([switch]$Hud)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$test = Join-Path $root (Join-Path '.research' ('deploy-' + [guid]::NewGuid().ToString('N')))
$src = Join-Path $test 'extracted'
$dest = Join-Path $test 'installed'
$zip = Join-Path $root 'dist/AuctionDesk-0.1.zip'
if ($Hud) { $zip = Join-Path $root 'dist/AuctionDesk-HUD-0.4.1.zip' }
[IO.Compression.ZipFile]::ExtractToDirectory($zip,$src)
$install = Join-Path $src 'Install.ps1'
& $install -InstallDir $dest -NoShortcut
$refused = $false
try {
    & $install -InstallDir $dest -NoShortcut
} catch {
    if ($_.Exception.Message -like 'Installation directory exists.*') { $refused = $true } else { throw }
}
if (!$refused) { throw 'Existing installation may have been replaced.' }
$exe = Join-Path $dest 'AuctionDesk.exe'
$original = Join-Path $root 'dist/AuctionDesk/AuctionDesk.exe'
if ($Hud) { $original = Join-Path $root 'dist/HUD-0.4.1/AuctionDesk/AuctionDesk.exe' }
if ((Get-FileHash -LiteralPath $exe).Hash -ne (Get-FileHash -LiteralPath $original).Hash) {
    throw 'Installed binary differs from build.'
}
$priorLocal = $env:LOCALAPPDATA
$priorQt = $env:QT_QPA_PLATFORM
try {
    $env:LOCALAPPDATA=$test
    $env:QT_QPA_PLATFORM='offscreen'
    $python=Join-Path $root '.venv/Scripts/python.exe'
    $video=Join-Path $root '.research/frames/91.png'
    $labels=Join-Path $root 'tests/labels.json'
    if (!(Test-Path -LiteralPath $video) -or !(Test-Path -LiteralPath $labels)) {
        & $python -c "import subprocess,sys;subprocess.run([sys.argv[1],'--smoke'],timeout=25,check=True)" $exe
        if ($LASTEXITCODE -ne 0) { throw 'Installed program failed.' }
        Write-Output 'Installed program, no-overwrite guard and offscreen startup OK. No local settlement fixture.'
        return
    }
    $out=Join-Path $test 'settlement.jsonl'
    & $python -c "import subprocess,sys; exe,video,out=sys.argv[1:];subprocess.run([exe,'--smoke'],timeout=25,check=True);subprocess.run([exe,'--replay',video,out],timeout=40,check=True)" $exe $video $out
    if ($LASTEXITCODE -ne 0) { throw 'Installed program failed.' }
    $record=Get-Content -Raw -Encoding utf8 -LiteralPath $out | ConvertFrom-Json
    $result=$record.state.game_state.settlement
    $expected=(Get-Content -Raw -Encoding utf8 -LiteralPath $labels | ConvertFrom-Json).'91'.settlement
    if ($result.self_profit -ne $expected.self_profit -or $result.value -ne $expected.value) { throw 'Settlement differs.' }
    Write-Output 'Installed program, no-overwrite guard, offscreen startup and screenshot replay OK'
} finally {
    $env:LOCALAPPDATA=$priorLocal
    $env:QT_QPA_PLATFORM=$priorQt
}
