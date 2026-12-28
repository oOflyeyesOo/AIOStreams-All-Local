#!/usr/bin/env bash
# ==============================================================================
# AIOStreams Self-Hosted Stack Management Script (Linux / Proxmox LXC)
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-.}")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

GREEN='\033[0;32m'
CYAN='\033[0;36m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

write_header() {
    echo -e "${CYAN}\n====================================================================${NC}"
    echo -e "  $1"
    echo -e "${CYAN}====================================================================${NC}"
}

ensure_directories() {
    echo -e "${CYAN}[i] Ensuring directory structures exist...${NC}"
    mkdir -p data/aiostreams \
             data/prowlarr \
             data/bttrsubs \
             data/redis \
             data/postgres \
             data/aiometadata \
             data/pictorium \
             init/postgres \
             templates/setup-templates \
             templates/formatters \
             templates/filtering-and-expressions \
             templates/regex-rankings \
             templates/aiometadata-configs \
             templates/builtin
    chmod +x init/postgres/init-databases.sh 2>/dev/null || true
    # Only set the repo's hooks path when the user has not configured their own.
    if [ -d .git ] && [ -z "$(git config --get core.hooksPath 2>/dev/null || true)" ]; then
        git config core.hooksPath .githooks 2>/dev/null || true
    fi
    echo -e "${GREEN}[✓] Directories ready.${NC}"
}

