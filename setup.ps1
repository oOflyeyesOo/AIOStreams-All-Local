<#
.SYNOPSIS
    AIOStreams Self-Hosted Stack Management Script & Web Bridge Server
.DESCRIPTION
    Provides automated directory creation, port conflict pre-flight checks,
    local HTTP server for 1-click web deployment, CLI setup wizard,
    and Docker stack lifecycle commands.
#>

[CmdletBinding()]
param (
    [switch]$Portal,
    [switch]$Serve,
    [switch]$Wizard,
    [switch]$Check,
    [switch]$Start,
    [switch]$Stop,
    [switch]$Status,
    [switch]$Update,
    [switch]$Backup,
    [switch]$Restore,
    [string]$Archive = "",
    [switch]$Prune,
    [int]$KeepLast = 5,
    [switch]$Watchdog,
    [switch]$Test,
    [switch]$Benchmark,
    [switch]$BuildAppliance,
    [switch]$CleanCache,
    [switch]$Doctor,
    [switch]$Repair,
    [switch]$Resources,
    [switch]$Stats,
    [string]$Profile = "",
    [int]$Port = 8088
)

$ErrorActionPreference = 'Stop'
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $ScriptDir

# Colors for terminal output
function Write-Header {
    param([string]$Text)
    Write-Host "`n====================================================================" -ForegroundColor Cyan
    Write-Host "  $Text" -ForegroundColor White
    Write-Host "====================================================================" -ForegroundColor Cyan
}

function Write-Success { param([string]$Msg) Write-Host "[+] $Msg" -ForegroundColor Green }
function Write-Info    { param([string]$Msg) Write-Host "[i] $Msg" -ForegroundColor Cyan }
function Write-Warn    { param([string]$Msg) Write-Host "[!] $Msg" -ForegroundColor Yellow }
function Write-Err     { param([string]$Msg) Write-Host "[-] $Msg" -ForegroundColor Red }

# Resolve a usable Python interpreter or fail with a clear message.
function Get-PythonCommand {
    $py = Get-Command python, python3 -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $py) {
        throw "Python 3 was not found in PATH. Install Python 3 (https://www.python.org/downloads/) and re-run this command."
    }
    return $py.Name
}

# Poll the portal health endpoint until it answers (the portal installs its
# docker CLI on boot, so it is not reachable the instant the container starts).
function Wait-ForPortal {
    param([string]$Url, [int]$TimeoutSeconds = 120)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri "$Url/healthz" -UseBasicParsing -TimeoutSec 3
            if ($resp.StatusCode -eq 200) { return $true }
        } catch {
            # Not up yet; keep polling.
        }
        Start-Sleep -Seconds 2
    }
    return $false
}

