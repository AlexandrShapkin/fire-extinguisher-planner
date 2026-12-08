[CmdletBinding()]
param(
    [string]$Python = "python",
    [string]$OutputRoot = "build\windows"
)

$ErrorActionPreference = "Stop"
if ($env:OS -ne "Windows_NT") { throw "This script must run on Windows; Linux success is not compatibility evidence." }

$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$pyproject = Get-Content (Join-Path $repo "pyproject.toml") -Raw
if ($pyproject -notmatch '(?m)^version\s*=\s*"([^"]+)"') { throw "Could not read project version." }
$version = $Matches[1]
$root = Join-Path $repo $OutputRoot
$dist = Join-Path $root "dist"
$work = Join-Path $root "work"
$archive = Join-Path $root "fire-planner-windows-x64-v$version.zip"

if (Test-Path $root) { Remove-Item $root -Recurse -Force }
New-Item $dist, $work -ItemType Directory -Force | Out-Null
& $Python -m pip install --upgrade pyinstaller
if ($LASTEXITCODE -ne 0) { throw "PyInstaller installation failed." }
& $Python -m PyInstaller --noconfirm --clean `
    --distpath $dist --workpath $work `
    (Join-Path $repo "packaging\windows\fire-planner.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

$bundle = Join-Path $dist "fire-planner"
if (-not (Test-Path (Join-Path $bundle "fire-planner.exe"))) { throw "Frozen executable is missing." }
Compress-Archive -Path $bundle -DestinationPath $archive -CompressionLevel Optimal
$hash = (Get-FileHash $archive -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -Path "$archive.sha256" -Value "$hash  $(Split-Path $archive -Leaf)" -NoNewline
Write-Output $archive
