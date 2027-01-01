param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Programs/AuctionDesk-0.4.1'),
    [switch]$NoShortcut
)

$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot 'AuctionDesk'
if (!(Test-Path -LiteralPath (Join-Path $source 'AuctionDesk.exe'))) {
    $source = Join-Path $PSScriptRoot 'dist/HUD-0.4.1/AuctionDesk'
    if (!(Test-Path -LiteralPath (Join-Path $source 'AuctionDesk.exe'))) {
        $source = Join-Path $PSScriptRoot 'dist/AuctionDesk'
    }
}
if (!(Test-Path -LiteralPath (Join-Path $source 'AuctionDesk.exe') -PathType Leaf)) {
    throw 'Extract the package before installing.'
}
$dest = [IO.Path]::GetFullPath($InstallDir)
if ($dest.StartsWith(([IO.Path]::GetFullPath($source) + '\'), [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Choose a directory outside the package.'
}
if (Test-Path -LiteralPath $dest) {
    throw 'Installation directory exists. Use the existing copy or choose a new directory.'
}
if (!$NoShortcut) {
    $menu = [Environment]::GetFolderPath('Programs')
    $link = Join-Path $menu 'AuctionDesk 0.4.1.lnk'
    if (Test-Path -LiteralPath $link) { throw 'Shortcut exists. Use -NoShortcut to keep it.' }
}
New-Item -ItemType Directory -Path $dest | Out-Null
Get-ChildItem -LiteralPath $source -Force | Copy-Item -Destination $dest -Recurse
if (!$NoShortcut) {
    $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
    $shortcut.TargetPath = Join-Path $dest 'AuctionDesk.exe'
    $shortcut.WorkingDirectory = $dest
    $shortcut.Save()
}
Write-Output $dest
