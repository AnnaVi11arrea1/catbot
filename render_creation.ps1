# Render a Catbot creation with the WHOLE machine.
#
# Image renders need every byte of the 4070's 12 GB. Instead of just evicting
# Ollama (the old studio flow), this closes Catbot completely — server, ears,
# Electron pet — renders with flux-image-gen, drops the picture into
# creations\, then relaunches the whole stack. On startup the server finds
# creations\_pending.json, turns it into a notification, and Catbot asks Anna
# whether she wants the picture pulled up.
#
# Launched DETACHED by /api/studio (via `cmd /c start`, so it is orphaned
# before stop_catbot.ps1 tree-kills the server that spawned it). Never run
# it from inside a process you intend it to kill.

param(
    [Parameter(Mandatory = $true)][string]$Prompt,
    [switch]$MyStyle
)

$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $MyInvocation.MyCommand.Definition
$creations = Join-Path $root 'creations'
$pending = Join-Path $creations '_pending.json'
$log = Join-Path $creations 'render.log'
$flux = Join-Path (Split-Path -Parent $root) 'flux-image-gen'
$fluxPy = Join-Path $flux 'venv\Scripts\python.exe'

New-Item -ItemType Directory -Force $creations | Out-Null

function Log([string]$msg) {
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $msg" |
        Add-Content -Path $log -Encoding UTF8
}

function Write-Pending([hashtable]$data) {
    ($data | ConvertTo-Json) | Set-Content -Path $pending -Encoding UTF8
}

Log "=== render_creation: '$Prompt' (MyStyle=$MyStyle) ==="
Write-Pending @{ status = 'rendering'; prompt = $Prompt; started = (Get-Date -Format 'o') }

# Give Catbot a few seconds to finish saying "closing up shop" out loud
Start-Sleep -Seconds 7

Log 'Stopping the Catbot stack...'
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'stop_catbot.ps1') *>> $log

# evict any loaded Ollama models too — the render wants EVERY byte of VRAM
try {
    & ollama ps 2>$null | Select-Object -Skip 1 | ForEach-Object {
        $name = ($_ -split '\s+')[0]
        if ($name) { & ollama stop $name 2>$null; Log "unloaded ollama model $name" }
    }
} catch { Log "ollama eviction skipped: $_" }
Start-Sleep -Seconds 3   # let ports free + GPU memory drain

try {
    $renderPrompt = $Prompt
    $args = @((Join-Path $flux 'generate.py'), '--prompt')
    if ($MyStyle) {
        if ($renderPrompt -notmatch 'EVERFLUO') { $renderPrompt = "EVERFLUO style painting of $renderPrompt" }
        $args += @($renderPrompt, '--model', 'dev', '--lora', (Join-Path $flux 'training\output'))
    } else {
        $args += @($renderPrompt)
    }

    Log "Rendering: $fluxPy $($args -join ' ')"
    $env:HF_HUB_DISABLE_SYMLINKS = '1'
    $out = & $fluxPy @args 2>&1
    $out | Out-String | Add-Content -Path $log -Encoding UTF8

    $line = $out | Where-Object { $_ -match '->\s*(.+\.png)' } | Select-Object -Last 1
    if (-not $line) { throw "generate.py produced no output image (see render.log)" }
    $src = ($line -replace '.*->\s*', '').Trim()
    if (-not (Test-Path $src)) { $src = Join-Path $flux $src }
    if (-not (Test-Path $src)) { throw "rendered file not found: $src" }

    # friendly filename: prompt slug + timestamp
    $slug = ($Prompt.ToLower() -replace '[^\w\s-]', '' -replace '\s+', '-')
    if ($slug.Length -gt 48) { $slug = $slug.Substring(0, 48).TrimEnd('-') }
    $dest = Join-Path $creations "$slug-$(Get-Date -Format 'yyyyMMdd-HHmmss').png"
    Copy-Item $src $dest -Force
    Log "Creation saved: $dest"

    Write-Pending @{ status = 'done'; prompt = $Prompt; file = "$dest"
                     finished = (Get-Date -Format 'o') }
}
catch {
    Log "RENDER FAILED: $_"
    Write-Pending @{ status = 'failed'; prompt = $Prompt; error = "$_"
                     finished = (Get-Date -Format 'o') }
}

Log 'Restarting Catbot...'
# start_catbot.bat clears any stragglers first, then brings up server+ears+pet
Start-Process -FilePath (Join-Path $root 'start_catbot.bat') -WorkingDirectory $root
Log 'Done.'