# Convert a SecureString (from Read-Host -AsSecureString) to plain text.
function ConvertFrom-SecureInput {
    param([System.Security.SecureString]$Secure)
    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($Secure)
    try {
        return [System.Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    } finally {
        [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

function Initialize-Environment {
    Write-Info "Initializing .env with the setup container..."
    $previousUid = $env:SETUP_UID
    $previousGid = $env:SETUP_GID
    try {
        $env:SETUP_UID = "0"
        $env:SETUP_GID = "0"
        docker compose -f compose.setup.yml --profile setup run --rm env-init
        if ($LASTEXITCODE -ne 0) {
            throw "The environment setup container failed."
        }
    } finally {
        $env:SETUP_UID = $previousUid
        $env:SETUP_GID = $previousGid
    }
}

# Ensure required directory structures exist
function Ensure-Directories {
    Write-Info "Ensuring data and configuration directory structures..."
    $dirs = @(
        "data/aiostreams",
        "data/prowlarr",
        "data/subsense",
        "data/redis",
        "data/postgres",
        "data/aiometadata",
        "data/postersplus",
        "init/postgres",
        "templates/setup-templates",
        "templates/formatters",
        "templates/filtering-and-expressions",
        "templates/regex-rankings",
        "templates/aiometadata-configs",
        "templates/builtin"
    )
    foreach ($d in $dirs) {
        $p = Join-Path $ScriptDir $d
        if (-not (Test-Path $p)) {
            New-Item -ItemType Directory -Path $p -Force | Out-Null
        }
    }
    # Only set the repo's hooks path when the user has not configured their own.
    if (Test-Path (Join-Path $ScriptDir ".git")) {
        $existingHooks = git config --get core.hooksPath 2>$null
        if (-not $existingHooks) { git config core.hooksPath .githooks 2>$null }
    }
    Write-Success "All directories ready."
}

# Pre-flight check: Docker daemon and port availability
function Test-SystemPrerequisites {
    Write-Header "Pre-Flight Diagnostics & Port Collision Check"
    
    # 1. Docker check
    try {
        $dockerVer = docker --version 2>$null
        if ($dockerVer) {
            Write-Success "Docker CLI detected: $dockerVer"
        } else {
            Write-Err "Docker CLI not found in PATH. Please install Docker Desktop or Docker Engine."
            return $false
        }
    } catch {
        Write-Err "Docker command failed. Is Docker installed?"
        return $false
    }

    # A failing native command does not throw, so test the exit code instead
    # of relying on try/catch (which always reported the daemon as running).
    $daemonOk = $false
    $previousEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        docker info *> $null
        $daemonOk = ($LASTEXITCODE -eq 0)
    } catch {
        $daemonOk = $false
    } finally {
        $ErrorActionPreference = $previousEap
    }
    if ($daemonOk) {
        Write-Success "Docker daemon is running."
    } else {
        Write-Warn "Docker daemon appears unreachable. Ensure Docker Desktop is started."
    }

    # 2. Port conflict test or live diagnostic doctor
    $runningContainers = @(docker ps -q 2>$null)
    if ($runningContainers.Count -gt 0 -and (Test-Path "tools/doctor.py")) {
        Write-Info "Active containers detected ($($runningContainers.Count) running). Running comprehensive stack diagnostic doctor..."
        $py = Get-Command python, python3 -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($py) {
            & $py.Name tools/doctor.py
            return $true
        }
    }

    Write-Info "Checking target port availability..."
    $portsToCheck = @(
        @{ Port = 3001; Service = "AIOStreams" }
        @{ Port = 3100; Service = "SubSense Subtitles" }
        @{ Port = 4005; Service = "AIOMetadata" }
        @{ Port = 7005; Service = "Anime Kitsu" }
        @{ Port = 8001; Service = "Jikan API" }
        @{ Port = 8080; Service = "StremThru Proxy" }
        @{ Port = 8088; Service = "Setup Portal" }
        @{ Port = 8181; Service = "Zilean (DMM Cache)" }
        @{ Port = 8191; Service = "FlareSolverr / Byparr" }
        @{ Port = 9039; Service = "Posters+" }
        @{ Port = 9696; Service = "Prowlarr" }
    )

    $conflicts = @()
    foreach ($item in $portsToCheck) {
        $occupied = $false
        try {
            # Bind on all interfaces: Docker publishes on 0.0.0.0, and a
            # loopback-only bind can succeed even when that port is taken.
            $tcp = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Any, $item.Port)
            $tcp.Start()
            $tcp.Stop()
        } catch {
            $occupied = $true
        }

        if ($occupied) {
            Write-Warn "Port $($item.Port) ($($item.Service)) is currently IN USE by another process."
            $conflicts += $item
        } else {
            Write-Host "  + Port $($item.Port) available ($($item.Service))" -ForegroundColor DarkGray
        }
    }

    if ($conflicts.Count -eq 0) {
        Write-Success "All $($portsToCheck.Count) stack ports are available with no collisions!"
        return $true
    } else {
        Write-Warn "$($conflicts.Count) port conflict(s) detected. If these are existing stack containers, 'docker compose up' will recreate them."
        return $true
    }
}

# Open Setup Portal in Browser
function Open-SetupPortal {
    param([int]$ListenPort = 8088)

    Ensure-Directories
    $portalUrl = "http://localhost:$ListenPort"

    $portalRunning = $false
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $connect = $tcp.BeginConnect("127.0.0.1", $ListenPort, $null, $null)
        $wait = $connect.AsyncWaitHandle.WaitOne(1000, $false)
        if ($wait) {
            $tcp.EndConnect($connect)
            $portalRunning = $true
        }
        $tcp.Close()
    } catch {
        $portalRunning = $false
    }

    if (-not $portalRunning) {
        Write-Info "AIO Setup Portal is not currently active. Starting the Docker stack..."
        Start-Stack
    }

    Write-Header "AIO Local Setup Portal"
    if ($ListenPort -ne 8088) {
        Write-Warn "docker-compose.yml publishes the portal on 8088; -Port only changes the address opened here."
    }
    Write-Info "Waiting for the portal to respond (the first start can take a minute)..."
    if (Wait-ForPortal -Url $portalUrl) {
        Write-Success "Setup Portal is ready."
    } else {
        Write-Warn "The portal did not answer within the timeout; opening the browser anyway. Check 'docker compose logs portal'."
    }
    Write-Success "Opening Setup Portal: $portalUrl"
    Write-Info "Find the generated ADDON_PASSWORD in the private .env file."
    Start-Process $portalUrl
}

# Run Automated 23-Service E2E Verification Suite
function Invoke-Tests {
    Write-Header "Running Automated End-to-End Test Suite"
    docker exec aio-portal python3 /app/tests/check_all_services_e2e.py
}

# Run bounded, read-only local system benchmarks
function Invoke-Benchmarks {
    Write-Header "Running Bounded Read-Only System Benchmarks"
    docker exec aio-portal python3 /app/tests/benchmark_system.py
}

# Interactive CLI Wizard
function Invoke-CLIWizard {
    Write-Header "Interactive Console Configuration Wizard"
    Ensure-Directories

    Write-Host "Press Enter to keep each saved value (or its template default)."
    $baseUrlInput = Read-Host "AIOStreams Public Domain / Base URL"
    # Secrets are read as SecureString so they are not echoed to the screen.
    $tmdbInput = ConvertFrom-SecureInput (Read-Host "TMDB v3 API Key" -AsSecureString)
    $tvdbInput = ConvertFrom-SecureInput (Read-Host "TheTVDB v4 API Key" -AsSecureString)
    $rdInput = ConvertFrom-SecureInput (Read-Host "Real-Debrid API Token" -AsSecureString)

    $previousUid = $env:SETUP_UID
    $previousGid = $env:SETUP_GID
    try {
        $env:SETUP_UID = "0"
        $env:SETUP_GID = "0"
        # Stdin keeps credentials out of process arguments and container metadata.
        @($baseUrlInput, $tmdbInput, $tvdbInput, $rdInput) -join "`n" |
            docker compose -f compose.setup.yml --profile setup run --rm -T env-init python3 tools/wizard_env.py
        if ($LASTEXITCODE -ne 0) { throw "The wizard environment update failed." }
    } finally {
        $env:SETUP_UID = $previousUid
        $env:SETUP_GID = $previousGid
    }

    # Write 01-init-dbs.sql as UTF-8 WITHOUT a BOM and with LF line endings.
    # Windows PowerShell 5.1's "-Encoding utf8" adds a BOM, which can make
    # Postgres choke on the first statement.
    $sqlContent = @"
SELECT 'CREATE DATABASE zilean' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'zilean')\gexec
SELECT 'CREATE DATABASE aiometadata' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'aiometadata')\gexec
"@
    $sqlContent = ($sqlContent -replace "`r`n", "`n") + "`n"
    $sqlPath = Join-Path $ScriptDir "init/postgres/01-init-dbs.sql"
    [System.IO.File]::WriteAllText($sqlPath, $sqlContent, (New-Object System.Text.UTF8Encoding($false)))
    Write-Success "init/postgres/01-init-dbs.sql verified."

    $startNow = Read-Host "`nStart Docker stack now? (y/n) [y]"
    if ($startNow -ne 'n') {
        Start-Stack
    }
}