check_prerequisites() {
    write_header "Pre-Flight Diagnostics & Port Collision Check"

    if command -v docker &>/dev/null; then
        echo -e "${GREEN}[✓] Docker CLI detected: $(docker --version)${NC}"
    else
        echo -e "${RED}[✗] Docker CLI not found. Please install Docker.${NC}"
        return 1
    fi

    if docker info &>/dev/null; then
        echo -e "${GREEN}[✓] Docker daemon is running.${NC}"
    else
        echo -e "${YELLOW}[!] Docker daemon unreachable. Is the service active?${NC}"
    fi

    local running_containers
    running_containers=$(docker ps -q 2>/dev/null | wc -l || echo 0)
    running_containers=${running_containers// /}
    if [ "$running_containers" -gt 0 ] && [ -f "tools/doctor.py" ]; then
        echo -e "${CYAN}[i] Active containers detected ($running_containers running). Running comprehensive stack diagnostic doctor...${NC}"
        if command -v python3 &>/dev/null; then
            python3 tools/doctor.py
            return 0
        elif command -v python &>/dev/null; then
            python tools/doctor.py
            return 0
        fi
    fi

    echo -e "${CYAN}[i] Testing port availability...${NC}"
    if ! command -v ss &>/dev/null; then
        echo -e "${YELLOW}[!] 'ss' not found (install iproute2); skipping port check.${NC}"
        return 0
    fi

    # Host-published ports: AIOStreams, BttrSubs, AIOMetadata, Yomi Anime Meta,
    # Jikan, Portal, Zilean, Bypassarr (FlareSolverr API), Pictorium, Prowlarr
    local ports=(3001 4005 7000 7006 8001 8088 8181 8191 8090 9696)
    local conflicts=0

    local ss_out
    ss_out="$(ss -tuln 2>/dev/null || true)"
    for port in "${ports[@]}"; do
        if grep -q ":$port " <<<"$ss_out"; then
            echo -e "${YELLOW}[!] Port $port is already in use by another process.${NC}"
            # NOTE: ((conflicts++)) returns status 1 when conflicts is 0, which
            # aborts the whole script under 'set -e'. Use arithmetic expansion.
            conflicts=$((conflicts + 1))
        else
            echo -e "  ✓ Port $port is available"
        fi
    done

    if [ "$conflicts" -eq 0 ]; then
        echo -e "${GREEN}[✓] All ports available without conflict.${NC}"
    else
        echo -e "${YELLOW}[!] $conflicts port conflict(s) detected.${NC}"
    fi
}

start_stack() {
    local legacy_arg="$*"
    write_header "Starting Docker Compose Stack"
    ensure_directories
    initialize_environment

    if [ -n "$legacy_arg" ]; then
        echo -e "${YELLOW}[!] Ignoring legacy profile argument '${legacy_arg}'; .env controls optional services (AIO_ANIME_REPLICAS / AIO_TUNNEL_REPLICAS).${NC}"
    fi
    echo -e "${CYAN}[i] Launching Docker Compose stack from .env...${NC}"
    docker compose up -d --remove-orphans
    echo -e "${GREEN}[✓] Docker stack started.${NC}"
    show_links
}

initialize_environment() {
    echo -e "${CYAN}[i] Initializing .env with the setup container...${NC}"
    SETUP_UID="$(id -u)" SETUP_GID="$(id -g)" \
        docker compose -f compose.setup.yml --profile setup run --rm env-init
    if [ -f .env ]; then
        chmod 600 .env 2>/dev/null || true
    fi
}

stop_stack() {
    write_header "Stopping Docker Compose Stack"
    docker compose --profile test down
    echo -e "${GREEN}[✓] Stack stopped.${NC}"
}

show_status() {
    write_header "Stack Status"
    docker compose ps
}

show_links() {
    write_header "Stremio Manifest & Service URLs"
    local base_url="http://localhost:3001" val=""
    if [ -f .env ]; then
        # First match only; strip CR (Windows-edited files) and surrounding quotes.
        val=$(grep -E '^BASE_URL=' .env | head -n 1 | cut -d '=' -f2- | tr -d '\r' | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'\$//" || true)
        [ -n "$val" ] && base_url="$val"
    fi

    echo -e "${GREEN}Central AIOStreams Addon Base URL:${NC}"
    echo -e "  ${base_url}"
    echo -e "  (Copy your per-user manifest URL from the Setup Portal Overview tab.)\n"

    echo -e "${CYAN}Web Management Portals:${NC}"
    echo -e "  • Appliance Hub (Landing Page): http://localhost:8088"
    echo -e "  • AIOStreams Portal:     http://localhost:3001"
    echo -e "  • AIOStreams Web Player: http://localhost:3001/jellyfin/web/"
    echo -e "  • AIOMetadata:           http://localhost:4005"
    echo -e "  • BttrSubs Subtitles:     http://localhost:7000"
    echo -e "  • Yomi Anime Meta:       http://localhost:7006"
    echo -e "  • Prowlarr Indexers:     http://localhost:9696"
    echo -e "  • Zilean Hash Cache:     http://localhost:8181\n"

    echo -e "  AIOMetadata (:4005) serves as your primary local rich metadata & catalog provider.\n"
}

cli_wizard() {
    write_header "Interactive CLI Configuration Wizard"
    ensure_directories

    echo "Press Enter to keep each saved value (or its template default)."
    local inp_base inp_tmdb inp_tvdb inp_rd
    read -r -p "AIOStreams Public Domain / Base URL: " inp_base
    read -r -s -p "TMDB v3 API Key: " inp_tmdb; echo
    read -r -s -p "TheTVDB v4 API Key: " inp_tvdb; echo
    read -r -s -p "Real-Debrid API Token: " inp_rd; echo

    printf '%s\n' "$inp_base" "$inp_tmdb" "$inp_tvdb" "$inp_rd" |
        SETUP_UID="$(id -u)" SETUP_GID="$(id -g)" \
        docker compose -f compose.setup.yml --profile setup run --rm -T env-init python3 tools/wizard_env.py

    mkdir -p init/postgres
    cat <<'EOF' > init/postgres/01-init-dbs.sql
SELECT 'CREATE DATABASE zilean' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'zilean')\gexec
SELECT 'CREATE DATABASE aiometadata' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'aiometadata')\gexec
EOF
    echo -e "${GREEN}[✓] init/postgres/01-init-dbs.sql written.${NC}"

    local start_now=""
    read -r -p "Start Docker stack now? (y/n) [y]: " start_now
    if [ "${start_now:-}" != "n" ]; then
        start_stack
    fi
}

