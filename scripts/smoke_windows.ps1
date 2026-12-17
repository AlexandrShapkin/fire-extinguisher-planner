[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Archive,
    [Parameter(Mandatory = $true)][string]$Sha256File,
    [string]$Root = "$env:TEMP\fire-planner-smoke-$([guid]::NewGuid())"
)

$ErrorActionPreference = "Stop"
if ($env:OS -ne "Windows_NT") { throw "This smoke gate must run on Windows." }
if (-not (Test-Path $Archive)) { throw "Archive not found: $Archive" }
if (-not (Test-Path $Sha256File)) { throw "SHA-256 sidecar not found: $Sha256File" }
$hash = Get-FileHash $Archive -Algorithm SHA256
$expected = (Get-Content $Sha256File -Raw).Trim().Split(" ")[0].ToUpperInvariant()
if ($expected -ne $hash.Hash.ToUpperInvariant()) { throw "SHA-256 sidecar does not match archive." }

$extract = Join-Path $Root "extracted"
$data = Join-Path $Root "user-data"
$port = 18765 + (Get-Random -Minimum 0 -Maximum 1000)
New-Item $extract, $data -ItemType Directory -Force | Out-Null
Expand-Archive -Path $Archive -DestinationPath $extract -Force
$exe = Join-Path $extract "fire-planner\fire-planner.exe"
if (-not (Test-Path $exe)) { throw "Expected one-folder executable is missing." }
$bundleVersionFile = Join-Path $extract "fire-planner\VERSION.txt"
if (-not (Test-Path $bundleVersionFile)) { throw "Packaged VERSION.txt is missing." }
$bundleVersion = (Get-Content $bundleVersionFile -Raw).Trim()
if (-not $bundleVersion) { throw "Packaged VERSION.txt is empty." }
$expectedArchive = "fire-planner-windows-x64-v$bundleVersion.zip"
if ((Split-Path $Archive -Leaf) -ne $expectedArchive) {
    throw "Archive name does not match packaged version $bundleVersion (expected $expectedArchive)."
}

$oldPath = $env:PATH
$process = $null
try {
    # Deliberately omit Python and the repository from PATH.
    $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
    $env:FIRE_PLANNER_DATA_ROOT = $data
    $env:FIRE_PLANNER_NO_BROWSER = "1"
    $process = Start-Process -FilePath $exe -ArgumentList @("--port", "$port") `
        -WorkingDirectory (Split-Path $exe) -PassThru
    $base = "http://127.0.0.1:$port"
    $ready = $false
    for ($attempt = 0; $attempt -lt 20; $attempt++) {
        Start-Sleep -Seconds 1
        if ($process.HasExited) { break }
        try {
            $null = Invoke-WebRequest "$base/" -UseBasicParsing -TimeoutSec 2
            $ready = $true
            break
        } catch { }
    }
    if (-not $ready) { throw "Frozen GUI did not become ready within 20 seconds." }

    $page = (Invoke-WebRequest "$base/" -UseBasicParsing).Content
    if ($page -notmatch '/assets/app\.js' -or $page -notmatch '/assets/styles\.css') {
        throw "Bundled frontend HTML does not reference its assets."
    }
    foreach ($asset in @("app.js", "styles.css")) {
        $assetResponse = Invoke-WebRequest "$base/assets/$asset" -UseBasicParsing
        if ([string]::IsNullOrWhiteSpace($assetResponse.Content)) { throw "Bundled asset is empty: $asset" }
    }

    $session = Invoke-RestMethod "$base/api/session"
    if ($session.version -ne "gui-v$bundleVersion") {
        throw "Frozen session version does not match packaged VERSION.txt ($bundleVersion)."
    }
    $demo = Join-Path $extract "fire-planner\demo\demo-building.dxf"
    if (-not (Test-Path $demo)) { throw "Packaged demo DXF is missing." }
    $demoBytes = [IO.File]::ReadAllBytes($demo)
    $demoDigest = (Get-FileHash $demo -Algorithm SHA256).Hash.ToLowerInvariant()
    $repoDemo = (Resolve-Path (Join-Path $PSScriptRoot "..\packaging\windows\demo\demo-building.dxf")).Path
    $repoDemoDigest = (Get-FileHash $repoDemo -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($demoDigest -ne $repoDemoDigest) {
        throw "Packaged demo DXF differs from the checked-out demo."
    }
    $encoded = [Convert]::ToBase64String($demoBytes)
    $body = @{ filename = "demo-building.dxf"; content_b64 = $encoded; page = 1 } | ConvertTo-Json
    $preview = Invoke-RestMethod "$base/api/source" -Method Post `
        -Headers @{"x-gui-nonce" = $session.nonce} `
        -ContentType "application/json" -Body $body
    if ($preview.source_sha256 -ne $demoDigest) {
        throw "Source digest in preview response does not match the packaged demo."
    }
    $p = $preview.preview.geometry
    if ($preview.preview.status -ne "rendered" -or $p.format -ne "dxf" -or
        $p.source_frame -ne "dxf-modelspace-native" -or
        $p.width -ne 6 -or $p.height -ne 4 -or $p.truncated -ne $false -or
        $p.primitives.Count -ne 4 -or
        ($p.primitives | Where-Object { $_.kind -ne "line" }).Count -ne 0) {
        throw "Bundled preview module returned an unexpected demo preview."
    }
    if ($process.HasExited -and $process.ExitCode -ne 0) {
        throw "Frozen executable exited with code $($process.ExitCode)."
    }
} finally {
    if ($process -and -not $process.HasExited) { Stop-Process -Id $process.Id -Force }
    $env:PATH = $oldPath
    $env:FIRE_PLANNER_DATA_ROOT = $null
    Remove-Item $Root -Recurse -Force -ErrorAction SilentlyContinue
}
