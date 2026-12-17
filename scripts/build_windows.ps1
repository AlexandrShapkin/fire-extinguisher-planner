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
$versionFile = Join-Path $repo "packaging\windows\VERSION.txt"
$declaredVersion = (Get-Content $versionFile -Raw).Trim()
if ($declaredVersion -ne $version) {
    throw "packaging/windows/VERSION.txt ($declaredVersion) does not match pyproject version ($version)."
}
$root = Join-Path $repo $OutputRoot
$dist = Join-Path $root "dist"
$work = Join-Path $root "work"
$archive = Join-Path $root "fire-planner-windows-x64-v$version.zip"
$notices = Join-Path $root "THIRD_PARTY_NOTICES.md"
$pyinstallerVersion = "6.16.0"

if (Test-Path $root) { Remove-Item $root -Recurse -Force }
New-Item $dist, $work -ItemType Directory -Force | Out-Null
& $Python -m pip install "pyinstaller==$pyinstallerVersion"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller installation failed." }
& $Python (Join-Path $repo "scripts\collect_licenses.py") $notices
if ($LASTEXITCODE -ne 0) { throw "Complete third-party licence evidence is required." }
$env:FIRE_PLANNER_LICENSE_NOTICES = $notices
& $Python -m PyInstaller --noconfirm --clean `
    --distpath $dist --workpath $work `
    (Join-Path $repo "packaging\windows\fire-planner.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

$bundle = Join-Path $dist "fire-planner"
if (-not (Test-Path (Join-Path $bundle "fire-planner.exe"))) { throw "Frozen executable is missing." }
# PyInstaller stores datas under _internal in one-folder mode.  Keep the
# release instructions, notices, version and demo visible beside the EXE.
Copy-Item (Join-Path $repo "packaging\windows\QUICKSTART_RU.md") $bundle -Force
Copy-Item (Join-Path $repo "packaging\windows\VERSION.txt") $bundle -Force
Copy-Item $notices $bundle -Force
Copy-Item (Join-Path $repo "packaging\windows\demo") (Join-Path $bundle "demo") -Recurse -Force
Compress-Archive -Path $bundle -DestinationPath $archive -CompressionLevel Optimal
$hash = (Get-FileHash $archive -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -Path "$archive.sha256" -Value "$hash  $(Split-Path $archive -Leaf)" -NoNewline
Write-Output $archive