build_appliance() {
    echo -e "${CYAN}====================================================================${NC}"
    echo -e "  Building All-In-One Appliance Image (GHCR / Local)"
    echo -e "${CYAN}====================================================================${NC}"
    # Test the command directly: under 'set -e' a failing 'docker build'
    # followed by 'if [ $? -eq 0 ]' exits before the else branch can run.
    if docker build -t aiostreams-aio:latest -t ghcr.io/ooflyeyesoo/aiostreams-aio:latest -f ./docker/all-in-one/Dockerfile .; then
        echo -e "${GREEN}[✓] Appliance image successfully built!${NC}"
        echo -e "Local tags:"
        echo -e "  • aiostreams-aio:latest"
        echo -e "  • ghcr.io/ooflyeyesoo/aiostreams-aio:latest"
    else
        echo -e "${RED}[✗] Build failed.${NC}"
        return 1
    fi
}

run_tests() {
    write_header "Running Automated 23-Service E2E Verification Suite"
    docker exec aio-portal python3 /app/tests/check_all_services_e2e.py
}

run_benchmarks() {
    write_header "Running Bounded Read-Only System Benchmarks"
    docker exec aio-portal python3 /app/tests/benchmark_system.py
}

backup_stack() {
    write_header "Creating AIO Local Stack Backup"
    python3 tools/backup.py --backup
}

restore_stack() {
    write_header "Restoring AIO Local Stack from Backup"
    if [ -n "${1:-}" ]; then
        python3 tools/backup.py --restore "$1"
    else
        python3 tools/backup.py --list
        local arch_path=""
        read -r -p "Enter path to backup archive: " arch_path
        if [ -n "${arch_path:-}" ]; then
            python3 tools/backup.py --restore "$arch_path"
        fi
    fi
}

update_stack() {
    write_header "Updating AIO Local Services & Container Images"
    if [ "${AIO_SKIP_GIT_PULL:-0}" != "1" ] && [ -d .git ] && command -v git &>/dev/null; then
        if git diff --quiet && git diff --cached --quiet; then
            echo -e "${CYAN}[i] Pulling latest repository changes (fast-forward only)...${NC}"
            if ! git pull --ff-only; then
                echo -e "${YELLOW}[!] git pull --ff-only did not succeed; continuing with image updates.${NC}"
            fi
        else
            echo -e "${YELLOW}[!] Local git changes detected; skipping git pull (run 'git status' to review).${NC}"
        fi
    fi
    initialize_environment
    echo -e "${CYAN}[i] Pulling newest upstream container images...${NC}"
    docker compose pull --ignore-buildable
    echo -e "${CYAN}[i] Rebuilding local custom images...${NC}"
    docker compose build --pull
    echo -e "${CYAN}[i] Re-launching stack with updated images...${NC}"
    docker compose up -d --remove-orphans
    echo -e "${CYAN}[i] Verifying stack health post-update...${NC}"
    docker compose --profile test run --rm --no-deps stack-check
    echo -e "${GREEN}[✓] Stack update completed successfully!${NC}"
}

clean_cache() {
    write_header "AIO Local Storage & Ephemeral Cache Cleanup"
    if command -v python3 &>/dev/null; then
        python3 tools/clean_cache.py "$@"
    else
        docker run --rm -v "${PWD}:/workspace" -w /workspace python:3.15-alpine python tools/clean_cache.py "$@"
    fi
}

show_resources() {
    write_header "AIO Local Live Container Resource Monitor"
    if command -v python3 &>/dev/null; then
        python3 tools/resources.py "$@"
    else
        docker stats --no-stream
    fi
}

run_watchdog() {
    write_header "Running Self-Healing Watchdog Probe"
    if command -v python3 &>/dev/null; then
        python3 tools/watchdog.py --check-once
    else
        docker exec aio-portal python3 /app/tools/watchdog.py --check-once
    fi
}

