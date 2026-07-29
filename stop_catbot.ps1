# Stop Catbot — the authoritative "quit everything" for the whole stack.
#
# Catbot runs as several independent processes (server, voice ears, the
# Electron pet, plus optional pywebview porthole / classic 2D pets). On
# Windows the venv's python.exe/pythonw.exe is a *redirector* that spawns
# the real interpreter as a CHILD — so killing a recorded PID can orphan the
# worker that actually holds the port and the window. This script finds every
# Catbot process by three independent means and TREE-kills each (/T), so no
# orphan can survive:
#
#   1. command line matches a Catbot script under THIS folder's venv
#   2. an Electron process whose command line references pet-electron
#   3. whoever currently owns Catbot's ports (8800/8801/8807/8808)
#
# Safe to run anytime; it only ever touches this Catbot install. Used by the
# tray "Quit Catbot", by stop_catbot.bat, and by start_catbot.bat (to clear
# any stale instance before launching a fresh one — so duplicates never pile
# up, which is what caused the "didn't close correctly" bug).
#
# -SkipElectron: don't touch the Electron pet. The pet calls this itself while
# it's still alive (to kill the server + ears cleanly) and then quits its own
# process — so it must not be a target, and a spawned-then-orphaned killer
# isn't relied upon.

param([switch]$SkipElectron)

$ErrorActionPreference = 'SilentlyContinue'
$root = Split-Path -Parent $MyInvocation.MyCommand.Definition
$venv = Join-Path $root 'venv'

$targets = New-Object System.Collections.Generic.HashSet[int]

# 1 + 2 — match by command line (scoped to THIS install)
foreach ($p in Get-CimInstance Win32_Process) {
    $cmd = $p.CommandLine
    if (-not $cmd) { continue }
    $isPy = ($p.Name -match 'python') -and
            ($p.ExecutablePath -like "$venv\*") -and
            ($cmd -match 'server\.py|catbot_ears\.py|catbot_pet3d\.py|catbot_pet\.py')
    $isElectron = (-not $SkipElectron) -and ($p.Name -eq 'electron.exe') -and ($cmd -match 'pet-electron')
    if ($isPy -or $isElectron) { [void]$targets.Add([int]$p.ProcessId) }
}

# 3 — whoever holds Catbot's ports (catches orphaned worker children whose
# parent redirector was already killed)
foreach ($port in 8800, 8801, 8807, 8808) {
    foreach ($c in Get-NetTCPConnection -LocalPort $port -State Listen) {
        if ($c.OwningProcess) { [void]$targets.Add([int]$c.OwningProcess) }
    }
}

if ($targets.Count -eq 0) {
    Write-Host 'Catbot is not running — nothing to stop.'
    return
}

foreach ($procId in $targets) {
    $name = (Get-CimInstance Win32_Process -Filter "ProcessId=$procId").Name
    & taskkill /PID $procId /T /F *> $null
    Write-Host "stopped PID $procId ($name)"
}
Write-Host "Catbot stopped ($($targets.Count) process tree(s))."