# Start the stack
function Start-Stack {
    param([string]$ComposeProfile = "")
    Write-Header "Starting Docker Compose Stack"
    Ensure-Directories
    Initialize-Environment
    if ($ComposeProfile) {
        # An explicit --profile overrides COMPOSE_PROFILES from .env.
        Write-Info "Launching with profile: $ComposeProfile..."
        docker compose --profile $ComposeProfile up -d --remove-orphans
    } else {
        # No profile given: honour COMPOSE_PROFILES from .env (default: core)
        # instead of forcing '--profile all', which also starts the anime stack.
        Write-Info "Launching with the profiles saved in .env (COMPOSE_PROFILES)..."
        docker compose up -d --remove-orphans
    }
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose up failed (exit $LASTEXITCODE). See the output above."
    }
    Write-Success "Docker stack started."
    Show-StremioLinks
}

# Stop the stack
function Stop-Stack {
    Write-Header "Stopping Docker Compose Stack"
    # '--profile "*"' enables every profile so anime, tunnel and test containers
    # are stopped too, not only the ones listed in COMPOSE_PROFILES.
    docker compose --profile '*' down
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose down failed (exit $LASTEXITCODE). See the output above."
    }
    Write-Success "Docker stack stopped."
}

# Display Status & Health
function Show-StackStatus {
    Write-Header "Stack Service Status"
    docker compose ps
}