run_watchdog_daemon() {
    write_header "Starting Self-Healing Watchdog Background Daemon"
    if command -v python3 &>/dev/null; then
        # Run detached on the host too, matching the container fallback below
        # (previously this blocked the terminal in the foreground).
        mkdir -p data
        nohup python3 tools/watchdog.py --daemon >> data/watchdog-daemon.log 2>&1 &
        echo -e "${GREEN}[✓] Watchdog daemon started (PID $!). Log: data/watchdog-daemon.log${NC}"
    else
        docker exec -d aio-portal python3 /app/tools/watchdog.py --daemon
        echo -e "${GREEN}[✓] Watchdog daemon started inside aio-portal.${NC}"
    fi
}

prune_backups_cli() {
    write_header "Pruning Old Stack Backups (Retaining last 7)"
    if command -v python3 &>/dev/null; then
        python3 tools/backup.py --prune "${1:-7}"
    else
        docker exec aio-portal python3 /app/tools/backup.py --prune "${1:-7}"
    fi
}

case "${1:-}" in
    wizard)      cli_wizard ;;
    check)       check_prerequisites ;;
    start)       shift; start_stack "$@" ;;
    stop)        stop_stack ;;
    status)      show_status ;;
    test)        run_tests ;;
    benchmark)   run_benchmarks ;;
    backup)      backup_stack ;;
    restore)     restore_stack "${2:-}" ;;
    prune)       prune_backups_cli "${2:-}" ;;
    watchdog)    run_watchdog ;;
    daemon)      run_watchdog_daemon ;;
    update)      update_stack ;;
    # Forward all remaining arguments (and none when there are none) instead of
    # a possibly-empty "$2", which handed Python an empty-string argument.
    clean-cache) shift; clean_cache "$@" ;;
    resources)   shift; show_resources "$@" ;;
    stats)       shift; show_resources "$@" ;;
    links)       show_links ;;
    build)       build_appliance ;;
    *)
        while true; do
            echo -e "${CYAN}====================================================================${NC}"
            echo -e "  AIO Local Stack Control (Linux / LXC)"
            echo -e "${CYAN}====================================================================${NC}"
            echo -e " 1) Interactive Setup Wizard"
            echo -e " 2) Run Pre-Flight Diagnostics & Port Collision Check"
            echo -e " 3) Start Stack (docker compose up -d)"
            echo -e " 4) View Stack Status (docker compose ps)"
            echo -e " 5) Stop Stack (docker compose down)"
            echo -e " 6) Update Stack & Pull Latest Images (docker compose pull)"
            echo -e " 7) Create Full Stack Backup (Auto-Prune to 5)"
            echo -e " 8) Restore Stack from Backup Archive"
            echo -e " 9) Prune Old Backups (Keep Last 5)"
            echo -e " 10) Run Self-Healing Watchdog Health Probe"
            echo -e " 11) Run Automated 23-Service E2E Verification Suite"
            echo -e " 12) Run Pathway & Speed Benchmark Suite"
            echo -e " 13) View Stremio Manifest & Service URLs"
            echo -e " 14) Build All-In-One Appliance Docker Package (ghcr.io/ooflyeyesoo/aiostreams-aio)"
            echo -e " 15) Clean Ephemeral Caches & Scraper Dumps (Recover GBs of disk)"
            echo -e " 16) Live Container Resource Monitor (Real-time RAM & CPU stats)"
            echo -e " 0) Exit"
            local opt=""
            read -r -p "Select option [1-16, 0]: " opt
            case "${opt:-}" in
                1) cli_wizard ;;
                2) check_prerequisites ;;
                3) start_stack ;;
                4) show_status ;;
                5) stop_stack ;;
                6) update_stack ;;
                7) backup_stack ;;
                8) restore_stack ;;
                9) prune_backups_cli ;;
                10) run_watchdog ;;
                11) run_tests ;;
                12) run_benchmarks ;;
                13) show_links ;;
                14) build_appliance ;;
                15) clean_cache ;;
                16) show_resources ;;
                0) exit 0 ;;
                *) echo "Invalid option." ;;
            esac
        done
        ;;
esac
