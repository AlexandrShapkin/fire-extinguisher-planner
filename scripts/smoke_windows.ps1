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
    $dxf = @"
0
SECTION
2
ENTITIES
0
LINE
8
DEMO
10
0
20
0
11
10
21
0
0
ENDSEC
0
EOF
"@
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($dxf))
    $body = @{ filename = "generated-demo.dxf"; content_b64 = $encoded; page = 1 } | ConvertTo-Json
    $preview = Invoke-RestMethod "$base/api/source" -Method Post `
        -Headers @{"x-gui-nonce" = $session.nonce} `
        -ContentType "application/json" -Body $body
    if ($preview.preview.status -ne "rendered" -or $null -eq $preview.preview.geometry) {
        throw "Bundled preview module did not render the generated fixture."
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