# Show Stremio links & endpoints
function Show-StremioLinks {
    Write-Header "Stremio Addon Installation & Service Links"
    $baseUrl = "http://localhost:3001"
    $envFile = Join-Path $ScriptDir ".env"
    if (Test-Path $envFile) {
        # First BASE_URL entry only; trim whitespace and surrounding quotes.
        $line = Get-Content $envFile | Where-Object { $_ -match '^BASE_URL=' } | Select-Object -First 1
        if ($line) {
            $val = ($line -replace '^BASE_URL=', '').Trim().Trim('"').Trim("'")
            if ($val) { $baseUrl = $val }
        }
    }

    Write-Host "Central AIOStreams Addon Base URL:" -ForegroundColor Green
    Write-Host "  $baseUrl" -ForegroundColor White
    Write-Host "  (Copy your per-user manifest URL from the Setup Portal Overview tab.)" -ForegroundColor DarkGray

    Write-Host "`nWeb Management Portals:" -ForegroundColor Cyan
    Write-Host "  • Appliance Hub (Landing Page): http://localhost:8088"
    Write-Host "  • AIOStreams Portal:     http://localhost:3001"
    Write-Host "  • AIOStreams Web Player: http://localhost:3001/jellyfin/web/"
    Write-Host "  • AIOMetadata:           http://localhost:4005"
    Write-Host "  • SubSense Subtitles:    http://localhost:3100"
    Write-Host "  • Anime Kitsu:           http://localhost:7005"
    Write-Host "  • Prowlarr Indexers:     http://localhost:9696"
    Write-Host "  • Zilean Hash Cache:     http://localhost:8181"
    Write-Host "  • StremThru Proxy UI:    http://localhost:8080"
    Write-Host "  • Hidden Cinemeta:       https://hidden-cinemeta.vercel.app/"

    Write-Host "`nCinemeta Removal (Optional external utility):" -ForegroundColor Yellow
    Write-Host "  1. Visit Hidden Cinemeta: https://hidden-cinemeta.vercel.app/"
    Write-Host "     (Hosted Fallback: https://hidden-cinemeta.vercel.app/ | Source: https://github.com/Skarian/hidden-cinemeta)"
    Write-Host "  2. Input your Stremio AuthKey to hide Cinemeta's cloud catalogs."
    Write-Host "  3. AIOMetadata (:4005) serves as your primary local rich metadata & catalog provider."
    Write-Host ""
}

