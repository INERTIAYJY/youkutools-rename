param(
    [string]$FfprobePath
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = 'python'
# Windows PowerShell 5.1 reads UTF-8 scripts without a BOM using the local ANSI
# code page. Construct the Chinese distribution name from code points so the
# output folder and executable are correct on every supported Chinese Windows.
$appName = -join [char[]](0x6279, 0x91CF, 0x89C6, 0x9891, 0x547D, 0x540D, 0x5DE5, 0x5177)

if (-not $FfprobePath) {
    $ffprobeCommand = Get-Command ffprobe -ErrorAction Stop
    $FfprobePath = $ffprobeCommand.Source
}

if (-not (Test-Path -LiteralPath $FfprobePath -PathType Leaf)) {
    throw "ffprobe.exe not found: $FfprobePath"
}

& $python -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --onefile `
    --name $appName `
    --paths (Join-Path $projectRoot 'src') `
    --add-binary "$FfprobePath;." `
    --add-data "$(Join-Path $projectRoot 'THIRD_PARTY_NOTICES.md');." `
    --distpath (Join-Path $projectRoot 'dist') `
    --workpath (Join-Path $projectRoot 'build') `
    (Join-Path $projectRoot 'src\main.py')

$exePath = Join-Path (Join-Path $projectRoot 'dist') ($appName + '.exe')
Write-Output "Executable created: $exePath"