# Build All-In-One Appliance Image (Single Container Package)
function Build-AllInOneImage {
    Write-Header "Building All-In-One Appliance Image (GHCR/Local Package)"
    Write-Info "Executing: docker build -t aiostreams-aio:latest -t ghcr.io/ooflyeyesoo/aiostreams-aio:latest -f ./docker/all-in-one/Dockerfile ."
    docker build -t aiostreams-aio:latest -t ghcr.io/ooflyeyesoo/aiostreams-aio:latest -f ./docker/all-in-one/Dockerfile .
    if ($LASTEXITCODE -eq 0) {
        Write-Success "All-In-One appliance image successfully built!"
        Write-Info "Local tags available for running or testing:"
        Write-Host "  • aiostreams-aio:latest" -ForegroundColor White
        Write-Host "  • ghcr.io/ooflyeyesoo/aiostreams-aio:latest" -ForegroundColor White
        Write-Host "`nTo push to GHCR (requires GitHub PAT with write:packages):" -ForegroundColor Cyan
        Write-Host "  docker push ghcr.io/ooflyeyesoo/aiostreams-aio:latest" -ForegroundColor DarkGray
    } else {
        Write-Err "Build failed. Check docker logs above."
    }
}

function Invoke-Backup {
    Write-Header "Creating AIO Local Stack Backup"
    $py = Get-PythonCommand
    & $py tools/backup.py --backup
    if ($LASTEXITCODE -ne 0) { throw "Backup failed (exit $LASTEXITCODE)." }
}

function Invoke-Restore {
    param([string]$ArchivePath = "")
    Write-Header "Restoring AIO Local Stack from Backup"
    $py = Get-PythonCommand
    if ($ArchivePath) {
        & $py tools/backup.py --restore $ArchivePath
    } else {
        & $py tools/backup.py --list
        $chosen = Read-Host "Enter path to backup archive (.tar.gz)"
        if ($chosen) {
            & $py tools/backup.py --restore $chosen
        }
    }
    if ($LASTEXITCODE -ne 0) { throw "Restore failed (exit $LASTEXITCODE)." }
}

function Invoke-Update {
    Write-Header "Updating AIO Local Services & Container Images"
    Initialize-Environment
    $stages = @(
        @{ Message = "Pulling container images"; Arguments = @("compose", "pull") },
        @{ Message = "Rebuilding custom images"; Arguments = @("compose", "build", "--pull") },
        @{ Message = "Starting updated services"; Arguments = @("compose", "up", "-d") },
        @{ Message = "Checking stack health"; Arguments = @("compose", "--profile", "test", "run", "--rm", "--no-deps", "stack-check") }
    )
    foreach ($stage in $stages) {
        Write-Info $stage.Message
        & docker @($stage.Arguments)
        if ($LASTEXITCODE -ne 0) {
            throw "Update stopped: $($stage.Message) failed (exit $LASTEXITCODE)."
        }
    }
    Write-Success "Stack update completed successfully!"
}

function Invoke-CleanCache {
    param([switch]$DryRun, [switch]$All)
    Write-Header "AIO Local Storage & Ephemeral Cache Cleanup"
    $cmdArgs = @("tools/clean_cache.py")
    if ($DryRun) { $cmdArgs += "--dry-run" }
    if ($All) { $cmdArgs += "--all" }
    $py = Get-Command python -ErrorAction SilentlyContinue
    if ($py) {
        & python @cmdArgs
    } else {
        # Keep the flags in the Docker fallback too (they were dropped before).
        docker run --rm -v "${PWD}:/workspace" -w /workspace python:3.11-slim python @cmdArgs
    }
}

function Invoke-Watchdog {
    Write-Header "Running Self-Healing Watchdog Probe"
    $py = Get-Command python -ErrorAction SilentlyContinue
    if ($py) {
        & python tools/watchdog.py --check-once
    } else {
        docker exec aio-portal python3 /app/tools/watchdog.py --check-once
    }
}

function Invoke-PruneBackups {
    param([int]$Keep = 5)
    Write-Header "Pruning Old Stack Backups (Retaining last $Keep)"
    $py = Get-Command python -ErrorAction SilentlyContinue
    if ($py) {
        & python tools/backup.py --prune $Keep
    } else {
        docker exec aio-portal python3 /app/tools/backup.py --prune $Keep
    }
}

function Show-StackResources {
    Write-Header "AIO Local Live Container Resource Monitor"
    $py = Get-Command python -ErrorAction SilentlyContinue
    if ($py) {
        & python tools/resources.py
    } else {
        docker stats --no-stream
    }
}

# Main Menu
function Show-Menu {
    Clear-Host
    Write-Header "AIO Local Self-Hosted Control Center"
    Write-Host " 1) Open Setup Portal in Browser (http://localhost:8088)" -ForegroundColor Green
    Write-Host " 2) Interactive CLI Setup Wizard (Configure in terminal)"
    Write-Host " 3) Run Pre-Flight Diagnostics & Port Collision Check"
    Write-Host " 4) Start Stack (docker compose up -d)"
    Write-Host " 5) View Stack Status & Health (docker compose ps)"
    Write-Host " 6) Stop Stack (docker compose down)"
    Write-Host " 7) Update Stack & Pull Latest Images (docker compose pull)"
    Write-Host " 8) Create Full Stack Backup (Auto-Prune to 5)"
    Write-Host " 9) Restore Stack from Backup Archive"
    Write-Host " 10) Prune Old Backups (Keep Last 5)"
    Write-Host " 11) Run Self-Healing Watchdog Health Probe"
    Write-Host " 12) Run Automated 23-Service E2E Verification Suite" -ForegroundColor Yellow
    Write-Host " 13) Run Pathway & Speed Benchmark Suite" -ForegroundColor Yellow
    Write-Host " 14) View Stremio Manifest & Service URLs"
    Write-Host " 15) Build All-In-One Appliance Docker Package (ghcr.io/ooflyeyesoo/aiostreams-aio)"
    Write-Host " 16) Clean Ephemeral Caches & Scraper Dumps (Recover GBs of disk)" -ForegroundColor Cyan
    Write-Host " 17) Live Container Resource Monitor (Real-time RAM & CPU stats)" -ForegroundColor Cyan
    Write-Host " 0) Exit"
    Write-Host ""
    $choice = Read-Host "Select an option [1-17, 0]"

    switch ($choice) {
        "1" { Open-SetupPortal -ListenPort $Port; pause }
        "2" { Invoke-CLIWizard }
        "3" { Test-SystemPrerequisites | Out-Null; pause }
        "4" { Start-Stack; pause }
        "5" { Show-StackStatus; pause }
        "6" { Stop-Stack; pause }
        "7" { Invoke-Update; pause }
        "8" { Invoke-Backup; pause }
        "9" { Invoke-Restore; pause }
        "10" { Invoke-PruneBackups -Keep $KeepLast; pause }
        "11" { Invoke-Watchdog; pause }
        "12" { Invoke-Tests; pause }
        "13" { Invoke-Benchmarks; pause }
        "14" { Show-StremioLinks; pause }
        "15" { Build-AllInOneImage; pause }
        "16" { Invoke-CleanCache; pause }
        "17" { Show-StackResources; pause }
        "0" { exit }
        default { Write-Warn "Invalid choice." }
    }
}

# CLI Argument routing
if ($Portal -or $Serve) {
    Open-SetupPortal -ListenPort $Port
} elseif ($Wizard) {
    Invoke-CLIWizard
} elseif ($Check) {
    Test-SystemPrerequisites | Out-Null
} elseif ($Start) {
    Start-Stack -ComposeProfile $Profile
} elseif ($Stop) {
    Stop-Stack
} elseif ($Status) {
    Show-StackStatus
} elseif ($Update) {
    Invoke-Update
} elseif ($Backup) {
    Invoke-Backup
} elseif ($Restore) {
    Invoke-Restore -ArchivePath $Archive
} elseif ($Prune) {
    Invoke-PruneBackups -Keep $KeepLast
} elseif ($Watchdog) {
    Invoke-Watchdog
} elseif ($Test) {
    Invoke-Tests
} elseif ($BuildAppliance) {
    Build-AllInOneImage
} elseif ($Benchmark) {
    Invoke-Benchmarks
} elseif ($CleanCache) {
    Invoke-CleanCache
} elseif ($Doctor -or $Repair) {
    $doctorArgs = @("tools/doctor.py")
    if ($Repair) { $doctorArgs += "--repair" }
    $py = Get-PythonCommand
    & $py @doctorArgs
} elseif ($Resources -or $Stats) {
    Show-StackResources
} else {
    Show-Menu
}
