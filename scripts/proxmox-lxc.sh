#!/usr/bin/env bash
# Single-file Proxmox VE 8/9 host prep & hardened unprivileged LXC provisioner
# with shared GPU passthrough (NVIDIA/Intel/AMD), Docker CE + ZFS guard,
# pre-installed DockTun, and AIOStreams readiness.
set -euo pipefail

# Hosts often claim a locale (LANG=en_US.UTF-8) that was never generated;
# perl/apt then spam "Setting locale failed" on every call. Capture the
# wanted locale first, then run this script (and its children, including
# the payload) under a quiet working locale: C.UTF-8 is built into Debian
# glibc, so prefer it and fall back to C.
HOST_WANT_LOCALE="${LC_ALL:-${LANG:-}}"
if locale -a 2>/dev/null | grep -qxF "C.utf8"; then
  export LC_ALL=C.UTF-8
else
  export LC_ALL=C
fi

DRY_RUN="${DRY_RUN:-0}"
NON_INTERACTIVE="${NON_INTERACTIVE:-0}"
SKIP_HOST_PREP="${SKIP_HOST_PREP:-0}"
HOST_PREP_ONLY="${HOST_PREP_ONLY:-0}"
PROVISION_ONLY="${PROVISION_ONLY:-0}"
DOCTOR_MODE="${DOCTOR_MODE:-0}"
LIST_MODE="${LIST_MODE:-0}"
DESTROY_MODE="${DESTROY_MODE:-0}"
RESIZE_MODE="${RESIZE_MODE:-0}"
VERIFY_MODE="${VERIFY_MODE:-0}"
CLEANUP_ON_FAILURE="${CLEANUP_ON_FAILURE:-0}"
CHOWN_MEDIA_DIR="${CHOWN_MEDIA_DIR:-0}"

# Script release version (see --version; releases are cut as tags
# proxmox-lxc-vX.Y.Z with a published proxmox-lxc.sh.sha256 checksum).
SCRIPT_VERSION="1.5.1"
# Optional config file (--config); CLI flags always override it.
CONFIG_FILE=""
# Optional Docker data-root relocation (--docker-data-dir); empty = Docker default.
DOCKER_DATA_DIR=""
# Optional anime toggle staged into .env.generated / .env (--aio-anime yes|no); default 0 (off).
AIO_ANIME="0"
# Deprecated alias (--aio-profiles); mapped to AIO_ANIME during validation.
AIO_PROFILES=""
# Optional AIOStreams project backup timer (--aio-backup); off by default.
# Auto-start after provisioning is ON by default — the stack starts
# automatically so one command leaves a working stack; --no-aio-up opts
# out (and --aio-up is accepted as a no-op for backward compatibility).
AIO_BACKUP=0
AIO_UP=1
declare -a ORIG_ARGS=()
# Standalone update modes (--check-update / --self-update); both exit
# before any provisioning.
CHECK_UPDATE_MODE=0
SELF_UPDATE_MODE=0
# GitHub repo that publishes the proxmox-lxc-v* releases (used by
# --check-update / --self-update).
UPDATE_REPO="oOflyeyesOo/AIOStreams-All-Local"
# --resize-disk target (<ctid> <size>, e.g. 100 +32G).
RESIZE_CTID=""
RESIZE_SIZE=""
# --destroy: skip the pre-destroy snapshot (only meaningful when snapshots
# are unavailable; interactive confirmation still applies).
NO_SNAPSHOT=0
# --verify-checksum <script> <sha256-file>.
VERIFY_SCRIPT=""
VERIFY_SUMS=""

# Provisioning defaults (auto-detected values fill empty fields before prompts/execution)
CTID=""
HOSTNAME="media-lxc"
OS_CHOICE="debian12"
STORAGE=""
TEMPLATE_STORAGE=""
CORES="4"
# Sizing defaults: Stage 5 (lxc_prepare_aiostreams) runs unconditionally in
# lxc_payload_main, so every LXC this script creates is an AIOStreams host
# and the AIO sizing is the script default (no --aio-* gating needed).
# The AIOStreams core stack's per-service mem_limit caps sum to ~9.6 GiB
# (zilean alone 3072 MiB; --aio-anime yes adds ~1.2 GiB), so 8192 MiB is
# a working default that is still tight under full core load: pass
# --memory 12288 (16384 with --aio-anime yes) when the host has room.
# 64 GiB disk leaves headroom over the 48 GiB in the repo quickstart for
# Docker images + volumes, which grow over time. Swap stays 2048 MiB: it
# only absorbs overflow, and the sizing problem is RAM/disk, not swap.
MEMORY="8192"
SWAP="2048"
DISK="64"
BRIDGE=""
VLAN_TAG=""
MTU_BYTES=""
IP_ADDR="dhcp"
GW_ADDR=""
DNS_ADDR="1.1.1.1"
SSH_PUBKEY_FILE=""
SSH_PUBKEY=""
ADMIN_USER="mediaadmin"
GPU_MODE="auto"
PCI_SLOT=""
# Default 8080 (DockTun's own default). NOTE: Wolf Den also defaults
# to 8080, and Docker treats 0.0.0.0:8080 as overlapping — if you run
# Wolf Den inside this LXC, pass --docktun-port 8081 instead.
DOCKTUN_PORT="8080"
DOCKTUN_DIR="/opt/docktun"
DOCKTUN_IMAGE="${DOCKTUN_IMAGE:-ghcr.io/ooflyeyesoo/docktun:latest}"
DOCKTUN_ADMIN_USER=""
DOCKTUN_ADMIN_PASSWORD=""
CT_CONSOLE_PASSWORD=""
CONSOLE_PASSWORD_SET=0
LAN_SUBNETS="10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
MEDIA_DIR=""
declare -a EXTRA_MOUNTS=()
WITH_FUSE=0
WITH_WOLF_INPUT=0
WITH_ZEROCONF=1
ALLOW_UNCONFINED_APPARMOR=0
TEMPLATE_HYGIENE=0
STARTUP_SPEC=""
AIO_COMPOSE_FILE=""
# Optional host KEY=value file (--aio-env-file) merged into the LXC
# project .env before the stack starts (user keys win over generated
# defaults, never over the 6 generated secrets). Empty = none.
AIO_ENV_FILE=""
# Key names from --aio-env-file (values are never stored or printed).
AIO_ENV_FILE_KEYS=""
# Optional host JSON file (--aio-indexers-file) with extra NZB indexers
# and extra Usenet servers (bulk setup). Empty = none.
AIO_INDEXERS_FILE=""
# Summary of --aio-indexers-file after host-side validation (counts and
# entry URLs/hostnames only — never secrets). Set by
# validate_aio_indexers_file; empty when no file was given.
AIO_INDEXERS_SUMMARY=""
AIO_INDEXERS_COUNT=0
AIO_SERVERS_COUNT=0
# Staging file (0600) holding the converted USENET_EXTRA_*_B64 vars,
# written by validate_aio_indexers_file. Streamed into the LXC as
# AIO_INDEXERS_B64 (base64 of the file) and deleted after staging.
AIO_INDEXERS_STAGING_FILE=""
# Result of applying --aio-indexers-file after the stack starts
# (ok | partial | failed | skipped-<reason> | not run). The payload prints
# an AIO_INDEXERS_APPLY_RESULT=<value> marker that stream_lxc_payload
# parses; the cheat sheet reports it.
AIO_INDEXERS_APPLY_RESULT="not run"
# Fail-fast mode (--strict): an NVIDIA driver mismatch or a CPU
# overcommit dies instead of warning and continuing. Off by default.
STRICT=0
# Interactive wizard state: WIZARD_RAN is set once the guided wizard has
# collected inputs (wizard_confirm runs only then). WIZARD_GIVEN records
# the settings the user already set on the command line or in --config —
# the wizard never re-prompts for those.
WIZARD_RAN=0
# Set by wizard_validate_indexers_file on success (e.g. "2 indexers,
# 1 servers: api.nzbgeek.info, www.drunkenslug.com, news.eweka.nl").
WIZARD_INDEXERS_SUMMARY=""
declare -A WIZARD_GIVEN=()
AIO_REPO_URL=""
AIO_REPO_BRANCH=""
AIO_DOMAIN="aio.example.com"
AIO_TIMEZONE="${AIO_TIMEZONE:-}"
NVIDIA_SMOKE_IMAGE="${NVIDIA_SMOKE_IMAGE:-nvidia/cuda:12.6.0-base-ubuntu24.04}"
DOCKTUN_HEALTH_TIMEOUT="${DOCKTUN_HEALTH_TIMEOUT:-60}"
HOST_NVIDIA_VERSION="${HOST_NVIDIA_VERSION:-}"
HOST_NVIDIA_PROC_VERSION_FILE="${HOST_NVIDIA_PROC_VERSION_FILE:-/proc/driver/nvidia/version}"
HOST_APT_DIR="${HOST_APT_DIR:-/etc/apt}"
APT_BACKUP_DIR="${APT_BACKUP_DIR:-/var/backups/proxmox-lxc-apt}"

# Runtime state
DEV_IDX=0
MP_IDX=0
TMP_WORK_DIR=""
CREATED_CTID=""
PROVISION_SUCCEEDED=0
POST_BOOT_DEV_ADDED=0
GPUS_RESOLVED=0
PREFLIGHT_DONE=0
CLI_CTID=""
MODE_CTID=""
EFFECTIVE_ZEROCONF=""
EFFECTIVE_ZEROCONF_FALLBACK=""
declare -a CREATION_FLAGS_USED=()
LXC_OSTYPE="debian"
TPL_PATTERN="debian-12-standard_"
LXC_TEMPLATE=""
DETECTED_NVIDIA=0
DETECTED_INTEL=0
DETECTED_AMD=0
DETECTED_GPU_COUNT=0
DETECTED_INTEL_DRIVER=""
DETECTED_GPU_DESC=""
DETECTED_GPU_VENDOR=""
# Host NVIDIA driver version captured by the preflight (validate_nvidia_
# driver_match); reused by the smoke test to compare against the version
# inside the LXC. Empty when the mode is not NVIDIA.
HOST_NVIDIA_DRIVER_VERSION=""
# Set by validate_nvidia_driver_match when the host NVIDIA driver has no
# matching userspace (or its version cannot be read): the run proceeds
# CPU-only (resolve_effective_gpus forces DO_NVIDIA=0). --strict restores
# the old fail-fast behavior instead.
GPU_DRIVER_DEGRADED=0
SMOKE_DOCKER="not run"
SMOKE_GPU="not run"
SMOKE_GPU_VER="not run"
SMOKE_PORTAL="not run"
DO_NVIDIA=0
DO_INTEL=0
DO_AMD=0
HOST_PREP_NEEDED=1
RUN_HOST_PREP=1
OS_ID=""
OS_CODENAME=""
OS_VERSION_ID=""
PVE_MAJOR=""
PVE_MINOR=""

# Safe BASH_SOURCE check for bash -c "$(curl ...)" and curl | bash
SCRIPT_SOURCE="${BASH_SOURCE[0]:-}"

if [[ -z "${NO_COLOR:-}" ]] && [[ -t 1 || -t 2 ]]; then
  _CLR_RESET=$'\033[0m'
  _CLR_BOLD=$'\033[1m'
  _CLR_BLUE=$'\033[0;34m'
  _CLR_GREEN=$'\033[0;32m'
  _CLR_YELLOW=$'\033[0;33m'
  _CLR_RED=$'\033[0;31m'
  _CLR_CYAN=$'\033[0;36m'
else
  _CLR_RESET=""
  _CLR_BOLD=""
  _CLR_BLUE=""
  _CLR_GREEN=""
  _CLR_YELLOW=""
  _CLR_RED=""
  _CLR_CYAN=""
fi

log_info()    { printf '%s[INFO]%s %s\n' "${_CLR_BLUE}" "${_CLR_RESET}" "$*"; }
log_warn()    { printf '%s[WARN]%s %s\n' "${_CLR_YELLOW}" "${_CLR_RESET}" "$*" >&2; }
log_error()   { printf '%s[ERROR]%s %s\n' "${_CLR_RED}" "${_CLR_RESET}" "$*" >&2; }
log_success() { printf '%s[OK]%s %s\n' "${_CLR_GREEN}" "${_CLR_RESET}" "$*"; }

die() {
  log_error "$*"
  exit 1
}

destroy_ct_with_cleanup() {
  local ctid="${1:?destroy_ct_with_cleanup requires CTID}"
  pct stop "$ctid" >/dev/null 2>&1 || true
  if ! pct destroy "$ctid" --purge >/dev/null 2>&1; then
    pct unlock "$ctid" >/dev/null 2>&1 || true
    pct stop "$ctid" >/dev/null 2>&1 || true
    pct destroy "$ctid" --purge >/dev/null 2>&1 || return 1
  fi
  rm -f "/usr/local/libexec/nvidia-lxc-prestart-${ctid}.sh"
  return 0
}

declare -a HOST_TMP_PATHS=()

cleanup() {
  local tmp_path=""
  for tmp_path in ${HOST_TMP_PATHS[@]+"${HOST_TMP_PATHS[@]}"}; do
    if [[ -n "$tmp_path" ]] && [[ -e "$tmp_path" || -L "$tmp_path" ]]; then
      rm -rf -- "$tmp_path"
    fi
  done
  if [[ -n "${TMP_WORK_DIR:-}" && -d "${TMP_WORK_DIR}" ]]; then
    rm -rf -- "${TMP_WORK_DIR}"
  fi
  if [[ -n "${AIO_INDEXERS_STAGING_FILE:-}" ]]; then
    rm -f -- "${AIO_INDEXERS_STAGING_FILE}"
  fi
  if [[ -n "${CREATED_CTID:-}" && "${PROVISION_SUCCEEDED:-0}" != "1" ]]; then
    if (( CLEANUP_ON_FAILURE )); then
      log_warn "Provisioning failed mid-run; destroying partial LXC ${CREATED_CTID} (--cleanup-on-failure)..."
      if ! destroy_ct_with_cleanup "$CREATED_CTID"; then
        log_error "Failed to destroy partial LXC ${CREATED_CTID}; clean up manually with: pct unlock ${CREATED_CTID}; pct stop ${CREATED_CTID}; pct destroy ${CREATED_CTID} --purge"
      fi
    else
      local script_name="proxmox-lxc.sh"
      if [[ -n "${SCRIPT_SOURCE:-}" && "${SCRIPT_SOURCE}" != "bash" && "${SCRIPT_SOURCE}" != "-bash" ]]; then
        script_name="${SCRIPT_SOURCE##*/}"
      fi
      log_error "LXC ${CREATED_CTID} provisioning did not complete."
      log_error "To remove the partial container: pct stop ${CREATED_CTID} 2>/dev/null; pct destroy ${CREATED_CTID} --purge"
      log_error "Or to re-provision it: ${script_name} --provision-only ${CREATED_CTID}"
    fi
  fi
}

ensure_tmp_dir() {
  if [[ -z "${TMP_WORK_DIR:-}" ]]; then
    TMP_WORK_DIR="$(mktemp -d)"
  fi
}

host_mktemp() {
  [[ "${1:-}" != __host_mk_* ]] || die "host_mktemp: invalid output variable name '${1:-}'"
  local -n __host_mk_out="$1"
  shift
  local __host_mk_f=""
  __host_mk_f="$(mktemp "$@")" || return 1
  HOST_TMP_PATHS+=("$__host_mk_f")
  __host_mk_out="$__host_mk_f"
}

require_root() {
  if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
    die "This script must be run as root (EUID 0)."
  fi
}

has_controlling_tty() {
  [[ -c /dev/tty ]] && (: </dev/tty) 2>/dev/null
}

run_cmd() {
  if [[ "$#" -eq 0 ]]; then
    return 0
  fi
  if [[ "${DRY_RUN:-0}" == "1" ]]; then
    local rendered=""
    printf -v rendered '%q ' "$@"
    printf '%s[DRY-RUN]%s %s\n' "${_CLR_CYAN}" "${_CLR_RESET}" "${rendered% }"
    return 0
  fi
  "$@"
}

wait_for() {
  local timeout="${1:?wait_for requires timeout}"
  local desc="${2:?wait_for requires description}"
  shift 2
  if [[ "$#" -eq 0 ]]; then
    die "wait_for requires a command to poll"
  fi
  local elapsed=0
  log_info "Waiting up to ${timeout}s for ${desc}..."
  while (( elapsed < timeout )); do
    if "$@"; then
      return 0
    fi
    sleep 1
    elapsed=$((elapsed + 1))
  done
  log_error "Timed out after ${timeout}s waiting for: ${desc}"
  return 1
}

detect_os() {
  local os_file="${OS_RELEASE_FILE:-/etc/os-release}"
  if [[ ! -r "$os_file" ]]; then
    return 1
  fi
  local id="" version_id="" version_codename="" ubuntu_codename="" key="" val=""
  while IFS='=' read -r key val || [[ -n "$key" ]]; do
    [[ -z "$key" || "$key" == \#* ]] && continue
    val="${val%$'\r'}"
    val="${val#\"}"
    val="${val%\"}"
    val="${val#\'}"
    val="${val%\'}"
    case "$key" in
      ID) id="$val" ;;
      VERSION_ID) version_id="$val" ;;
      VERSION_CODENAME) version_codename="$val" ;;
      UBUNTU_CODENAME) ubuntu_codename="$val" ;;
    esac
  done < "$os_file"

  OS_ID="$id"
  OS_VERSION_ID="$version_id"
  OS_CODENAME="${version_codename:-$ubuntu_codename}"
  if [[ -z "$OS_CODENAME" ]] && command -v lsb_release >/dev/null 2>&1; then
    OS_CODENAME="$(lsb_release -cs 2>/dev/null || true)"
  fi
  [[ -n "$OS_ID" ]]
}

detect_pve_version() {
  PVE_MAJOR=""
  PVE_MINOR=""
  if ! command -v pveversion >/dev/null 2>&1; then
    return 1
  fi
  local out=""
  out="$(pveversion 2>/dev/null || true)"
  if [[ "$out" =~ pve-manager/([0-9]+)\.([0-9]+) ]]; then
    PVE_MAJOR="${BASH_REMATCH[1]}"
    PVE_MINOR="${BASH_REMATCH[2]}"
    return 0
  fi
  return 1
}

get_char_major() {
  local dev="${1:-}"
  if [[ -z "$dev" || ! -c "$dev" ]]; then
    return 1
  fi
  local hex_major=""
  hex_major="$(stat -L -c '%t' "$dev" 2>/dev/null || true)"
  if [[ ! "$hex_major" =~ ^[0-9a-fA-F]+$ ]]; then
    return 1
  fi
  printf '%d\n' "0x${hex_major}"
}

glob_matches() {
  local -n _gm_out="$1"
  shift
  _gm_out=()
  local pat="" m=""
  for pat in "$@"; do
    while IFS= read -r m; do
      if [[ -n "$m" ]]; then
        _gm_out+=("$m")
      fi
    done < <(compgen -G "$pat" || true)
  done
}

strip_pct_snapshots() {
  awk '/^\[/ && $0 != "[PENDING]" {exit} {print}' <<< "${1:-}"
}

usage() {
  cat <<'EOF'
Usage: proxmox-lxc.sh [OPTIONS]

Single-file Proxmox VE 8/9 host preparer and unprivileged LXC provisioner with
shared GPU passthrough (NVIDIA/Intel/AMD), security hardening, Docker CE + ZFS
guard, pre-installed DockTun, and AIOStreams readiness.

Quickstart (one-liner — downloads the pinned release and verifies its
published checksum before running anything; the stack starts automatically
after provisioning, so one command leaves a working stack):
  Interactive (default human path — a wizard asks for hostname, storage,
  GPU, bridge, network, domain, repo, backups, keys file and indexers file,
  with defaults pre-filled; it can build the indexers file entry by
  entry or open the keys/indexers files in your editor mid-install):
  curl -fsSL https://raw.githubusercontent.com/oOflyeyesOo/AIOStreams-All-Local/proxmox-lxc-v1.5.1/scripts/install-proxmox-lxc.sh | bash -s --
  Fully automatic (no prompts; the same choices as flags):
  curl -fsSL https://raw.githubusercontent.com/oOflyeyesOo/AIOStreams-All-Local/proxmox-lxc-v1.5.1/scripts/install-proxmox-lxc.sh | bash -s -- --non-interactive [--gpu nvidia|intel|amd] [--aio-env-file keys.env] [--aio-indexers-file indexers.json]
  (add --dry-run to preview without changing anything)
Manual install (inspect the script before running it):
  curl -fsSLO https://raw.githubusercontent.com/oOflyeyesOo/AIOStreams-All-Local/proxmox-lxc-v1.5.1/scripts/proxmox-lxc.sh
  curl -fsSLO https://raw.githubusercontent.com/oOflyeyesOo/AIOStreams-All-Local/proxmox-lxc-v1.5.1/scripts/proxmox-lxc.sh.sha256
  bash proxmox-lxc.sh --verify-checksum proxmox-lxc.sh proxmox-lxc.sh.sha256
  bash proxmox-lxc.sh
  (or bash proxmox-lxc.sh --non-interactive [--gpu nvidia|intel|amd] [--aio-env-file keys.env] [--aio-indexers-file indexers.json])

Options:
  --version                     Print the script version and exit
      --verify-checksum <script> <sha256-file>
                                  Verify a downloaded script against its published
                                  .sha256 checksum file and exit (0 = OK)
      --check-update              Compare this script's version with the latest
                                  proxmox-lxc-v* release and exit (never fails
                                  when offline — it only warns)
      --self-update               Download the latest proxmox-lxc-v* release,
                                  verify its published .sha256 checksum, and
                                  replace this script file with it (refuses on
                                  checksum mismatch or download failure)
      --config <file>             Load options from a key=value file (see below);
                                  CLI flags always override the file
  -y, --yes, --non-interactive    Skip the interactive wizard; use detected defaults & flags
      --dry-run                   Preview planned commands and changes without modifying system
      --skip-host-prep            Skip Proxmox host preparation step
      --host-prep-only            Only prepare the Proxmox host (do not create an LXC)
      --ctid <id>                 LXC container ID (>= 100; default: next free cluster ID)
      --hostname <name>           Container hostname (default: media-lxc)
      --os <debian12|debian13|ubuntu2404>
                                  Container OS template (default: debian12)
      --storage <name>            Proxmox rootfs storage (default: auto rootdir)
      --template-storage <name>   Proxmox template storage (default: auto vztmpl)
      --cores <n>                 CPU cores (default: 4)
      --memory <mb>               Memory in MiB (default: 8192)
      --swap <mb>                 Swap in MiB (default: 2048)
      --disk <gb>                 Root disk size in GiB (default: 64)
      --bridge <vmbrX>            Proxmox network bridge (default: auto or vmbr0)
      --vlan <tag>                Optional VLAN tag (1-4094) for LXC net0
      --mtu <bytes>               Optional MTU (576-65535) for LXC net0
      --ip <cidr|dhcp>            IPv4 CIDR (e.g. 192.168.1.50/24) or dhcp (default: dhcp)
                                  DHCP is convenient, but a static IP (or DHCP
                                  reservation) keeps the LXC address — and the
                                  BASE_URL derived from it — stable
      --gw <ip>                   IPv4 gateway (used with static --ip)
      --dns <ip>                  DNS nameserver IP (default: 1.1.1.1)
      --timezone <tz>             IANA timezone inside LXC (default: host timezone)
      --ssh-pubkey-file <path>    Path to SSH public key file (auto-detected if present)
      --ssh-pubkey <key>          SSH public key string to authorize
      --admin-user <name>         Non-root sudo/docker user (default: mediaadmin)
      --gpu <auto|nvidia|intel|amd|all|none>
                                  Shared GPU mode (default: auto — detects the
                                  host GPU via lspci, falling back to
                                  /dev/dri render nodes; auto uses whatever
                                  was detected and says so, an explicit
                                  vendor that does not match the detected
                                  hardware fails before creation, or warns
                                  in --dry-run; none skips passthrough. A
                                  host NVIDIA driver with no matching
                                  userspace warns loudly and continues
                                  CPU-only unless --strict is passed)
      --pci-slot <slot>           Target GPU PCI slot on multi-GPU hosts (e.g. 0000:01:00.0)
      --docktun-port <port>       DockTun dashboard port (default: 8080; collides
                                  with Wolf Den if you run it — use 8081 then)
      --docktun-dir <dir>         DockTun directory inside LXC (default: /opt/docktun)
      --docker-data-dir <dir>     Relocate Docker's data root inside the LXC
                                  (daemon.json data-root; default: Docker default
                                  /var/lib/docker)
      --docktun-admin-user <user> Optional pre-seeded DockTun admin username
      --docktun-admin-password <pw>
                                  Optional pre-seeded DockTun admin password (12-72 bytes)
      --lan-subnets <cidrs>       Comma-separated trusted LAN CIDRs (IPv4/IPv6) for UFW/DOCKER-USER
                                  (default: 10.0.0.0/8,172.16.0.0/12,192.168.0.0/16)
      --media-dir <host_path>     Optional host media path mounted at /mnt/media
      --chown-media-dir           Chown existing --media-dir to 101000:101000 (ADMIN_USER UID 1000)
      --mount <host_path>:<ct_path>
                                  Repeatable extra bind mount (e.g. /mnt/dl:/mnt/downloads)
      --startup <spec>            Optional Proxmox startup order (e.g. order=2,up=30,down=60)
      --aio-compose <host_file>   Optional host compose YAML pre-staged into AIOStreams dir if absent
      --aio-repo <git_url>        Optional HTTPS/SSH Git URL cloned into AIOStreams dir if absent
      --aio-branch <ref>          Optional Git branch or tag for --aio-repo
      --aio-anime <yes|no>        Enable or disable local Yomi Anime Meta & Jikan containers
                                  and native anime sources (default: no; stages
                                  AIO_ANIME_REPLICAS=0|1 and ENABLE_ANIME_SOURCES)
      --aio-profiles <list>       [deprecated alias] Maps legacy Compose profiles
                                  (anime/anime-db/all -> --aio-anime yes) with a warning
      --aio-backup                Install a daily backup timer for the AIOStreams
                                  project inside the LXC (timestamped tar.gz in
                                  <aio-dir>/backups, 7-day retention)
      --aio-up                    After provisioning, run 'docker compose up -d' for
                                  the staged AIOStreams project (best effort; runs
                                  env-init or copies .env.generated first).
                                  ON by default — the stack starts automatically;
                                  accepted for backward compatibility
      --no-aio-up                 Do NOT start the stack after provisioning
                                  (opt out of the default auto-start)
      --aio-env-file <file>       Host KEY=value file merged into the LXC project
                                  .env before the stack starts (user keys win over
                                  generated defaults, never over the 6 generated
                                  secrets ADDON_PASSWORD, SECRET_KEY,
                                  POSTGRES_PASSWORD, PROWLARR_API_KEY,
                                  PICTORIUM_ADMIN_TOKEN, BTTRSUBS_CONFIG_SECRET).
                                  Only key names are ever printed, never values;
                                  the file is copied into the LXC with 0600 perms
                                  and is never deleted — remove it from the host
                                  after the run if you no longer need it there.
                                  A missing file is a fatal error.
      --aio-indexers-file <file>  Host JSON file with EXTRA NZB indexers and
                                  EXTRA Usenet servers (bulk setup, fresh
                                  installs). The first Usenet server and the
                                  first NZB indexer still come from
                                  --aio-env-file (USENET_HOST/USER/PASS +
                                  USENET_ENABLED=true, NZB_INDEXER_URL/API_KEY);
                                  this file adds the rest. Format:
                                    {"indexers": [{"url": "https://api.nzbgeek.info",
                                                   "apiKey": "KEY"},
                                                  {"url": "https://www.drunkenslug.com",
                                                   "apiKey": "KEY"}],
                                     "servers": [{"host": "news.eweka.nl", "port": 563,
                                                  "username": "user", "password": "pass",
                                                  "tls": true, "connections": 10,
                                                  "backupOnly": false, "priority": 0}]}
                                  Either list may be omitted; at most 12 of
                                  each. Servers go straight into AIOStreams'
                                  native Usenet providers; indexers are
                                  registered in Prowlarr (disabled — AIOStreams
                                  queries them directly as Newznab presets).
                                  The file is converted to the stack's own
                                  USENET_EXTRA_*_B64 env vars and applied by
                                  the stack's setup after it starts, so the
                                  entries appear exactly as if added in the
                                  portal. Only URLs/hostnames are ever printed,
                                  never API keys or passwords. A missing,
                                  unreadable, or malformed file is a fatal
                                  error (validated before anything is created).
                                  Usenet must be enabled with a primary server
                                  or the extras are saved to .env but not
                                  applied (the portal can apply them later).
      --strict                    Fail fast: an NVIDIA driver mismatch or a CPU
                                  overcommit dies instead of warning and
                                  continuing CPU-only / degraded. Off by default
                                  Disk watching is always installed inside the LXC
                                  (aio-disk-watch.timer, hourly): it alerts at 85%
                                  (warn) / 95% (critical) disk usage via the stack's
                                  DISCORD_WEBHOOK_URL from the project .env, and
                                  stays quiet when no webhook is configured.
      --resize-disk <ctid> <size> Grow an existing LXC's root disk (e.g. 100 +32G)
      --no-snapshot               With --destroy: skip the pre-destroy snapshot even
                                  when snapshots are supported; also confirms a
                                  non-interactive destroy when snapshots are NOT
                                  available (interactive runs still ask)
      --with-fuse                 Enable fuse=1 feature on the LXC
      --with-wolf-input           Configure uinput/uhid & input passthrough for Wolf/Purah
      --with-zeroconf             Enable docktun-zeroconf mDNS (*.local, port 80; default: on)
      --no-zeroconf, --without-zeroconf  Disable docktun-zeroconf mDNS (leave host port 80 free)
      --allow-unconfined-apparmor Opt-in escape hatch to set lxc.apparmor.profile: unconfined
      --template-hygiene          Install SSH host-key first-boot regen, strip live state & machine-id
      --cleanup-on-failure        Destroy newly created CTID if provisioning fails mid-run
      --provision-only <ctid>     Run/re-run inner LXC provisioning on an existing unprivileged CTID
      --doctor <ctid>             Inspect an existing LXC config, GPU/TUN/UFW/DOCKER-USER, and DockTun health
      --list                      List docktun-tagged Proxmox LXCs with status and IP
      --destroy <ctid>            Stop, unlock, and purge an existing LXC (plus per-CTID prestart hook)
      --domain <hostname>         Domain placeholder for AIOStreams BASE_URL/Nginx
                                  (default: aio.example.com)

Interactive wizard (default when no -y/--non-interactive is given and a
terminal is available; --non-interactive keeps the fully-automatic path
with no prompts and no behavior change):
  The wizard asks, in order, for: hostname [media-lxc], CTID [first
  free], OS template [debian12], CPU cores [4], memory in MiB [8192],
  root disk in GiB [64], GPU mode [auto (detected: <card>) or auto (no
  GPU found)], network [dhcp, or static with IP/CIDR + gateway], domain
  [derived from the LXC IP], AIOStreams repo [default repo], daily project
  backup [off], keys file path
  [/root/aio-keys.env], indexers/servers file path
  [/root/aio-indexers.json]. Anything already passed as a flag (or in
  --config) is not re-asked. Enter accepts each default. A memory value
  below 8192 MiB warns (the core stack's per-service caps sum to
  ~9.6 GiB) and the summary's "Proceed?" is the confirmation.
  Keys file: enter credentials with hidden prompts (optional service groups),
  import an existing file, or skip until the portal. New files are private
  from creation and never overwrite existing paths. The wizard also offers
  to create a commented template and open it in $EDITOR (default nano, fallback vi),
  skip it, or use a different path. An existing file is used as-is
  (key NAMES are shown, never values).
  Indexers/servers file: if the path does not exist, the wizard offers
  to BUILD IT entry by entry (one indexer at a time: URL + API key;
  one server at a time: host, port [563], username, password, TLS [y],
  connections [10], backup-only [n]; "add another?" after each, up to
  12 of each), create it from a template and edit it in $EDITOR, skip
  it, or use a different path. A built file is validated the same way
  as a hand-written one before continuing.
  After the prompts, the wizard prints a summary (including the
  preflight outcome) and asks "Proceed? [Y/n]". Answering "no" exits
  without creating anything. Without a terminal and without
  --non-interactive, the run exits with an error instead of waiting
  on input that can never arrive.

Config file (--config <file>):
  key=value lines, one per key; '#' starts a comment line. CLI flags always
  override the file; unknown keys only warn. Supported keys include the
  long-option names without '--' (ctid, hostname, os, storage, cores,
  memory, swap, disk, bridge, vlan, mtu, ip, gw, dns, timezone,
  ssh-pubkey-file, admin-user, gpu, docktun-port, docker-data-dir,
  media-dir, domain, aio-compose, aio-repo, aio-branch, aio-anime, aio-profiles,
  aio-env-file, aio-indexers-file)
  and booleans (non-interactive, dry-run, skip-host-prep, cleanup-on-failure,
  chown-media-dir, with-fuse, with-wolf-input, with-zeroconf, no-zeroconf,
  allow-unconfined-apparmor, template-hygiene, aio-backup, aio-up,
  no-aio-up, strict).
  Booleans accept true/false, 1/0, yes/no, on/off. Mode flags (--destroy,
  --doctor, --list, --resize-disk, --verify-checksum, --host-prep-only,
  --provision-only, --check-update, --self-update) are NOT read from the
  file; pass them on the CLI.
  The file may hold secrets (docktun-admin-password) — keep it mode 0600.

Releases (how a version is cut and verified):
  1. Bump SCRIPT_VERSION near the top of the script.
  2. Tag the commit: git tag -a proxmox-lxc-vX.Y.Z -m "proxmox-lxc.sh vX.Y.Z".
  3. Publish the release asset: sha256sum scripts/proxmox-lxc.sh >
     proxmox-lxc.sh.sha256 and attach both files to the GitHub Release.
  4. Verify before running: --verify-checksum <script> <sha256-file>.
  NOTE: the pinned URLs above point at the proxmox-lxc-v1.5.1 release.
  When bumping SCRIPT_VERSION, update these URLs in the same commit;
  a regression test pins them to SCRIPT_VERSION.
  -h, --help                      Show this help message and exit
EOF
}

parse_args() {
  local opt="" val="" has_eq=0
  while [[ "$#" -gt 0 ]]; do
    opt="$1"
    val=""
    has_eq=0
    if [[ "$opt" == --*=* ]]; then
      val="${opt#*=}"
      opt="${opt%%=*}"
      has_eq=1
    fi
    case "$opt" in
      -y|--yes|--non-interactive) (( has_eq )) && die "${opt} does not accept a value"; NON_INTERACTIVE=1; shift ;;
      --dry-run) (( has_eq )) && die "${opt} does not accept a value"; DRY_RUN=1; shift ;;
      --skip-host-prep) (( has_eq )) && die "${opt} does not accept a value"; SKIP_HOST_PREP=1; shift ;;
      --host-prep-only) (( has_eq )) && die "${opt} does not accept a value"; HOST_PREP_ONLY=1; shift ;;
      --cleanup-on-failure) (( has_eq )) && die "${opt} does not accept a value"; CLEANUP_ON_FAILURE=1; shift ;;
      --chown-media-dir) (( has_eq )) && die "${opt} does not accept a value"; CHOWN_MEDIA_DIR=1; CREATION_FLAGS_USED+=("--chown-media-dir"); shift ;;
      --list) (( has_eq )) && die "${opt} does not accept a value"; LIST_MODE=1; shift ;;
      --with-fuse) (( has_eq )) && die "${opt} does not accept a value"; WITH_FUSE=1; CREATION_FLAGS_USED+=("--with-fuse"); shift ;;
      --with-wolf-input) (( has_eq )) && die "${opt} does not accept a value"; WITH_WOLF_INPUT=1; CREATION_FLAGS_USED+=("--with-wolf-input"); shift ;;
      --with-zeroconf) (( has_eq )) && die "${opt} does not accept a value"; WITH_ZEROCONF=1; shift ;;
      --no-zeroconf|--without-zeroconf) (( has_eq )) && die "${opt} does not accept a value"; WITH_ZEROCONF=0; shift ;;
      --allow-unconfined-apparmor) (( has_eq )) && die "${opt} does not accept a value"; ALLOW_UNCONFINED_APPARMOR=1; CREATION_FLAGS_USED+=("--allow-unconfined-apparmor"); shift ;;
      --template-hygiene) (( has_eq )) && die "${opt} does not accept a value"; TEMPLATE_HYGIENE=1; shift ;;
      -h|--help) (( has_eq )) && die "${opt} does not accept a value"; usage; exit 0 ;;
      --version) (( has_eq )) && die "${opt} does not accept a value"; printf 'proxmox-lxc.sh %s\n' "$SCRIPT_VERSION"; exit 0 ;;
      --verify-checksum) if (( has_eq )); then [[ -n "$val" ]] || die "--verify-checksum requires a script path"; VERIFY_SCRIPT="$val"; [[ "$#" -ge 2 ]] || die "--verify-checksum requires a .sha256 file"; VERIFY_SUMS="$2"; shift; else [[ "$#" -ge 3 ]] || die "--verify-checksum requires <script> <sha256-file>"; VERIFY_SCRIPT="$2"; VERIFY_SUMS="$3"; shift 2; fi; VERIFY_MODE=1; shift ;;
      --check-update) (( has_eq )) && die "${opt} does not accept a value"; CHECK_UPDATE_MODE=1; shift ;;
      --self-update) (( has_eq )) && die "${opt} does not accept a value"; SELF_UPDATE_MODE=1; shift ;;
      --config) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--config requires a file"; val="$2"; shift; }; [[ -n "$val" ]] || die "--config cannot be empty"; CONFIG_FILE="$val"; shift ;;
      --docker-data-dir) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--docker-data-dir requires a value"; val="$2"; shift; }; DOCKER_DATA_DIR="$val"; shift ;;
      --aio-anime) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--aio-anime requires yes|no"; val="$2"; shift; }; AIO_ANIME="$val"; wizard_mark_given aio-anime; shift ;;
      --aio-profiles) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--aio-profiles requires a value"; val="$2"; shift; }; [[ -n "$val" ]] || die "--aio-profiles cannot be empty"; AIO_PROFILES="$val"; wizard_mark_given aio-profiles; shift ;;
      --aio-backup) (( has_eq )) && die "${opt} does not accept a value"; AIO_BACKUP=1; wizard_mark_given aio-backup; shift ;;
      --aio-up) (( has_eq )) && die "${opt} does not accept a value"; AIO_UP=1; shift ;;
      --no-aio-up) (( has_eq )) && die "${opt} does not accept a value"; AIO_UP=0; shift ;;
      --strict) (( has_eq )) && die "${opt} does not accept a value"; STRICT=1; shift ;;
      --aio-env-file) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--aio-env-file requires a file"; val="$2"; shift; }; [[ -n "$val" ]] || die "--aio-env-file cannot be empty"; AIO_ENV_FILE="$val"; wizard_mark_given aio-env-file; shift ;;
      --aio-indexers-file) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--aio-indexers-file requires a file"; val="$2"; shift; }; [[ -n "$val" ]] || die "--aio-indexers-file cannot be empty"; AIO_INDEXERS_FILE="$val"; wizard_mark_given aio-indexers-file; shift ;;
      --resize-disk) if (( has_eq )); then [[ -n "$val" ]] || die "--resize-disk requires a CTID"; RESIZE_CTID="$val"; [[ "$#" -ge 2 ]] || die "--resize-disk requires <size> (e.g. +32G)"; RESIZE_SIZE="$2"; shift; else [[ "$#" -ge 3 ]] || die "--resize-disk requires <ctid> <size> (e.g. 100 +32G)"; RESIZE_CTID="$2"; RESIZE_SIZE="$3"; shift 2; fi; (( RESIZE_MODE )) && [[ "$RESIZE_CTID" != "${MODE_CTID:-}" ]] && die "Conflicting --resize-disk CTIDs: '${MODE_CTID}' vs '${RESIZE_CTID}'."; RESIZE_MODE=1; MODE_CTID="$RESIZE_CTID"; CTID="$RESIZE_CTID"; shift ;;
      --no-snapshot) (( has_eq )) && die "${opt} does not accept a value"; NO_SNAPSHOT=1; shift ;;
      --provision-only) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--provision-only requires a CTID"; val="$2"; shift; }; [[ -n "$val" ]] || die "--provision-only cannot be empty"; (( PROVISION_ONLY )) && [[ "$MODE_CTID" != "$val" ]] && die "Conflicting --provision-only CTIDs: '${MODE_CTID}' vs '${val}'."; PROVISION_ONLY=1; MODE_CTID="$val"; CTID="$val"; shift ;;
      --doctor) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--doctor requires a CTID"; val="$2"; shift; }; [[ -n "$val" ]] || die "--doctor cannot be empty"; (( DOCTOR_MODE )) && [[ "$MODE_CTID" != "$val" ]] && die "Conflicting --doctor CTIDs: '${MODE_CTID}' vs '${val}'."; DOCTOR_MODE=1; MODE_CTID="$val"; CTID="$val"; shift ;;
      --destroy) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--destroy requires a CTID"; val="$2"; shift; }; [[ -n "$val" ]] || die "--destroy cannot be empty"; (( DESTROY_MODE )) && [[ "$MODE_CTID" != "$val" ]] && die "Conflicting --destroy CTIDs: '${MODE_CTID}' vs '${val}'."; DESTROY_MODE=1; MODE_CTID="$val"; CTID="$val"; shift ;;
      --ctid) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--ctid requires a value"; val="$2"; shift; }; [[ -n "$val" ]] || die "--ctid cannot be empty"; CLI_CTID="$val"; CTID="$val"; wizard_mark_given ctid; shift ;;
      --hostname) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--hostname requires a value"; val="$2"; shift; }; HOSTNAME="$val"; CREATION_FLAGS_USED+=("--hostname"); wizard_mark_given hostname; shift ;;
      --os) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--os requires a value"; val="$2"; shift; }; OS_CHOICE="${val,,}"; CREATION_FLAGS_USED+=("--os"); wizard_mark_given os; shift ;;
      --storage) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--storage requires a value"; val="$2"; shift; }; STORAGE="$val"; CREATION_FLAGS_USED+=("--storage"); wizard_mark_given storage; shift ;;
      --template-storage) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--template-storage requires a value"; val="$2"; shift; }; TEMPLATE_STORAGE="$val"; CREATION_FLAGS_USED+=("--template-storage"); shift ;;
      --cores) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--cores requires a value"; val="$2"; shift; }; CORES="$val"; CREATION_FLAGS_USED+=("--cores"); wizard_mark_given cores; shift ;;
      --memory) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--memory requires a value"; val="$2"; shift; }; MEMORY="$val"; CREATION_FLAGS_USED+=("--memory"); wizard_mark_given memory; shift ;;
      --swap) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--swap requires a value"; val="$2"; shift; }; SWAP="$val"; CREATION_FLAGS_USED+=("--swap"); shift ;;
      --disk) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--disk requires a value"; val="$2"; shift; }; DISK="$val"; CREATION_FLAGS_USED+=("--disk"); wizard_mark_given disk; shift ;;
      --bridge) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--bridge requires a value"; val="$2"; shift; }; BRIDGE="$val"; CREATION_FLAGS_USED+=("--bridge"); wizard_mark_given bridge; shift ;;
      --vlan) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--vlan requires a value"; val="$2"; shift; }; VLAN_TAG="$val"; CREATION_FLAGS_USED+=("--vlan"); shift ;;
      --mtu) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--mtu requires a value"; val="$2"; shift; }; MTU_BYTES="$val"; CREATION_FLAGS_USED+=("--mtu"); shift ;;
      --ip) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--ip requires a value"; val="$2"; shift; }; IP_ADDR="$val"; CREATION_FLAGS_USED+=("--ip"); wizard_mark_given ip; shift ;;
      --gw) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--gw requires a value"; val="$2"; shift; }; GW_ADDR="$val"; CREATION_FLAGS_USED+=("--gw"); wizard_mark_given gw; shift ;;
      --dns) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--dns requires a value"; val="$2"; shift; }; DNS_ADDR="$val"; CREATION_FLAGS_USED+=("--dns"); shift ;;
      --timezone) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--timezone requires a value"; val="$2"; shift; }; AIO_TIMEZONE="$val"; shift ;;
      --ssh-pubkey-file) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--ssh-pubkey-file requires a value"; val="$2"; shift; }; SSH_PUBKEY_FILE="$val"; shift ;;
      --ssh-pubkey) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--ssh-pubkey requires a value"; val="$2"; shift; }; SSH_PUBKEY="$val"; shift ;;
      --admin-user) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--admin-user requires a value"; val="$2"; shift; }; ADMIN_USER="$val"; wizard_mark_given admin-user; shift ;;
      --gpu) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--gpu requires a value"; val="$2"; shift; }; GPU_MODE="${val,,}"; wizard_mark_given gpu; shift ;;
      --pci-slot) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--pci-slot requires a value"; val="$2"; shift; }; PCI_SLOT="$val"; shift ;;
      --docktun-port) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--docktun-port requires a value"; val="$2"; shift; }; DOCKTUN_PORT="$val"; wizard_mark_given docktun-port; shift ;;
      --docktun-dir) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--docktun-dir requires a value"; val="$2"; shift; }; DOCKTUN_DIR="$val"; wizard_mark_given docktun-dir; shift ;;
      --docktun-admin-user) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--docktun-admin-user requires a value"; val="$2"; shift; }; DOCKTUN_ADMIN_USER="$val"; shift ;;
      --docktun-admin-password) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--docktun-admin-password requires a value"; val="$2"; shift; }; DOCKTUN_ADMIN_PASSWORD="$val"; shift ;;
      --lan-subnets) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--lan-subnets requires a value"; val="$2"; shift; }; LAN_SUBNETS="$val"; shift ;;
      --media-dir) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--media-dir requires a value"; val="$2"; shift; }; MEDIA_DIR="$val"; CREATION_FLAGS_USED+=("--media-dir"); shift ;;
      --mount) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--mount requires <host_path>:<ct_path>"; val="$2"; shift; }; EXTRA_MOUNTS+=("$val"); CREATION_FLAGS_USED+=("--mount"); shift ;;
      --startup) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--startup requires a value"; val="$2"; shift; }; STARTUP_SPEC="$val"; CREATION_FLAGS_USED+=("--startup"); shift ;;
      --aio-compose) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--aio-compose requires a value"; val="$2"; shift; }; AIO_COMPOSE_FILE="$val"; wizard_mark_given aio-compose; shift ;;
      --aio-repo) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--aio-repo requires a value"; val="$2"; shift; }; AIO_REPO_URL="$val"; wizard_mark_given aio-repo; shift ;;
      --aio-branch) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--aio-branch requires a value"; val="$2"; shift; }; AIO_REPO_BRANCH="$val"; shift ;;
      --domain) (( has_eq )) || { [[ "$#" -ge 2 ]] || die "--domain requires a value"; val="$2"; shift; }; AIO_DOMAIN="$val"; wizard_mark_given domain; shift ;;
      *) die "Unknown option: $1 (use --help for usage)" ;;
    esac
  done
}

# ============================================================================
# Config file support (--config <file>)
# ============================================================================

# Load key=value options from a config file. main() calls this before
# parse_args so CLI flags always override the file. Unknown keys only warn
# (never die) so a newer config file keeps working with an older script.
load_config_file() {
  local file="$1"
  [[ -r "$file" ]] || die "Config file not readable: $file"
  local line="" key="" val="" raw=""
  while IFS= read -r line || [[ -n "$line" ]]; do
    # Trim leading/trailing whitespace; skip blank lines and comment lines.
    raw="${line#"${line%%[![:space:]]*}"}"
    raw="${raw%"${raw##*[![:space:]]}"}"
    [[ -z "$raw" || "$raw" == \#* ]] && continue
    [[ "$raw" == *=* ]] || { log_warn "Ignoring malformed line in config file ${file}: ${line}"; continue; }
    key="${raw%%=*}"
    val="${raw#*=}"
    key="${key%"${key##*[![:space:]]}"}"
    key="${key#"${key%%[![:space:]]*}"}"
    val="${val#"${val%%[![:space:]]*}"}"
    val="${val%"${val##*[![:space:]]}"}"
    # Strip one layer of matching surrounding quotes from the value.
    if (( ${#val} >= 2 )); then
      if [[ "${val:0:1}" == '"' && "${val: -1}" == '"' ]]; then val="${val:1:${#val}-2}"; fi
      if [[ "${val:0:1}" == "'" && "${val: -1}" == "'" ]]; then val="${val:1:${#val}-2}"; fi
    fi
    key="${key,,}"
    case "$key" in
      ctid) CLI_CTID="$val"; CTID="$val"; wizard_mark_given ctid ;;
      hostname) HOSTNAME="$val"; CREATION_FLAGS_USED+=("--hostname"); wizard_mark_given hostname ;;
      os) OS_CHOICE="${val,,}"; CREATION_FLAGS_USED+=("--os"); wizard_mark_given os ;;
      storage) STORAGE="$val"; CREATION_FLAGS_USED+=("--storage"); wizard_mark_given storage ;;
      template-storage) TEMPLATE_STORAGE="$val"; CREATION_FLAGS_USED+=("--template-storage") ;;
      cores) CORES="$val"; CREATION_FLAGS_USED+=("--cores"); wizard_mark_given cores ;;
      memory) MEMORY="$val"; CREATION_FLAGS_USED+=("--memory"); wizard_mark_given memory ;;
      swap) SWAP="$val"; CREATION_FLAGS_USED+=("--swap") ;;
      disk) DISK="$val"; CREATION_FLAGS_USED+=("--disk"); wizard_mark_given disk ;;
      bridge) BRIDGE="$val"; CREATION_FLAGS_USED+=("--bridge"); wizard_mark_given bridge ;;
      vlan) VLAN_TAG="$val"; CREATION_FLAGS_USED+=("--vlan") ;;
      mtu) MTU_BYTES="$val"; CREATION_FLAGS_USED+=("--mtu") ;;
      ip) IP_ADDR="$val"; CREATION_FLAGS_USED+=("--ip"); wizard_mark_given ip ;;
      gw) GW_ADDR="$val"; CREATION_FLAGS_USED+=("--gw"); wizard_mark_given gw ;;
      dns) DNS_ADDR="$val"; CREATION_FLAGS_USED+=("--dns") ;;
      timezone) AIO_TIMEZONE="$val" ;;
      ssh-pubkey-file) SSH_PUBKEY_FILE="$val" ;;
      ssh-pubkey) SSH_PUBKEY="$val" ;;
      admin-user) ADMIN_USER="$val"; wizard_mark_given admin-user ;;
      gpu) GPU_MODE="${val,,}"; wizard_mark_given gpu ;;
      pci-slot) PCI_SLOT="$val" ;;
      docktun-port) DOCKTUN_PORT="$val"; wizard_mark_given docktun-port ;;
      docktun-dir) DOCKTUN_DIR="$val"; wizard_mark_given docktun-dir ;;
      docktun-admin-user) DOCKTUN_ADMIN_USER="$val" ;;
      docktun-admin-password) DOCKTUN_ADMIN_PASSWORD="$val" ;;
      lan-subnets) LAN_SUBNETS="$val" ;;
      media-dir) MEDIA_DIR="$val"; CREATION_FLAGS_USED+=("--media-dir") ;;
      docker-data-dir) DOCKER_DATA_DIR="$val" ;;
      mount) EXTRA_MOUNTS+=("$val"); CREATION_FLAGS_USED+=("--mount") ;;
      startup) STARTUP_SPEC="$val"; CREATION_FLAGS_USED+=("--startup") ;;
      aio-compose) AIO_COMPOSE_FILE="$val"; wizard_mark_given aio-compose ;;
      aio-repo) AIO_REPO_URL="$val"; wizard_mark_given aio-repo ;;
      aio-branch) AIO_REPO_BRANCH="$val" ;;
      aio-anime) AIO_ANIME="$val"; wizard_mark_given aio-anime ;;
      aio-profiles) AIO_PROFILES="$val"; wizard_mark_given aio-profiles ;;
      aio-env-file) AIO_ENV_FILE="$val"; wizard_mark_given aio-env-file ;;
      aio-indexers-file) AIO_INDEXERS_FILE="$val"; wizard_mark_given aio-indexers-file ;;
      domain) AIO_DOMAIN="$val"; wizard_mark_given domain ;;
      non-interactive|dry-run|skip-host-prep|cleanup-on-failure|chown-media-dir|with-fuse|with-wolf-input|with-zeroconf|allow-unconfined-apparmor|template-hygiene|aio-backup|aio-up|no-aio-up|strict)
        case "${val,,}" in
          1|true|yes|on)
            case "$key" in
              non-interactive) NON_INTERACTIVE=1 ;;
              dry-run) DRY_RUN=1 ;;
              skip-host-prep) SKIP_HOST_PREP=1 ;;
              cleanup-on-failure) CLEANUP_ON_FAILURE=1 ;;
              chown-media-dir) CHOWN_MEDIA_DIR=1; CREATION_FLAGS_USED+=("--chown-media-dir") ;;
              with-fuse) WITH_FUSE=1; CREATION_FLAGS_USED+=("--with-fuse") ;;
              with-wolf-input) WITH_WOLF_INPUT=1; CREATION_FLAGS_USED+=("--with-wolf-input") ;;
              with-zeroconf) WITH_ZEROCONF=1 ;;
              allow-unconfined-apparmor) ALLOW_UNCONFINED_APPARMOR=1; CREATION_FLAGS_USED+=("--allow-unconfined-apparmor") ;;
              template-hygiene) TEMPLATE_HYGIENE=1 ;;
              aio-backup) AIO_BACKUP=1; wizard_mark_given aio-backup ;;
              aio-up) AIO_UP=1 ;;
              no-aio-up) AIO_UP=0 ;;
              strict) STRICT=1 ;;
            esac
            ;;
          0|false|no|off)
            case "$key" in
              with-zeroconf) WITH_ZEROCONF=0 ;;
              aio-up) AIO_UP=0 ;;
              no-aio-up) AIO_UP=1 ;;
              strict) STRICT=0 ;;
              *) : ;;  # false is the default for every other boolean
            esac
            ;;
          *) log_warn "Ignoring invalid boolean value for '${key}' in config file ${file}: ${val}" ;;
        esac
        ;;
      no-zeroconf)
        case "${val,,}" in
          1|true|yes|on) WITH_ZEROCONF=0 ;;
          0|false|no|off) WITH_ZEROCONF=1 ;;
          *) log_warn "Ignoring invalid boolean value for '${key}' in config file ${file}: ${val}" ;;
        esac
        ;;
      host-prep-only|provision-only|doctor|list|destroy|resize-disk|verify-checksum|check-update|self-update|config|help|version)
        log_warn "Ignoring '${key}' in config file ${file}: mode flags are not read from the file; pass them on the command line." ;;
      *) log_warn "Unknown key '${key}' in config file ${file}; ignoring." ;;
    esac
  done < "$file"
}

# ============================================================================
# Smart Auto-Detection & Interactive Prompts (/dev/tty)
# ============================================================================

detect_default_ctid() {
  if command -v pvesh >/dev/null 2>&1; then
    local next_id=""
    next_id="$(pvesh get /cluster/nextid 2>/dev/null | tr -d '[:space:]' || true)"
    if [[ "$next_id" =~ ^[0-9]+$ ]]; then
      printf '%s\n' "$next_id"
      return 0
    fi
  fi
  printf '100\n'
}

detect_default_storage() {
  local content="$1"
  local fallback="$2"
  if command -v pvesm >/dev/null 2>&1; then
    local found=""
    found="$(pvesm status -content "$content" 2>/dev/null | awk 'NR>1 && $3 == "active" {print $1; exit}' || true)"
    if [[ -n "$found" ]]; then
      printf '%s\n' "$found"
      return 0
    fi
  fi
  printf '%s\n' "$fallback"
}

detect_default_bridge() {
  local br=""
  if command -v ip >/dev/null 2>&1; then
    br="$(ip -4 route show default 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="dev") {print $(i+1); exit}}' || true)"
    if [[ -n "$br" ]]; then
      if [[ -d "/sys/class/net/${br}/bridge" ]] || \
         { command -v ovs-vsctl >/dev/null 2>&1 && ovs-vsctl br-exists "$br" >/dev/null 2>&1; } || \
         [[ "$br" =~ ^(vmbr[0-9a-zA-Z_-]*|vnet[0-9a-zA-Z_-]*|br[0-9a-zA-Z_-]*)$ ]]; then
        printf '%s\n' "$br"
        return 0
      fi
    fi
  fi
  local -a br_dirs=()
  glob_matches br_dirs "/sys/class/net/*/bridge" "/sys/class/net/vmbr*"
  local net_dir="" found_br=""
  for net_dir in ${br_dirs[@]+"${br_dirs[@]}"}; do
    [[ -d "$net_dir" ]] || continue
    if [[ "$net_dir" == */bridge ]]; then
      found_br="$(basename "$(dirname "$net_dir")")"
    elif [[ -d "${net_dir}/bridge" ]]; then
      found_br="$(basename "$net_dir")"
    else
      continue
    fi
    break
  done
  if [[ -z "$found_br" ]] && command -v ovs-vsctl >/dev/null 2>&1; then
    found_br="$(ovs-vsctl list-br 2>/dev/null | head -n1 || true)"
  fi
  if [[ -n "$found_br" ]]; then
    printf '%s\n' "$found_br"
    return 0
  fi
  printf 'vmbr0\n'
}

is_valid_ssh_pubkey_line() {
  local line="${1%$'\r'}"
  [[ -n "$line" && ! "$line" =~ ^[[:space:]]*# ]] || return 1
  [[ "$line" =~ (^|[[:space:]])(ssh-(rsa|dss|ed25519)|ecdsa-sha2-nistp[0-9]+|sk-(ssh-ed25519|ecdsa-sha2-nistp256)@openssh\.com)(-cert-v01@openssh\.com)?[[:space:]]+[^[:space:]]+ ]]
}

file_has_ssh_pubkey() {
  local file="$1"
  [[ -r "$file" && -s "$file" ]] || return 1
  local line=""
  while IFS= read -r line || [[ -n "$line" ]]; do
    if is_valid_ssh_pubkey_line "$line"; then
      return 0
    fi
  done < "$file"
  return 1
}

detect_default_ssh_pubkey_file() {
  local candidate="" found_file=""
  for candidate in /root/.ssh/id_ed25519.pub /root/.ssh/id_rsa.pub /root/.ssh/authorized_keys; do
    if file_has_ssh_pubkey "$candidate"; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  local -a pub_files=()
  glob_matches pub_files "/root/.ssh/*.pub"
  for candidate in ${pub_files[@]+"${pub_files[@]}"}; do
    if file_has_ssh_pubkey "$candidate"; then
      found_file="$candidate"
      break
    fi
  done
  printf '%s\n' "$found_file"
}

detect_default_timezone() {
  local tz=""
  if command -v timedatectl >/dev/null 2>&1; then
    tz="$(timedatectl show -p Timezone --value 2>/dev/null | tr -d '[:space:]' || true)"
  fi
  if [[ -z "$tz" && -r /etc/timezone ]]; then
    tz="$(head -n1 /etc/timezone 2>/dev/null | tr -d '[:space:]' || true)"
  fi
  if [[ -z "$tz" && -L /etc/localtime ]]; then
    local target=""
    target="$(readlink -f /etc/localtime 2>/dev/null || true)"
    if [[ "$target" == */zoneinfo/* ]]; then
      tz="${target#*/zoneinfo/}"
    fi
  fi
  printf '%s\n' "${tz:-UTC}"
}

get_pci_kernel_driver() {
  local slot="${1:-}"
  [[ -n "$slot" ]] || return 1
  local drv=""
  if [[ -L "/sys/bus/pci/devices/${slot}/driver" ]]; then
    local drv_target=""
    drv_target="$(readlink -f "/sys/bus/pci/devices/${slot}/driver" 2>/dev/null || true)"
    if [[ -n "$drv_target" ]]; then
      drv="$(basename "$drv_target")"
    fi
  fi
  if [[ -z "$drv" ]] && command -v lspci >/dev/null 2>&1; then
    drv="$(lspci -k -s "$slot" 2>/dev/null | awk -F': ' '/Kernel driver in use:/ {print $2; exit}' || true)"
  fi
  drv="${drv//[[:space:]]/}"
  [[ -n "$drv" ]] || return 1
  printf '%s\n' "$drv"
}

# Fallback when lspci is missing (or found no GPU): identify the host GPU
# from the DRM render nodes. /sys/class/drm/renderD*/device/vendor holds
# the PCI vendor ID (0x10de NVIDIA, 0x8086 Intel, 0x1002 AMD). Only sets
# the vendor flags when the vendor is readable; a render node with an
# unreadable vendor leaves detection empty rather than guessing.
detect_gpus_via_drm() {
  local node="" vendor=""
  for node in /sys/class/drm/renderD*; do
    [[ -e "$node/device/vendor" ]] || continue
    vendor="$(tr -d '[:space:]' < "$node/device/vendor" 2>/dev/null || true)"
    case "${vendor,,}" in
      0x10de) DETECTED_NVIDIA=1 ;;
      0x8086) DETECTED_INTEL=1 ;;
      0x1002) DETECTED_AMD=1 ;;
      *) continue ;;
    esac
    DETECTED_GPU_COUNT=$((DETECTED_GPU_COUNT + 1))
    if [[ -z "$DETECTED_GPU_VENDOR" ]]; then
      case "${vendor,,}" in
        0x10de) DETECTED_GPU_VENDOR="nvidia" ;;
        0x8086) DETECTED_GPU_VENDOR="intel" ;;
        0x1002) DETECTED_GPU_VENDOR="amd" ;;
      esac
      DETECTED_GPU_DESC="$(basename "$node") (${DETECTED_GPU_VENDOR}, via /dev/dri — lspci not available)"
    fi
  done
  return 0
}

detect_gpus_via_lspci() {
  DETECTED_NVIDIA=0
  DETECTED_INTEL=0
  DETECTED_AMD=0
  DETECTED_GPU_COUNT=0
  DETECTED_INTEL_DRIVER=""
  DETECTED_GPU_DESC=""
  DETECTED_GPU_VENDOR=""

  if ! command -v lspci >/dev/null 2>&1; then
    detect_gpus_via_drm
    return 0
  fi

  local all_gpu_lines="" gpu_lines=""
  all_gpu_lines="$(lspci -Dnn 2>/dev/null | grep -iE '\[(0300|0302|0380)\]|VGA compatible controller|3D controller|Display controller' || true)"
  if [[ -n "$all_gpu_lines" ]]; then
    DETECTED_GPU_COUNT="$(wc -l <<< "$all_gpu_lines" | tr -d '[:space:]')"
  fi

  if [[ -n "$PCI_SLOT" ]]; then
    local query_slot="$PCI_SLOT"
    if [[ "$query_slot" =~ ^[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-9a-fA-F]$ ]]; then
      query_slot="0000:${query_slot}"
    fi
    if [[ "$query_slot" =~ ^[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-9a-fA-F]$ ]]; then
      gpu_lines="$(lspci -Dnn -s "$query_slot" 2>/dev/null || true)"
    fi
  else
    gpu_lines="$all_gpu_lines"
  fi

  if [[ -z "$gpu_lines" ]]; then
    # lspci ran but found no GPU-class device; the DRM render nodes may
    # still see one (e.g. a device lspci's class filter missed). Only
    # when no explicit PCI slot scopes the search.
    if [[ -z "$PCI_SLOT" ]]; then
      detect_gpus_via_drm
    fi
    return 0
  fi

  if grep -qiE '(^|[^[:alnum:]])NVIDIA([^[:alnum:]]|$)|\[10de:' <<< "$gpu_lines"; then
    DETECTED_NVIDIA=1
  fi
  if grep -qiE '(^|[^[:alnum:]])Intel([^[:alnum:]]|$)|\[8086:' <<< "$gpu_lines"; then
    DETECTED_INTEL=1
  fi
  if grep -qiE '(^|[^[:alnum:]])(AMD|ATI)([^[:alnum:]]|$)|Advanced Micro Devices|\[1002:' <<< "$gpu_lines"; then
    DETECTED_AMD=1
  fi

  if (( DETECTED_INTEL )); then
    local intel_slot="" kdrv=""
    intel_slot="$(awk '/Intel|\[8086:/ {print $1; exit}' <<< "$gpu_lines" || true)"
    kdrv="$(get_pci_kernel_driver "$intel_slot" || true)"
    if [[ -z "$kdrv" ]]; then
      kdrv="$(lspci -k 2>/dev/null | awk '
        /(VGA|3D|Display).*Intel/ { in_intel=1; next }
        /^[^[:space:]]/ { in_intel=0 }
        in_intel && /Kernel driver in use:/ { sub(/^.*Kernel driver in use:[[:space:]]*/, ""); print; exit }
      ' || true)"
    fi
    DETECTED_INTEL_DRIVER="${kdrv//[[:space:]]/}"
  fi

  # Preferred device for reporting: on a multi-GPU host, the first discrete
  # GPU wins (a "3D controller" or a dGPU name scores above an integrated
  # one); ties fall to the first lspci line. The passthrough wiring still
  # uses all detected vendors for --gpu auto — this only picks which card
  # the log lines name.
  if [[ -n "$gpu_lines" ]]; then
    local best_score=-99 best_line="" best_vendor=""
    local line="" lvendor="" lscore=0
    while IFS= read -r line; do
      [[ -n "$line" ]] || continue
      lvendor=""
      case "$line" in
        *"[10de:"*|*"NVIDIA"*) lvendor="nvidia" ;;
        *"[8086:"*|*"Intel"*) lvendor="intel" ;;
        *"[1002:"*|*"AMD"*|*"Advanced Micro Devices"*) lvendor="amd" ;;
      esac
      [[ -n "$lvendor" ]] || continue
      lscore=0
      [[ "$line" == *"3D controller"* ]] && lscore=$((lscore + 2))
      [[ "$line" =~ (GeForce|RTX|Quadro|Arc|Radeon\ RX|Radeon\ Pro|Navi) ]] && lscore=$((lscore + 2))
      [[ "$line" =~ (UHD|Iris\ Xe|HD\ Graphics) ]] && lscore=$((lscore - 1))
      if (( lscore > best_score )); then
        best_score="$lscore"; best_line="$line"; best_vendor="$lvendor"
      fi
    done <<< "$gpu_lines"
    if [[ -n "$best_line" ]]; then
      DETECTED_GPU_VENDOR="$best_vendor"
      DETECTED_GPU_DESC="${best_line##*\]: }"
    fi
  fi
  return 0
}

resolve_effective_gpus() {
  DO_NVIDIA=0
  DO_INTEL=0
  DO_AMD=0

  case "$GPU_MODE" in
    auto)
      DO_NVIDIA="$DETECTED_NVIDIA"
      DO_INTEL="$DETECTED_INTEL"
      DO_AMD="$DETECTED_AMD"
      ;;
    all) DO_NVIDIA=1; DO_INTEL=1; DO_AMD=1 ;;
    nvidia) DO_NVIDIA=1 ;;
    intel) DO_INTEL=1 ;;
    amd) DO_AMD=1 ;;
    none) ;;
  esac
  # NVIDIA driver mismatch (validate_nvidia_driver_match): proceed CPU-only
  # — no NVIDIA host prep, no NVIDIA passthrough, no NVIDIA payload setup.
  if (( GPU_DRIVER_DEGRADED )); then
    DO_NVIDIA=0
  fi
  GPUS_RESOLVED=1
}

detect_host_prep_status() {
  HOST_PREP_NEEDED=0
  if [[ ! -f /etc/modules-load.d/media-lxc-net.conf || ! -f /etc/sysctl.d/99-media-lxc.conf ]]; then
    HOST_PREP_NEEDED=1
  fi
  if (( DO_NVIDIA )) && [[ ! -f /etc/systemd/system/nvidia-lxc-prestart.service || ! -f /etc/udev/rules.d/70-nvidia-lxc.rules || ! -r "${HOST_NVIDIA_PROC_VERSION_FILE:-/proc/driver/nvidia/version}" ]]; then
    HOST_PREP_NEEDED=1
  fi
  if (( DO_INTEL )); then
    if command -v dpkg-query >/dev/null 2>&1; then
      if ! dpkg-query -W -f='${Status}\n' intel-gpu-tools 2>/dev/null | grep -qE '^(install|hold) ok installed$'; then
        HOST_PREP_NEEDED=1
      fi
    elif ! command -v intel_gpu_top >/dev/null 2>&1; then
      HOST_PREP_NEEDED=1
    fi
  fi
  if (( WITH_WOLF_INPUT )) && [[ ! -f /etc/udev/rules.d/85-wolf-virtual-inputs.rules ]]; then
    HOST_PREP_NEEDED=1
  fi
  return 0
}

check_zeroconf_collision() {
  if (( ! WITH_ZEROCONF || HOST_PREP_ONLY || DOCTOR_MODE || PROVISION_ONLY || LIST_MODE || DESTROY_MODE )); then
    return 0
  fi
  local existing_ip=""
  if command -v avahi-resolve >/dev/null 2>&1; then
    if command -v timeout >/dev/null 2>&1; then
      existing_ip="$(timeout 2 avahi-resolve -n -4 docktun.local 2>/dev/null | awk '{print $2; exit}' || true)"
    else
      existing_ip="$(avahi-resolve -n -4 docktun.local 2>/dev/null | awk '{print $2; exit}' || true)"
    fi
  elif command -v getent >/dev/null 2>&1; then
    existing_ip="$(getent hosts docktun.local 2>/dev/null | awk '{print $1; exit}' || true)"
  fi
  if [[ -n "$existing_ip" ]]; then
    log_warn "docktun.local already responds on this LAN (${existing_ip}). For a secondary LXC, pass --no-zeroconf to avoid mDNS collisions."
  fi
  return 0
}

resolve_run_host_prep() {
  if [[ "$SKIP_HOST_PREP" == "1" || "$PROVISION_ONLY" == "1" || "$DOCTOR_MODE" == "1" || "$LIST_MODE" == "1" || "$DESTROY_MODE" == "1" ]]; then
    RUN_HOST_PREP=0
  elif [[ "$HOST_PREP_ONLY" == "1" || "$HOST_PREP_NEEDED" == "1" ]]; then
    RUN_HOST_PREP=1
  else
    RUN_HOST_PREP=0
  fi
}

auto_detect_defaults() {
  detect_os || true
  detect_pve_version || true
  detect_gpus_via_lspci
  resolve_effective_gpus

  if [[ -z "$CTID" ]]; then
    CTID="$(detect_default_ctid)"
  fi
  if [[ -z "$STORAGE" ]]; then
    STORAGE="$(detect_default_storage rootdir local-lvm)"
  fi
  if [[ -z "$TEMPLATE_STORAGE" ]]; then
    TEMPLATE_STORAGE="$(detect_default_storage vztmpl local)"
  fi
  if [[ -z "$BRIDGE" ]]; then
    BRIDGE="$(detect_default_bridge)"
  fi
  if [[ -z "$AIO_TIMEZONE" ]]; then
    AIO_TIMEZONE="$(detect_default_timezone)"
  fi
  if [[ -z "$SSH_PUBKEY_FILE" && -z "$SSH_PUBKEY" ]]; then
    SSH_PUBKEY_FILE="$(detect_default_ssh_pubkey_file)"
  fi
  check_zeroconf_collision
  detect_host_prep_status
  resolve_run_host_prep
}

# --- Interactive wizard helpers -------------------------------------------
# The wizard is the default human path: it runs when --non-interactive was
# NOT given and a terminal is available. Flags (or --config) override
# prompts — anything already set is never re-asked. Every prompt shows
# the current default in brackets; Enter accepts it. All prompts read
# from /dev/tty so the wizard also works when the script is piped in
# (the installer reattaches stdin to /dev/tty first).

wizard_mark_given() { WIZARD_GIVEN["$1"]=1; }
wizard_was_given() { [[ -n "${WIZARD_GIVEN[$1]:-}" ]]; }

# wizard_choice <prompt> <default-index> <label...> — print a numbered
# menu to stderr, read a choice from /dev/tty, print the chosen 1-based
# index to stdout (so callers can capture it). Enter accepts the default.
wizard_choice() {
  local prompt="$1" default="$2"
  shift 2
  local -a labels=("$@")
  local i="" ans=""
  printf '%s\n' "$prompt" >&2
  for (( i=0; i<${#labels[@]}; i++ )); do
    printf '  %d) %s\n' "$((i+1))" "${labels[$i]}" >&2
  done
  while true; do
    read -r -p "Choice [${default}]: " ans </dev/tty || die "Input aborted (EOF)."
    [[ -z "$ans" ]] && ans="$default"
    if [[ "$ans" =~ ^[0-9]+$ ]] && (( 10#$ans >= 1 && 10#$ans <= ${#labels[@]} )); then
      printf '%s\n' "$((10#$ans))"
      return 0
    fi
    log_warn "Please enter a number 1-${#labels[@]} (Enter = ${default})."
  done
}

# wizard_run_editor <file> — open $EDITOR (default nano, fallback vi) on
# the terminal and wait for it to exit. Returns the editor's exit status.
wizard_run_editor() {
  local file="$1" editor="${EDITOR:-}"
  local -a editor_cmd=()
  if [[ -n "$editor" ]]; then
    if command -v "$editor" >/dev/null 2>&1; then
      editor_cmd=("$editor")
    else
      read -r -a editor_cmd <<< "$editor"
      if (( ${#editor_cmd[@]} == 0 )) || ! command -v "${editor_cmd[0]}" >/dev/null 2>&1; then
        log_warn "Editor '${editor}' not found; trying nano, then vi."
        editor_cmd=()
      fi
    fi
  fi
  if (( ${#editor_cmd[@]} == 0 )); then
    if command -v nano >/dev/null 2>&1; then editor_cmd=("nano");
    elif command -v vi >/dev/null 2>&1; then editor_cmd=("vi");
    else log_error "No editor found (set \$EDITOR, or install nano/vi)."; return 1; fi
  fi
  log_info "Opening ${file} in ${editor_cmd[*]} (save and exit to continue)..."
  if has_controlling_tty; then
    "${editor_cmd[@]}" "$file" </dev/tty >/dev/tty 2>&1
  else
    "${editor_cmd[@]}" "$file"
  fi
}

# json_quote <value> — print the value as a JSON string literal. Reads
# from stdin (never argv) so secrets never appear in a process list.
# Needs python3, same as --aio-indexers-file validation.
json_quote() {
  printf '%s' "$1" | python3 -c 'import sys,json; sys.stdout.write(json.dumps(sys.stdin.read()))'
}

prompt_val() {
  local var_name="${1:?prompt_val requires variable name}"
  local prompt_text="${2:?prompt_val requires prompt text}"
  local default_val="${3:-}"
  local is_secret="${4:-0}"

  local current_val="${!var_name:-}"
  local effective_default="${current_val:-$default_val}"

  if [[ "${NON_INTERACTIVE:-0}" == "1" ]]; then
    printf -v "$var_name" '%s' "$effective_default"
    return 0
  fi

  local display_prompt="$prompt_text"
  if [[ -n "$effective_default" ]]; then
    if [[ "$is_secret" == "1" ]]; then
      display_prompt="${prompt_text} [****]: "
    else
      display_prompt="${prompt_text} [${effective_default}]: "
    fi
  else
    display_prompt="${prompt_text}: "
  fi

  local input=""
  if [[ "$is_secret" == "1" ]]; then
    read -r -s -p "$display_prompt" input </dev/tty || die "Input aborted (EOF)."
    printf '\n' >&2
  else
    read -r -p "$display_prompt" input </dev/tty || die "Input aborted (EOF)."
  fi

  if [[ -z "$input" ]]; then
    input="$effective_default"
  fi
  printf -v "$var_name" '%s' "$input"
}

prompt_yn() {
  local prompt_text="${1:?prompt_yn requires prompt text}"
  local default_yn="${2:-n}"
  default_yn="${default_yn,,}"

  if [[ "${NON_INTERACTIVE:-0}" == "1" ]]; then
    case "$default_yn" in
      y|yes|1|true) return 0 ;;
      *) return 1 ;;
    esac
  fi

  local hint="[y/N]"
  if [[ "$default_yn" == "y" || "$default_yn" == "yes" ]]; then
    hint="[Y/n]"
  fi

  local ans=""
  while true; do
    read -r -p "${prompt_text} ${hint}: " ans </dev/tty || die "Input aborted (EOF)."
    ans="${ans,,}"
    if [[ -z "$ans" ]]; then
      ans="$default_yn"
    fi
    case "$ans" in
      y|yes) return 0 ;;
      n|no) return 1 ;;
      *) log_warn "Please answer 'y' or 'n'." ;;
    esac
  done
}

print_summary_banner() {
  local pve_str="${PVE_MAJOR:-?}.${PVE_MINOR:-?}"
  local host_prep_str="skip (already configured)"
  if [[ "$SKIP_HOST_PREP" == "1" ]]; then
    host_prep_str="skipped (--skip-host-prep)"
  elif [[ "$RUN_HOST_PREP" == "1" ]]; then
    host_prep_str="will run (needed)"
  fi

  local gpu_desc="none"
  local -a gpu_parts=()
  (( DO_NVIDIA )) && gpu_parts+=("NVIDIA")
  (( DO_INTEL )) && gpu_parts+=("Intel${DETECTED_INTEL_DRIVER:+ (${DETECTED_INTEL_DRIVER})}")
  (( DO_AMD )) && gpu_parts+=("AMD")
  if [[ "${#gpu_parts[@]}" -gt 0 ]]; then
    gpu_desc="${gpu_parts[*]}"
  fi
  if (( GPU_DRIVER_DEGRADED )); then
    if [[ "$gpu_desc" == "none" ]]; then
      if [[ -n "$HOST_NVIDIA_DRIVER_VERSION" ]]; then
        gpu_desc="CPU-only (NVIDIA driver ${HOST_NVIDIA_DRIVER_VERSION} has no matching userspace)"
      else
        gpu_desc="CPU-only (no NVIDIA driver version could be read)"
      fi
    else
      gpu_desc+=" (NVIDIA CPU-only: driver ${HOST_NVIDIA_DRIVER_VERSION:-unknown} has no matching userspace)"
    fi
  fi

  local ssh_desc="NONE (PasswordAuthentication fallback)"
  if [[ -n "$SSH_PUBKEY" ]]; then
    ssh_desc="inline key"
  elif [[ -n "$SSH_PUBKEY_FILE" ]]; then
    ssh_desc="${SSH_PUBKEY_FILE}"
  fi

  local mdns_desc="disabled (port 80 free)"
  if (( WITH_ZEROCONF )); then
    mdns_desc="enabled (http://docktun.local)"
  fi
  local wolf_desc="off"
  if (( WITH_WOLF_INPUT )); then
    wolf_desc="on (uinput/uhid)"
  fi

  printf '%s=== proxmox-lxc.sh v%s ===%s\n' "${_CLR_BOLD}${_CLR_CYAN}" "${SCRIPT_VERSION}" "${_CLR_RESET}"
  printf '\n%s=== Auto-Detected Configuration Summary ===%s\n' "${_CLR_BOLD}${_CLR_CYAN}" "${_CLR_RESET}"
  printf '  Host          : PVE %s (%s %s), Host Prep: %s\n' \
    "$pve_str" "${OS_ID:-unknown}" "${OS_CODENAME:-unknown}" "$host_prep_str"
  if [[ "$HOST_PREP_ONLY" != "1" ]]; then
    if (( PROVISION_ONLY )); then
      printf '  Mode          : Update / re-provision existing LXC (CTID=%s, Hostname=%s)\n' "$CTID" "$HOSTNAME"
    else
      printf '  LXC Container : CTID=%s, Hostname=%s, OS=%s, TZ=%s\n' "$CTID" "$HOSTNAME" "$OS_CHOICE" "${AIO_TIMEZONE:-UTC}"
      local shm_note=""
      if [[ "$MEMORY" =~ ^[0-9]+$ ]] && (( 10#$MEMORY < 1024 )); then
        shm_note=" (WARN: /dev/shm < 512 MiB)"
      fi
      printf '  Compute/Disk  : %s cores, %s MiB RAM%s, %s MiB swap, %s GiB (%s / tpl:%s)%s\n' \
        "$CORES" "$MEMORY" "$shm_note" "$SWAP" "$DISK" "$STORAGE" "$TEMPLATE_STORAGE" "${STARTUP_SPEC:+ startup=${STARTUP_SPEC}}"
      local gw_display=""
      if [[ "${IP_ADDR,,}" != "dhcp" && -n "$GW_ADDR" ]]; then
        gw_display=" gw=${GW_ADDR}"
      fi
      printf '  Network       : bridge=%s%s%s, ip=%s%s, dns=%s\n' \
        "$BRIDGE" "${VLAN_TAG:+ vlan=${VLAN_TAG}}" "${MTU_BYTES:+ mtu=${MTU_BYTES}}" "$IP_ADDR" "$gw_display" "$DNS_ADDR"
      printf '  Security      : admin=%s, ssh=%s, AppArmor=%s\n' \
        "$ADMIN_USER" "$ssh_desc" "$( (( ALLOW_UNCONFINED_APPARMOR )) && echo 'unconfined (opt-in)' || echo 'confined (default)' )"
      printf '  GPU & Extras  : mode=%s (%s)%s, wolf=%s, fuse=%s\n' \
        "$GPU_MODE" "$gpu_desc" "${PCI_SLOT:+ slot=${PCI_SLOT}}" "$wolf_desc" "$WITH_FUSE"
    fi
    local anime_desc="off"
    case "${AIO_ANIME,,}" in
      1|yes|true|on) anime_desc="on" ;;
    esac
    printf '  DockTun / AIO : port=%s, mDNS=%s, dir=%s, domain=%s%s%s anime=%s\n' \
      "$DOCKTUN_PORT" "$mdns_desc" "$DOCKTUN_DIR" "$AIO_DOMAIN" "${AIO_COMPOSE_FILE:+ compose=${AIO_COMPOSE_FILE}}" "${AIO_REPO_URL:+ repo=${AIO_REPO_URL}${AIO_REPO_BRANCH:+ (${AIO_REPO_BRANCH})}}" "$anime_desc"
    local aio_opts=""
    [[ -n "$DOCKER_DATA_DIR" ]] && aio_opts+="docker-data-dir=${DOCKER_DATA_DIR} "
    (( AIO_BACKUP )) && aio_opts+="backup=daily "
    if (( AIO_UP )); then aio_opts+="auto-start=on "; else aio_opts+="auto-start=off "; fi
    [[ -n "$AIO_ENV_FILE" ]] && aio_opts+="aio-env-file=${AIO_ENV_FILE} "
    [[ -n "$AIO_INDEXERS_FILE" ]] && aio_opts+="aio-indexers-file=${AIO_INDEXERS_FILE} "
    (( STRICT )) && aio_opts+="strict "
    [[ -n "$aio_opts" ]] && printf '  AIO Options   : %s\n' "${aio_opts% }"
  fi
  printf '%s===========================================%s\n\n' "${_CLR_BOLD}${_CLR_CYAN}" "${_CLR_RESET}"
}

# Private files must be private at creation, not only after chmod. Refuse
# existing paths (including symlinks) rather than overwrite saved credentials.
wizard_write_private_file() (
  umask 077
  set -o noclobber
  cat > "$1"
)

# wizard_write_keys_template <file> — write a commented KEY=value
# template with the real key names the stack uses (from .env.example).
# Everything is commented out: uncomment the keys you have and fill in
# the value after '='. Written 0600 (it will hold secrets once edited).
wizard_write_keys_template() {
  local file="$1"
  wizard_write_private_file "$file" <<'WIZ_KEYS_EOF' || return 1
# AIOStreams keys file — created by proxmox-lxc.sh (interactive wizard).
# Uncomment the keys you have and fill in the value after '='.
# Lines left commented, or with an empty value, are ignored.
# Only key names are ever printed by the script — never values.
# Delete this file from the host after the run if you no longer need it here.
#
# Debrid services (uncomment the ones you use):
#REALDEBRID_API_KEY=
#PREMIUMIZE_API_KEY=
#ALLDEBRID_API_KEY=
#TORBOX_API_KEY=
#DEBRIDLINK_API_KEY=
#OFFCLOUD_API_KEY=
#SEEDR_API_KEY=
#EASYNEWS_USER=
#EASYNEWS_PASSWORD=
#
# Usenet — primary server (uncomment to enable Usenet):
#USENET_ENABLED=true
#USENET_HOST=
#USENET_PORT=563
#USENET_SSL=true
#USENET_USER=
#USENET_PASS=
#USENET_CONNECTIONS=10
#
# First NZB indexer (further indexers go in the indexers file):
#NZB_INDEXER_URL=
#NZB_INDEXER_API_KEY=
#
# Metadata, posters, tracking:
#RPDB_API_KEY=
#TMDB_API_KEY=
#TVDB_API_KEY=
#FANART_API_KEY=
#MDBLIST_API_KEY=
#TRAKT_CLIENT_ID=
#TRAKT_CLIENT_SECRET=
#
# Subtitles:
#OPENSUBTITLES_API_KEY=
#SUBDL_API_KEY=
#SUBSOURCE_API_KEY=
#WYZIE_API_KEY=
#
# AI:
#GEMINI_API_KEY=
WIZ_KEYS_EOF
  chmod 0600 "$file" || true
}

# wizard_write_indexers_template <file> — write an example
# --aio-indexers-file JSON with one example indexer and one example
# server. The secrets are EMPTY on purpose: the converter rejects empty
# API keys/passwords, so an unedited template can never slip through —
# the wizard re-offers the choices until every entry is filled in.
# Written 0600.
wizard_write_indexers_template() {
  local file="$1"
  wizard_write_private_file "$file" <<'WIZ_IDX_EOF' || return 1
{
  "indexers": [
    {"url": "https://indexer.example.com", "apiKey": ""}
  ],
  "servers": [
    {"host": "news.example.com", "port": 563, "username": "user", "password": "", "tls": true, "connections": 10, "backupOnly": false}
  ]
}
WIZ_IDX_EOF
  chmod 0600 "$file" || true
}

# wizard_validate_indexers_file <file> — validate an indexers file the
# wizard just wrote or found, using the same converter as
# validate_aio_indexers_file (but without touching the staging state
# validate_inputs sets up later). Sets WIZARD_INDEXERS_SUMMARY on
# success; prints the converter's error on failure. Returns 0/1.
wizard_validate_indexers_file() {
  local file="$1" staging="" err_file="" conv_out="" err_msg=""
  [[ -r "$file" && -s "$file" ]] || { log_error "--aio-indexers-file not readable or empty: ${file}"; return 1; }
  host_mktemp staging || die "Cannot create temp file for --aio-indexers-file"
  chmod 0600 "$staging"
  host_mktemp err_file || die "Cannot create temp file for --aio-indexers-file"
  if ! conv_out="$(aio_indexers_file_convert "$file" "$staging" 2>"$err_file")"; then
    err_msg="$(cat "$err_file" 2>/dev/null || true)"
    rm -f "$staging" "$err_file"
    log_error "--aio-indexers-file ${file}: ${err_msg:-validation failed}"
    return 1
  fi
  rm -f "$staging" "$err_file"
  WIZARD_INDEXERS_SUMMARY="$(printf '%s' "$conv_out" | sed -n 's/^SUMMARY=//p' | head -n1)"
  return 0
}

# wizard_keys_usenet_hint <file> — warn when a keys file sets a primary
# Usenet host without enabling Usenet (the extra indexers/servers from
# --aio-indexers-file only apply when Usenet is enabled).
wizard_keys_usenet_hint() {
  local file="$1"
  if grep -qE '^[[:space:]]*USENET_HOST=' "$file" 2>/dev/null && ! grep -qE "^[[:space:]]*USENET_ENABLED=['\"]?true(['\"]|[[:space:]]|$)" "$file" 2>/dev/null; then
    log_warn "USENET_HOST is set but USENET_ENABLED=true is not — Usenet (and any extra servers/indexers) will not apply until Usenet is enabled (uncomment USENET_ENABLED=true or enable it in the portal)."
  fi
}

# wizard_prompt_gpu — ask for the GPU mode, showing what was detected.
# A choice that contradicts a detected card is re-asked; when nothing
# was detected the choice is warned about once and accepted (detection
# can be blind on some hosts — validate_inputs still has the final say).
wizard_prompt_gpu() {
  local desc="no GPU found" input=""
  [[ -n "$DETECTED_GPU_DESC" ]] && desc="$DETECTED_GPU_DESC"
  while true; do
    read -r -p "Shared GPU mode (auto|nvidia|intel|amd|all|none) [auto (detected: ${desc})]: " input </dev/tty || die "Input aborted (EOF)."
    input="${input,,}"
    input="${input#"${input%%[![:space:]]*}"}"
    input="${input%"${input##*[![:space:]]}"}"
    [[ -z "$input" ]] && input="auto"
    case "$input" in
      auto|nvidia|intel|amd|all|none) ;;
      *) log_warn "Please enter auto, nvidia, intel, amd, all, or none."; continue ;;
    esac
    if [[ "$input" != "auto" && "$input" != "all" && "$input" != "none" && -n "${DETECTED_GPU_VENDOR:-}" && "$input" != "$DETECTED_GPU_VENDOR" ]]; then
      log_warn "The detected GPU is ${DETECTED_GPU_VENDOR} (${desc}); '${input}' does not match it. Choose 'auto' to use the detected GPU, or 'none' for CPU-only."
      continue
    fi
    if [[ "$input" != "auto" && "$input" != "all" && "$input" != "none" && -z "${DETECTED_GPU_VENDOR:-}" ]]; then
      log_warn "No GPU was detected on this host; '${input}' may fail validation later. Use 'auto' or 'none' unless you know the card is present."
    fi
    GPU_MODE="$input"
    break
  done
  detect_gpus_via_lspci
  resolve_effective_gpus
}

# wizard_prompt_disk — prompt for the root disk size (GiB), re-asking
# until it validates. Also used by the storage preflight retry, so the
# user can shrink the disk instead of picking another storage.
wizard_prompt_disk() {
  local _disk_default="$DISK"
  while true; do
    prompt_val DISK "Root disk (GiB)" "$DISK"
    if [[ "$DISK" =~ ^[1-9][0-9]*$ ]] && (( 10#$DISK >= 4 )); then
      break
    fi
    log_warn "Invalid disk '${DISK}' (must be an integer >= 4 GiB)."
    DISK="$_disk_default"
  done
}

# wizard_prompt_storage — list rootdir-capable storages with free space
# and let the user pick one. The wizard used to never ask, so a host
# whose default storage was full was a dead end at the preflight.
# Defaults to the auto-detected STORAGE. Skipped when --storage was
# given (unless forced, e.g. by the storage preflight retry), and when
# pvesm is absent (off-host/test) the auto-detected value stands. With
# fewer than two rootdir storages there is nothing to choose.
wizard_prompt_storage() {
  local force="${1:-}"
  if [[ "$force" != "force" ]] && wizard_was_given storage; then
    return 0
  fi
  if ! command -v pvesm >/dev/null 2>&1; then
    return 0
  fi
  local -a names=() labels=()
  local line="" name="" status="" avail_kb="" avail_gib=""
  while IFS= read -r line; do
    [[ -z "$line" ]] && continue
    read -r name _ status _ _ avail_kb _ <<< "$line"
    [[ "$status" == "active" ]] || continue
    [[ "$avail_kb" =~ ^[0-9]+$ ]] || continue
    avail_gib=$(( avail_kb / 1024 / 1024 ))
    names+=("$name")
    labels+=("${name} (${avail_gib} GiB free)")
  done < <(pvesm status -content rootdir 2>/dev/null | tail -n +2)
  if (( ${#names[@]} < 2 )); then
    if [[ "$force" == "force" ]]; then
      log_warn "Only one rootdir storage is available; pick a smaller disk or abort."
    fi
    return 0
  fi
  local default_idx=1 i=""
  for (( i=0; i<${#names[@]}; i++ )); do
    if [[ "${names[$i]}" == "$STORAGE" ]]; then
      default_idx=$((i+1))
      break
    fi
  done
  local choice=""
  choice="$(wizard_choice "Rootfs storage (free space shown; default is the auto-detected one):" "$default_idx" "${labels[@]}")"
  STORAGE="${names[$((choice-1))]}"
}

# wizard_prompt_gateway — prompt for the IPv4 gateway until it validates.
wizard_prompt_gateway() {
  local gw=""
  while true; do
    read -r -p "IPv4 gateway: " gw </dev/tty || die "Input aborted (EOF)."
    if is_valid_ipv4 "$gw"; then
      GW_ADDR="$gw"
      return 0
    fi
    log_warn "Not a valid IPv4 address."
  done
}

# wizard_prompt_network — DHCP (default) or static. A static choice
# prompts for the CIDR (validated) and then the gateway. When --ip was
# given on the command line, only a missing gateway is prompted for.
wizard_prompt_network() {
  if wizard_was_given ip; then
    if [[ "${IP_ADDR,,}" != "dhcp" ]] && ! wizard_was_given gw; then
      wizard_prompt_gateway
    fi
    return 0
  fi
  local choice="" cidr=""
  while true; do
    read -r -p "Network [dhcp|static] [dhcp]: " choice </dev/tty || die "Input aborted (EOF)."
    choice="${choice,,}"
    choice="${choice#"${choice%%[![:space:]]*}"}"
    choice="${choice%"${choice##*[![:space:]]}"}"
    case "$choice" in
      ""|dhcp)
        IP_ADDR="dhcp"
        GW_ADDR=""
        return 0
        ;;
      static)
        break
        ;;
      *)
        log_warn "Please enter 'dhcp' or 'static'."
        ;;
    esac
  done
  while true; do
    read -r -p "Static IPv4 CIDR (e.g. 192.168.1.50/24): " cidr </dev/tty || die "Input aborted (EOF)."
    if is_valid_ipv4_cidr "$cidr"; then
      IP_ADDR="$cidr"
      break
    fi
    log_warn "Not a valid IPv4 CIDR (e.g. 192.168.1.50/24)."
  done
  wizard_prompt_gateway
}

# wizard_prompt_bridge — list the host's bridges and let the user pick
# one. The first bridge is not always the right one (a management bridge
# vs a LAN bridge), so the wizard asks instead of silently taking the
# auto-detected one. Defaults to the auto-detected BRIDGE. Skipped when
# --bridge was given; with zero or one bridge there is nothing to
# choose (a single bridge is used as-is).
wizard_prompt_bridge() {
  if wizard_was_given bridge; then
    return 0
  fi
  local -a br_dirs=() bridges=()
  glob_matches br_dirs "/sys/class/net/*/bridge" "/sys/class/net/vmbr*"
  local net_dir="" br=""
  for net_dir in ${br_dirs[@]+"${br_dirs[@]}"}; do
    [[ -d "$net_dir" ]] || continue
    if [[ "$net_dir" == */bridge ]]; then
      br="$(basename "$(dirname "$net_dir")")"
    elif [[ -d "${net_dir}/bridge" ]]; then
      br="$(basename "$net_dir")"
    else
      continue
    fi
    [[ " ${bridges[*]} " == *" ${br} "* ]] || bridges+=("$br")
  done
  if (( ${#bridges[@]} < 2 )); then
    if (( ${#bridges[@]} == 1 )); then
      BRIDGE="${bridges[0]}"
    fi
    return 0
  fi
  local default_idx=1 i=""
  for (( i=0; i<${#bridges[@]}; i++ )); do
    if [[ "${bridges[$i]}" == "$BRIDGE" ]]; then
      default_idx=$((i+1))
      break
    fi
  done
  local choice=""
  choice="$(wizard_choice "Network bridge (the first bridge is not always the right one):" "$default_idx" "${bridges[@]}")"
  BRIDGE="${bridges[$((choice-1))]}"
}

# wizard_prompt_domain — Enter leaves the aio.example.com placeholder,
# which the script derives from the LXC IP later.
wizard_prompt_domain() {
  local input=""
  read -r -p "Domain (Enter = derive from LXC IP) [derived from LXC IP]: " input </dev/tty || die "Input aborted (EOF)."
  input="${input#"${input%%[![:space:]]*}"}"
  input="${input%"${input##*[![:space:]]}"}"
  if [[ -n "$input" ]]; then
    AIO_DOMAIN="$input"
  fi
}

# wizard_prompt_repo — ask for the AIOStreams repo to deploy. Enter
# accepts the default (this repo); 'none' skips deploying a stack, so a
# wizard-only run no longer silently provisions an empty LXC. An invalid
# URL re-prompts instead of dying (validate_aio_repo_opts still dies on
# a bad --aio-repo flag, with the same rules).
wizard_prompt_repo() {
  local input="" default_repo="https://github.com/oOflyeyesOo/AIOStreams-All-Local"
  while true; do
    read -r -p "AIOStreams repo URL (Enter = default, 'none' = skip) [${default_repo}]: " input </dev/tty || die "Input aborted (EOF)."
    input="${input#"${input%%[![:space:]]*}"}"
    input="${input%"${input##*[![:space:]]}"}"
    case "${input,,}" in
      "")
        AIO_REPO_URL="$default_repo"
        return 0
        ;;
      none|skip|no)
        AIO_REPO_URL=""
        log_info "No AIOStreams repo — the stack will not be deployed (add --aio-repo later or deploy via the portal)."
        return 0
        ;;
      *)
        if [[ "$input" == -* || "$input" =~ [[:space:][:cntrl:]] ]] || ! is_valid_aio_repo_url "$input"; then
          log_warn "Invalid repo URL '${input}' (expected a safe https://, ssh://, or user@host:path Git URL)."
          continue
        fi
        AIO_REPO_URL="$input"
        return 0
        ;;
    esac
  done
}

# Guided dotenv values must roundtrip through both Compose and the portal.
# wizard_key_present <key> — true when the key is already in the file
# being extended (WIZARD_EXISTING_KEYS, a local of
# wizard_build_keys_file, visible here through Bash dynamic scope).
# Safe to call when no file is being extended: an unset or empty list
# means "not present".
wizard_key_present() {
  local k=""
  for k in ${WIZARD_EXISTING_KEYS[@]+"${WIZARD_EXISTING_KEYS[@]}"}; do
    [[ "$k" == "$1" ]] && return 0
  done
  return 1
}

# WIZARD_KEY_LINES is local to wizard_build_keys_file (Bash dynamic scope).
wizard_keys_add() {
  local key="$1" value="$2"
  [[ -n "$value" ]] || return 0
  [[ "$key" =~ ^[A-Z][A-Z0-9_]*$ ]] || return 1
  # Never duplicate a key: skip keys already in the file being extended
  # or already added in this session. The prompt layer skips them too;
  # this is the safety net for direct callers like the Usenet block.
  if wizard_key_present "$key"; then
    return 0
  fi
  local existing=""
  for existing in ${WIZARD_KEY_LINES[@]+"${WIZARD_KEY_LINES[@]}"}; do
    [[ "$existing" == "${key}="* ]] && return 0
  done
  if [[ "$value" == *"'"* || "$value" == *'\'* || "$value" == *[[:cntrl:]]* || "$value" == '"'* || "$value" == *'"' ]]; then
    log_warn "This credential contains quoting or control characters unsupported by guided dotenv entry. Leave it blank and configure it in the portal instead."
    return 1
  fi
  WIZARD_KEY_LINES+=("${key}='${value}'")
}

wizard_keys_prompt() {
  local key="$1" label="$2" default="${3:-}" secret="${4:-1}" entry=""
  if wizard_key_present "$key"; then
    return 0
  fi
  while true; do
    entry=""
    prompt_val entry "$label (Enter = ${default:-skip})" "$default" "$secret"
    if wizard_keys_add "$key" "$entry"; then break; fi
  done
}

wizard_keys_group() {
  local label="$1" spec="" missing=0
  shift
  for spec in "$@"; do
    wizard_key_present "${spec%%:*}" || { missing=1; break; }
  done
  (( missing )) || return 0
  prompt_yn "Add ${label}?" "n" || return 0
  for spec in "$@"; do wizard_keys_prompt "${spec%%:*}" "${spec#*:}"; done
}

# wizard_build_keys_file <file> — prompt for credentials group by group
# (debrid, metadata/posters, subtitles, Trakt, Gemini, Easynews, primary
# Usenet, first NZB indexer), one key at a time, hidden input for
# secrets. Works for a new file or an existing one: keys already present
# in an existing file are skipped, never re-prompted or duplicated, and
# new entries are appended, preserving the existing content byte-for-byte
# with the file kept at mode 0600. Returns 0 when at least one new entry
# was written, 1 when nothing new was entered (so the caller re-offers
# the menu). Never follows symlinks.
wizard_build_keys_file() {
  local file="$1"
  local -a WIZARD_KEY_LINES=()
  local -a WIZARD_EXISTING_KEYS=()
  local host="" username="" password="" port="" connections="" tls="true"
  local nzb_url="" nzb_key=""
  if [[ -L "$file" ]]; then
    log_warn "Guided entry refuses symlinks; choose a different path."
    return 1
  fi
  if [[ -e "$file" && ! -f "$file" ]]; then
    log_warn "Guided entry needs a regular file (or a new path)."
    return 1
  fi
  if [[ -f "$file" ]]; then
    local existing_names=""
    existing_names="$(aio_env_file_key_names "$file" 2>/dev/null || true)"
    if [[ -n "$existing_names" ]]; then
      IFS=', ' read -r -a WIZARD_EXISTING_KEYS <<< "$existing_names"
    fi
    log_info "Adding to the existing keys file ${file}; keys already present are skipped, never duplicated."
  fi
  log_info "Enter only credentials you have. Secrets are hidden; Enter skips optional keys."
  log_info "Credentials will be saved privately at ${file}. Remove this host copy after a successful install if it is no longer needed."
  wizard_keys_group "debrid providers" \
    REALDEBRID_API_KEY:Real-Debrid PREMIUMIZE_API_KEY:Premiumize \
    ALLDEBRID_API_KEY:AllDebrid TORBOX_API_KEY:TorBox \
    DEBRIDLINK_API_KEY:Debrid-Link OFFCLOUD_API_KEY:Offcloud SEEDR_API_KEY:Seedr
  wizard_keys_group "metadata and poster keys" \
    TMDB_API_KEY:TMDB TVDB_API_KEY:TVDB FANART_API_KEY:Fanart \
    MDBLIST_API_KEY:MDBList RPDB_API_KEY:RPDB
  wizard_keys_group "subtitle provider keys" \
    OPENSUBTITLES_API_KEY:OpenSubtitles SUBDL_API_KEY:SubDL \
    SUBSOURCE_API_KEY:Subsource WYZIE_API_KEY:Wyzie
  wizard_keys_group "Trakt application credentials" \
    TRAKT_CLIENT_ID:'Trakt client ID' TRAKT_CLIENT_SECRET:'Trakt client secret'
  wizard_keys_group "Gemini API key" GEMINI_API_KEY:Gemini
  if ! wizard_key_present EASYNEWS_USER || ! wizard_key_present EASYNEWS_PASSWORD; then
    if prompt_yn "Add Easynews web search login (separate from NNTP)?" "n"; then
      if wizard_key_present EASYNEWS_USER; then
        username=""
      else
        prompt_val username "Easynews username (Enter = skip)" "" 1
      fi
      if [[ -z "$username" ]] && ! wizard_key_present EASYNEWS_USER; then
        log_warn "Easynews skipped: both username and password must be supported, nonempty values."
      else
        if wizard_key_present EASYNEWS_PASSWORD; then
          password=""
        else
          prompt_val password "Easynews password" "" 1
        fi
        local before=${#WIZARD_KEY_LINES[@]}
        if [[ -n "$password" ]] || wizard_key_present EASYNEWS_PASSWORD; then
          if ! wizard_keys_add EASYNEWS_USER "$username" || ! wizard_keys_add EASYNEWS_PASSWORD "$password"; then
            WIZARD_KEY_LINES=("${WIZARD_KEY_LINES[@]:0:before}")
            log_warn "Easynews skipped: both username and password must be supported, nonempty values."
          fi
        else
          log_warn "Easynews skipped: both username and password must be supported, nonempty values."
        fi
      fi
      username=""; password=""
    fi
  fi
  # A primary server already in the file is complete; further servers go
  # in the indexers file, so the whole block is skipped, not re-asked.
  if ! wizard_key_present USENET_HOST && prompt_yn "Add a primary Usenet server?" "n"; then
    prompt_val host "NNTP hostname (Enter = skip)" "" 0
    if [[ -n "$host" ]]; then
      prompt_val username "NNTP username" "" 1
      prompt_val password "NNTP password" "" 1
      if [[ -n "$username" && -n "$password" ]]; then
        while true; do
          port=""; prompt_val port "NNTP port" "563" 0
          [[ "$port" =~ ^[0-9]{1,5}$ ]] && (( 10#$port >= 1 && 10#$port <= 65535 )) && break
          log_warn "Port must be 1-65535."
        done
        if prompt_yn "Use TLS encryption?" "y"; then tls=true; else tls=false; fi
        while true; do
          connections=""; prompt_val connections "Maximum NNTP connections" "10" 0
          [[ "$connections" =~ ^[0-9]{1,4}$ ]] && (( 10#$connections >= 1 && 10#$connections <= 1000 )) && break
          log_warn "Connections must be 1-1000."
        done
        local before=${#WIZARD_KEY_LINES[@]}
        if [[ "$host" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*$ ]] && \
            wizard_keys_add USENET_HOST "$host" && \
            wizard_keys_add USENET_USER "$username" && wizard_keys_add USENET_PASS "$password"; then
          wizard_keys_add USENET_ENABLED true
          wizard_keys_add USENET_PORT "$((10#$port))"
          wizard_keys_add USENET_SSL "$tls"
          wizard_keys_add USENET_CONNECTIONS "$((10#$connections))"
          log_info "Primary Usenet configured. Add indexers and additional servers in the next step."
        else
          WIZARD_KEY_LINES=("${WIZARD_KEY_LINES[@]:0:before}")
          log_warn "Primary Usenet skipped: unsupported hostname or credentials. Configure it in the portal."
        fi
      else
        log_warn "Primary Usenet skipped: username and password are required."
      fi
      username=""; password=""
    fi
  fi
  # First NZB indexer (further indexers go in the indexers file). The URL
  # is prompted first and is NOT secret-masked — URLs are not secrets —
  # then the API key, hidden. An empty URL skips the pair; a URL that is
  # not a plausible http(s) address warns and skips it, mirroring the
  # Usenet hostname check above.
  if ! wizard_key_present NZB_INDEXER_URL && prompt_yn "Add a first NZB indexer (further indexers go in the indexers file)?" "n"; then
    prompt_val nzb_url "NZB indexer URL (Enter = skip)" "" 0
    if [[ -n "$nzb_url" ]]; then
      if [[ "$nzb_url" =~ ^https?://[A-Za-z0-9][A-Za-z0-9.-]*(:[0-9]+)?(/[^[:space:]]*)?$ ]]; then
        prompt_val nzb_key "NZB indexer API key" "" 1
        local before=${#WIZARD_KEY_LINES[@]}
        if [[ -n "$nzb_key" ]] && wizard_keys_add NZB_INDEXER_URL "$nzb_url" && wizard_keys_add NZB_INDEXER_API_KEY "$nzb_key"; then
          :
        else
          WIZARD_KEY_LINES=("${WIZARD_KEY_LINES[@]:0:before}")
          log_warn "NZB indexer skipped: a valid URL and a supported API key are both required."
        fi
      else
        log_warn "NZB indexer skipped: '${nzb_url}' is not a plausible http(s) URL."
      fi
    fi
    nzb_url=""; nzb_key=""
  fi
  if (( ${#WIZARD_KEY_LINES[@]} == 0 )); then
    log_info "No credentials entered; no file was created."
    return 1
  fi
  if [[ -f "$file" ]]; then
    # Append only the new entries, preserving the existing content
    # byte-for-byte. The symlink check at the top rules out writing
    # through a link; the file stays mode 0600.
    if ! printf '%s\n' "${WIZARD_KEY_LINES[@]}" >> "$file"; then
      log_warn "Could not append to the existing keys file. Choose a different path."
      return 1
    fi
    chmod 0600 "$file" || true
    log_info "Appended ${#WIZARD_KEY_LINES[@]} setting(s) to ${file} (mode 0600; values are not printed)."
    return 0
  fi
  if ! printf '%s\n' "${WIZARD_KEY_LINES[@]}" | wizard_write_private_file "$file"; then
    log_warn "Could not create a new private keys file. Choose a new path."
    return 1
  fi
  log_info "Saved ${#WIZARD_KEY_LINES[@]} settings in ${file} (mode 0600; values are not printed)."
}

# wizard_keys_file_step — resolve the keys file: use an existing one
# (showing key NAMES, never values), or offer guided entry / editor / skip /
# a different path when it does not exist yet (or has no usable keys).
wizard_keys_file_step() {
  local path="" input="" keys="" choice=""
  if wizard_was_given aio-env-file; then
    path="$AIO_ENV_FILE"
  else
    read -r -p "Keys file path (Enter = /root/aio-keys.env, 'none' = skip) [/root/aio-keys.env]: " input </dev/tty || die "Input aborted (EOF)."
    input="${input#"${input%%[![:space:]]*}"}"
    input="${input%"${input##*[![:space:]]}"}"
    case "${input,,}" in
      "")
        path="/root/aio-keys.env"
        ;;
      none|skip|no)
        AIO_ENV_FILE=""
        log_info "No keys file — keys can be added later in the Setup Portal."
        return 0
        ;;
      *)
        path="$input"
        ;;
    esac
  fi
  while true; do
    if [[ -f "$path" ]]; then
      if [[ -r "$path" && -s "$path" ]]; then
        keys="$(aio_env_file_key_names "$path")"
        if [[ -n "$keys" ]]; then
          AIO_ENV_FILE="$path"
          log_info "Keys file ${path}: found keys ${keys} (values are never printed)."
          wizard_keys_usenet_hint "$path"
          if prompt_yn "Add more credentials to this file now (hidden input)?" "n"; then
            if wizard_build_keys_file "$path"; then
              return 0
            fi
            continue
          fi
          return 0
        fi
        log_warn "Keys file ${path} has no KEY=value entries; nothing will be merged."
      else
        log_warn "Keys file ${path} is not readable or is empty."
      fi
    else
      log_info "Keys file ${path} does not exist yet."
    fi
    local edit_label="Create it from a template and edit it now (opens \$EDITOR)"
    [[ -f "$path" ]] && edit_label="Edit it now (opens \$EDITOR)"
    choice="$(wizard_choice "Keys file — what would you like to do?" "1" \
      "Enter credentials here (hidden input; new or existing file)" \
      "$edit_label" \
      "Skip it (add keys later in the Setup Portal)" \
      "Use a different path")"
    case "$choice" in
      1)
        if wizard_build_keys_file "$path"; then
          AIO_ENV_FILE="$path"
          return 0
        fi
        continue
        ;;
      2)
        if [[ ! -f "$path" ]]; then
          if ! wizard_write_keys_template "$path"; then
            log_warn "Could not write ${path}."
            continue
          fi
        fi
        if ! wizard_run_editor "$path"; then
          log_warn "Editor exited with an error; checking the file anyway."
        fi
        keys="$(aio_env_file_key_names "$path" 2>/dev/null || true)"
        if [[ -n "$keys" ]]; then
          AIO_ENV_FILE="$path"
          log_info "Keys file ${path}: found keys ${keys} (values are never printed)."
          wizard_keys_usenet_hint "$path"
          return 0
        fi
        log_warn "No keys found in ${path} — uncomment the keys you have and fill in their values."
        continue
        ;;
      3)
        AIO_ENV_FILE=""
        log_info "Skipped keys file — keys can be added later in the Setup Portal."
        return 0
        ;;
      4)
        read -r -p "Keys file path: " path </dev/tty || die "Input aborted (EOF)."
        path="${path#"${path%%[![:space:]]*}"}"
        path="${path%"${path##*[![:space:]]}"}"
        if [[ -z "$path" ]]; then
          log_warn "Empty path — keeping the previous path."
          continue
        fi
        case "${path,,}" in
          none|skip|no)
            AIO_ENV_FILE=""
            log_info "Skipped keys file — keys can be added later in the Setup Portal."
            return 0
            ;;
        esac
        continue
        ;;
    esac
  done
}

# wizard_build_indexers_file <file> — prompt for indexers (URL + API
# key) and then Usenet servers (host, port, user, password, TLS,
# connections, backup-only), one entry at a time, asking after each
# whether to add another. Writes the --aio-indexers-file JSON (0600)
# with the exact schema validate_aio_indexers_file expects; secrets are
# JSON-escaped via python3 reading stdin (never argv). Returns 0 when a
# file with at least one entry was written, 1 when nothing was added.
wizard_build_indexers_file() {
  local file="$1"
  command -v python3 >/dev/null 2>&1 || { log_error "--aio-indexers-file needs python3 on this host to validate the JSON file"; return 1; }
  local -a idx_json=() srv_json=()
  local url="" key="" host="" port="" user="" pw="" tls="" conns="" backup="" first=1 item="" _host_orig=""
  log_info "Add NZB indexers (up to 12). Leave the URL empty when done."
  while (( ${#idx_json[@]} < 12 )); do
    WIZ_BUILD_KEY=""
    read -r -p "Indexer $(( ${#idx_json[@]} + 1 )) URL (empty = done): " url </dev/tty || die "Input aborted (EOF)."
    url="${url#"${url%%[![:space:]]*}"}"
    url="${url%"${url##*[![:space:]]}"}"
    [[ -z "$url" ]] && break
    prompt_val WIZ_BUILD_KEY "Indexer API key" "" 1
    key="$WIZ_BUILD_KEY"
    WIZ_BUILD_KEY=""
    if [[ -z "$key" ]]; then
      log_warn "Empty API key — entry skipped."
      continue
    fi
    idx_json+=("{\"url\": $(json_quote "$url"), \"apiKey\": $(json_quote "$key")}")
    key=""
    if (( ${#idx_json[@]} >= 12 )); then
      log_info "12 indexers reached (the limit)."
      break
    fi
    if ! prompt_yn "Add another indexer?" "n"; then
      break
    fi
  done
  log_info "Now Usenet servers (up to 12). Leave the host empty when done."
  while (( ${#srv_json[@]} < 12 )); do
    WIZ_BUILD_USER=""
    WIZ_BUILD_PASS=""
    read -r -p "Server $(( ${#srv_json[@]} + 1 )) host (empty = done): " host </dev/tty || die "Input aborted (EOF)."
    host="${host#"${host%%[![:space:]]*}"}"
    host="${host%"${host##*[![:space:]]}"}"
    # Users paste Usenet addresses as URLs; the host field wants a bare
    # hostname, so strip a scheme/path/port the same way the converter
    # does (the port lives in its own prompt right after this one).
    _host_orig="$host"
    if [[ "$host" =~ ^[A-Za-z][A-Za-z0-9+.-]*:// ]]; then
      host="${host#*://}"
      host="${host%%/*}"
      host="${host%%\?*}"
      host="${host%%\#*}"
    fi
    if [[ "$host" != *"["* && "$host" =~ ^(.+):[0-9]+$ ]]; then
      host="${BASH_REMATCH[1]}"
    fi
    if [[ "$host" != "$_host_orig" ]]; then
      log_warn "Stripped the URL scheme/path from the server host — using bare host '${host}'."
    fi
    [[ -z "$host" ]] && break
    while true; do
      read -r -p "  Port [563]: " port </dev/tty || die "Input aborted (EOF)."
      [[ -z "$port" ]] && port="563"
      if [[ "$port" =~ ^[0-9]+$ ]] && (( 10#$port >= 1 && 10#$port <= 65535 )); then
        break
      fi
      log_warn "Port must be 1-65535."
    done
    prompt_val WIZ_BUILD_USER "  Username" ""
    user="$WIZ_BUILD_USER"
    WIZ_BUILD_USER=""
    prompt_val WIZ_BUILD_PASS "  Password" "" 1
    pw="$WIZ_BUILD_PASS"
    WIZ_BUILD_PASS=""
    if [[ -z "$user" || -z "$pw" ]]; then
      log_warn "Username and password are required — entry skipped."
      continue
    fi
    if prompt_yn "  Use TLS?" "y"; then tls="true"; else tls="false"; fi
    while true; do
      read -r -p "  Connections [10]: " conns </dev/tty || die "Input aborted (EOF)."
      [[ -z "$conns" ]] && conns="10"
      if [[ "$conns" =~ ^[0-9]+$ ]] && (( 10#$conns >= 1 && 10#$conns <= 1000 )); then
        break
      fi
      log_warn "Connections must be 1-1000."
    done
    if prompt_yn "  Backup-only server?" "n"; then backup="true"; else backup="false"; fi
    srv_json+=("{\"host\": $(json_quote "$host"), \"port\": $((10#$port)), \"username\": $(json_quote "$user"), \"password\": $(json_quote "$pw"), \"tls\": $tls, \"connections\": $((10#$conns)), \"backupOnly\": $backup}")
    host=""; user=""; pw=""
    if (( ${#srv_json[@]} >= 12 )); then
      log_info "12 servers reached (the limit)."
      break
    fi
    if ! prompt_yn "Add another server?" "n"; then
      break
    fi
  done
  if (( ${#idx_json[@]} == 0 && ${#srv_json[@]} == 0 )); then
    log_warn "Nothing was added — no file written."
    return 1
  fi
  {
    printf '{\n  "indexers": ['
    first=1
    for item in "${idx_json[@]}"; do
      if (( first )); then first=0; else printf ','; fi
      printf '\n    %s' "$item"
    done
    printf '\n  ],\n  "servers": ['
    first=1
    for item in "${srv_json[@]}"; do
      if (( first )); then first=0; else printf ','; fi
      printf '\n    %s' "$item"
    done
    printf '\n  ]\n}\n'
  } | wizard_write_private_file "$file" || { log_error "Could not create new private file ${file}; choose a different path to preserve existing credentials."; return 1; }
  chmod 0600 "$file" || true
  log_info "Wrote ${file}: ${#idx_json[@]} indexer(s), ${#srv_json[@]} server(s)."
  return 0
}

# wizard_indexers_file_step — resolve the indexers/servers file: use an
# existing one (showing counts + hostnames/URLs, never secrets), or
# offer build-it-interactively / template+editor / skip / a different
# path when it does not exist yet. A file that fails validation is
# re-offered so the user can fix it in the editor or rebuild it.
wizard_indexers_file_step() {
  local path="" input="" choice=""
  if wizard_was_given aio-indexers-file; then
    path="$AIO_INDEXERS_FILE"
  else
    read -r -p "Indexers/servers file path (Enter = /root/aio-indexers.json, 'none' = skip) [/root/aio-indexers.json]: " input </dev/tty || die "Input aborted (EOF)."
    input="${input#"${input%%[![:space:]]*}"}"
    input="${input%"${input##*[![:space:]]}"}"
    case "${input,,}" in
      "")
        path="/root/aio-indexers.json"
        ;;
      none|skip|no)
        AIO_INDEXERS_FILE=""
        log_info "No indexers file — indexers can be added later in Prowlarr or the portal."
        return 0
        ;;
      *)
        path="$input"
        ;;
    esac
  fi
  while true; do
    if [[ -f "$path" ]]; then
      if wizard_validate_indexers_file "$path"; then
        AIO_INDEXERS_FILE="$path"
        log_info "Indexers file ${path}: ${WIZARD_INDEXERS_SUMMARY}."
        return 0
      fi
      log_warn "Indexers file ${path} failed validation (see above) — fix it or choose again."
    else
      log_info "Indexers file ${path} does not exist yet."
    fi
    local build_label="Build it now, entry by entry (indexers, then Usenet servers)"
    local edit_label="Create it from a template and edit it now (opens \$EDITOR)"
    if [[ -f "$path" ]]; then
      build_label="Build it again from scratch (overwrites the file)"
      edit_label="Edit it now (opens \$EDITOR)"
    fi
    choice="$(wizard_choice "Indexers/servers file — what would you like to do?" "1" \
      "$build_label" \
      "$edit_label" \
      "Skip it" \
      "Use a different path")"
    case "$choice" in
      1)
        if wizard_build_indexers_file "$path"; then
          if wizard_validate_indexers_file "$path"; then
            AIO_INDEXERS_FILE="$path"
            log_info "Indexers file ${path}: ${WIZARD_INDEXERS_SUMMARY}."
            return 0
          fi
          log_warn "The file did not pass validation — fix it in the editor or rebuild it."
        fi
        continue
        ;;
      2)
        if [[ ! -f "$path" ]]; then
          if ! wizard_write_indexers_template "$path"; then
            log_warn "Could not write ${path}."
            continue
          fi
          log_info "Replace the example URL/host and fill in every API key/password; entries with an empty key or password will be rejected."
        fi
        if ! wizard_run_editor "$path"; then
          log_warn "Editor exited with an error; checking the file anyway."
        fi
        if wizard_validate_indexers_file "$path"; then
          AIO_INDEXERS_FILE="$path"
          log_info "Indexers file ${path}: ${WIZARD_INDEXERS_SUMMARY}."
          return 0
        fi
        log_warn "The file did not pass validation — fix it in the editor or rebuild it."
        continue
        ;;
      3)
        AIO_INDEXERS_FILE=""
        log_info "Skipped indexers file."
        return 0
        ;;
      4)
        read -r -p "Indexers/servers file path: " path </dev/tty || die "Input aborted (EOF)."
        path="${path#"${path%%[![:space:]]*}"}"
        path="${path%"${path##*[![:space:]]}"}"
        if [[ -z "$path" ]]; then
          log_warn "Empty path — keeping the previous path."
          continue
        fi
        case "${path,,}" in
          none|skip|no)
            AIO_INDEXERS_FILE=""
            log_info "Skipped indexers file."
            return 0
            ;;
        esac
        continue
        ;;
    esac
  done
}

# Pull existing domain, profile, port, hostname, and backup settings from an
# already-installed CT so interactive re-provisioning preserves user choices
# unless overridden on the CLI or via --config.
load_existing_ct_reprovision_defaults() {
  local ctid="${1:-$CTID}"
  [[ "${DRY_RUN}" != "1" ]] && command -v pct >/dev/null 2>&1 || return 0
  local status_out="" cfg="" cfg_hostname=""
  status_out="$(pct status "$ctid" 2>/dev/null || true)"
  [[ -n "$status_out" ]] || return 0
  cfg="$(strip_pct_snapshots "$(pct config "$ctid" 2>/dev/null || true)")"
  if ! wizard_was_given hostname; then
    cfg_hostname="$(awk -F': ' '/^hostname:/ {print $2; exit}' <<< "$cfg" || true)"
    [[ -n "$cfg_hostname" ]] && HOSTNAME="$cfg_hostname"
  fi
  local cfg_rootfs="" cfg_storage="" cfg_disk="" cfg_net0="" cfg_bridge="" cfg_mem="" cfg_cores="" cfg_swap=""
  cfg_rootfs="$(awk -F': ' '/^rootfs:/ {print $2; exit}' <<< "$cfg" || true)"
  if [[ -n "$cfg_rootfs" ]]; then
    cfg_storage="${cfg_rootfs%%:*}"
    if [[ -n "$cfg_storage" ]] && ! wizard_was_given storage; then
      STORAGE="$cfg_storage"
    fi
    if [[ "$cfg_rootfs" =~ size=([0-9]+)G ]] && ! wizard_was_given disk; then
      DISK="${BASH_REMATCH[1]}"
    fi
  fi
  cfg_net0="$(awk -F': ' '/^net0:/ {print $2; exit}' <<< "$cfg" || true)"
  if [[ "$cfg_net0" =~ bridge=([^,[:space:]]+) ]] && ! wizard_was_given bridge; then
    cfg_bridge="${BASH_REMATCH[1]}"
    [[ -n "$cfg_bridge" ]] && BRIDGE="$cfg_bridge"
  fi
  cfg_mem="$(awk -F': ' '/^memory:/ {print $2; exit}' <<< "$cfg" || true)"
  if [[ "$cfg_mem" =~ ^[0-9]+$ ]] && ! wizard_was_given memory; then
    MEMORY="$cfg_mem"
  fi
  cfg_cores="$(awk -F': ' '/^cores:/ {print $2; exit}' <<< "$cfg" || true)"
  if [[ "$cfg_cores" =~ ^[0-9]+$ ]] && ! wizard_was_given cores; then
    CORES="$cfg_cores"
  fi
  cfg_swap="$(awk -F': ' '/^swap:/ {print $2; exit}' <<< "$cfg" || true)"
  if [[ "$cfg_swap" =~ ^[0-9]+$ ]] && ! wizard_was_given swap; then
    SWAP="$cfg_swap"
  fi
  [[ "$status_out" == *"running"* ]] || return 0
  if ! wizard_was_given docktun-port; then
    local detected_port=""
    detected_port="$(detect_ct_docktun_port "$ctid")"
    [[ -n "$detected_port" ]] && DOCKTUN_PORT="$detected_port"
  fi
  local ct_meta=""
  ct_meta="$(pct exec "$ctid" -- bash -c '
    dt_dir="${1:-/opt/docktun}"
    envf="${dt_dir}/projects/aiostreams/.env"
    [[ -f "$envf" ]] || envf="${dt_dir}/projects/aiostreams/.env.generated"
    if [[ -r "$envf" ]]; then
      grep -E "^[[:space:]]*(export[[:space:]]+)?(BASE_URL|AIO_ANIME_REPLICAS|COMPOSE_PROFILES)=" "$envf" 2>/dev/null || true
    fi
    if command -v systemctl >/dev/null 2>&1 && systemctl is-enabled aio-backup.timer >/dev/null 2>&1; then
      echo "AIO_BACKUP_ENABLED=1"
    fi
  ' _ "$DOCKTUN_DIR" 2>/dev/null || true)"
  local line="" val="" saw_anime_replicas=0
  while IFS= read -r line; do
    line="${line%$'\r'}"
    case "$line" in
      *BASE_URL=*)
        if ! wizard_was_given domain; then
          val="${line#*BASE_URL=}"
          val="${val#\"}" ; val="${val%\"}" ; val="${val#\'}" ; val="${val%\'}"
          val="${val#https://}" ; val="${val#http://}" ; val="${val%%/*}" ; val="${val%%:*}"
          [[ -n "$val" ]] && AIO_DOMAIN="$val"
        fi
        ;;
      *AIO_ANIME_REPLICAS=*)
        if ! wizard_was_given aio-anime && ! wizard_was_given aio-profiles; then
          val="${line#*AIO_ANIME_REPLICAS=}"
          val="${val%%#*}" ; val="${val//\"/}" ; val="${val//\'/}" ; val="${val//[[:space:]]/}"
          case "${val,,}" in
            1|true|yes|on) AIO_ANIME="1"; saw_anime_replicas=1 ;;
            0|false|no|off) AIO_ANIME="0"; saw_anime_replicas=1 ;;
          esac
        fi
        ;;
      *COMPOSE_PROFILES=*)
        if ! wizard_was_given aio-anime && ! wizard_was_given aio-profiles && (( ! saw_anime_replicas )); then
          val="${line#*COMPOSE_PROFILES=}"
          val="${val%%#*}" ; val="${val//\"/}" ; val="${val//\'/}" ; val="${val//[[:space:]]/}" ; val="${val,,}"
          case ",${val}," in
            *,anime,*|*,anime-db,*|*,all,*) AIO_ANIME="1" ;;
          esac
        fi
        ;;
      AIO_BACKUP_ENABLED=1)
        if ! wizard_was_given aio-backup; then
          AIO_BACKUP=1
        fi
        ;;
    esac
  done <<< "$ct_meta"
}

wizard_maybe_self_update() {
  [[ "${DRY_RUN}" != "1" ]] || return 0
  [[ "${PROXMOX_LXC_SKIP_SELF_UPDATE_CHECK:-0}" != "1" ]] || return 0
  local self_path="${SCRIPT_SOURCE:-$0}"
  [[ -f "$self_path" && "$self_path" != *"aio-lxc-install."* ]] || return 0
  grep -q '^SCRIPT_VERSION=' "$self_path" 2>/dev/null || return 0
  command -v curl >/dev/null 2>&1 || return 0
  local latest=""
  latest="$(latest_proxmox_lxc_release_tag 2 || true)"
  [[ -n "$latest" ]] || return 0
  local latest_ver="${latest#proxmox-lxc-v}"
  [[ "$latest_ver" != "$SCRIPT_VERSION" ]] || return 0
  [[ "$(printf '%s\n%s\n' "$SCRIPT_VERSION" "$latest_ver" | sort -V | tail -n1)" == "$latest_ver" ]] || return 0
  if prompt_yn "A newer proxmox-lxc.sh release (${latest}) is available (current: ${SCRIPT_VERSION}). Update the script before continuing?" "y"; then
    run_self_update_mode
    log_info "Restarting updated proxmox-lxc.sh..."
    if (( ${#ORIG_ARGS[@]} > 0 )); then
      exec bash "$self_path" "${ORIG_ARGS[@]}" </dev/tty
    else
      exec bash "$self_path" </dev/tty
    fi
  fi
}

wizard_offer_existing_ct_update() {
  (( ! PROVISION_ONLY )) || return 0
  ! wizard_was_given ctid || return 0
  (( ${#CREATION_FLAGS_USED[@]} == 0 )) || return 0
  local found=""
  found="$(find_docktun_lxcs)"
  [[ -n "$found" ]] || return 0

  local -a ctids=() labels=()
  local vmid="" st="" name="" tags="" cfg_ip=""
  while IFS='|' read -r vmid st name tags cfg_ip; do
    [[ -n "$vmid" ]] || continue
    ctids+=("$vmid")
    labels+=("Update / re-provision existing LXC ${vmid} (${name:-unknown}, ${st}) — import keys/indexers & update setup")
  done <<< "$found"
  (( ${#ctids[@]} > 0 )) || return 0

  log_info "Detected existing AIOStreams/DockTun LXC container(s) on this Proxmox host."
  local new_idx=$(( ${#ctids[@]} + 1 ))
  local abort_idx=$(( ${#ctids[@]} + 2 ))
  local choice=""
  choice="$(wizard_choice "An installation already exists — what would you like to do?" "1" \
    "${labels[@]}" \
    "Create a new LXC (CTID ${CTID})" \
    "Abort")"
  if (( choice == abort_idx )); then
    log_info "Aborted by user — nothing was modified."
    exit 0
  fi
  if (( choice < new_idx )); then
    CTID="${ctids[$((choice - 1))]}"
    MODE_CTID="$CTID"
    PROVISION_ONLY=1
    resolve_run_host_prep
    load_existing_ct_reprovision_defaults "$CTID"
  fi
}

wizard_prompt_console_password() {
  [[ -z "$CT_CONSOLE_PASSWORD" ]] || return 0
  if (( PROVISION_ONLY )) && [[ "${DRY_RUN}" != "1" ]] && command -v pct >/dev/null 2>&1; then
    local root_hash=""
    root_hash="$(pct exec "$CTID" -- sh -c 'getent shadow root 2>/dev/null | cut -d: -f2' 2>/dev/null || true)"
    if [[ -n "$root_hash" && "$root_hash" != "!"* && "$root_hash" != "*"* ]]; then
      return 0
    fi
  fi
  local _pw1="" _pw2=""
  while true; do
    prompt_val _pw1 "Optional Proxmox Console password for 'root' & '${ADMIN_USER}' (Enter = skip, use 'pct enter')" "" 1
    if [[ -z "$_pw1" ]]; then
      CT_CONSOLE_PASSWORD=""
      return 0
    fi
    if [[ "$_pw1" == *$'\n'* || "$_pw1" == *$'\r'* ]]; then
      log_warn "Console password cannot contain newlines."
      continue
    fi
    prompt_val _pw2 "Confirm Proxmox Console password" "" 1
    if [[ "$_pw1" != "$_pw2" ]]; then
      log_warn "Passwords did not match; try again (or press Enter to skip)."
      _pw1=""; _pw2=""
      continue
    fi
    CT_CONSOLE_PASSWORD="$_pw1"
    _pw1=""; _pw2=""
    return 0
  done
}

wizard_run_reprovision_steps() {
  load_existing_ct_reprovision_defaults "$CTID"
  print_summary_banner
  log_info "Updating / re-provisioning existing LXC ${CTID} (${HOSTNAME}) — existing containers and data are preserved; Enter imports your filled-out files."
  wizard_keys_file_step
  wizard_indexers_file_step
  wizard_prompt_console_password
  WIZARD_RAN=1
}

run_interactive_wizard() {
  if [[ "${NON_INTERACTIVE:-0}" == "1" || "$DOCTOR_MODE" == "1" || "$LIST_MODE" == "1" || "$DESTROY_MODE" == "1" || "$RESIZE_MODE" == "1" ]]; then
    return 0
  fi

  if ! has_controlling_tty; then
    die "No controlling TTY available; pass --non-interactive (-y|--yes) with CLI flags, or run from a terminal."
  fi

  # Host preparation only: there is nothing to provision, so just
  # confirm and return (the guided prompts are all LXC settings).
  if [[ "$HOST_PREP_ONLY" == "1" ]]; then
    print_summary_banner
    if ! prompt_yn "Proceed with host preparation?" "y"; then
      log_info "Aborted by user (nothing was created)."
      exit 0
    fi
    return 0
  fi

  wizard_maybe_self_update
  wizard_offer_existing_ct_update

  if (( PROVISION_ONLY )); then
    wizard_run_reprovision_steps
    return 0
  fi

  print_summary_banner
  log_info "Interactive setup — press Enter to accept each default, or type a value."

  local _host_default="$HOSTNAME" _ctid_default="$CTID"
  local _os_default="$OS_CHOICE" _cores_default="$CORES"
  local _memory_default="$MEMORY"
  if ! wizard_was_given hostname; then
    while true; do
      prompt_val HOSTNAME "Hostname" "$HOSTNAME"
      if [[ "$HOSTNAME" =~ ^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$ ]]; then
        break
      fi
      log_warn "Invalid hostname '${HOSTNAME}' (letters, digits, hyphens; must start and end with a letter or digit)."
      HOSTNAME="$_host_default"
    done
  fi

  if ! wizard_was_given ctid; then
    while true; do
      prompt_val CTID "CTID" "$CTID"
      if [[ "$CTID" =~ ^[1-9][0-9]*$ ]] && (( 10#$CTID >= 100 )); then
        if check_ctid_exists_cluster "$CTID"; then
          if prompt_yn "CTID ${CTID} already exists. Update / re-provision it instead (import keys/indexers & refresh setup)?" "y"; then
            PROVISION_ONLY=1
            MODE_CTID="$CTID"
            resolve_run_host_prep
            wizard_run_reprovision_steps
            return 0
          fi
          CTID="$_ctid_default"
          continue
        fi
        break
      fi
      log_warn "Invalid CTID '${CTID}' (must be an integer >= 100 without leading zeros)."
      CTID="$_ctid_default"
    done
  fi

  if ! wizard_was_given os; then
    while true; do
      prompt_val OS_CHOICE "OS template (debian12|debian13|ubuntu2404)" "$OS_CHOICE"
      case "${OS_CHOICE,,}" in
        debian12|debian13|ubuntu2404) OS_CHOICE="${OS_CHOICE,,}"; break ;;
        *) log_warn "Invalid OS '${OS_CHOICE}' (expected debian12, debian13, or ubuntu2404)."; OS_CHOICE="$_os_default" ;;
      esac
    done
  fi

  if ! wizard_was_given cores; then
    while true; do
      prompt_val CORES "CPU cores" "$CORES"
      if [[ "$CORES" =~ ^[1-9][0-9]*$ ]] && (( 10#$CORES >= 1 )); then
        break
      fi
      log_warn "Invalid cores '${CORES}' (must be an integer >= 1)."
      CORES="$_cores_default"
    done
  fi

  if ! wizard_was_given memory; then
    while true; do
      prompt_val MEMORY "Memory (MiB)" "$MEMORY"
      if [[ "$MEMORY" =~ ^[1-9][0-9]*$ ]] && (( 10#$MEMORY >= 512 )); then
        # Mirror the P0 rule (validate_inputs): a value below 8192 MiB
        # warns here, at the prompt, and the summary's "Proceed?" is the
        # confirmation. The value is accepted, never silently and never
        # fatal — the default (8192) never warns.
        if (( 10#$MEMORY < 8192 )); then
          log_warn "Memory ${MEMORY} MiB is below the 8192 MiB default: the AIOStreams core stack's per-service mem_limit caps sum to ~9.6 GiB, so a small LXC can starve the stack (OOM kills / capped services). Use the default or pass --memory 12288 (16384 with --aio-anime yes) when the host has room."
        fi
        break
      fi
      log_warn "Invalid memory '${MEMORY}' (must be an integer >= 512 MiB)."
      MEMORY="$_memory_default"
    done
  fi

  if ! wizard_was_given disk; then
    wizard_prompt_disk
  fi

  wizard_prompt_storage

  if ! wizard_was_given gpu; then
    wizard_prompt_gpu
  fi

  wizard_prompt_bridge
  wizard_prompt_network

  if ! wizard_was_given domain; then
    wizard_prompt_domain
  fi

  if ! wizard_was_given aio-repo && ! wizard_was_given aio-compose; then
    wizard_prompt_repo
  fi

  if ! wizard_was_given aio-backup; then
    if prompt_yn "Install daily project backup (aio-backup.timer, keeps 7 days of archives)?" "n"; then
      AIO_BACKUP=1
    else
      AIO_BACKUP=0
    fi
  fi

  wizard_keys_file_step
  wizard_indexers_file_step
  wizard_prompt_console_password

  WIZARD_RAN=1
}

# wizard_confirm — final summary + confirmation, after validate_inputs
# has run (so the preflight outcome is known: validate_inputs dies on
# failure, so reaching here means it passed). Only runs when the guided
# wizard collected inputs (WIZARD_RAN=1). A "no" exits 0 — the LXC was
# never created, so nothing needs cleaning up.
wizard_confirm() {
  [[ "${WIZARD_RAN:-0}" == "1" ]] || return 0
  local key_count=0
  print_summary_banner
  if [[ -n "$AIO_ENV_FILE" ]]; then
    if [[ -n "${AIO_ENV_FILE_KEYS:-}" ]]; then
      key_count="$(printf '%s' "$AIO_ENV_FILE_KEYS" | awk -F', ' '{print NF}')"
    fi
    printf '  Keys file         : %s (%s key(s))\n' "$AIO_ENV_FILE" "$key_count"
  else
    printf '  Keys file         : none (add keys later in the Setup Portal)\n'
  fi
  if [[ -n "$AIO_INDEXERS_FILE" ]]; then
    printf '  Indexers file     : %s (%s)\n' "$AIO_INDEXERS_FILE" "${WIZARD_INDEXERS_SUMMARY:-?}"
  else
    printf '  Indexers file     : none\n'
  fi
  if (( AIO_BACKUP )); then
    printf '  Backups           : daily project backup (aio-backup.timer, 7-day retention)\n'
  else
    printf '  Backups           : off\n'
  fi
  printf '  Preflight         : passed (warnings, if any, were shown above)\n'
  printf '\n'
  if ! prompt_yn "Proceed?" "y"; then
    if (( PROVISION_ONLY )); then
      log_info "Aborted by user — no changes were made."
    else
      log_info "Aborted by user — nothing was created."
    fi
    exit 0
  fi
}

# ============================================================================
# Validation
# ============================================================================

normalize_pci_slot() {
  local slot="$1"
  if [[ -z "$slot" ]]; then
    return 0
  fi
  if [[ "$slot" =~ ^[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-9a-fA-F]$ ]]; then
    slot="0000:${slot}"
  fi
  if [[ ! "$slot" =~ ^[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-9a-fA-F]$ ]]; then
    die "Invalid --pci-slot format '${slot}' (expected e.g. 0000:01:00.0 or 01:00.0)"
  fi
  printf '%s\n' "${slot,,}"
}

is_valid_ipv4() {
  local ip="$1"
  [[ "$ip" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]] || return 1
  local o=""
  for o in "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}" "${BASH_REMATCH[3]}" "${BASH_REMATCH[4]}"; do
    [[ "$o" =~ ^(0|[1-9][0-9]*)$ ]] || return 1
    (( 10#$o <= 255 )) || return 1
  done
  return 0
}

is_valid_ipv4_cidr() {
  local cidr="$1"
  [[ "$cidr" == */* ]] || return 1
  local addr="${cidr%/*}"
  local prefix="${cidr#*/}"
  is_valid_ipv4 "$addr" || return 1
  [[ "$prefix" =~ ^(0|[1-9][0-9]*)$ ]] || return 1
  (( 10#$prefix <= 32 ))
}

is_valid_ipv6() {
  local ip="$1"
  [[ "$ip" == *:* && "$ip" =~ ^[0-9a-fA-F:]+$ ]] || return 1
  [[ "$ip" != *:::* ]] || return 1
  local dbl="${ip#*::}"
  if [[ "$dbl" != "$ip" && "$dbl" == *::* ]]; then
    return 1
  fi
  if [[ "$ip" == *::* ]]; then
    local left="${ip%%::*}" right="${ip#*::}"
    local -a lg=() rg=()
    local non_empty=0 g=""
    if [[ -n "$left" ]]; then
      [[ "$left" != :* && "$left" != *: ]] || return 1
      IFS=':' read -ra lg <<< "$left"
      for g in "${lg[@]}"; do
        [[ "$g" =~ ^[0-9a-fA-F]{1,4}$ ]] || return 1
        non_empty=$((non_empty + 1))
      done
    fi
    if [[ -n "$right" ]]; then
      [[ "$right" != :* && "$right" != *: ]] || return 1
      IFS=':' read -ra rg <<< "$right"
      for g in "${rg[@]}"; do
        [[ "$g" =~ ^[0-9a-fA-F]{1,4}$ ]] || return 1
        non_empty=$((non_empty + 1))
      done
    fi
    (( non_empty <= 7 )) || return 1
  else
    [[ "$ip" != :* && "$ip" != *: ]] || return 1
    local -a groups=()
    IFS=':' read -ra groups <<< "$ip"
    (( ${#groups[@]} == 8 )) || return 1
    local g=""
    for g in "${groups[@]}"; do
      [[ "$g" =~ ^[0-9a-fA-F]{1,4}$ ]] || return 1
    done
  fi
  return 0
}

is_valid_ipv6_cidr() {
  local cidr="$1"
  [[ "$cidr" == */* ]] || return 1
  local addr="${cidr%/*}"
  local prefix="${cidr#*/}"
  is_valid_ipv6 "$addr" || return 1
  [[ "$prefix" =~ ^(0|[1-9][0-9]*)$ ]] || return 1
  (( 10#$prefix <= 128 ))
}

is_valid_cidr() {
  local cidr="$1"
  is_valid_ipv4_cidr "$cidr" || is_valid_ipv6_cidr "$cidr"
}

check_ctid_exists_cluster() {
  local id="$1"
  if [[ -f "/etc/pve/lxc/${id}.conf" ]]; then
    return 0
  fi
  if [[ -f "/etc/pve/qemu-server/${id}.conf" ]]; then
    return 0
  fi
  local -a cluster_confs=()
  local f=""
  glob_matches cluster_confs "/etc/pve/nodes/*/lxc/${id}.conf" "/etc/pve/nodes/*/qemu-server/${id}.conf"
  for f in ${cluster_confs[@]+"${cluster_confs[@]}"}; do
    if [[ -f "$f" ]]; then
      return 0
    fi
  done
  if command -v pct >/dev/null 2>&1 && pct status "$id" >/dev/null 2>&1; then
    return 0
  fi
  if command -v qm >/dev/null 2>&1 && qm status "$id" >/dev/null 2>&1; then
    return 0
  fi
  return 1
}

normalize_mount_target() {
  local raw="${1:-}"
  if [[ "$raw" =~ [[:cntrl:]=] ]]; then
    die "Invalid mount path '${raw}' (control characters and '=' are not allowed)"
  fi
  if [[ "$raw" =~ (^|/)\.\.?(/|$) ]]; then
    die "Invalid mount path '${raw}' (path traversal '.' or '..' segments are not allowed)"
  fi
  local norm=""
  norm="$(printf '%s' "$raw" | sed -E 's#/+#/#g; s#/$##')"
  [[ -z "$norm" ]] && norm="/"
  printf '%s\n' "$norm"
}

is_protected_system_path() {
  local check_path="${1:-}"
  local include_root_mnt="${2:-0}"
  case "$check_path" in
    /|/bin|/bin/*|/boot|/boot/*|/dev|/dev/*|/etc|/etc/*|/lib|/lib/*|/lib32|/lib32/*|/lib64|/lib64/*|/libx32|/libx32/*|/proc|/proc/*|/run|/run/*|/sbin|/sbin/*|/sys|/sys/*|/usr|/usr/*|/var)
      return 0
      ;;
    /mnt|/root|/root/*)
      (( include_root_mnt )) && return 0
      return 1
      ;;
  esac
  return 1
}

validate_docktun_dir() {
  [[ -n "$DOCKTUN_DIR" && "$DOCKTUN_DIR" == /* ]] || \
    die "Invalid --docktun-dir '${DOCKTUN_DIR}' (must be an absolute path)"
  if [[ "$DOCKTUN_DIR" =~ [[:space:][:cntrl:]:,%] || "$DOCKTUN_DIR" == *'$'* ]]; then
    die "Invalid --docktun-dir '${DOCKTUN_DIR}' (whitespace, control chars, ':', ',', '\$', and '%' are not allowed)"
  fi
  # The path is embedded in generated shell scripts (via %q), systemd
  # units, and compose YAML: quotes, backticks, '#', and backslashes
  # could break out of those contexts even after %q, so reject them
  # outright (a case pattern, not a regex class — the escaping is exact).
  case "$DOCKTUN_DIR" in
    *\"*|*\`*|*\'*|*#*|*\\*)
      die "Invalid --docktun-dir '${DOCKTUN_DIR}' (quotes, backticks, '#', and backslashes are not allowed)"
      ;;
  esac
  if [[ "$DOCKTUN_DIR" =~ (^|/)\.\.?(/|$) ]]; then
    die "Invalid --docktun-dir '${DOCKTUN_DIR}' (path traversal '.' or '..' segments are not allowed)"
  fi
}

validate_mode_flags() {
  if (( HOST_PREP_ONLY && SKIP_HOST_PREP )); then
    die "--host-prep-only and --skip-host-prep cannot be used together."
  fi
  if [[ -n "${MODE_CTID:-}" && -n "${CLI_CTID:-}" && "$MODE_CTID" != "$CLI_CTID" ]]; then
    die "Conflicting CTID values: mode CTID '${MODE_CTID}' vs --ctid '${CLI_CTID}'."
  fi
  local mode_count=0
  (( HOST_PREP_ONLY )) && mode_count=$((mode_count + 1))
  (( PROVISION_ONLY )) && mode_count=$((mode_count + 1))
  (( DOCTOR_MODE )) && mode_count=$((mode_count + 1))
  (( LIST_MODE )) && mode_count=$((mode_count + 1))
  (( DESTROY_MODE )) && mode_count=$((mode_count + 1))
  (( RESIZE_MODE )) && mode_count=$((mode_count + 1))
  if (( mode_count > 1 )); then
    die "--host-prep-only, --provision-only, --doctor, --list, --destroy, and --resize-disk cannot be combined."
  fi
}

validate_gpu_and_pci_slot() {
  case "$GPU_MODE" in
    auto|nvidia|intel|amd|all|none) ;;
    *) die "Invalid --gpu '${GPU_MODE}'. Expected: auto|nvidia|intel|amd|all|none" ;;
  esac
  if [[ -n "$PCI_SLOT" ]]; then
    PCI_SLOT="$(normalize_pci_slot "$PCI_SLOT")"
  fi
}

validate_startup_spec() {
  local spec="${1:-}"
  [[ -n "$spec" ]] || return 0
  if [[ "$spec" == *$'\n'* || "$spec" == *$'\r'* || "$spec" =~ [[:cntrl:]] ]]; then
    die "Invalid --startup '${spec}' (newlines and control characters are not allowed)"
  fi
  if [[ "$spec" == ,* || "$spec" == *, || "$spec" == *,,* ]]; then
    die "Invalid --startup '${spec}' (empty token; expected comma-separated order=<uint>, up=<uint>, down=<uint>)"
  fi
  local -a tokens=()
  local tok="" key="" count=0
  local -A seen=()
  IFS=',' read -ra tokens <<< "$spec"
  for tok in "${tokens[@]}"; do
    [[ "$tok" =~ ^(order|up|down)=([0-9]+)$ ]] || \
      die "Invalid --startup '${spec}': unexpected token '${tok}' (expected order=<uint>, up=<uint>, or down=<uint>)"
    key="${BASH_REMATCH[1]}"
    if [[ -n "${seen[$key]+x}" ]]; then
      die "Invalid --startup '${spec}': duplicate key '${key}'"
    fi
    seen["$key"]=1
    count=$((count + 1))
  done
  (( count >= 1 )) || die "Invalid --startup '${spec}' (must contain at least one of order=<uint>, up=<uint>, down=<uint>)"
}

validate_aio_compose_file() {
  [[ -n "$AIO_COMPOSE_FILE" ]] || return 0
  [[ -r "$AIO_COMPOSE_FILE" && -s "$AIO_COMPOSE_FILE" ]] || \
    die "AIOStreams compose file not readable or empty: ${AIO_COMPOSE_FILE}"
  case "${AIO_COMPOSE_FILE,,}" in
    *.yml|*.yaml) ;;
    *) die "Invalid --aio-compose '${AIO_COMPOSE_FILE}' (expected a .yml or .yaml file)" ;;
  esac
  local raw_bytes="" clean_bytes=""
  raw_bytes="$(LC_ALL=C wc -c < "$AIO_COMPOSE_FILE" | tr -d '[:space:]')"
  clean_bytes="$(LC_ALL=C tr -d '\0' < "$AIO_COMPOSE_FILE" | wc -c | tr -d '[:space:]')"
  if [[ "$raw_bytes" != "$clean_bytes" ]]; then
    die "Invalid --aio-compose '${AIO_COMPOSE_FILE}': file contains NUL bytes"
  fi
  if ! grep -qE '[^[:space:]]' "$AIO_COMPOSE_FILE"; then
    die "Invalid --aio-compose '${AIO_COMPOSE_FILE}': file contains only whitespace"
  fi
}

# Key names (only) from a KEY=value file: values are never printed or
# stored anywhere — this is used for logging what --aio-env-file will
# merge. Returns a comma-separated list of unique valid key names.
aio_env_file_key_names() {
  local file="$1"
  local line="" key="" out="" n=""
  local -a names=()
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    [[ -z "${line//[[:space:]]/}" ]] && continue
    [[ "$line" =~ ^[[:space:]]*# ]] && continue
    if [[ "$line" =~ ^[[:space:]]*export[[:space:]]+(.*)$ ]]; then
      line="${BASH_REMATCH[1]}"
    fi
    [[ "$line" == *=* ]] || continue
    key="${line%%=*}"
    key="${key#"${key%%[![:space:]]*}"}"
    key="${key%"${key##*[![:space:]]}"}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    [[ " ${names[*]} " == *" ${key} "* ]] || names+=("$key")
  done < "$file"
  for n in "${names[@]}"; do
    [[ -n "$out" ]] && out+=", "
    out+="$n"
  done
  printf '%s' "$out"
}

validate_aio_env_file() {
  [[ -n "$AIO_ENV_FILE" ]] || return 0
  [[ -r "$AIO_ENV_FILE" && -s "$AIO_ENV_FILE" ]] || \
    die "--aio-env-file not readable or empty: ${AIO_ENV_FILE}"
  AIO_ENV_FILE_KEYS="$(aio_env_file_key_names "$AIO_ENV_FILE")"
  if [[ -n "$AIO_ENV_FILE_KEYS" ]]; then
    log_info "--aio-env-file ${AIO_ENV_FILE}: will merge keys ${AIO_ENV_FILE_KEYS} into the LXC project .env before the stack starts (values are never printed; the 6 generated secrets are never overwritten). Remove the file from the host after the run if you no longer need it there."
  else
    log_warn "--aio-env-file ${AIO_ENV_FILE} contains no KEY=value entries; nothing will be merged."
  fi
}

# Convert --aio-indexers-file (JSON) to the stack's own
# USENET_EXTRA_SERVERS_B64 / USENET_EXTRA_INDEXERS_B64 env vars.
# The stack (tools/usenet_config.py, init/bootstrap/setup_stack.py) is the
# authority for the row shapes and the validation rules, so this converter
# mirrors them exactly:
#   indexer row: {"id", "url", "apiKey"} — url is an http(s) NZB base
#     address without credentials/query/fragment; apiKey 1..400 chars.
#   server row: {"id", "host", "port", "username", "password",
#     "connections", "tls", "backupOnly", "priority"} — port/connections
#     stored as strings, tls/backupOnly bools, priority int.
#   at most 12 of each; duplicate indexer endpoints (canonical /api URL)
#   and duplicate server identities (host, port, user) are rejected.
# Row ids are stable sha256[:32] hex of the entry identity (the portal
# assigns uuid4 hex to new rows; setup_stack's Prowlarr names require
# exactly 32 lowercase hex chars), so re-running the same file is
# idempotent instead of creating duplicate Prowlarr entries.
# Writes a staging file with USENET_EXTRA_*_B64=<base64> lines (only the
# non-empty sections) and prints three lines on stdout:
#   INDEXERS=<n> / SERVERS=<m> / SUMMARY=<counts and entry URLs/hosts>.
# Only URLs/hostnames are ever printed — never API keys or passwords.
# Dies (exit 1, message on stderr naming the entry) on any error.
# Usage: aio_indexers_file_convert <json-file> <staging-out-path>
aio_indexers_file_convert() {
  local src="$1" out="$2"
  command -v python3 >/dev/null 2>&1 || die "--aio-indexers-file needs python3 on this host to validate the JSON file"
  python3 - "$src" "$out" <<'PYEOF'
import base64
import hashlib
import ipaddress
import json
import re
import sys
from urllib.parse import urlsplit, urlunsplit

MAX_EACH = 12


def fail(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def check_secret(value, what):
    if not isinstance(value, str) or not value or len(value) > 400:
        fail(f"{what} must be a non-empty string of at most 400 characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        fail(f"{what} must not contain control characters")


def indexer_address(value, where):
    # Mirrors tools/usenet_config.py::indexer_address.
    if not isinstance(value, str):
        fail(f"{where}: url must be a string")
    value = value.strip().rstrip('/')
    if len(value) > 2000 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        fail(f"{where}: url must be an HTTP(S) NZB indexer base address without credentials or a query")
    try:
        url = urlsplit(value)
    except ValueError:
        fail(f"{where}: url is not a valid HTTP(S) address")
    if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password or url.query or url.fragment:
        fail(f"{where}: url must be an HTTP(S) NZB indexer base address without credentials or a query")
    try:
        url.port
    except ValueError:
        fail(f"{where}: url has an invalid port")
    return value


def newznab_endpoint(value, where):
    # Mirrors tools/usenet_config.py::newznab_endpoint.
    parsed = urlsplit(indexer_address(value, where))
    host = parsed.hostname.lower()
    if ':' in host:
        host = '[' + host + ']'
    default_port = 443 if parsed.scheme == 'https' else 80
    if parsed.port is not None and parsed.port != default_port:
        host += ':' + str(parsed.port)
    path = parsed.path.rstrip('/')
    if not path.endswith('/api'):
        path += '/api'
    return urlunsplit((parsed.scheme, host, path, '', ''))


def strip_server_host(raw, where):
    # A server "host" is a bare hostname/IP, but users paste Usenet
    # provider addresses as URLs (https://news.example.com). Strip a
    # leading URL scheme and any trailing path/query/fragment — and a
    # trailing :port, which belongs in the separate "port" field — and
    # warn, so the file can be fixed at the source. Indexer "url"
    # fields keep their full URLs; only server hosts are stripped.
    host = raw.strip()
    stripped = host
    scheme = re.match(r'^[A-Za-z][A-Za-z0-9+.-]*://', stripped)
    if scheme:
        stripped = stripped[scheme.end():]
    for sep in ('/', '?', '#'):
        if sep in stripped:
            stripped = stripped.split(sep, 1)[0]
    if stripped.startswith('['):
        port_match = re.fullmatch(r'(\[[^\]]+\]):[0-9]+', stripped)
    else:
        port_match = re.fullmatch(r'(.+):[0-9]+', stripped)
    if port_match:
        stripped = port_match.group(1)
    if stripped != host:
        print(f"WARNING: {where}: host {raw.strip()!r} had a URL scheme, path or port — using bare host {stripped!r}",
              file=sys.stderr)
    return stripped


def as_int(value, where, field, low, high, default=None):
    if value is None:
        if default is None:
            fail(f"{where}: {field} is required")
        return default
    if isinstance(value, bool):
        fail(f"{where}: {field} must be a number, not true/false")
    if isinstance(value, int):
        num = value
    elif isinstance(value, str) and re.fullmatch(r'[0-9]+', value.strip()):
        num = int(value.strip())
    else:
        fail(f"{where}: {field} must be a whole number")
    if not low <= num <= high:
        fail(f"{where}: {field} must be {low}..{high}")
    return num


def as_bool(value, where, field, default):
    if value is None:
        return default
    if not isinstance(value, bool):
        fail(f"{where}: {field} must be true or false")
    return value


def main():
    src, out = sys.argv[1], sys.argv[2]
    try:
        with open(src, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
    except FileNotFoundError:
        fail(f"cannot read {src}")
    except UnicodeDecodeError as exc:
        fail(f"{src} is not valid UTF-8: {exc}")
    except json.JSONDecodeError as exc:
        fail(f"{src} is not valid JSON ({exc.msg}: line {exc.lineno} column {exc.colno})")
    if not isinstance(data, dict):
        fail("top level must be a JSON object with \"indexers\" and/or \"servers\" lists")
    for key in data:
        if key not in ('indexers', 'servers'):
            fail(f"unknown top-level key \"{key}\" (only \"indexers\" and \"servers\" are supported)")
    indexers = data.get('indexers') or []
    servers = data.get('servers') or []
    if not isinstance(indexers, list):
        fail("\"indexers\" must be a list")
    if not isinstance(servers, list):
        fail("\"servers\" must be a list")
    if len(indexers) > MAX_EACH:
        fail(f"at most {MAX_EACH} indexers are supported (got {len(indexers)})")
    if len(servers) > MAX_EACH:
        fail(f"at most {MAX_EACH} servers are supported (got {len(servers)})")
    if not indexers and not servers:
        fail("the file has no indexers and no servers; nothing to add")

    indexer_rows = []
    seen_endpoints = set()
    display_urls = []
    for pos, entry in enumerate(indexers):
        where = f"indexers[{pos}]"
        if not isinstance(entry, dict):
            fail(f"{where} must be an object with \"url\" and \"apiKey\"")
        for key in entry:
            if key not in ('url', 'apiKey'):
                fail(f"{where}: unknown key \"{key}\" (only \"url\" and \"apiKey\" are supported)")
        if 'url' not in entry or 'apiKey' not in entry:
            fail(f"{where} needs both \"url\" and \"apiKey\"")
        url = indexer_address(entry['url'], where)
        endpoint = newznab_endpoint(entry['url'], where)
        if endpoint in seen_endpoints:
            fail(f"{where}: indexer address {url} appears more than once")
        seen_endpoints.add(endpoint)
        key = entry['apiKey']
        if not isinstance(key, str):
            fail(f"{where}: apiKey must be a string")
        check_secret(key.strip(), f"{where}: apiKey")
        row_id = hashlib.sha256(("endpoint:" + endpoint).encode()).hexdigest()[:32]
        indexer_rows.append({'id': row_id, 'url': url, 'apiKey': key.strip()})
        display_urls.append(urlsplit(url).netloc)

    server_rows = []
    seen_servers = set()
    display_hosts = []
    for pos, entry in enumerate(servers):
        where = f"servers[{pos}]"
        if not isinstance(entry, dict):
            fail(f"{where} must be an object with \"host\", \"username\" and \"password\"")
        for key in entry:
            if key not in ('host', 'port', 'username', 'password', 'tls', 'connections', 'backupOnly', 'priority'):
                fail(f"{where}: unknown key \"{key}\"")
        for key in ('host', 'username', 'password'):
            if key not in entry:
                fail(f"{where} needs \"host\", \"username\" and \"password\"")
        host = entry['host']
        if not isinstance(host, str) or not host.strip():
            fail(f"{where}: host must be a non-empty hostname or IP address")
        host = strip_server_host(host, where)
        try:
            ipaddress.ip_address(host.strip('[]'))
        except ValueError:
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}', host):
                fail(f"{where}: host is not a valid hostname or IP address — use a bare hostname with no scheme or path (drop the https://)")
        user = entry['username']
        pw = entry['password']
        if not isinstance(user, str):
            fail(f"{where}: username must be a string")
        if not isinstance(pw, str):
            fail(f"{where}: password must be a string")
        check_secret(user, f"{where}: username")
        check_secret(pw, f"{where}: password")
        port = as_int(entry.get('port'), where, 'port', 1, 65535, 563)
        conns = as_int(entry.get('connections'), where, 'connections', 1, 1000, 10)
        tls = as_bool(entry.get('tls'), where, 'tls', True)
        backup = as_bool(entry.get('backupOnly'), where, 'backupOnly', False)
        priority = as_int(entry.get('priority'), where, 'priority', 0, 999, 1 if backup else 0)
        identity = (host.lower().rstrip('.'), port, user)
        if identity in seen_servers:
            fail(f"{where}: Usenet server {host}:{port} for user {user} appears more than once")
        seen_servers.add(identity)
        row_id = hashlib.sha256(("server:" + host.lower() + ":" + str(port) + ":" + user).encode()).hexdigest()[:32]
        server_rows.append({'id': row_id, 'host': host.strip('[]'), 'port': str(port),
                            'username': user, 'password': pw, 'connections': str(conns),
                            'tls': tls, 'backupOnly': backup, 'priority': priority})
        display_hosts.append(f"{host}:{port}")

    lines = []
    if server_rows:
        lines.append('USENET_EXTRA_SERVERS_B64=' + base64.b64encode(
            json.dumps(server_rows, separators=(',', ':')).encode()).decode())
    if indexer_rows:
        lines.append('USENET_EXTRA_INDEXERS_B64=' + base64.b64encode(
            json.dumps(indexer_rows, separators=(',', ':')).encode()).decode())
    with open(out, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(lines) + '\n')
    summary = f"{len(indexer_rows)} indexer(s)"
    if display_urls:
        summary += ": " + ", ".join(display_urls)
    summary += f"; {len(server_rows)} server(s)"
    if display_hosts:
        summary += ": " + ", ".join(display_hosts)
    print(f"INDEXERS={len(indexer_rows)}")
    print(f"SERVERS={len(server_rows)}")
    print(f"SUMMARY={summary}")


main()
PYEOF
}

validate_aio_indexers_file() {
  [[ -n "$AIO_INDEXERS_FILE" ]] || return 0
  [[ -r "$AIO_INDEXERS_FILE" && -s "$AIO_INDEXERS_FILE" ]] || \
    die "--aio-indexers-file not readable or empty: ${AIO_INDEXERS_FILE}"
  local staging="" err_file="" conv_out="" err_msg=""
  host_mktemp staging || die "Cannot create temp file for --aio-indexers-file"
  chmod 0600 "$staging"
  host_mktemp err_file || die "Cannot create temp file for --aio-indexers-file"
  if ! conv_out="$(aio_indexers_file_convert "$AIO_INDEXERS_FILE" "$staging" 2>"$err_file")"; then
    err_msg="$(cat "$err_file" 2>/dev/null || true)"
    rm -f "$staging" "$err_file"
    die "--aio-indexers-file ${AIO_INDEXERS_FILE}: ${err_msg:-validation failed}"
  fi
  rm -f "$err_file"
  AIO_INDEXERS_STAGING_FILE="$staging"
  AIO_INDEXERS_COUNT="$(printf '%s' "$conv_out" | sed -n 's/^INDEXERS=//p' | head -n1)"
  AIO_SERVERS_COUNT="$(printf '%s' "$conv_out" | sed -n 's/^SERVERS=//p' | head -n1)"
  AIO_INDEXERS_SUMMARY="$(printf '%s' "$conv_out" | sed -n 's/^SUMMARY=//p' | head -n1)"
  log_info "--aio-indexers-file ${AIO_INDEXERS_FILE}: ${AIO_INDEXERS_SUMMARY} (converted to the stack's USENET_EXTRA_* vars; only URLs/hostnames are shown, never API keys or passwords). The extras apply after the stack starts; Usenet must be enabled with a primary server (USENET_HOST/USER/PASS + USENET_ENABLED=true in --aio-env-file) or they are saved to .env but not applied."
  if [[ -z "$AIO_ENV_FILE" ]]; then
    log_info "--aio-indexers-file given without --aio-env-file: set the primary Usenet server in --aio-env-file or in the portal's Usenet settings for the extras to apply."
  fi
}

# is_valid_aio_repo_url <url> — the URL-shape half of
# validate_aio_repo_opts, as a predicate so the wizard can re-prompt
# instead of dying. The leading-dash / whitespace guard stays with the
# caller (validate_aio_repo_opts dies on it; the wizard re-prompts).
is_valid_aio_repo_url() {
  [[ "$1" =~ ^(https://[A-Za-z0-9._-]+(:[0-9]+)?/[A-Za-z0-9._~/%+-]+|ssh://([A-Za-z0-9._-]+@)?[A-Za-z0-9._-]+(:[0-9]+)?/[A-Za-z0-9._~/%+-]+|[A-Za-z0-9._-]+@[A-Za-z0-9._-]+:[A-Za-z0-9._~/%+][A-Za-z0-9._~/%+-]*)$ ]]
}

validate_aio_repo_opts() {
  if [[ -n "$AIO_REPO_URL" && -n "$AIO_COMPOSE_FILE" ]]; then
    die "--aio-repo and --aio-compose are mutually exclusive; choose one."
  fi
  if [[ -n "$AIO_REPO_BRANCH" && -z "$AIO_REPO_URL" ]]; then
    die "--aio-branch requires --aio-repo."
  fi
  if [[ -n "$AIO_REPO_URL" ]]; then
    if [[ "$AIO_REPO_URL" == -* || "$AIO_REPO_URL" =~ [[:space:][:cntrl:]] ]]; then
      die "Invalid --aio-repo '${AIO_REPO_URL}' (must be a safe HTTPS or SSH Git URL)"
    fi
    if ! is_valid_aio_repo_url "$AIO_REPO_URL"; then
      die "Invalid --aio-repo '${AIO_REPO_URL}' (expected safe https://, ssh://, or user@host:path Git URL)"
    fi
  fi
  if [[ -n "$AIO_REPO_BRANCH" ]]; then
    if [[ ! "$AIO_REPO_BRANCH" =~ ^[A-Za-z0-9._/-]+$ ]] || \
       [[ "$AIO_REPO_BRANCH" == -* || "$AIO_REPO_BRANCH" == .* || "$AIO_REPO_BRANCH" == /* || "$AIO_REPO_BRANCH" == */ || "$AIO_REPO_BRANCH" == *..* || "$AIO_REPO_BRANCH" == *//* || "$AIO_REPO_BRANCH" == *.lock ]]; then
      die "Invalid --aio-branch '${AIO_REPO_BRANCH}' (unsafe Git branch/tag ref)"
    fi
  fi
}

validate_media_dir() {
  [[ -n "$MEDIA_DIR" ]] || return 0
  [[ "$MEDIA_DIR" == /* && "$MEDIA_DIR" != *[,:]* ]] || \
    die "Invalid --media-dir '${MEDIA_DIR}' (must be an absolute path without commas or colons)"
  if [[ "$MEDIA_DIR" =~ [[:cntrl:]=] ]]; then
    die "Invalid --media-dir '${MEDIA_DIR}' (control characters and '=' are not allowed)"
  fi
  # The path reaches pct mount arguments and compose volumes; quotes,
  # backticks, '$', '#', and backslashes could alter those contexts.
  case "$MEDIA_DIR" in
    *\"*|*\`*|*\$*|*\'*|*#*|*\\*)
      die "Invalid --media-dir '${MEDIA_DIR}' (quotes, backticks, '\$', '#', and backslashes are not allowed)"
      ;;
  esac
  if [[ "$MEDIA_DIR" =~ (^|/)\.\.?(/|$) ]]; then
    die "Invalid --media-dir '${MEDIA_DIR}' (path traversal '.' or '..' segments are not allowed)"
  fi
  if (( CHOWN_MEDIA_DIR )); then
    local norm_media=""
    norm_media="$(normalize_mount_target "$MEDIA_DIR")"
    if is_protected_system_path "$norm_media" 1; then
      die "Refusing --chown-media-dir on protected system path '${MEDIA_DIR}'."
    fi
    if [[ "${DRY_RUN}" != "1" ]]; then
      if [[ -L "$MEDIA_DIR" ]]; then
        die "Refusing --chown-media-dir on symlink '${MEDIA_DIR}'."
      fi
      if command -v realpath >/dev/null 2>&1; then
        local resolved_media=""
        resolved_media="$(realpath -m -- "$MEDIA_DIR" 2>/dev/null || true)"
        if [[ -n "$resolved_media" ]] && is_protected_system_path "$resolved_media" 1; then
          die "Refusing --chown-media-dir on protected system path '${MEDIA_DIR}' (resolves to '${resolved_media}')."
        fi
      fi
    fi
  fi
}

# --docker-data-dir: absolute path inside the LXC; it is written verbatim
# into /etc/docker/daemon.json (data-root), so it must not contain anything
# that breaks the JSON merge (control characters, quotes) or traverse out.
validate_docker_data_dir() {
  [[ -n "$DOCKER_DATA_DIR" ]] || return 0
  [[ "$DOCKER_DATA_DIR" == /* ]] || die "Invalid --docker-data-dir '${DOCKER_DATA_DIR}' (must be an absolute path)"
  if [[ "$DOCKER_DATA_DIR" =~ [[:cntrl:]\"\\] ]]; then
    die "Invalid --docker-data-dir '${DOCKER_DATA_DIR}' (control characters, quotes and backslashes are not allowed)"
  fi
  # It is JSON-encoded into daemon.json and %q-quoted into the payload,
  # so quotes are already safe there — but backticks, '$', and single
  # quotes are rejected anyway so the value is safe in every context.
  case "$DOCKER_DATA_DIR" in
    *\`*|*\$*|*\'*) die "Invalid --docker-data-dir '${DOCKER_DATA_DIR}' (backticks, '\$', and single quotes are not allowed)" ;;
  esac
  if [[ "$DOCKER_DATA_DIR" =~ (^|/)\.\.?(/|$) ]]; then
    die "Invalid --docker-data-dir '${DOCKER_DATA_DIR}' (path traversal '.' or '..' segments are not allowed)"
  fi
  if [[ "$DOCKER_DATA_DIR" == "/" ]]; then
    die "Invalid --docker-data-dir '/': the Docker data root cannot be the filesystem root"
  fi
}

# --aio-anime yes|no: normalized to 1 or 0.
# --aio-profiles (deprecated): mapped with the migration rules and a warning.
validate_aio_profiles() {
  case "${AIO_ANIME,,}" in
    1|yes|true|on) AIO_ANIME="1" ;;
    0|no|false|off|"") AIO_ANIME="0" ;;
    *) die "Invalid --aio-anime '${AIO_ANIME}' (expected: yes or no)" ;;
  esac
  if [[ -n "$AIO_PROFILES" ]]; then
    local -a profs=()
    local p="" seen="" cleaned="" legacy_anime="0"
    cleaned="${AIO_PROFILES%%#*}"
    IFS=',' read -ra profs <<< "$cleaned"
    [[ "${#profs[@]}" -gt 0 ]] || die "--aio-profiles cannot be empty"
    for p in "${profs[@]}"; do
      p="${p#"${p%%[![:space:]]*}"}"
      p="${p%"${p##*[![:space:]]}"}"
      p="${p#\"}" ; p="${p%\"}" ; p="${p#\'}" ; p="${p%\'}"
      p="${p,,}"
      [[ -n "$p" ]] || continue
      case "$p" in
        anime|anime-db|all) legacy_anime="1" ;;
        core|scrapers|tunnel|test) ;;
        *) die "Invalid profile '${p}' in --aio-profiles '${AIO_PROFILES}' (expected: core, anime, anime-db, scrapers, tunnel, all, test)" ;;
      esac
      case " $seen " in
        *" $p "*) die "Duplicate profile '${p}' in --aio-profiles '${AIO_PROFILES}'" ;;
      esac
      seen+="$p "
    done
    [[ -n "$seen" ]] || die "--aio-profiles cannot be empty"
    if ! wizard_was_given aio-anime; then
      AIO_ANIME="$legacy_anime"
    fi
    log_warn "--aio-profiles is deprecated; use --aio-anime $( (( AIO_ANIME )) && echo yes || echo no ) instead."
  fi
}

validate_timezone_value() {
  if [[ -n "$AIO_TIMEZONE" ]]; then
    if [[ "$AIO_TIMEZONE" =~ (^|/)\.\.?(/|$) ]]; then
      die "Invalid --timezone '${AIO_TIMEZONE}' (path traversal segments are not allowed)"
    fi
    [[ "$AIO_TIMEZONE" =~ ^[A-Za-z0-9_+.-]+(/[A-Za-z0-9_+.-]+)*$ ]] || die "Invalid --timezone '${AIO_TIMEZONE}'"
    if [[ "${DRY_RUN}" != "1" && -d /usr/share/zoneinfo && ! -f "/usr/share/zoneinfo/${AIO_TIMEZONE}" ]]; then
      die "Unknown timezone '${AIO_TIMEZONE}' (not found under /usr/share/zoneinfo)"
    fi
  fi
}

validate_docktun_admin_password() {
  if [[ -n "$DOCKTUN_ADMIN_USER" ]]; then
    if [[ "$DOCKTUN_ADMIN_USER" == *$'\n'* || "$DOCKTUN_ADMIN_USER" == *$'\r'* || "$DOCKTUN_ADMIN_USER" =~ [[:cntrl:]] ]]; then
      die "--docktun-admin-user cannot contain newlines or control characters."
    fi
  fi
  if [[ -n "$DOCKTUN_ADMIN_PASSWORD" ]]; then
    if [[ "$DOCKTUN_ADMIN_PASSWORD" == *$'\n'* || "$DOCKTUN_ADMIN_PASSWORD" == *$'\r'* ]]; then
      die "--docktun-admin-password cannot contain newline characters."
    fi
    local pw_bytes=0
    pw_bytes="$(LC_ALL=C printf '%s' "$DOCKTUN_ADMIN_PASSWORD" | wc -c | tr -d '[:space:]')"
    if (( pw_bytes < 12 || pw_bytes > 72 )); then
      die "--docktun-admin-password must be 12-72 bytes (got ${pw_bytes} bytes; DockTun rejects out-of-range bootstrap passwords)."
    fi
  fi
  if (( TEMPLATE_HYGIENE )) && [[ -n "$DOCKTUN_ADMIN_PASSWORD" ]]; then
    die "--template-hygiene cannot be combined with --docktun-admin-password (avoids baking plaintext passwords into template compose.yml)."
  fi
}

validate_extra_mounts() {
  if (( ${#EXTRA_MOUNTS[@]} == 0 )); then
    return 0
  fi
  local mnt="" host_p="" ct_p="" norm_ct="" docktun_norm=""
  local -A seen_ct_paths=()
  [[ -n "$MEDIA_DIR" ]] && seen_ct_paths["/mnt/media"]=1
  docktun_norm="$(normalize_mount_target "$DOCKTUN_DIR")"
  for mnt in "${EXTRA_MOUNTS[@]}"; do
    [[ "$mnt" == *:* ]] || \
      die "Invalid --mount '${mnt}' (expected <host_path>:<ct_path>)"
    if [[ "$mnt" =~ [[:cntrl:]=] ]]; then
      die "Invalid --mount '${mnt}' (control characters and '=' are not allowed)"
    fi
    host_p="${mnt%%:*}"
    ct_p="${mnt#*:}"
    [[ "$host_p" == /* && "$ct_p" == /* && "$host_p" != *:* && "$ct_p" != *:* && "$host_p" != *,* && "$ct_p" != *,* ]] || \
      die "Invalid --mount '${mnt}' (both paths must be absolute without commas or extra colons)"
    if [[ "$host_p" =~ (^|/)\.\.?(/|$) || "$ct_p" =~ (^|/)\.\.?(/|$) ]]; then
      die "Invalid --mount '${mnt}': path traversal ('.' or '..') segments are not allowed"
    fi
    norm_ct="$(normalize_mount_target "$ct_p")"
    if is_protected_system_path "$norm_ct" 0; then
      die "Invalid --mount '${mnt}': refusing protected container target '${norm_ct}'"
    fi
    if [[ "$norm_ct" == "$docktun_norm" || "$norm_ct" == "${docktun_norm}/"* || "$docktun_norm" == "${norm_ct}/"* ]]; then
      die "Invalid --mount '${mnt}': container target collides with --docktun-dir (${docktun_norm})"
    fi
    if [[ -n "${seen_ct_paths[$norm_ct]+x}" ]]; then
      die "Duplicate container mount target '${norm_ct}' in --mount / --media-dir"
    fi
    seen_ct_paths["$norm_ct"]=1
  done
}

validate_early_cli_inputs() {
  validate_mode_flags
  if (( LIST_MODE )); then
    return 0
  fi
  validate_gpu_and_pci_slot
  if [[ -n "$CTID" ]]; then
    [[ "$CTID" =~ ^[1-9][0-9]*$ ]] && (( 10#$CTID >= 100 )) || die "Invalid CTID '${CTID}'; must be an integer >= 100 without leading zeros."
  elif (( PROVISION_ONLY || DOCTOR_MODE || DESTROY_MODE )); then
    die "A CTID (>= 100) is required."
  fi
  if (( HOST_PREP_ONLY || DESTROY_MODE )); then
    return 0
  fi
  validate_docktun_dir
  if (( DOCTOR_MODE )); then
    return 0
  fi
  validate_timezone_value
  validate_docktun_admin_password
  validate_startup_spec "$STARTUP_SPEC"
  validate_aio_compose_file
  validate_aio_repo_opts
  validate_media_dir
  validate_extra_mounts
}

# Fail fast before LXC creation: host RAM must cover the requested LXC
# memory plus a 2048 MiB host reserve, and the rootfs storage must have
# the requested disk plus a 2 GiB margin. Fatal in real mode, report-only
# in dry-run (a dry-run must stay usable off-host, where pvesm does not
# exist). Called at the end of validate_inputs, which already returns
# early for every mode that does not create (--destroy, --resize-disk,
# --doctor, --list, --host-prep-only); --verify-checksum, --version and
# --help return in main() before validate_inputs runs. --provision-only
# reaches here too, so the checks apply to it as well.
preflight_creation_resources() {
  local reserve_mib=2048 margin_mib=2048
  # --- RAM (MemAvailable, falling back to `free -m`) ---
  local avail_mib="" mem_kb=""
  if [[ -r /proc/meminfo ]]; then
    mem_kb="$(awk '/^MemAvailable:/ {print $2; exit}' /proc/meminfo 2>/dev/null || true)"
    [[ "$mem_kb" =~ ^[0-9]+$ ]] && avail_mib=$(( mem_kb / 1024 ))
  fi
  if [[ -z "$avail_mib" ]] && command -v free >/dev/null 2>&1; then
    avail_mib="$(free -m 2>/dev/null | awk '/^Mem:/ {print $7; exit}' || true)"
  fi
  if [[ -n "$avail_mib" && "$MEMORY" =~ ^[0-9]+$ ]]; then
    local need_mib=$(( 10#$MEMORY + reserve_mib ))
    if (( avail_mib >= need_mib )); then
      log_info "Host preflight: ${avail_mib} MiB RAM available covers LXC memory ${MEMORY} MiB + ${reserve_mib} MiB host reserve."
    elif [[ "${DRY_RUN}" == "1" ]]; then
      log_warn "[DRY-RUN] Host preflight: only ${avail_mib} MiB RAM available, but LXC memory ${MEMORY} MiB + ${reserve_mib} MiB host reserve needs ${need_mib} MiB — a live run would fail here."
    else
      die "Host preflight: only ${avail_mib} MiB RAM available, but LXC memory ${MEMORY} MiB + ${reserve_mib} MiB host reserve needs ${need_mib} MiB. Pass a smaller --memory or free host RAM."
    fi
  elif [[ -z "$avail_mib" ]]; then
    log_info "Host preflight: could not read host free RAM; skipping RAM check."
  fi
  # --- Storage (pvesm status, Available column is KiB — same parse as
  # check_host_storage_and_bridge) ---
  if (( PROVISION_ONLY )); then
    log_info "Host preflight: updating existing LXC ${CTID}; skipping new-disk free-space check on '${STORAGE}'."
    return 0
  fi
  if ! command -v pvesm >/dev/null 2>&1; then
    log_info "Host preflight: pvesm not present; rootfs storage free-space check skipped (run on a Proxmox host to check it)."
    return 0
  fi
  while true; do
    local stor_line="" stor_status="" stor_avail_kb=""
    stor_line="$(pvesm status -content rootdir 2>/dev/null | awk -v s="$STORAGE" 'NR>1 && $1 == s {print $3, $6; exit}' || true)"
    read -r stor_status stor_avail_kb <<< "$stor_line"
    if [[ -z "$stor_status" ]]; then
      log_info "Host preflight: storage '${STORAGE}' not found in 'pvesm status'; free-space check skipped."
      return 0
    fi
    if [[ ! "$stor_avail_kb" =~ ^[0-9]+$ || ! "$DISK" =~ ^[0-9]+$ ]]; then
      return 0
    fi
    local stor_avail_mib=$(( stor_avail_kb / 1024 ))
    local stor_need_mib=$(( 10#$DISK * 1024 + margin_mib ))
    if (( stor_avail_mib >= stor_need_mib )); then
      log_info "Host preflight: storage '${STORAGE}' has ${stor_avail_mib} MiB free, covering disk ${DISK} GiB + ${margin_mib} MiB margin."
      return 0
    fi
    if [[ "${DRY_RUN}" == "1" ]]; then
      log_warn "[DRY-RUN] Host preflight: storage '${STORAGE}' has only ${stor_avail_mib} MiB free, but disk ${DISK} GiB + ${margin_mib} MiB margin needs ${stor_need_mib} MiB — a live run would fail here."
      return 0
    fi
    if [[ "${WIZARD_RAN:-0}" != "1" ]]; then
      die "Host preflight: storage '${STORAGE}' has only ${stor_avail_mib} MiB free, but disk ${DISK} GiB + ${margin_mib} MiB margin needs ${stor_need_mib} MiB. Free space or pass a smaller --disk."
    fi
    # Wizard mode: dying here strands the user mid-install with no way
    # back to the storage choice, so offer to pick another storage or
    # shrink the disk, then re-check. Each pass needs user input, so
    # the loop cannot spin on its own; Abort exits via die.
    log_warn "Host preflight: storage '${STORAGE}' has only ${stor_avail_mib} MiB free, but disk ${DISK} GiB + ${margin_mib} MiB margin needs ${stor_need_mib} MiB."
    local fix_choice=""
    fix_choice="$(wizard_choice "Storage '${STORAGE}' cannot fit a ${DISK} GiB disk — what would you like to do?" "1" \
      "Pick another storage" \
      "Use a smaller disk" \
      "Abort the install")"
    case "$fix_choice" in
      1)
        wizard_prompt_storage force
        ;;
      2)
        wizard_prompt_disk
        ;;
      *)
        die "Aborted: storage '${STORAGE}' cannot fit a ${DISK} GiB disk."
        ;;
    esac
  done
}

# GPU selection check: --gpu auto uses whatever was detected (and says
# so); an explicit vendor that does not match the detected hardware is a
# hard error in real mode — it would silently provision an LXC with no
# usable passthrough, which only shows up later as CPU transcoding — and
# a warning in dry-run. --gpu none and --gpu all skip this (all means
# "every detected vendor", so it cannot mismatch).
validate_gpu_detection() {
  local detected_desc=""
  if [[ -n "$DETECTED_GPU_DESC" ]]; then
    detected_desc="$DETECTED_GPU_DESC"
  elif (( ${DETECTED_GPU_COUNT:-0} > 0 )); then
    detected_desc="${DETECTED_GPU_COUNT} GPU(s) detected"
  else
    detected_desc="no GPU"
  fi
  case "$GPU_MODE" in
    auto)
      if (( ${DETECTED_NVIDIA:-0} || ${DETECTED_INTEL:-0} || ${DETECTED_AMD:-0} )); then
        log_info "GPU auto-detect: using ${detected_desc}."
      else
        log_info "GPU auto-detect: no GPU found on this host; proceeding without GPU passthrough."
      fi
      ;;
    nvidia|intel|amd)
      local want_flag=0
      case "$GPU_MODE" in
        nvidia) want_flag="${DETECTED_NVIDIA:-0}" ;;
        intel) want_flag="${DETECTED_INTEL:-0}" ;;
        amd) want_flag="${DETECTED_AMD:-0}" ;;
      esac
      if (( ! want_flag )); then
        local msg="--gpu ${GPU_MODE} requested, but the host has ${detected_desc}."
        if [[ "${DRY_RUN}" == "1" ]]; then
          log_warn "[DRY-RUN] GPU mismatch: ${msg} A live run would fail here."
        else
          die "GPU mismatch: ${msg} Pass --gpu auto (or the matching vendor) or fix the host GPU."
        fi
      fi
      ;;
    all|none) ;;
  esac
}

# Download a Debian Packages index ($1, .gz or plain) to a temp file and
# print its path (the name keeps the .gz suffix when the URL has one, so
# the matcher below knows whether to zcat it). Returns 2 when the download
# fails (offline, or no curl) — the caller treats that as "cannot tell",
# never as a failure. The caller removes the file.
fetch_packages_index() {
  local url="$1"
  local tmp=""
  command -v curl >/dev/null 2>&1 || return 2
  if [[ -n "${TMP_WORK_DIR:-}" && -d "${TMP_WORK_DIR}" ]]; then
    tmp="$(mktemp "${TMP_WORK_DIR}/packages.XXXXXX")" || return 2
  else
    tmp="$(mktemp)" || return 2
  fi
  if [[ "$url" == *.gz ]]; then
    mv -f "$tmp" "${tmp}.gz" || { rm -f "$tmp"; return 2; }
    tmp="${tmp}.gz"
  fi
  if ! curl -fsSL --proto '=https' --max-time 20 -o "$tmp" "$url" 2>/dev/null; then
    rm -f "$tmp"
    return 2
  fi
  printf '%s\n' "$tmp"
}

# Check whether a downloaded Packages file ($1) contains package $2 at a
# version whose upstream part starts with $3 (the host driver version),
# following the same rule as the payload's lxc_apt_exact_version_spec: the
# version (epoch stripped) must start with the host version followed by -,
# ~, + or end. Returns 0 = found, 1 = absent, 2 = cannot parse (a .gz
# file without zcat).
packages_file_has_version() {
  local file="$1" pkg="$2" host_ver="$3"
  local awk_prog='
    BEGIN { gsub(/\./, "\\.", v) }
    /^Package: / { cur=$2 }
    /^Version: / {
      if (cur == pkg) {
        ver=$2; sub(/^[0-9]+:/, "", ver)
        if (ver ~ ("^" v "([-~+]|$)")) { found=1 }
      }
    }
    END { exit !found }
  '
  if [[ "$file" == *.gz ]]; then
    command -v zcat >/dev/null 2>&1 || return 2
    zcat "$file" 2>/dev/null | awk -v pkg="$pkg" -v v="$host_ver" "$awk_prog"
  else
    awk -v pkg="$pkg" -v v="$host_ver" "$awk_prog" "$file"
  fi
}

# Check one repo index (Packages base URL without suffix; $1) for an
# exact-match compute package and utils package at host driver version $2
# — the two package families the payload requires (have_compute &&
# have_utils), with the payload's exact candidate order:
#   compute: libnvidia-compute-<major>, libnvidia-compute, libcuda1
#   utils:   nvidia-utils-<major>, nvidia-utils, nvidia-smi
# The fallbacks matter: the CUDA repo carries no libnvidia-compute /
# nvidia-utils at all, and Debian non-free carries neither either — in
# practice the match comes from libcuda1 + nvidia-smi (e.g. 535.261.03 in
# bookworm non-free, 570.172.08 in the CUDA repo). The index is downloaded
# once and all candidates are checked against it. Returns 0 = both
# present, 1 = fetched but at least one absent, 2 = could not fetch.
nvidia_repo_has_exact_packages() {
  local base_url="$1" host_ver="$2"
  local major="${host_ver%%.*}"
  local suffix=".gz"
  command -v zcat >/dev/null 2>&1 || suffix=""
  local url="${base_url}/Packages${suffix}"
  local idx=""
  idx="$(fetch_packages_index "$url")" || return 2
  HOST_TMP_PATHS+=("$idx")
  local pkg="" rc=1
  for pkg in "libnvidia-compute-${major}" "libnvidia-compute" "libcuda1"; do
    if packages_file_has_version "$idx" "$pkg" "$host_ver"; then rc=0; break; fi
  done
  if (( rc != 0 )); then
    rm -f -- "$idx"
    return 1
  fi
  rc=1
  for pkg in "nvidia-utils-${major}" "nvidia-utils" "nvidia-smi"; do
    if packages_file_has_version "$idx" "$pkg" "$host_ver"; then rc=0; break; fi
  done
  rm -f -- "$idx"
  return "$rc"
}

# Loud multi-line warning for a degraded NVIDIA run (driver mismatch):
# the LXC is created CPU-only. $1 = host driver version (may be empty),
# $2 = detail message. Never dies; --strict callers die before calling it.
log_nvidia_degraded_warning() {
  local host_ver="$1" detail="$2"
  log_warn "=================================================================="
  log_warn "NVIDIA DRIVER MISMATCH — proceeding WITHOUT GPU passthrough (CPU-only)."
  if [[ -n "$host_ver" ]]; then
    log_warn "  Host driver: ${host_ver}"
  fi
  log_warn "  ${detail}"
  log_warn "  The LXC will be created CPU-only; transcodes run on the CPU."
  if [[ -n "$host_ver" ]]; then
    log_warn "  To enable GPU passthrough, update the host driver to a version with matching userspace packages (e.g. 570.172.08), then re-run with --gpu nvidia."
  else
    log_warn "  To enable GPU passthrough, install/load the host NVIDIA driver first, then re-run with --gpu nvidia."
  fi
  log_warn "  Pass --strict to make a driver mismatch fail the run instead of degrading."
  log_warn "=================================================================="
}

# NVIDIA driver-version match. There is no pinned version: the payload
# installs userspace packages whose version must exactly match the host
# driver (lxc_apt_exact_version_spec), from the CUDA repo for the guest OS
# plus Debian non-free for Debian guests. Check BEFORE creation that those
# repos actually carry exact-match userspace packages
# (libnvidia-compute/libcuda1 + nvidia-utils/nvidia-smi) for the host
# driver version; if they do not, a mismatch degrades the run to CPU-only
# (loud warning, GPU_DRIVER_DEGRADED=1, DO_NVIDIA forced to 0) instead of
# failing — the run can still succeed with less. --strict restores the old
# fail-fast behavior (die). Report-only in dry-run, which never dies.
# Skipped when the mode is not NVIDIA, and skipped (INFO) when the repo
# indexes cannot be fetched (the payload re-checks at provision time, so an
# offline preflight never blocks a run that could still work).
validate_nvidia_driver_match() {
  local want_nvidia=0
  case "$GPU_MODE" in
    nvidia|all) want_nvidia=1 ;;
    auto) (( ${DETECTED_NVIDIA:-0} )) && want_nvidia=1 ;;
  esac
  (( want_nvidia )) || return 0

  # Host driver version: nvidia-smi first, /proc/driver/nvidia/version
  # second (same parse as the payload's lxc_setup_nvidia).
  local host_ver=""
  if command -v nvidia-smi >/dev/null 2>&1; then
    host_ver="$(nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -n1 | tr -d '[:space:]' || true)"
  fi
  if [[ -z "$host_ver" && -r "${HOST_NVIDIA_PROC_VERSION_FILE:-/proc/driver/nvidia/version}" ]]; then
    local content=""
    content="$(cat "${HOST_NVIDIA_PROC_VERSION_FILE:-/proc/driver/nvidia/version}" 2>/dev/null || true)"
    if [[ "$content" =~ Kernel[[:space:]]+Module([[:space:]]+for[[:space:]]+[^[:space:]]+)?[[:space:]]+([0-9]+(\.[0-9]+)+) ]]; then
      host_ver="${BASH_REMATCH[2]}"
    fi
  fi
  if [[ -z "$host_ver" ]]; then
    local msg="--gpu ${GPU_MODE} selected, but no working NVIDIA driver version could be read on the host (nvidia-smi and /proc/driver/nvidia/version both unavailable)."
    if [[ "${DRY_RUN}" == "1" ]]; then
      log_warn "[DRY-RUN] NVIDIA driver match: ${msg} A live run would warn and continue CPU-only (or fail with --strict)."
      GPU_DRIVER_DEGRADED=1
    elif (( STRICT )); then
      die "NVIDIA driver match: ${msg} Install/load the host NVIDIA driver first (or drop --strict to continue CPU-only)."
    else
      log_nvidia_degraded_warning "" "$msg"
      GPU_DRIVER_DEGRADED=1
    fi
    return 0
  fi
  HOST_NVIDIA_DRIVER_VERSION="$host_ver"

  # Guest OS -> CUDA repo (same mapping as the payload's lxc_setup_nvidia).
  local cuda_repo="debian12" deb_codename="bookworm"
  case "${OS_CHOICE,,}" in
    debian13) cuda_repo="debian13"; deb_codename="trixie" ;;
    ubuntu2404) cuda_repo="ubuntu2404"; deb_codename="" ;;
    ubuntu2204) cuda_repo="ubuntu2204"; deb_codename="" ;;
    *) cuda_repo="debian12"; deb_codename="bookworm" ;;
  esac
  local -a repo_bases=()
  repo_bases+=("https://developer.download.nvidia.com/compute/cuda/repos/${cuda_repo}/x86_64")
  if [[ -n "$deb_codename" ]]; then
    repo_bases+=("https://deb.debian.org/debian/dists/${deb_codename}/non-free/binary-amd64")
  fi
  local base="" rc=0 checked=0 found=0 found_base=""
  for base in "${repo_bases[@]}"; do
    rc=0
    nvidia_repo_has_exact_packages "$base" "$host_ver" || rc=$?
    if (( rc == 0 )); then found=1; found_base="$base"; break; fi
    if (( rc == 1 )); then checked=1; fi
    # rc == 2: fetch failed — do not count as a check, try the next repo.
  done
  if (( found )); then
    log_info "NVIDIA driver match: host driver ${host_ver} has exact-match userspace packages in ${found_base}."
    return 0
  fi
  if (( ! checked )); then
    log_info "NVIDIA driver match: could not fetch the CUDA/Debian package indexes (offline?); skipping the userspace check — the payload re-checks at provision time."
    return 0
  fi
  local deb_suffix=""
  [[ -n "$deb_codename" ]] && deb_suffix=" or Debian ${deb_codename} non-free"
  local msg="host driver ${host_ver} has no exact-match userspace packages (libnvidia-compute/libcuda1 + nvidia-utils/nvidia-smi) in the CUDA repo for ${cuda_repo}${deb_suffix} — the payload cannot install NVIDIA userspace for this driver. Update the host driver to a version with matching userspace packages, or install the host driver from the CUDA repo."
  if [[ "${DRY_RUN}" == "1" ]]; then
    log_warn "[DRY-RUN] NVIDIA driver match: ${msg} A live run would warn and continue CPU-only (or fail with --strict)."
    GPU_DRIVER_DEGRADED=1
  elif (( STRICT )); then
    die "NVIDIA driver match: ${msg} (or drop --strict to continue CPU-only)."
  else
    log_nvidia_degraded_warning "$host_ver" "$msg"
    GPU_DRIVER_DEGRADED=1
  fi
}

# More fail-fast preflight (same creation-modes-only, same real-mode-die /
# dry-run-warn split as preflight_creation_resources; called beside it at
# the end of validate_inputs): the bridge must exist, a static IP must be
# free on the LAN, :80 must be free when zeroconf is on, the host should
# have at least as many CPU cores as requested (warn-only — Proxmox allows
# overcommit), and the endpoints the run needs must be reachable.
preflight_creation_network() {
  # --- Bridge exists (/sys/class/net, plus OVS fallback — same check as
  # check_host_storage_and_bridge, which only runs it in real mode) ---
  if [[ -n "$BRIDGE" ]]; then
    if [[ -d "/sys/class/net/${BRIDGE}" ]] || { command -v ovs-vsctl >/dev/null 2>&1 && ovs-vsctl br-exists "$BRIDGE" >/dev/null 2>&1; }; then
      log_info "Host preflight: bridge '${BRIDGE}' exists."
    else
      local msg="bridge '${BRIDGE}' does not exist on this host (checked /sys/class/net/${BRIDGE} and ovs-vsctl)."
      if [[ "${DRY_RUN}" == "1" ]]; then
        log_warn "[DRY-RUN] Host preflight: ${msg} A live run would fail here."
      else
        die "Host preflight: ${msg} Pass an existing bridge with --bridge."
      fi
    fi
  fi
  # --- Static IP free on the LAN (arping first, else a short ping) ---
  if [[ "${IP_ADDR,,}" != "dhcp" ]]; then
    local bare_ip="${IP_ADDR%/*}" ip_conflict=0
    if command -v arping >/dev/null 2>&1; then
      local arp_rc=0
      arping -c 2 -w 3 -I "$BRIDGE" "$bare_ip" >/dev/null 2>&1 || arp_rc=$?
      if (( arp_rc == 0 )); then
        ip_conflict=1
      elif (( arp_rc == 1 )); then
        log_info "Host preflight: static IP ${bare_ip} got no ARP reply (appears free)."
      else
        log_info "Host preflight: could not ARP-check ${bare_ip} (arping exit ${arp_rc}); skipping the IP-conflict check."
      fi
    elif command -v ping >/dev/null 2>&1; then
      local ping_rc=0
      ping -c 1 -W 2 "$bare_ip" >/dev/null 2>&1 || ping_rc=$?
      if (( ping_rc == 0 )); then
        ip_conflict=1
      elif (( ping_rc == 1 )); then
        log_info "Host preflight: static IP ${bare_ip} did not answer ping (appears free)."
      else
        log_info "Host preflight: could not ping-check ${bare_ip} (ping exit ${ping_rc}); skipping the IP-conflict check."
      fi
    else
      log_info "Host preflight: neither arping nor ping is available; static-IP conflict check skipped."
    fi
    if (( ip_conflict )); then
      local msg="static IP ${bare_ip} already answers on the LAN."
      if [[ "${DRY_RUN}" == "1" ]]; then
        log_warn "[DRY-RUN] Host preflight: ${msg} A live run would fail here."
      else
        die "Host preflight: ${msg} Pick a free IP with --ip."
      fi
    fi
  fi
  # --- Port 80 free when zeroconf is on (docktun-zeroconf binds :80) ---
  if (( WITH_ZEROCONF )); then
    local port80_listener=""
    if command -v ss >/dev/null 2>&1; then
      port80_listener="$(ss -tln 2>/dev/null | awk '$1 == "LISTEN" && $4 ~ /:80$/ {print $4; exit}' || true)"
    fi
    if [[ -z "$port80_listener" ]]; then
      # Fallback (no ss): /proc/net/tcp{,6} LISTEN sockets (state 0A)
      # whose local port is 0050.
      port80_listener="$(awk '$2 ~ /:0050$/ && $4 == "0A" {print $2; exit}' /proc/net/tcp /proc/net/tcp6 2>/dev/null || true)"
    fi
    if [[ -n "$port80_listener" ]]; then
      local msg="something is already listening on host :80 (${port80_listener}); docktun-zeroconf binds :80."
      if [[ "${DRY_RUN}" == "1" ]]; then
        log_warn "[DRY-RUN] Host preflight: ${msg} A live run would fail here."
      else
        die "Host preflight: ${msg} Stop it, or pass --no-zeroconf."
      fi
    else
      log_info "Host preflight: host :80 is free (zeroconf can bind it)."
    fi
  fi
  # --- CPU cores (warn-only: Proxmox allows overcommit) ---
  local host_cores=""
  if command -v nproc >/dev/null 2>&1; then
    host_cores="$(nproc 2>/dev/null || true)"
  elif [[ -r /proc/cpuinfo ]]; then
    host_cores="$(grep -c '^processor' /proc/cpuinfo 2>/dev/null || true)"
  fi
  if [[ "$host_cores" =~ ^[0-9]+$ && "$CORES" =~ ^[0-9]+$ ]] && (( 10#$host_cores < 10#$CORES )); then
    local msg="host has ${host_cores} CPU core(s) but ${CORES} were requested — Proxmox allows overcommit (expect slower builds/transcodes)."
    if [[ "${DRY_RUN}" == "1" ]]; then
      log_warn "[DRY-RUN] Host preflight: ${msg} A live run would warn (or fail with --strict)."
    elif (( STRICT )); then
      die "Host preflight: ${msg} Pass fewer --cores or drop --strict."
    else
      log_warn "Host preflight: ${msg}"
    fi
  elif [[ -n "$host_cores" ]]; then
    log_info "Host preflight: host has ${host_cores} CPU core(s); ${CORES} requested."
  fi
  # --- Internet reachable (endpoints this run actually needs) ---
  if command -v curl >/dev/null 2>&1; then
    local -a endpoints=("https://raw.githubusercontent.com" "https://download.proxmox.com")
    local -a failed=()
    local ep="" code=""
    for ep in "${endpoints[@]}"; do
      code="$(curl -sSI --proto '=https' --max-time 8 -o /dev/null -w '%{http_code}' "$ep" 2>/dev/null || true)"
      if [[ -z "$code" || "$code" == "000" ]]; then
        failed+=("$ep")
      fi
    done
    if (( ${#failed[@]} > 0 )); then
      local msg="cannot reach ${failed[*]} — the run needs them (template mirror / GitHub raw)."
      if [[ "${DRY_RUN}" == "1" ]]; then
        log_warn "[DRY-RUN] Host preflight: ${msg} A live run would fail here."
      else
        die "Host preflight: ${msg} Check host DNS/network first."
      fi
    else
      log_info "Host preflight: template/GitHub endpoints reachable."
    fi
  else
    log_info "Host preflight: curl not found; internet-reachability check skipped."
  fi
}

validate_inputs() {
  validate_mode_flags

  if (( LIST_MODE )); then
    return 0
  fi

  validate_gpu_and_pci_slot

  if [[ "$HOST_PREP_ONLY" == "1" ]]; then
    resolve_effective_gpus
    return 0
  fi

  [[ "$CTID" =~ ^[1-9][0-9]*$ ]] && (( 10#$CTID >= 100 )) || die "Invalid CTID '${CTID}'; must be an integer >= 100 without leading zeros."

  if (( DESTROY_MODE )); then
    return 0
  fi

  if (( RESIZE_MODE )); then
    [[ "$RESIZE_SIZE" =~ ^\+[0-9]+[GM]$ ]] || die "Invalid --resize-disk size '${RESIZE_SIZE}' (expected a growth amount, e.g. +32G or +512M)"
    return 0
  fi

  [[ "$DOCKTUN_PORT" =~ ^[1-9][0-9]*$ ]] && (( 10#$DOCKTUN_PORT >= 1 && 10#$DOCKTUN_PORT <= 65535 )) || die "Invalid --docktun-port '${DOCKTUN_PORT}'"
  if [[ "$DOCKTUN_PORT" == "8080" ]]; then
    log_warn "--docktun-port 8080 collides with Wolf Den if you run it in this LXC (it defaults to 8080); Docker treats 0.0.0.0:8080 as overlapping, so Wolf Den would fail to start. Pass --docktun-port 8081 if you run Wolf Den here."
  fi
  validate_docktun_dir
  [[ "$ADMIN_USER" =~ ^[a-z_][a-z0-9_-]*$ ]] || die "Invalid --admin-user '${ADMIN_USER}' (must be a valid Linux username)"
  case "$ADMIN_USER" in
    root|daemon|bin|sys|sync|games|man|lp|mail|news|uucp|proxy|www-data|backup|list|irc|_apt|nobody|systemd-network|systemd-resolve|messagebus|sshd|docker|ubuntu|debian)
      die "Invalid --admin-user '${ADMIN_USER}': system account names cannot be used."
      ;;
  esac

  if (( DOCTOR_MODE )); then
    resolve_effective_gpus
    return 0
  fi

  if (( PROVISION_ONLY )) && (( ${#CREATION_FLAGS_USED[@]} > 0 )); then
    log_warn "--provision-only ignores container-creation flags (${CREATION_FLAGS_USED[*]})."
  fi

  validate_timezone_value
  if (( 10#$DOCKTUN_PORT == 80 && WITH_ZEROCONF == 1 )); then
    die "--docktun-port 80 conflicts with docktun-zeroconf (port 80). Use a different --docktun-port or pass --no-zeroconf."
  fi
  validate_docktun_admin_password
  validate_aio_compose_file
  validate_aio_env_file
  validate_aio_indexers_file
  validate_aio_repo_opts
  validate_docker_data_dir
  validate_aio_profiles
  [[ "$AIO_DOMAIN" =~ ^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)*$ ]] || \
    die "Invalid --domain '${AIO_DOMAIN}' (expected valid hostname)"

  if [[ "$LAN_SUBNETS" == *$'\n'* || "$LAN_SUBNETS" == *$'\r'* || "$LAN_SUBNETS" =~ [[:cntrl:]] ]]; then
    die "Invalid --lan-subnets (newlines and control characters are not allowed)"
  fi
  local -a lan_tokens=()
  local tok="" valid_lan_count=0
  IFS=',' read -ra lan_tokens <<< "$LAN_SUBNETS"
  for tok in "${lan_tokens[@]}"; do
    tok="${tok#"${tok%%[![:space:]]*}"}"
    tok="${tok%"${tok##*[![:space:]]}"}"
    [[ -z "$tok" ]] && continue
    is_valid_cidr "$tok" || die "Invalid CIDR '${tok}' in --lan-subnets"
    valid_lan_count=$((valid_lan_count + 1))
  done
  (( valid_lan_count > 0 )) || die "--lan-subnets must contain at least one valid IPv4 or IPv6 CIDR."

  local inline_key="" file_keys="" combined_keys=""
  if [[ -n "$SSH_PUBKEY" ]]; then
    SSH_PUBKEY="${SSH_PUBKEY//$'\r'/}"
    inline_key="$(grep -vE '^[[:space:]]*(#|$)' <<< "$SSH_PUBKEY" | head -n1 || true)"
    is_valid_ssh_pubkey_line "$inline_key" || die "--ssh-pubkey did not contain a valid SSH public key"
    SSH_PUBKEY="$inline_key"
  fi
  if [[ -n "$SSH_PUBKEY_FILE" ]]; then
    [[ -r "$SSH_PUBKEY_FILE" && -s "$SSH_PUBKEY_FILE" ]] || die "SSH public key file not readable or empty: ${SSH_PUBKEY_FILE}"
    local line=""
    while IFS= read -r line || [[ -n "$line" ]]; do
      line="${line%$'\r'}"
      if is_valid_ssh_pubkey_line "$line"; then
        file_keys+="${line}"$'\n'
      fi
    done < "$SSH_PUBKEY_FILE"
    [[ -n "$file_keys" ]] || die "No valid SSH public key found in ${SSH_PUBKEY_FILE}"
  fi

  if [[ -n "$inline_key" && -n "$file_keys" ]]; then
    combined_keys="${inline_key}"$'\n'"${file_keys}"
    SSH_PUBKEY="${combined_keys%$'\n'}"
    if [[ "${DRY_RUN}" != "1" ]]; then
      ensure_tmp_dir
      SSH_PUBKEY_FILE="${TMP_WORK_DIR}/authorized_key.pub"
      printf '%s\n' "$SSH_PUBKEY" > "$SSH_PUBKEY_FILE"
      chmod 0644 "$SSH_PUBKEY_FILE"
    fi
  elif [[ -n "$inline_key" ]]; then
    if [[ "${DRY_RUN}" == "1" ]]; then
      SSH_PUBKEY_FILE="/tmp/dry-run-authorized_key.pub"
    else
      ensure_tmp_dir
      SSH_PUBKEY_FILE="${TMP_WORK_DIR}/authorized_key.pub"
      printf '%s\n' "$SSH_PUBKEY" > "$SSH_PUBKEY_FILE"
      chmod 0644 "$SSH_PUBKEY_FILE"
    fi
  elif [[ -n "$file_keys" ]]; then
    SSH_PUBKEY="${file_keys%$'\n'}"
  else
    log_warn "No SSH public key configured; container SSH will retain PasswordAuthentication yes, but '${ADMIN_USER}' has no password set yet (PermitRootLogin is prohibit-password). Enter via 'pct enter ${CTID}' and run 'passwd ${ADMIN_USER}' to enable SSH login."
  fi

  if (( ! PROVISION_ONLY )); then
    [[ "$CORES" =~ ^[1-9][0-9]*$ ]] && (( 10#$CORES >= 1 )) || die "Invalid --cores '${CORES}'"
    [[ "$MEMORY" =~ ^[1-9][0-9]*$ ]] && (( 10#$MEMORY >= 512 )) || die "Invalid --memory '${MEMORY}' (min 512)"
    if (( 10#$MEMORY < 1024 )); then
      log_warn "Memory ${MEMORY} MiB yields /dev/shm < 512 MiB (Proxmox LXC defaults /dev/shm to 50% of RAM); consider >= 1024 MiB for Docker/FFmpeg/Postgres workloads."
    fi
    # Only warn on an explicitly requested small value: the 8192 MiB default
    # is a working size, so a default run stays quiet. Below it, the
    # AIOStreams core stack's per-service mem_limit caps (~9.6 GiB summed)
    # exceed the LXC and the stack can starve (OOM kills / capped services).
    if [[ " ${CREATION_FLAGS_USED[*]} " == *" --memory "* ]] && (( 10#$MEMORY < 8192 )); then
      log_warn "Memory ${MEMORY} MiB is below the 8192 MiB default: the AIOStreams core stack's per-service mem_limit caps sum to ~9.6 GiB, so a small LXC can starve the stack (OOM kills / capped services). Use the default or pass --memory 12288 (16384 with --aio-anime yes) when the host has room."
    fi
    [[ "$SWAP" =~ ^(0|[1-9][0-9]*)$ ]] || die "Invalid --swap '${SWAP}'"
    [[ "$DISK" =~ ^[1-9][0-9]*$ ]] && (( 10#$DISK >= 4 )) || die "Invalid --disk '${DISK}' (min 4 GiB)"
    [[ -n "$HOSTNAME" && "$HOSTNAME" =~ ^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)*$ ]] || \
      die "Invalid --hostname '${HOSTNAME}'"
    [[ -n "$STORAGE" ]] || die "--storage cannot be empty"
    [[ -n "$TEMPLATE_STORAGE" ]] || die "--template-storage cannot be empty"
    [[ -n "$BRIDGE" ]] || die "--bridge cannot be empty"

    if [[ -n "$VLAN_TAG" ]]; then
      [[ "$VLAN_TAG" =~ ^[1-9][0-9]*$ ]] && (( 10#$VLAN_TAG >= 1 && 10#$VLAN_TAG <= 4094 )) || \
        die "Invalid --vlan '${VLAN_TAG}' (expected integer 1-4094)"
    fi
    if [[ -n "$MTU_BYTES" ]]; then
      [[ "$MTU_BYTES" =~ ^[1-9][0-9]*$ ]] && (( 10#$MTU_BYTES >= 576 && 10#$MTU_BYTES <= 65535 )) || \
        die "Invalid --mtu '${MTU_BYTES}' (expected integer 576-65535)"
    fi
    validate_startup_spec "$STARTUP_SPEC"
    validate_media_dir
    validate_extra_mounts

    case "$OS_CHOICE" in
      debian12|debian13|ubuntu2404) ;;
      *) die "Unsupported --os '${OS_CHOICE}'. Expected: debian12|debian13|ubuntu2404" ;;
    esac

    if [[ "${IP_ADDR,,}" != "dhcp" ]]; then
      is_valid_ipv4_cidr "$IP_ADDR" || die "Invalid --ip '${IP_ADDR}'; expected IPv4 CIDR (e.g. 192.168.1.50/24) or 'dhcp'."
      local ip_prefix="${IP_ADDR#*/}"
      if (( 10#$ip_prefix < 1 || 10#$ip_prefix > 32 )); then
        die "Invalid --ip '${IP_ADDR}'; CIDR prefix must be between 1 and 32."
      fi
      if [[ -z "$GW_ADDR" ]]; then
        log_warn "Static IP '${IP_ADDR}' specified without --gw; container may lack a default route."
      fi
    else
      IP_ADDR="dhcp"
      log_info "DHCP in use: the LXC address can change on a lease renewal, which also moves the BASE_URL derived from it. For a stable setup, prefer a static IP (--ip <cidr> --gw <gw>) or a DHCP reservation for this LXC."
    fi
    if [[ -n "$GW_ADDR" ]]; then
      is_valid_ipv4 "$GW_ADDR" || die "Invalid --gw '${GW_ADDR}'; expected valid IPv4 address."
    fi
    if [[ -n "$DNS_ADDR" ]]; then
      [[ "$DNS_ADDR" != *,* ]] || die "Invalid --dns '${DNS_ADDR}'; separate multiple nameservers with spaces, not commas."
      local dns_tok=""
      local -a dns_toks=()
      read -ra dns_toks <<< "$DNS_ADDR"
      for dns_tok in ${dns_toks[@]+"${dns_toks[@]}"}; do
        is_valid_ipv4 "$dns_tok" || is_valid_ipv6 "$dns_tok" || die "Invalid --dns entry '${dns_tok}'"
      done
    fi

    if check_ctid_exists_cluster "$CTID"; then
      die "CTID ${CTID} already exists in Proxmox cluster."
    fi
  fi

  # Creation-gated preflight: runs for create and --provision-only only
  # (every other mode returned above). Detection already ran in
  # auto_detect_defaults before this point.
  preflight_creation_resources
  preflight_creation_network
  validate_gpu_detection
  validate_nvidia_driver_match

  resolve_effective_gpus
}

# ============================================================================
# Proxmox Host Preparation
# ============================================================================

write_file_managed() {
  local target="$1"
  local mode="$2"
  local content="$3"

  if [[ "${DRY_RUN}" == "1" ]]; then
    log_info "[DRY-RUN] Would write ${target} (mode ${mode})"
    return 0
  fi

  local dir="" tmp_file=""
  dir="$(dirname "$target")"
  mkdir -p "$dir"
  host_mktemp tmp_file "${target}.XXXXXX" || die "Cannot create temp file for ${target}"
  printf '%s' "$content" > "$tmp_file"
  chmod "$mode" "$tmp_file"
  mv "$tmp_file" "$target"
}

backup_once() {
  local file="$1"
  [[ -f "$file" ]] || return 0
  local backup_dir="${APT_BACKUP_DIR:-/var/backups/proxmox-lxc-apt}"
  local flat="${file#/}"
  flat="${flat//\//_}"
  local backup_path="${backup_dir}/${flat}.bak"
  if [[ ! -f "$backup_path" ]]; then
    run_cmd mkdir -p "$backup_dir"
    run_cmd cp -a "$file" "$backup_path"
  fi
  return 0
}

enable_nonfree_in_list_file() {
  local file="$1"
  [[ -f "$file" ]] || return 0

  local updated="" rc=0
  updated="$(awk '
    BEGIN { changed = 0 }
    /^[[:space:]]*(deb|deb-src)[[:space:]]+/ {
      if (($0 ~ /([a-z0-9-]+\.)*debian\.org/ || $0 ~ /https?:\/\/[^[:space:]]+\/debian(-security)?([[:space:]]|\/|$)/) && $0 !~ /proxmox\.com/) {
        line = $0
        comment = ""
        hash_idx = index(line, "#")
        if (hash_idx > 0) {
          comment = substr(line, hash_idx)
          line = substr(line, 1, hash_idx - 1)
          sub(/[[:space:]]+$/, "", line)
        }
        has_nf = (line ~ /(^|[[:space:]])non-free([[:space:]]|$)/)
        has_nff = (line ~ /(^|[[:space:]])non-free-firmware([[:space:]]|$)/)
        if (!has_nf) {
          line = line " non-free"
          changed = 1
        }
        if (!has_nff) {
          line = line " non-free-firmware"
          changed = 1
        }
        if (comment != "") {
          line = line " " comment
        }
        print line
        next
      }
    }
    { print }
    END { if (changed == 0) exit 10 }
  ' "$file")" && rc=0 || rc=$?

  if [[ "$rc" -eq 0 ]]; then
    log_info "Updating legacy APT list for non-free/non-free-firmware: ${file}"
    backup_once "$file"
    write_file_managed "$file" 0644 "${updated}"$'\n'
  elif [[ "$rc" -eq 10 ]]; then
    log_info "Legacy APT list already configured or non-Debian: ${file}"
  else
    die "Failed processing ${file}"
  fi
}

enable_nonfree_in_sources_file() {
  local file="$1"
  [[ -f "$file" ]] || return 0

  local updated="" rc=0
  updated="$(awk '
    function strip_comment(s,    idx) {
      idx = index(s, "#")
      if (idx > 0) s = substr(s, 1, idx - 1)
      return s
    }
    function flush_stanza(    i, cur_key, code, key, rest, uris_val, enabled_val, comp_val, comp_last_idx, has_debian, enabled_ok, has_nf, has_nff, cl, cidx, ccomment) {
      if (n == 0) return
      cur_key = ""
      uris_val = ""
      enabled_val = ""
      comp_val = ""
      comp_last_idx = 0
      for (i = 1; i <= n; i++) {
        if (lines[i] ~ /^[[:space:]]*#/) {
          continue
        }
        if (lines[i] ~ /^[A-Za-z0-9_-]+:/) {
          code = strip_comment(lines[i])
          key = code
          sub(/:.*$/, "", key)
          rest = code
          sub(/^[A-Za-z0-9_-]+:[[:space:]]*/, "", rest)
          cur_key = tolower(key)
          if (cur_key == "uris") uris_val = uris_val " " rest
          else if (cur_key == "enabled") enabled_val = enabled_val " " rest
          else if (cur_key == "components") {
            comp_val = comp_val " " rest
            comp_last_idx = i
          }
        } else if (lines[i] ~ /^[[:space:]]+/ && cur_key != "") {
          rest = strip_comment(lines[i])
          if (cur_key == "uris") uris_val = uris_val " " rest
          else if (cur_key == "enabled") enabled_val = enabled_val " " rest
          else if (cur_key == "components") {
            comp_val = comp_val " " rest
            comp_last_idx = i
          }
        } else {
          cur_key = ""
        }
      }
      has_debian = ((uris_val ~ /([a-z0-9-]+\.)*debian\.org/ || uris_val ~ /https?:\/\/[^[:space:]]+\/debian(-security)?([[:space:]]|\/|$)/) && uris_val !~ /proxmox\.com/)
      enabled_ok = (tolower(enabled_val) !~ /(^|[[:space:]])(no|false|0)([[:space:]]|$)/)
      if (has_debian && enabled_ok && comp_last_idx > 0) {
        has_nf = (comp_val ~ /(^|[[:space:]])non-free([[:space:]]|$)/)
        has_nff = (comp_val ~ /(^|[[:space:]])non-free-firmware([[:space:]]|$)/)
        if (!has_nf || !has_nff) {
          cl = lines[comp_last_idx]
          ccomment = ""
          cidx = index(cl, "#")
          if (cidx > 0) {
            ccomment = substr(cl, cidx)
            cl = substr(cl, 1, cidx - 1)
          }
          sub(/[[:space:]]+$/, "", cl)
          if (!has_nf) {
            cl = cl " non-free"
            changed = 1
          }
          if (!has_nff) {
            cl = cl " non-free-firmware"
            changed = 1
          }
          if (ccomment != "") {
            cl = cl " " ccomment
          }
          lines[comp_last_idx] = cl
        }
      }
      for (i = 1; i <= n; i++) {
        out[++out_n] = lines[i]
      }
      n = 0
    }
    BEGIN { n = 0; out_n = 0; changed = 0 }
    /^[[:space:]]*$/ {
      flush_stanza()
      out[++out_n] = $0
      next
    }
    {
      lines[++n] = $0
    }
    END {
      flush_stanza()
      if (changed == 0) exit 10
      for (i = 1; i <= out_n; i++) {
        print out[i]
      }
    }
  ' "$file")" && rc=0 || rc=$?

  if [[ "$rc" -eq 0 ]]; then
    log_info "Updating deb822 APT source for non-free/non-free-firmware: ${file}"
    backup_once "$file"
    write_file_managed "$file" 0644 "${updated}"$'\n'
  elif [[ "$rc" -eq 10 ]]; then
    log_info "deb822 APT source already configured or non-Debian: ${file}"
  else
    die "Failed processing ${file}"
  fi
}

configure_host_apt_nonfree() {
  log_info "Ensuring host Debian non-free and non-free-firmware components are enabled..."
  local apt_dir="${HOST_APT_DIR:-/etc/apt}"
  local f=""
  if [[ -f "${apt_dir}/sources.list" ]]; then
    enable_nonfree_in_list_file "${apt_dir}/sources.list"
  fi
  local -a list_files=() source_files=()
  glob_matches list_files "${apt_dir}/sources.list.d/*.list"
  glob_matches source_files "${apt_dir}/sources.list.d/*.sources"
  for f in ${list_files[@]+"${list_files[@]}"}; do
    enable_nonfree_in_list_file "$f"
  done
  for f in ${source_files[@]+"${source_files[@]}"}; do
    enable_nonfree_in_sources_file "$f"
  done
}

configure_host_network_modules() {
  local mods=(
    tun
    wireguard
    br_netfilter
    ip_tables
    iptable_filter
    iptable_nat
    xt_conntrack
    xt_MASQUERADE
    nf_nat
  )
  local content="# Managed by proxmox-lxc.sh for LXC Docker / DockTun / WireGuard networking"$'\n'
  local m=""
  for m in "${mods[@]}"; do
    content+="${m}"$'\n'
  done

  log_info "Persisting networking kernel modules in /etc/modules-load.d/media-lxc-net.conf"
  write_file_managed "/etc/modules-load.d/media-lxc-net.conf" 0644 "$content"

  for m in "${mods[@]}"; do
    if ! run_cmd modprobe "$m"; then
      log_warn "Could not modprobe '${m}' (may be built-in or unavailable on this kernel)."
    fi
  done
}

configure_host_sysctl() {
  log_info "Configuring host global sysctls in /etc/sysctl.d/99-media-lxc.conf"
  local content=""
  content="$(cat <<'EOF'
# Managed by proxmox-lxc.sh for media/Docker/Redis/AIOStreams LXC workloads
vm.overcommit_memory = 1
fs.inotify.max_user_watches = 524288
fs.inotify.max_user_instances = 1024
net.core.somaxconn = 4096
EOF
)"
  write_file_managed "/etc/sysctl.d/99-media-lxc.conf" 0644 "${content}"$'\n'
  if command -v sysctl >/dev/null 2>&1; then
    run_cmd sysctl -p /etc/sysctl.d/99-media-lxc.conf || run_cmd sysctl --system
  fi
}

setup_nvidia_host() {
  log_info "Configuring NVIDIA host driver & pre-start device initialization..."

  local kver=""
  kver="$(uname -r)"
  local cuda_repo="debian12"
  case "${OS_CODENAME:-}" in
    trixie) cuda_repo="debian13" ;;
    bookworm) cuda_repo="debian12" ;;
    *)
      log_warn "Unrecognized host Debian codename '${OS_CODENAME:-unknown}'; defaulting CUDA repo to debian12."
      cuda_repo="debian12"
      ;;
  esac

  local nv_driver_present=0
  if [[ -r "${HOST_NVIDIA_PROC_VERSION_FILE:-/proc/driver/nvidia/version}" ]]; then
    nv_driver_present=1
  elif command -v dpkg-query >/dev/null 2>&1; then
    local nv_pkg=""
    for nv_pkg in nvidia-kernel-dkms nvidia-kernel-open-dkms nvidia-open-kernel-dkms nvidia-open; do
      if dpkg-query -W -f='${Status}\n' "$nv_pkg" 2>/dev/null | grep -qE '^(install|hold) ok installed$'; then
        nv_driver_present=1
        break
      fi
    done
  fi

  local need_headers=0
  [[ ! -d "/lib/modules/${kver}/build" ]] && need_headers=1

  if (( need_headers || ! nv_driver_present )); then
    run_cmd apt-get update
  fi

  if (( need_headers )); then
    local -a hdr_pkgs=()
    local hcand=""
    for hcand in "proxmox-headers-${kver}" "proxmox-default-headers" "pve-headers-${kver}" "linux-headers-${kver}"; do
      if [[ "${DRY_RUN}" == "1" ]] || apt-cache show "$hcand" >/dev/null 2>&1; then
        hdr_pkgs+=("$hcand")
        break
      fi
    done
    if (( ${#hdr_pkgs[@]} > 0 )); then
      log_info "Ensuring kernel headers (${hdr_pkgs[*]})..."
      run_cmd env DEBIAN_FRONTEND=noninteractive apt-get install -y "${hdr_pkgs[@]}" curl gnupg ca-certificates
    else
      log_warn "No kernel headers package matched for '${kver}'; installing base tools only."
      run_cmd env DEBIAN_FRONTEND=noninteractive apt-get install -y curl gnupg ca-certificates
    fi
  else
    log_info "Kernel headers already present at /lib/modules/${kver}/build."
  fi

  log_info "Blacklisting nouveau in /etc/modprobe.d/blacklist-nouveau.conf"
  local nouveau_conf=""
  nouveau_conf="$(cat <<'EOF'
blacklist nouveau
options nouveau modeset=0
EOF
)"
  write_file_managed "/etc/modprobe.d/blacklist-nouveau.conf" 0644 "${nouveau_conf}"$'\n'

  if (( nv_driver_present )); then
    log_info "Existing NVIDIA host driver detected (active module or DKMS/open package); skipping CUDA driver install while configuring udev/modprobe/prestart."
  else
    if (( ! need_headers )); then
      run_cmd env DEBIAN_FRONTEND=noninteractive apt-get install -y curl gnupg ca-certificates
    fi
    local list_file="/etc/apt/sources.list.d/cuda-${cuda_repo}-x86_64.list"
    local sources_file="/etc/apt/sources.list.d/cuda-${cuda_repo}-x86_64.sources"
    local -a old_cuda_files=()
    glob_matches old_cuda_files "/etc/apt/sources.list.d/cuda-debian*.list" "/etc/apt/sources.list.d/cuda-debian*.sources"
    local f=""
    for f in ${old_cuda_files[@]+"${old_cuda_files[@]}"}; do
      if [[ "$f" != "$list_file" && "$f" != "$sources_file" ]]; then
        run_cmd rm -f "$f"
      fi
    done

    local keyring_url="https://developer.download.nvidia.com/compute/cuda/repos/${cuda_repo}/x86_64/cuda-keyring_1.1-1_all.deb"
    ensure_tmp_dir
    local keyring_tmp="${TMP_WORK_DIR}/cuda-keyring_1.1-1_all.deb"
    if [[ ! -s /usr/share/keyrings/cuda-archive-keyring.gpg ]]; then
      run_cmd curl -fsSL --proto '=https' "$keyring_url" -o "$keyring_tmp"
      run_cmd dpkg -i "$keyring_tmp"
    fi

    if [[ ! -f "$list_file" && ! -f "$sources_file" ]]; then
      local cuda_list="deb [signed-by=/usr/share/keyrings/cuda-archive-keyring.gpg] https://developer.download.nvidia.com/compute/cuda/repos/${cuda_repo}/x86_64/ /"
      write_file_managed "$list_file" 0644 "${cuda_list}"$'\n'
    fi

    run_cmd apt-get update
    run_cmd env DEBIAN_FRONTEND=noninteractive apt-get install -y \
      nvidia-driver-cuda nvidia-kernel-dkms nvidia-persistenced

    if [[ "${DRY_RUN}" != "1" ]] && command -v dkms >/dev/null 2>&1; then
      local dkms_out=""
      dkms_out="$(dkms status 2>/dev/null || true)"
      [[ -n "$dkms_out" ]] && log_info "DKMS status: ${dkms_out//$'\n'/; }"
      if grep -qiE 'nvidia.*(broken|error)' <<< "$dkms_out"; then
        die "NVIDIA DKMS module build failed for kernel ${kver}; inspect 'dkms status' and /var/lib/dkms/nvidia/*/build/make.log."
      fi
    fi
  fi

  log_info "Enabling nvidia-drm modeset=1 and persisting NVIDIA modules at boot..."
  write_file_managed "/etc/modprobe.d/nvidia-drm.conf" 0644 $'options nvidia-drm modeset=1\n'

  local nv_mods=""
  nv_mods="$(cat <<'EOF'
nvidia
nvidia_modeset
nvidia_uvm
nvidia_drm
EOF
)"
  write_file_managed "/etc/modules-load.d/nvidia.conf" 0644 "${nv_mods}"$'\n'

  log_info "Installing /etc/udev/rules.d/70-nvidia-lxc.rules for unprivileged nvidia-caps permissions..."
  local nv_udev_rules=""
  nv_udev_rules="$(cat <<'EOF'
# Allow unprivileged LXC containers to access NVIDIA capability device nodes
SUBSYSTEM=="nvidia-caps", KERNEL=="nvidia-cap*", MODE="0666"
EOF
)"
  write_file_managed "/etc/udev/rules.d/70-nvidia-lxc.rules" 0644 "${nv_udev_rules}"$'\n'
  if command -v udevadm >/dev/null 2>&1; then
    run_cmd udevadm control --reload-rules || log_warn "udevadm control --reload-rules failed (udev daemon may not be running)."
    run_cmd udevadm trigger --subsystem-match=nvidia-caps || true
  fi

  if (( ! nv_driver_present )) && command -v update-initramfs >/dev/null 2>&1; then
    run_cmd update-initramfs -u -k all
  fi

  if [[ "${DRY_RUN}" != "1" && ! -r "${HOST_NVIDIA_PROC_VERSION_FILE:-/proc/driver/nvidia/version}" ]]; then
    if [[ ! -d /sys/module/nouveau ]]; then
      log_info "nouveau is not loaded; attempting to modprobe NVIDIA kernel modules..."
      local nvm=""
      for nvm in nvidia nvidia_modeset nvidia_uvm nvidia_drm; do
        modprobe "$nvm" >/dev/null 2>&1 || true
      done
    fi
  fi

  log_info "Installing nvidia-lxc-prestart.service (Before=pve-guests.service)..."
  local service_unit=""
  service_unit="$(cat <<'EOF'
[Unit]
Description=Pre-initialize NVIDIA device nodes for Proxmox LXCs before guest startup
After=systemd-modules-load.service nvidia-persistenced.service
Before=pve-guests.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/sh -c 'found=0; for f in /proc/driver/nvidia/gpus/*/information; do [ -r "$f" ] || continue; m=$(awk "/Device Minor:/ {print \$3; exit}" "$f" 2>/dev/null); [ -n "$m" ] && /usr/bin/nvidia-modprobe -u -c"$m" -m >/dev/null 2>&1 && found=1 || true; done; [ "$found" -eq 0 ] && /usr/bin/nvidia-modprobe -u -c0 -m >/dev/null 2>&1 || true; /usr/bin/nvidia-smi >/dev/null 2>&1 || true; udevadm settle --timeout=5 >/dev/null 2>&1 || true'

[Install]
WantedBy=multi-user.target
EOF
)"
  write_file_managed "/etc/systemd/system/nvidia-lxc-prestart.service" 0644 "${service_unit}"$'\n'

  if command -v systemctl >/dev/null 2>&1; then
    run_cmd systemctl daemon-reload
    if [[ "${DRY_RUN}" == "1" ]] || systemctl list-unit-files nvidia-persistenced.service 2>/dev/null | grep -q 'nvidia-persistenced\.service'; then
      run_cmd systemctl enable nvidia-persistenced.service || true
      run_cmd systemctl start nvidia-persistenced.service || log_warn "nvidia-persistenced start deferred until reboot."
    fi
    run_cmd systemctl enable nvidia-lxc-prestart.service
    run_cmd systemctl start nvidia-lxc-prestart.service || true
  fi

  if [[ "${DRY_RUN}" != "1" && ! -r "${HOST_NVIDIA_PROC_VERSION_FILE:-/proc/driver/nvidia/version}" ]]; then
    log_warn "NVIDIA kernel module is not yet active (nouveau may still be loaded). Reboot the Proxmox host before creating/starting NVIDIA LXCs."
  fi
  return 0
}

setup_intel_host() {
  log_info "Configuring Intel iGPU/Arc host tools..."
  if [[ "$DETECTED_INTEL_DRIVER" == "xe" ]]; then
    log_info "Intel 'xe' kernel driver detected (GuC/HuC enabled natively; skipping i915 modprobe options)."
  elif [[ "$DETECTED_INTEL_DRIVER" == "i915" ]]; then
    log_info "Intel 'i915' kernel driver detected (retaining safe kernel defaults without forcing enable_guc=3)."
  fi
  run_cmd apt-get update
  run_cmd env DEBIAN_FRONTEND=noninteractive apt-get install -y intel-gpu-tools
}

setup_amd_host() {
  log_info "Configuring AMD GPU/APU host support..."
  if dpkg-query -W -f='${Status}\n' pve-firmware 2>/dev/null | grep -qE '^(install|hold) ok installed$'; then
    log_info "pve-firmware is installed (already includes AMD GPU firmware; skipping firmware-amd-graphics)."
  elif command -v pveversion >/dev/null 2>&1; then
    log_info "Proxmox VE host detected; skipping firmware-amd-graphics to avoid conflicting with pve-firmware."
  else
    run_cmd apt-get update
    run_cmd env DEBIAN_FRONTEND=noninteractive apt-get install -y firmware-amd-graphics
  fi
}

setup_wolf_input_host() {
  log_info "Configuring Wolf virtual input modules (uinput, uhid) and udev rules..."
  local wolf_mods=""
  wolf_mods="$(cat <<'EOF'
uinput
uhid
EOF
)"
  write_file_managed "/etc/modules-load.d/wolf-input.conf" 0644 "${wolf_mods}"$'\n'
  run_cmd modprobe uinput || log_warn "Could not load uinput module."
  run_cmd modprobe uhid || log_warn "Could not load uhid module."

  local udev_rules=""
  udev_rules="$(cat <<'EOF'
# Virtual input permissions and seat isolation for Wolf/Moonlight streaming containers
KERNEL=="uinput", SUBSYSTEM=="misc", MODE="0660", GROUP="input", OPTIONS+="static_node=uinput"
KERNEL=="uhid", SUBSYSTEM=="misc", MODE="0660", GROUP="input", OPTIONS+="static_node=uhid"
SUBSYSTEM=="input", DEVPATH=="*/virtual/input/*", MODE="0666", ENV{ID_SEAT}="seat9"
KERNEL=="hidraw*", ATTRS{name}=="*Wolf*", MODE="0666", ENV{ID_SEAT}="seat9"
EOF
)"
  write_file_managed "/etc/udev/rules.d/85-wolf-virtual-inputs.rules" 0644 "${udev_rules}"$'\n'

  if command -v udevadm >/dev/null 2>&1; then
    run_cmd udevadm control --reload-rules || log_warn "udevadm control --reload-rules failed (udev daemon may not be running)."
    run_cmd udevadm trigger --subsystem-match=misc || true
    run_cmd udevadm trigger --subsystem-match=input || true
  fi
  return 0
}

preflight_host_checks() {
  if (( PREFLIGHT_DONE )); then
    return 0
  fi
  PREFLIGHT_DONE=1

  local apt_dir="${HOST_APT_DIR:-/etc/apt}"
  local -a apt_files=() extra_lists=() extra_sources=()
  [[ -f "${apt_dir}/sources.list" ]] && apt_files+=("${apt_dir}/sources.list")
  glob_matches extra_lists "${apt_dir}/sources.list.d/*.list"
  glob_matches extra_sources "${apt_dir}/sources.list.d/*.sources"
  apt_files+=(${extra_lists[@]+"${extra_lists[@]}"} ${extra_sources[@]+"${extra_sources[@]}"})

  local af="" has_active_enterprise=0
  for af in ${apt_files[@]+"${apt_files[@]}"}; do
    [[ -r "$af" ]] || continue
    if [[ "$af" == *.sources ]]; then
      if awk '
        function strip_comment(s, idx) {
          idx = index(s, "#")
          if (idx > 0) s = substr(s, 1, idx - 1)
          return s
        }
        BEGIN { ent=0; dis=0; found=0; cur_key="" }
        /^[[:space:]]*$/ { if (ent && !dis) found=1; ent=0; dis=0; cur_key=""; next }
        /^[[:space:]]*#/ { next }
        /^[A-Za-z0-9_-]+:/ {
          line = strip_comment($0)
          key = line; sub(/:.*$/, "", key); cur_key = tolower(key)
          rest = line; sub(/^[A-Za-z0-9_-]+:[[:space:]]*/, "", rest)
          if (cur_key == "uris" && rest ~ /enterprise\.proxmox\.com/) ent = 1
          if (cur_key == "enabled" && tolower(rest) ~ /(^|[[:space:]])(no|false|0)([[:space:]]|$)/) dis = 1
          next
        }
        /^[[:space:]]+/ && cur_key != "" {
          rest = strip_comment($0)
          if (cur_key == "uris" && rest ~ /enterprise\.proxmox\.com/) ent = 1
          if (cur_key == "enabled" && tolower(rest) ~ /(^|[[:space:]])(no|false|0)([[:space:]]|$)/) dis = 1
          next
        }
        { cur_key = "" }
        END { if (ent && !dis) found=1; exit !found }
      ' "$af" 2>/dev/null; then
        has_active_enterprise=1
        break
      fi
    else
      if grep -qE '^[[:space:]]*(deb|deb-src)[[:space:]].*enterprise\.proxmox\.com' "$af" 2>/dev/null; then
        has_active_enterprise=1
        break
      fi
    fi
  done

  if (( has_active_enterprise )); then
    local sub_active=0
    if command -v pvesubscription >/dev/null 2>&1; then
      if pvesubscription get 2>/dev/null | grep -qiE 'status:[[:space:]]*active'; then
        sub_active=1
      fi
    fi
    if (( ! sub_active )); then
      log_warn "Active 'enterprise.proxmox.com' APT repository detected without an active PVE subscription; APT updates may fail with 401 Unauthorized unless switched to pve-no-subscription."
    fi
  fi

  local amd_needs_apt=0
  if (( ${DO_AMD:-0} )); then
    if ! { command -v dpkg-query >/dev/null 2>&1 && dpkg-query -W -f='${Status}\n' pve-firmware 2>/dev/null | grep -qE '^(install|hold) ok installed$'; } && \
       ! command -v pveversion >/dev/null 2>&1; then
      amd_needs_apt=1
    fi
  fi
  local skip_net_probe=0
  if (( HOST_PREP_ONLY )) && [[ "$GPU_MODE" == "none" || ( "${GPUS_RESOLVED:-0}" == "1" && "${DO_NVIDIA:-0}" == "0" && "${DO_INTEL:-0}" == "0" && "$amd_needs_apt" == "0" ) ]]; then
    skip_net_probe=1
  fi
  if (( skip_net_probe )); then
    log_info "Skipping remote deb.debian.org network probe (--host-prep-only with no GPU APT installs required)."
    return 0
  fi

  local probe_proxy="" env_proxy=""
  if command -v apt-config >/dev/null 2>&1; then
    local apt_cfg_out="" apt_https_proxy="" apt_http_proxy="" cand_proxy=""
    apt_cfg_out="$(apt-config dump Acquire::http::Proxy Acquire::https::Proxy 2>/dev/null || true)"
    apt_https_proxy="$(awk -F'"' '/^Acquire::https::Proxy "/ {print $2; exit}' <<< "$apt_cfg_out" || true)"
    apt_http_proxy="$(awk -F'"' '/^Acquire::http::Proxy "/ {print $2; exit}' <<< "$apt_cfg_out" || true)"
    for cand_proxy in "$apt_https_proxy" "$apt_http_proxy"; do
      if [[ -n "$cand_proxy" && "${cand_proxy^^}" != "DIRECT" && "${cand_proxy,,}" != "false" ]]; then
        probe_proxy="$cand_proxy"
        break
      fi
    done
  fi
  if [[ -z "$probe_proxy" ]]; then
    env_proxy="${https_proxy:-${HTTPS_PROXY:-${http_proxy:-${HTTP_PROXY:-}}}}"
  fi

  local net_fail=0
  if [[ -n "$probe_proxy" ]]; then
    if command -v curl >/dev/null 2>&1; then
      if ! curl -fsSIL --max-time 5 --proxy "$probe_proxy" https://deb.debian.org >/dev/null 2>&1 && \
         ! curl -fsSIL --max-time 5 --proxy "$probe_proxy" http://deb.debian.org >/dev/null 2>&1; then
        net_fail=1
      fi
    fi
  elif [[ -n "$env_proxy" ]]; then
    if command -v curl >/dev/null 2>&1; then
      if ! curl -fsSIL --max-time 5 https://deb.debian.org >/dev/null 2>&1 && \
         ! curl -fsSIL --max-time 5 http://deb.debian.org >/dev/null 2>&1; then
        net_fail=1
      fi
    fi
  else
    if command -v getent >/dev/null 2>&1 && ! getent ahosts deb.debian.org >/dev/null 2>&1; then
      net_fail=1
    fi
    if (( ! net_fail )) && command -v curl >/dev/null 2>&1; then
      if ! curl -fsSIL --max-time 5 https://deb.debian.org >/dev/null 2>&1; then
        net_fail=1
      fi
    fi
  fi
  if (( net_fail )); then
    if [[ "${DRY_RUN}" == "1" ]]; then
      log_warn "[DRY-RUN] Host pre-flight DNS/HTTPS check to deb.debian.org failed; verify host DNS/proxy/firewall before live APT/pveam operations."
    else
      die "Host pre-flight network check failed (DNS/HTTPS to deb.debian.org unreachable). Verify /etc/resolv.conf, gateway, proxy, or firewall before running APT/pveam."
    fi
  fi
}

# ensure_host_locale — generate the locale named by HOST_WANT_LOCALE when
# it is missing (minimal Proxmox/Debian hosts commonly claim en_US.UTF-8
# without ever generating it, so every perl/apt call warns). Best-effort
# only: logs a warning and returns 1 on failure, never dies — the LC_ALL
# export at the top already keeps this script's own output quiet.
# Uses HOST_WANT_LOCALE, not LC_ALL, because the top already overrode LC_ALL.
ensure_host_locale() {
  local want="${HOST_WANT_LOCALE:-}"
  [[ -n "$want" ]] || return 0
  case "${want,,}" in
    c|c.utf-8|c.utf8|posix) return 0 ;;
  esac
  [[ "$want" =~ ^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z0-9-]+)?(@[A-Za-z0-9-]+)?$ ]] || return 0
  local want_norm="" have_norm=""
  want_norm="$(printf '%s' "$want" | tr '[:upper:]' '[:lower:]' | tr -d '-')"
  have_norm="$(locale -a 2>/dev/null | tr '[:upper:]' '[:lower:]' | tr -d '-' || true)"
  if grep -qxF "$want_norm" <<< "$have_norm"; then
    return 0
  fi
  log_info "Locale '${want}' is not generated on this host; generating it so perl/apt stop warning."
  if ! command -v locale-gen >/dev/null 2>&1; then
    run_cmd apt-get update || true
    if ! run_cmd env DEBIAN_FRONTEND=noninteractive apt-get install -y locales; then
      log_warn "Could not install 'locales'; locale '${want}' stays ungenerated (cosmetic warnings may continue)."
      return 1
    fi
  fi
  if ! run_cmd locale-gen "$want"; then
    log_warn "locale-gen '${want}' failed; locale stays ungenerated (cosmetic warnings may continue)."
    return 1
  fi
  if command -v update-locale >/dev/null 2>&1; then
    run_cmd update-locale "LANG=$want" || log_warn "update-locale failed; the generated locale still works for new shells."
  fi
  return 0
}

run_host_preparation() {
  preflight_host_checks
  ensure_host_locale || true
  log_info "Preparing Proxmox VE host (shared driver mode, never vfio-pci)..."
  if command -v lspci >/dev/null 2>&1; then
    if [[ -n "$PCI_SLOT" ]]; then
      local slot_drv=""
      slot_drv="$(get_pci_kernel_driver "$PCI_SLOT" || true)"
      if [[ "$slot_drv" == "vfio-pci" ]]; then
        die "Target GPU ${PCI_SLOT} is bound to vfio-pci! Shared LXC passthrough requires the host kernel driver (never vfio-pci)."
      fi
    else
      local vfio_check=""
      vfio_check="$(lspci -k 2>/dev/null | awk '
        /(VGA|3D|Display)/ { blk=$0; in_gpu=1; next }
        /^[^[:space:]]/ { in_gpu=0 }
        in_gpu { blk=blk "\n" $0; if (/Kernel driver in use:[[:space:]]*vfio-pci/) print blk }
      ' || true)"
      if [[ -n "$vfio_check" ]]; then
        log_warn "Detected GPU(s) bound to vfio-pci! Shared LXC passthrough requires the host kernel driver (never vfio-pci):"
        log_warn "$vfio_check"
      fi
    fi
  fi

  configure_host_apt_nonfree
  configure_host_network_modules
  configure_host_sysctl

  if (( DO_NVIDIA )); then setup_nvidia_host; fi
  if (( DO_INTEL )); then setup_intel_host; fi
  if (( DO_AMD )); then setup_amd_host; fi
  if (( WITH_WOLF_INPUT )); then setup_wolf_input_host; fi

  log_success "Proxmox host preparation complete."
}

# ============================================================================
# Proxmox LXC Creation & Shared GPU Passthrough
# ============================================================================

check_host_storage_and_bridge() {
  if command -v pvesm >/dev/null 2>&1; then
    local root_line="" root_status="" root_avail_kb="" tpl_status=""
    root_line="$(pvesm status -content rootdir 2>/dev/null | awk -v s="$STORAGE" 'NR>1 && $1 == s {print $3, $6; exit}' || true)"
    read -r root_status root_avail_kb <<< "$root_line"
    tpl_status="$(pvesm status -content vztmpl 2>/dev/null | awk -v s="$TEMPLATE_STORAGE" 'NR>1 && $1 == s {print $3; exit}' || true)"
    if [[ "$root_status" != "active" ]]; then
      if [[ "${DRY_RUN}" == "1" ]]; then
        log_warn "[DRY-RUN] Storage '${STORAGE}' is not active/rootdir-capable (status='${root_status:-missing}')."
      else
        die "Storage '${STORAGE}' is missing, inactive, or does not support 'rootdir' content (status='${root_status:-missing}')."
      fi
    elif [[ "$root_avail_kb" =~ ^[0-9]+$ && "$DISK" =~ ^[0-9]+$ ]]; then
      local req_kb=$(( 10#$DISK * 1024 * 1024 ))
      if (( root_avail_kb > 0 && root_avail_kb < req_kb )); then
        local avail_gb=$(( root_avail_kb / 1024 / 1024 ))
        log_warn "Storage '${STORAGE}' reports ${avail_gb} GiB (${root_avail_kb} KiB) available (< requested --disk ${DISK} GiB); verify capacity or thin-provisioning headroom."
      fi
    fi
    if [[ "$tpl_status" != "active" ]]; then
      if [[ "${DRY_RUN}" == "1" ]]; then
        log_warn "[DRY-RUN] Template storage '${TEMPLATE_STORAGE}' is not active/vztmpl-capable (status='${tpl_status:-missing}')."
      else
        die "Template storage '${TEMPLATE_STORAGE}' is missing, inactive, or does not support 'vztmpl' content (status='${tpl_status:-missing}')."
      fi
    fi
  fi

  if [[ "${DRY_RUN}" != "1" && -d /sys/class/net ]]; then
    if [[ ! -d "/sys/class/net/${BRIDGE}/bridge" ]] && \
       ! { command -v ovs-vsctl >/dev/null 2>&1 && ovs-vsctl br-exists "$BRIDGE" >/dev/null 2>&1; } && \
       [[ ! -d "/sys/class/net/${BRIDGE}" ]]; then
      die "Proxmox network bridge '${BRIDGE}' does not exist (checked /sys/class/net/${BRIDGE} and ovs-vsctl)."
    fi
  fi
}

resolve_template() {
  case "$OS_CHOICE" in
    debian12)
      LXC_OSTYPE="debian"
      TPL_PATTERN="debian-12-standard_"
      ;;
    debian13)
      LXC_OSTYPE="debian"
      TPL_PATTERN="debian-13-standard_"
      ;;
    ubuntu2404)
      LXC_OSTYPE="ubuntu"
      TPL_PATTERN="ubuntu-24.04-standard_"
      ;;
  esac

  if ! command -v pveam >/dev/null 2>&1; then
    if [[ "${DRY_RUN}" == "1" ]]; then
      LXC_TEMPLATE="${TEMPLATE_STORAGE}:vztmpl/${TPL_PATTERN}dryrun_amd64.tar.zst"
      log_info "[DRY-RUN] pveam not present; using placeholder template ${LXC_TEMPLATE}"
      return 0
    fi
    die "'pveam' command not found; must be run on a Proxmox VE host."
  fi

  local existing_volid=""
  existing_volid="$(pveam list "$TEMPLATE_STORAGE" 2>/dev/null | awk -v pat="$TPL_PATTERN" '
    {
      name = $1
      sub(/^.*\//, "", name)
      if (index(name, pat) == 1 && name ~ /amd64/) print $1
    }
  ' | sort -V | tail -n1 || true)"
  if [[ -n "$existing_volid" ]]; then
    LXC_TEMPLATE="$existing_volid"
    log_info "Using cached template: ${LXC_TEMPLATE}"
    return 0
  fi

  log_info "Updating Proxmox appliance index (pveam update)..."
  run_cmd pveam update

  local avail_tpl=""
  avail_tpl="$(pveam available --section system 2>/dev/null | awk -v pat="$TPL_PATTERN" 'index($2, pat) == 1 && $2 ~ /amd64/ {print $2}' | sort -V | tail -n1 || true)"
  if [[ -z "$avail_tpl" ]]; then
    if [[ "${DRY_RUN}" == "1" ]]; then
      LXC_TEMPLATE="${TEMPLATE_STORAGE}:vztmpl/${TPL_PATTERN}dryrun_amd64.tar.zst"
      log_info "[DRY-RUN] Would download latest ${TPL_PATTERN}* template into ${TEMPLATE_STORAGE}"
      return 0
    fi
    die "No available amd64 template matching '${TPL_PATTERN}' from pveam available --section system"
  fi

  log_info "Downloading template ${avail_tpl} to ${TEMPLATE_STORAGE}..."
  run_cmd pveam download "$TEMPLATE_STORAGE" "$avail_tpl"
  LXC_TEMPLATE="${TEMPLATE_STORAGE}:vztmpl/${avail_tpl}"
}

append_lxc_conf_lines() {
  local conf_file="/etc/pve/lxc/${CTID}.conf"
  local line=""
  for line in "$@"; do
    if [[ "${DRY_RUN}" == "1" ]]; then
      log_info "[DRY-RUN] Would append to ${conf_file}: ${line}"
      continue
    fi
    local live_cfg=""
    if [[ -f "$conf_file" ]]; then
      live_cfg="$(strip_pct_snapshots "$(cat "$conf_file" 2>/dev/null || true)")"
    fi
    if ! grep -qxF -- "$line" <<< "$live_cfg" 2>/dev/null; then
      if [[ -f "$conf_file" ]] && grep -qE '^\[' "$conf_file" 2>/dev/null; then
        ensure_tmp_dir
        local tmp_conf="${TMP_WORK_DIR}/lxc_${CTID}.conf"
        AWK_INS="$line" awk '
          BEGIN { ins = ENVIRON["AWK_INS"]; inserted = 0 }
          !inserted && /^\[/ { print ins; inserted = 1 }
          { print }
          END { if (!inserted) print ins }
        ' "$conf_file" > "$tmp_conf"
        [[ -s "$tmp_conf" ]] || die "Failed updating ${conf_file}: generated temp config is empty."
        cat "$tmp_conf" > "$conf_file"
      else
        printf '%s\n' "$line" >> "$conf_file"
      fi
    fi
  done
}

is_pve_ge_82() {
  [[ -n "${PVE_MAJOR:-}" && -n "${PVE_MINOR:-}" ]] || return 1
  (( PVE_MAJOR > 8 )) || (( PVE_MAJOR == 8 && PVE_MINOR >= 2 ))
}

resolve_nvidia_minors_for_slot() {
  local slot="${1:-}"
  local info_file="" minor=""
  local -a found=() gpu_info_files=()

  glob_matches gpu_info_files "/proc/driver/nvidia/gpus/*/information"

  for info_file in ${gpu_info_files[@]+"${gpu_info_files[@]}"}; do
    [[ -r "$info_file" ]] || continue
    local dir_slot=""
    dir_slot="$(basename "$(dirname "$info_file")")"
    if [[ -z "$slot" || "${dir_slot,,}" == "${slot,,}" ]]; then
      minor="$(awk '/Device Minor:/ {print $3; exit}' "$info_file" 2>/dev/null || true)"
      if [[ "$minor" =~ ^[0-9]+$ ]]; then
        found+=("$minor")
      fi
    fi
  done

  if (( ${#found[@]} == 0 )) && command -v nvidia-smi >/dev/null 2>&1; then
    local smi_out="" idx="" bus_id=""
    smi_out="$(nvidia-smi --query-gpu=index,pci.bus_id --format=csv,noheader 2>/dev/null || true)"
    while IFS=',' read -r idx bus_id; do
      idx="$(tr -d '[:space:]' <<< "$idx")"
      bus_id="$(tr -d '[:space:]' <<< "$bus_id")"
      if [[ "$bus_id" =~ ^0000([0-9a-fA-F]{4}:.*)$ ]]; then
        bus_id="${BASH_REMATCH[1]}"
      fi
      if [[ -z "$slot" || "${bus_id,,}" == "${slot,,}" ]]; then
        if [[ "$idx" =~ ^[0-9]+$ ]]; then
          found+=("$idx")
        fi
      fi
    done <<< "$smi_out"
  fi

  if (( ${#found[@]} == 0 )); then
    return 1
  fi
  printf '%s\n' "${found[@]}" | awk '!seen[$0]++' | sort -n
}

resolve_nvidia_pci_slots() {
  local -a slots=() gpu_dirs=()
  if [[ -n "$PCI_SLOT" ]]; then
    printf '%s\n' "$PCI_SLOT"
    return 0
  fi
  glob_matches gpu_dirs "/proc/driver/nvidia/gpus/*"
  local d="" slot_base=""
  for d in ${gpu_dirs[@]+"${gpu_dirs[@]}"}; do
    [[ -d "$d" ]] || continue
    slot_base="$(basename "$d")"
    slots+=("${slot_base,,}")
  done
  if (( ${#slots[@]} == 0 )) && command -v nvidia-smi >/dev/null 2>&1; then
    local smi_out="" bus_id=""
    smi_out="$(nvidia-smi --query-gpu=pci.bus_id --format=csv,noheader 2>/dev/null || true)"
    while IFS= read -r bus_id; do
      bus_id="$(tr -d '[:space:]' <<< "$bus_id")"
      if [[ "$bus_id" =~ ^0000([0-9a-fA-F]{4}:.*)$ ]]; then
        bus_id="${BASH_REMATCH[1]}"
      fi
      if [[ -n "$bus_id" ]]; then
        slots+=("${bus_id,,}")
      fi
    done <<< "$smi_out"
  fi
  if (( ${#slots[@]} == 0 )) && command -v lspci >/dev/null 2>&1; then
    local line=""
    while IFS= read -r line; do
      if [[ -n "$line" ]]; then
        slots+=("${line,,}")
      fi
    done < <(lspci -Dnn 2>/dev/null | awk '/VGA|3D|Display/ && (/NVIDIA/ || /\[10de:/) {print $1}')
  fi
  if (( ${#slots[@]} > 0 )); then
    printf '%s\n' "${slots[@]}" | awk '!seen[$0]++'
  fi
}

resolve_dri_nodes_for_slot() {
  local slot="${1:-}"
  local -n _out_r="$2"
  local -n _out_c="$3"
  [[ -n "$slot" ]] || return 0

  local r_node="" c_node=""
  if [[ -e "/dev/dri/by-path/pci-${slot}-render" ]]; then
    r_node="$(readlink -f "/dev/dri/by-path/pci-${slot}-render" 2>/dev/null || true)"
    [[ -n "$r_node" ]] && _out_r+=("$r_node")
  fi
  if [[ -z "$r_node" ]]; then
    local -a sys_r=()
    local sr=""
    glob_matches sys_r "/sys/bus/pci/devices/${slot}/drm/renderD*"
    for sr in ${sys_r[@]+"${sys_r[@]}"}; do
      _out_r+=("/dev/dri/${sr##*/}")
    done
  fi

  if [[ -e "/dev/dri/by-path/pci-${slot}-card" ]]; then
    c_node="$(readlink -f "/dev/dri/by-path/pci-${slot}-card" 2>/dev/null || true)"
    [[ -n "$c_node" ]] && _out_c+=("$c_node")
  fi
  if [[ -z "$c_node" ]]; then
    local -a sys_c=()
    local sc=""
    glob_matches sys_c "/sys/bus/pci/devices/${slot}/drm/card*"
    for sc in ${sys_c[@]+"${sys_c[@]}"}; do
      _out_c+=("/dev/dri/${sc##*/}")
    done
  fi
}

ensure_nvidia_prestart_hook() {
  local -a minors=("$@")
  if (( ${#minors[@]} == 0 )); then
    minors=("0")
  fi
  local hook_path="/usr/local/libexec/nvidia-lxc-prestart-${CTID}.sh"
  local modprobe_cmds="" m=""
  for m in "${minors[@]}"; do
    modprobe_cmds+="/usr/bin/nvidia-modprobe -u -c${m} -m >/dev/null 2>&1 || true"$'\n'
  done
  local hook_body=""
  hook_body="#!/usr/bin/env bash"$'\n'"${modprobe_cmds}/usr/bin/nvidia-smi >/dev/null 2>&1 || true"$'\n'"command -v udevadm >/dev/null 2>&1 && udevadm settle --timeout=5 >/dev/null 2>&1 || true"
  if [[ "${DRY_RUN}" == "1" ]]; then
    log_info "[DRY-RUN] Would write executable NVIDIA pre-start hook ${hook_path} (minors: ${minors[*]})" >&2
  else
    mkdir -p /usr/local/libexec
    printf '%s\n' "$hook_body" > "$hook_path"
    chmod 0755 "$hook_path"
  fi
  printf '%s\n' "$hook_path"
}

configure_nvidia_passthrough() {
  log_info "Configuring shared NVIDIA GPU passthrough for LXC ${CTID}..."

  local -a nv_minors=()
  local m=""
  if mapfile -t nv_minors < <(resolve_nvidia_minors_for_slot "$PCI_SLOT") && (( ${#nv_minors[@]} > 0 )); then
    :
  else
    if [[ "${DRY_RUN}" == "1" ]]; then
      nv_minors=("0")
      log_warn "[DRY-RUN] NVIDIA driver not active on this host; simulating resolved device index ${nv_minors[0]}."
    else
      die "Could not resolve /dev/nvidia<N> for PCI slot '${PCI_SLOT:-auto}'. Run host prep and reboot first."
    fi
  fi

  if [[ "${DRY_RUN}" != "1" ]]; then
    if command -v nvidia-modprobe >/dev/null 2>&1; then
      for m in "${nv_minors[@]}"; do
        nvidia-modprobe -u -c"${m}" -m >/dev/null 2>&1 || true
      done
    fi
    if command -v nvidia-smi >/dev/null 2>&1; then
      nvidia-smi >/dev/null 2>&1 || true
    fi
  fi

  local -a nv_majors=()
  local nv_dev="" nv_major=""
  for m in "${nv_minors[@]}"; do
    nv_dev="/dev/nvidia${m}"
    nv_major="195"
    if [[ -c "$nv_dev" ]]; then
      nv_major="$(get_char_major "$nv_dev")" || die "Failed to determine major device number for ${nv_dev}"
    elif [[ "${DRY_RUN}" != "1" ]]; then
      die "NVIDIA device node ${nv_dev} is missing after nvidia-modprobe; verify host NVIDIA driver and reboot state."
    fi
    nv_majors+=("$nv_major")
  done

  local uvm_major="" caps_major=""
  if [[ -c /dev/nvidia-uvm ]]; then
    uvm_major="$(get_char_major /dev/nvidia-uvm || true)"
  fi
  if [[ -z "$uvm_major" && -r /proc/devices ]]; then
    uvm_major="$(awk '$2 == "nvidia-uvm" {print $1; exit}' /proc/devices 2>/dev/null || true)"
  fi
  local -a cap_nodes=()
  glob_matches cap_nodes "/dev/nvidia-caps/nvidia-cap*"
  local cap_node=""
  for cap_node in ${cap_nodes[@]+"${cap_nodes[@]}"}; do
    if [[ -c "$cap_node" ]]; then
      caps_major="$(get_char_major "$cap_node" || true)"
      break
    fi
  done
  if [[ -z "$caps_major" && -r /proc/devices ]]; then
    caps_major="$(awk '$2 == "nvidia-caps" {print $1; exit}' /proc/devices 2>/dev/null || true)"
  fi

  local hook_path=""
  hook_path="$(ensure_nvidia_prestart_hook "${nv_minors[@]}")"

  local -a lines=("lxc.hook.pre-start: ${hook_path}")
  local seen_majors=""
  for nv_major in "${nv_majors[@]}"; do
    if [[ " ${seen_majors} " != *" ${nv_major} "* ]]; then
      lines+=("lxc.cgroup2.devices.allow: c ${nv_major}:* rwm")
      seen_majors+=" ${nv_major}"
    fi
  done
  [[ -n "$uvm_major" ]] && lines+=("lxc.cgroup2.devices.allow: c ${uvm_major}:* rwm")
  [[ -n "$caps_major" ]] && lines+=("lxc.cgroup2.devices.allow: c ${caps_major}:* rwm")
  if ! is_pve_ge_82; then
    lines+=("lxc.cgroup2.devices.allow: c 226:* rwm")
  fi
  for m in "${nv_minors[@]}"; do
    lines+=("lxc.mount.entry: /dev/nvidia${m} dev/nvidia${m} none bind,optional,create=file")
  done
  lines+=(
    "lxc.mount.entry: /dev/nvidiactl dev/nvidiactl none bind,optional,create=file"
    "lxc.mount.entry: /dev/nvidia-modeset dev/nvidia-modeset none bind,optional,create=file"
    "lxc.mount.entry: /dev/nvidia-uvm dev/nvidia-uvm none bind,optional,create=file"
    "lxc.mount.entry: /dev/nvidia-uvm-tools dev/nvidia-uvm-tools none bind,optional,create=file"
    "lxc.mount.entry: /dev/nvidia-caps dev/nvidia-caps none bind,optional,create=dir"
  )

  if (( ! DO_INTEL && ! DO_AMD )) && ! is_pve_ge_82; then
    if [[ -n "$PCI_SLOT" ]]; then
      local -a nv_r_nodes=() nv_c_nodes=()
      local node=""
      resolve_dri_nodes_for_slot "$PCI_SLOT" nv_r_nodes nv_c_nodes
      for node in ${nv_r_nodes[@]+"${nv_r_nodes[@]}"} ${nv_c_nodes[@]+"${nv_c_nodes[@]}"}; do
        lines+=("lxc.mount.entry: ${node} dev/dri/${node##*/} none bind,optional,create=file")
      done
    else
      lines+=("lxc.mount.entry: /dev/dri dev/dri none bind,optional,create=dir")
    fi
  fi

  append_lxc_conf_lines "${lines[@]}"
}

configure_tun_device() {
  if is_pve_ge_82; then
    log_info "Passing /dev/net/tun via Proxmox native dev${DEV_IDX}..."
    run_cmd pct set "$CTID" "--dev${DEV_IDX}" "/dev/net/tun,uid=0,gid=0,mode=0666"
    DEV_IDX=$((DEV_IDX + 1))
  else
    log_info "Passing /dev/net/tun via cgroup2 + lxc.mount.entry..."
    append_lxc_conf_lines \
      "lxc.cgroup2.devices.allow: c 10:200 rwm" \
      "lxc.mount.entry: /dev/net/tun dev/net/tun none bind,optional,create=file"
  fi
}

configure_wolf_input_passthrough() {
  if is_pve_ge_82; then
    log_info "Configuring Wolf virtual input cgroups and /dev/input mounts for LXC ${CTID} (uinput/uhid will use dev[n] after boot)..."
    append_lxc_conf_lines \
      "lxc.cgroup2.devices.allow: c 13:* rwm" \
      "lxc.mount.entry: /dev/input dev/input none bind,optional,create=dir" \
      "lxc.mount.entry: /run/udev run/udev none bind,ro,optional,create=dir"
  else
    log_info "Configuring Wolf virtual input cgroups and bind mounts for LXC ${CTID} (PVE < 8.2)..."
    log_warn "On PVE < 8.2, /dev/uinput and /dev/uhid bind-mounts appear as nobody:nogroup in unprivileged LXCs unless lxc.idmap is configured."
    append_lxc_conf_lines \
      "lxc.cgroup2.devices.allow: c 10:* rwm" \
      "lxc.cgroup2.devices.allow: c 13:* rwm" \
      "lxc.mount.entry: /dev/uinput dev/uinput none bind,optional,create=file" \
      "lxc.mount.entry: /dev/uhid dev/uhid none bind,optional,create=file" \
      "lxc.mount.entry: /dev/input dev/input none bind,optional,create=dir" \
      "lxc.mount.entry: /run/udev run/udev none bind,ro,optional,create=dir"
  fi
}

check_lxc_systemd_running() {
  local state=""
  state="$(pct exec "$CTID" -- systemctl is-system-running 2>/dev/null || true)"
  [[ "$state" == "running" || "$state" == "degraded" ]]
}

wait_lxc_systemd_ready() {
  if [[ "${DRY_RUN}" == "1" ]]; then
    log_info "[DRY-RUN] Would wait for LXC ${CTID} systemd readiness"
    return 0
  fi
  wait_for 90 "LXC ${CTID} systemd readiness" check_lxc_systemd_running
}

check_lxc_net_ready() {
  pct exec "$CTID" -- bash -c '
    if command -v ip >/dev/null 2>&1; then
      ip -4 -o addr show scope global 2>/dev/null | grep -q "inet "
    elif command -v hostname >/dev/null 2>&1; then
      hostname -I 2>/dev/null | grep -qE "[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+"
    else
      exit 0
    fi
  ' >/dev/null 2>&1
}

wait_lxc_net_ready() {
  if [[ "${DRY_RUN}" == "1" ]]; then
    log_info "[DRY-RUN] Would wait for LXC ${CTID} non-loopback IPv4 readiness"
    return 0
  fi
  if ! wait_for 30 "LXC ${CTID} IPv4 network readiness" check_lxc_net_ready; then
    log_warn "Timed out waiting for non-loopback IPv4 address inside LXC ${CTID}; continuing."
  fi
}

sync_pct_indices_from_config() {
  local cfg="${1:-}"
  if [[ -z "$cfg" ]] && command -v pct >/dev/null 2>&1; then
    cfg="$(pct config "$CTID" 2>/dev/null || true)"
  fi
  cfg="$(strip_pct_snapshots "$cfg")"
  local max_dev=-1 max_mp=-1 idx=""
  while IFS= read -r idx; do
    [[ "$idx" =~ ^[0-9]+$ ]] || continue
    if (( idx > max_dev )); then
      max_dev="$idx"
    fi
  done < <(awk -F: '/^dev[0-9]+:/ {sub(/^dev/, "", $1); print $1}' <<< "$cfg")
  while IFS= read -r idx; do
    [[ "$idx" =~ ^[0-9]+$ ]] || continue
    if (( idx > max_mp )); then
      max_mp="$idx"
    fi
  done < <(awk -F: '/^mp[0-9]+:/ {sub(/^mp/, "", $1); print $1}' <<< "$cfg")
  DEV_IDX=$((max_dev + 1))
  MP_IDX=$((max_mp + 1))
}

configure_dri_and_kfd_after_boot() {
  local do_reboot="${1:-1}"
  if (( ! DO_INTEL && ! DO_AMD && ! DO_NVIDIA )); then
    return 0
  fi
  if (( DO_NVIDIA && ! DO_INTEL && ! DO_AMD )) && ! is_pve_ge_82; then
    return 0
  fi

  local pve_ge_82=0
  if is_pve_ge_82; then
    pve_ge_82=1
  fi

  if (( ! pve_ge_82 )); then
    local -a dri_lines=()
    local node=""
    if (( ! DO_NVIDIA )); then
      dri_lines+=("lxc.cgroup2.devices.allow: c 226:* rwm")
    fi
    if [[ -n "$PCI_SLOT" ]]; then
      local -a pve81_render=() pve81_card=()
      resolve_dri_nodes_for_slot "$PCI_SLOT" pve81_render pve81_card
      for node in ${pve81_render[@]+"${pve81_render[@]}"} ${pve81_card[@]+"${pve81_card[@]}"}; do
        dri_lines+=("lxc.mount.entry: ${node} dev/dri/${node##*/} none bind,optional,create=file")
      done
      if (( ${#pve81_render[@]} == 0 && ${#pve81_card[@]} == 0 )); then
        dri_lines+=("lxc.mount.entry: /dev/dri dev/dri none bind,optional,create=dir")
      fi
    else
      dri_lines+=("lxc.mount.entry: /dev/dri dev/dri none bind,optional,create=dir")
    fi
    if (( DO_AMD )) && [[ -c /dev/kfd ]]; then
      local kfd_major=""
      kfd_major="$(get_char_major /dev/kfd || true)"
      if [[ -n "$kfd_major" ]]; then
        dri_lines+=("lxc.cgroup2.devices.allow: c ${kfd_major}:* rwm")
        dri_lines+=("lxc.mount.entry: /dev/kfd dev/kfd none bind,optional,create=file")
      fi
    fi
    log_warn "PVE < 8.2 uses lxc.mount.entry for DRI/KFD; unprivileged LXCs may require host udev or lxc.idmap for render/video permissions."
    if (( ${#dri_lines[@]} > 0 )); then
      append_lxc_conf_lines "${dri_lines[@]}"
      POST_BOOT_DEV_ADDED=1
      if [[ "${DRY_RUN}" != "1" && "$do_reboot" == "1" ]]; then
        run_cmd pct reboot "$CTID"
        wait_lxc_systemd_ready
      fi
    fi
    return 0
  fi

  if [[ "${DRY_RUN}" == "1" ]]; then
    log_info "[DRY-RUN] Would query dynamic video/render GIDs inside LXC ${CTID} and attach /dev/dri/* (and /dev/kfd for AMD) via dev[n]"
    return 0
  fi

  local gid_pair="" video_gid="44" render_gid="104" parsed_v="" parsed_r=""
  gid_pair="$(pct exec "$CTID" -- bash -c '
    getent group render >/dev/null 2>&1 || groupadd -r render
    v=$(getent group video | cut -d: -f3)
    r=$(getent group render | cut -d: -f3)
    echo "${v:-44}:${r:-104}"
  ' 2>/dev/null || true)"
  if [[ "$gid_pair" == *:* ]]; then
    parsed_v="${gid_pair%%:*}"
    parsed_r="${gid_pair##*:}"
    [[ "$parsed_v" =~ ^[0-9]+$ ]] && video_gid="$parsed_v"
    [[ "$parsed_r" =~ ^[0-9]+$ ]] && render_gid="$parsed_r"
  fi

  local added_dev=0 node=""
  local -a render_nodes=()
  local -a card_nodes=()

  if [[ -n "$PCI_SLOT" ]]; then
    resolve_dri_nodes_for_slot "$PCI_SLOT" render_nodes card_nodes
  elif (( DO_NVIDIA && ! DO_INTEL && ! DO_AMD )); then
    local nv_slot=""
    while IFS= read -r nv_slot; do
      [[ -n "$nv_slot" ]] || continue
      resolve_dri_nodes_for_slot "$nv_slot" render_nodes card_nodes
    done < <(resolve_nvidia_pci_slots)
  else
    glob_matches render_nodes "/dev/dri/renderD*"
    glob_matches card_nodes "/dev/dri/card*"
  fi

  for node in ${render_nodes[@]+"${render_nodes[@]}"}; do
    [[ -c "$node" ]] || continue
    run_cmd pct set "$CTID" "--dev${DEV_IDX}" "${node},gid=${render_gid},mode=0660"
    DEV_IDX=$((DEV_IDX + 1))
    added_dev=1
  done
  for node in ${card_nodes[@]+"${card_nodes[@]}"}; do
    [[ -c "$node" ]] || continue
    run_cmd pct set "$CTID" "--dev${DEV_IDX}" "${node},gid=${video_gid},mode=0660"
    DEV_IDX=$((DEV_IDX + 1))
    added_dev=1
  done

  if (( DO_AMD )) && [[ -c /dev/kfd ]]; then
    run_cmd pct set "$CTID" "--dev${DEV_IDX}" "/dev/kfd,gid=${render_gid},mode=0660"
    DEV_IDX=$((DEV_IDX + 1))
    added_dev=1
  fi

  if (( added_dev )); then
    POST_BOOT_DEV_ADDED=1
    if [[ "$do_reboot" == "1" ]]; then
      log_info "Restarting LXC ${CTID} to activate Proxmox dev[n] GPU nodes..."
      run_cmd pct reboot "$CTID"
      wait_lxc_systemd_ready
    fi
  fi
  return 0
}

configure_wolf_input_after_boot() {
  local do_reboot="${1:-1}"
  if (( ! WITH_WOLF_INPUT )) || ! is_pve_ge_82; then
    return 0
  fi

  if [[ "${DRY_RUN}" == "1" ]]; then
    log_info "[DRY-RUN] Would query input GID inside LXC ${CTID} and attach /dev/uinput and /dev/uhid via dev[n] (mode=0660)"
    return 0
  fi

  local input_gid="105" queried_gid=""
  queried_gid="$(pct exec "$CTID" -- bash -c '
    getent group input >/dev/null 2>&1 || groupadd -r input
    getent group input | cut -d: -f3
  ' 2>/dev/null || true)"
  [[ "$queried_gid" =~ ^[0-9]+$ ]] && input_gid="$queried_gid"

  local added_wolf=0 node=""
  for node in /dev/uinput /dev/uhid; do
    if [[ -c "$node" ]]; then
      run_cmd pct set "$CTID" "--dev${DEV_IDX}" "${node},gid=${input_gid},mode=0660"
      DEV_IDX=$((DEV_IDX + 1))
      added_wolf=1
    fi
  done

  if (( added_wolf )); then
    POST_BOOT_DEV_ADDED=1
    if [[ "$do_reboot" == "1" ]]; then
      log_info "Restarting LXC ${CTID} to activate Proxmox dev[n] Wolf input nodes..."
      run_cmd pct reboot "$CTID"
      wait_lxc_systemd_ready
    fi
  fi
  return 0
}

# ============================================================================
# Inner LXC Payload (Streamed via pct exec "$CTID" -- bash -s)
# ============================================================================

emit_lxc_payload() {
  cat <<'EOF_LXC_PAYLOAD_HEAD'
set -euo pipefail

DRY_RUN="${DRY_RUN:-0}"
ADMIN_USER="${ADMIN_USER:-mediaadmin}"
SSH_PUBKEY="${SSH_PUBKEY:-}"
# 8080 default: see host-side DOCKTUN_PORT (Wolf Den collision note).
DOCKTUN_PORT="${DOCKTUN_PORT:-8080}"
DOCKTUN_DIR="${DOCKTUN_DIR:-/opt/docktun}"
DOCKTUN_IMAGE="${DOCKTUN_IMAGE:-ghcr.io/ooflyeyesoo/docktun:latest}"
DOCKTUN_ADMIN_USER="${DOCKTUN_ADMIN_USER:-}"
DOCKTUN_ADMIN_PASSWORD="${DOCKTUN_ADMIN_PASSWORD:-}"
LAN_SUBNETS="${LAN_SUBNETS:-10.0.0.0/8,172.16.0.0/12,192.168.0.0/16}"
ENABLE_UFW="${ENABLE_UFW:-1}"
ENABLE_WIREGUARD_PORT="${ENABLE_WIREGUARD_PORT:-1}"
WITH_ZEROCONF="${WITH_ZEROCONF:-1}"
WITH_WOLF_INPUT="${WITH_WOLF_INPUT:-0}"
GPU_MODE="${GPU_MODE:-auto}"
AIO_DOMAIN="${AIO_DOMAIN:-aio.example.com}"
AIO_TIMEZONE="${AIO_TIMEZONE:-}"
AIO_DIR="${AIO_DIR:-${DOCKTUN_DIR}/projects/aiostreams}"
AIO_COMPOSE_B64="${AIO_COMPOSE_B64:-}"
AIO_REPO_URL="${AIO_REPO_URL:-}"
AIO_REPO_BRANCH="${AIO_REPO_BRANCH:-}"
DOCKER_DATA_DIR="${DOCKER_DATA_DIR:-}"
AIO_ANIME="${AIO_ANIME:-0}"
AIO_PROFILES="${AIO_PROFILES:-}"
AIO_BACKUP="${AIO_BACKUP:-0}"
AIO_UP="${AIO_UP:-0}"
SCRIPT_VERSION="${SCRIPT_VERSION:-unknown}"
OS_ID=""
OS_VERSION_ID=""
OS_CODENAME=""
LXC_OS_ID=""
LXC_OS_VERSION_ID=""
LXC_OS_CODENAME=""
PVE_MAJOR="${PVE_MAJOR:-}"
PVE_MINOR="${PVE_MINOR:-}"
TEMPLATE_HYGIENE="${TEMPLATE_HYGIENE:-0}"
DOCKER_DAEMON_JSON="${DOCKER_DAEMON_JSON:-/etc/docker/daemon.json}"
CONTAINERD_CONFIG="${CONTAINERD_CONFIG:-/etc/containerd/config.toml}"
NVIDIA_PROC_VERSION_FILE="${NVIDIA_PROC_VERSION_FILE:-/proc/driver/nvidia/version}"
HOST_NVIDIA_VERSION="${HOST_NVIDIA_VERSION:-}"
NVIDIA_CDI_OUTPUT="${NVIDIA_CDI_OUTPUT:-/etc/cdi/nvidia.yaml}"
NVIDIA_SMOKE_IMAGE="${NVIDIA_SMOKE_IMAGE:-nvidia/cuda:12.6.0-base-ubuntu24.04}"
DOCKTUN_HEALTH_TIMEOUT="${DOCKTUN_HEALTH_TIMEOUT:-60}"
LXC_APT_BACKUP_DIR="${LXC_APT_BACKUP_DIR:-/var/backups/proxmox-lxc-apt}"
APT_BACKUP_DIR="${LXC_APT_BACKUP_DIR}"
SYS_CLASS_DRM="${SYS_CLASS_DRM:-/sys/class/drm}"
DOCKTUN_FIRSTBOOT_SCRIPT="${DOCKTUN_FIRSTBOOT_SCRIPT:-/usr/local/libexec/docktun-firstboot.sh}"

declare -a TMP_LXC_FILES=()

lxc_cleanup() {
  local f=""
  for f in ${TMP_LXC_FILES[@]+"${TMP_LXC_FILES[@]}"}; do
    if [[ -n "$f" ]] && [[ -e "$f" || -L "$f" ]]; then
      rm -rf -- "$f"
    fi
  done
  return 0
}
trap lxc_cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

lxc_mktemp() {
  [[ "${1:-}" != __lxc_mk_* ]] || lxc_die "lxc_mktemp: invalid output variable name '${1:-}'"
  local -n __lxc_mk_out="$1"
  shift
  local __lxc_mk_f=""
  __lxc_mk_f="$(mktemp "$@")" || return 1
  TMP_LXC_FILES+=("$__lxc_mk_f")
  __lxc_mk_out="$__lxc_mk_f"
}

lxc_log_info()    { printf '[LXC INFO] %s\n' "$*"; }
lxc_log_warn()    { printf '[LXC WARN] %s\n' "$*" >&2; }
lxc_log_error()   { printf '[LXC ERROR] %s\n' "$*" >&2; }
lxc_log_success() { printf '[LXC OK] %s\n' "$*"; }
lxc_die()         { lxc_log_error "$*"; exit 1; }

log_info()  { lxc_log_info "$@"; }
log_warn()  { lxc_log_warn "$@"; }
log_error() { lxc_log_error "$@"; }
die()       { lxc_die "$@"; }

lxc_run_cmd() {
  if [[ "$#" -eq 0 ]]; then return 0; fi
  if [[ "${DRY_RUN}" == "1" ]]; then
    local rendered=""
    printf -v rendered '%q ' "$@"
    printf '[DRY-RUN] %s\n' "${rendered% }"
    return 0
  fi
  "$@"
}
run_cmd() { lxc_run_cmd "$@"; }

lxc_apt_install() {
  DEBIAN_FRONTEND=noninteractive lxc_run_cmd apt-get install -y \
    -o Dpkg::Options::="--force-confdef" \
    -o Dpkg::Options::="--force-confold" \
    "$@"
}

lxc_wait_for() {
  local timeout="$1" desc="$2"; shift 2
  local elapsed=0
  lxc_log_info "Waiting up to ${timeout}s for ${desc}..."
  while (( elapsed < timeout )); do
    if "$@"; then return 0; fi
    sleep 1
    elapsed=$((elapsed + 1))
  done
  lxc_log_error "Timed out after ${timeout}s waiting for: ${desc}"
  return 1
}
EOF_LXC_PAYLOAD_HEAD

  declare -f is_valid_ipv4 is_valid_ipv4_cidr is_valid_ipv6 is_valid_ipv6_cidr \
    is_valid_ssh_pubkey_line detect_os glob_matches write_file_managed \
    backup_once enable_nonfree_in_list_file enable_nonfree_in_sources_file

  cat <<'EOF_LXC_PAYLOAD'
lxc_detect_os() {
  detect_os || return 1
  LXC_OS_ID="$OS_ID"
  LXC_OS_VERSION_ID="$OS_VERSION_ID"
  LXC_OS_CODENAME="$OS_CODENAME"
}

lxc_write_file() {
  local target="$1"
  local mode="${2:-0644}"
  local content=""
  content="$(cat)"
  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_log_info "[DRY-RUN] Would write ${target} (mode ${mode})"
    return 0
  fi
  install -d -m 0755 "$(dirname "$target")"
  local tmp_f=""
  lxc_mktemp tmp_f "${target}.XXXXXX"
  printf '%s\n' "$content" > "$tmp_f"
  chmod "$mode" "$tmp_f"
  mv -f "$tmp_f" "$target"
}

lxc_port_in_use() {
  local p="$1"
  local ss_out="" ns_out="" dk_ports="" nat_out=""
  if command -v ss >/dev/null 2>&1; then
    ss_out="$(ss -H -tuln 2>/dev/null || true)"
    if grep -E ":${p}([[:space:]]|$)" >/dev/null <<< "$ss_out"; then
      return 0
    fi
  elif command -v netstat >/dev/null 2>&1; then
    ns_out="$(netstat -tuln 2>/dev/null || true)"
    if grep -E ":${p}([[:space:]]|$)" >/dev/null <<< "$ns_out"; then
      return 0
    fi
  fi
  if command -v docker >/dev/null 2>&1; then
    dk_ports="$(docker ps --format '{{.Ports}}' 2>/dev/null || true)"
    if grep -E "(^|[,[:space:]])([^[:space:],]+:)?${p}->" >/dev/null <<< "$dk_ports"; then
      return 0
    fi
  fi
  if [[ "${EUID:-$(id -u)}" -eq 0 ]] && command -v iptables >/dev/null 2>&1; then
    nat_out="$(iptables -t nat -S DOCKER 2>/dev/null || true)"
    if grep -E -- "--dport ${p}([[:space:]]|$)" >/dev/null <<< "$nat_out"; then
      return 0
    fi
  fi
  return 1
}

lxc_is_valid_ipv4() { is_valid_ipv4 "$@"; }
lxc_is_valid_ipv4_cidr() { is_valid_ipv4_cidr "$@"; }
lxc_is_valid_ipv6() { is_valid_ipv6 "$@"; }
lxc_is_valid_ipv6_cidr() { is_valid_ipv6_cidr "$@"; }
lxc_is_valid_ssh_pubkey_line() { is_valid_ssh_pubkey_line "$@"; }

# --- Stage 1: LXC Hardening -------------------------------------------------

lxc_fix_networkd_wait_online() {
  lxc_log_info "Configuring systemd-networkd-wait-online timeout (--timeout=5 --any)..."
  local wait_bin="/lib/systemd/systemd-networkd-wait-online"
  if [[ -x /usr/lib/systemd/systemd-networkd-wait-online ]]; then
    wait_bin="/usr/lib/systemd/systemd-networkd-wait-online"
  fi
  lxc_write_file "/etc/systemd/system/systemd-networkd-wait-online.service.d/override.conf" 0644 <<EOF
[Service]
ExecStart=
ExecStart=${wait_bin} --timeout=5 --any
EOF
  if [[ "${DRY_RUN}" != "1" ]] && command -v systemctl >/dev/null 2>&1; then
    systemctl daemon-reload || true
  fi
  return 0
}

lxc_append_unique_key() {
  local key="${1%$'\r'}" auth_file="$2"
  [[ -z "$key" ]] && return 0
  if ! grep -qxF "$key" "$auth_file" 2>/dev/null; then
    printf '%s\n' "$key" >> "$auth_file"
  fi
}

lxc_has_authorized_ssh_key() {
  local file="" line=""
  for file in "$@"; do
    [[ -r "$file" ]] || continue
    while IFS= read -r line || [[ -n "$line" ]]; do
      if lxc_is_valid_ssh_pubkey_line "$line"; then
        return 0
      fi
    done < "$file"
  done
  return 1
}

lxc_strip_docker_user_block() {
  local rules_file="$1"
  local out_file="${2:-}"
  [[ -f "$rules_file" ]] || return 0
  local target_tmp="$out_file"
  if [[ -z "$target_tmp" ]]; then
    lxc_mktemp target_tmp "${rules_file}.XXXXXX"
  fi
  awk '
    BEGIN { in_blk=0; buf="" }
    /^# BEGIN DOCKTUN DOCKER-USER$/ {
      if (in_blk) { printf "%s", buf; buf="" }
      in_blk=1; buf=$0 "\n"; next
    }
    in_blk && /^# END DOCKTUN DOCKER-USER$/ {
      in_blk=0; buf=""; next
    }
    in_blk { buf = buf $0 "\n"; next }
    { print }
    END { if (in_blk) printf "%s", buf }
  ' "$rules_file" > "$target_tmp"
  if [[ -z "$out_file" ]]; then
    chmod 0640 "$target_tmp"
    chmod --reference="$rules_file" "$target_tmp" 2>/dev/null || true
    mv -f "$target_tmp" "$rules_file"
  fi
}

lxc_inject_docker_user_block() {
  local rules_file="$1"
  local ufw_forward_chain="$2"
  shift 2
  local -a subnets=("$@")
  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_log_info "[DRY-RUN] Would inject DOCKER-USER block into ${rules_file}"
    return 0
  fi
  [[ -f "$rules_file" ]] || return 0

  if [[ ! -f "${rules_file}.bak.pre-docktun" ]]; then
    cp -a "$rules_file" "${rules_file}.bak.pre-docktun"
  fi
  local tmp_rules="" tmp_out=""
  lxc_mktemp tmp_rules
  lxc_strip_docker_user_block "$rules_file" "$tmp_rules"

  local def_if="" route_flag="-4"
  if [[ "$ufw_forward_chain" == "ufw6-user-forward" || "$rules_file" == *after6.rules* ]]; then
    route_flag="-6"
  fi
  if command -v ip >/dev/null 2>&1; then
    def_if="$(ip "$route_flag" route show default 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="dev") {print $(i+1); exit}}' || true)"
    def_if="${def_if%%@*}"
  fi

  local block="" subnet=""
  block+="# BEGIN DOCKTUN DOCKER-USER"$'\n'
  block+="*filter"$'\n'
  block+=":DOCKER-USER - [0:0]"$'\n'
  # ufw-init's ufw_start restores after.rules BEFORE creating the
  # ufw-user-* chains, so a jump to ufw-user-forward fails on a fresh
  # enable ("Chain 'ufw-user-forward' does not exist") — stock after.rules
  # never references those chains, so upstream never notices. Define the
  # jump target here so the block is self-contained; redefining an
  # existing chain under iptables-restore -n is a no-op.
  block+=":${ufw_forward_chain} - [0:0]"$'\n'
  block+="-F DOCKER-USER"$'\n'
  block+="-A DOCKER-USER -m conntrack --ctstate RELATED,ESTABLISHED -j RETURN"$'\n'
  block+="-A DOCKER-USER -i docker0 -j RETURN"$'\n'
  block+="-A DOCKER-USER -i br-+ -j RETURN"$'\n'
  for subnet in ${subnets[@]+"${subnets[@]}"}; do
    [[ -z "$subnet" ]] && continue
    block+="-A DOCKER-USER -s ${subnet} -j RETURN"$'\n'
  done
  if [[ "$ENABLE_WIREGUARD_PORT" == "1" ]]; then
    block+="-A DOCKER-USER -p udp -m conntrack --ctorigdstport 51820 -j RETURN"$'\n'
  fi
  block+="-A DOCKER-USER -j ${ufw_forward_chain}"$'\n'
  block+="-A DOCKER-USER -i eth+ -m conntrack --ctstate NEW -j DROP"$'\n'
  if [[ -n "$def_if" && "$def_if" =~ ^[a-zA-Z0-9._-]+$ && ! "$def_if" =~ ^(eth|docker0|br-|veth|wg|tailscale|tun|zt|tap|lo) ]]; then
    block+="-A DOCKER-USER -i ${def_if} -m conntrack --ctstate NEW -j DROP"$'\n'
  fi
  block+="-A DOCKER-USER -j RETURN"$'\n'
  block+="COMMIT"$'\n'
  block+="# END DOCKTUN DOCKER-USER"$'\n'

  lxc_mktemp tmp_out "${rules_file}.XXXXXX"
  {
    cat "$tmp_rules"
    printf '%s' "$block"
  } > "$tmp_out"
  chmod 0640 "$tmp_out"
  chmod --reference="$rules_file" "$tmp_out" 2>/dev/null || true
  mv -f "$tmp_out" "$rules_file"
}

lxc_configure_ufw_docker_user() {
  local after_rules="/etc/ufw/after.rules"
  local after6_rules="/etc/ufw/after6.rules"
  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_log_info "[DRY-RUN] Would append standalone DOCKER-USER filter block in ${after_rules} (and ${after6_rules} when IPv6/ip6tables active)"
    return 0
  fi

  local -a subnets=() ipv4_subnets=() ipv6_subnets=()
  local subnet=""
  IFS=',' read -ra subnets <<< "$LAN_SUBNETS"
  for subnet in "${subnets[@]}"; do
    subnet="${subnet#"${subnet%%[![:space:]]*}"}"
    subnet="${subnet%"${subnet##*[![:space:]]}"}"
    [[ -z "$subnet" ]] && continue
    if lxc_is_valid_ipv4_cidr "$subnet"; then
      ipv4_subnets+=("$subnet")
    elif lxc_is_valid_ipv6_cidr "$subnet"; then
      ipv6_subnets+=("$subnet")
    else
      lxc_log_warn "Ignoring invalid CIDR '${subnet}' in LAN_SUBNETS."
    fi
  done

  if [[ -f "$after_rules" ]]; then
    lxc_inject_docker_user_block "$after_rules" "ufw-user-forward" ${ipv4_subnets[@]+"${ipv4_subnets[@]}"}
  fi

  if [[ -f "$after6_rules" ]]; then
    local ufw_ipv6_disabled=0
    if [[ -r /etc/default/ufw ]] && grep -qE '^[[:space:]]*IPV6[[:space:]]*=[[:space:]]*["'\'']?[Nn][Oo]["'\'']?' /etc/default/ufw; then
      ufw_ipv6_disabled=1
    fi
    if (( ! ufw_ipv6_disabled )) && command -v ip6tables >/dev/null 2>&1 && ip6tables -L -n >/dev/null 2>&1; then
      local ip6_test_ok=1
      if command -v ip6tables-restore >/dev/null 2>&1; then
        local test6=""
        test6="$(printf '*filter\n:ufw6-user-forward - [0:0]\n:DOCKER-USER - [0:0]\n-F DOCKER-USER\n-A DOCKER-USER -m conntrack --ctstate RELATED,ESTABLISHED -j RETURN\n-A DOCKER-USER -j ufw6-user-forward\n-A DOCKER-USER -i eth+ -m conntrack --ctstate NEW -j DROP\n-A DOCKER-USER -j RETURN\nCOMMIT\n')"
        if ! ip6tables-restore --test <<< "$test6" >/dev/null 2>&1; then
          ip6_test_ok=0
        fi
      fi
      if (( ip6_test_ok )); then
        lxc_inject_docker_user_block "$after6_rules" "ufw6-user-forward" ${ipv6_subnets[@]+"${ipv6_subnets[@]}"}
      else
        lxc_log_warn "ip6tables-restore --test failed; skipping IPv6 DOCKER-USER injection in ${after6_rules}."
      fi
    else
      lxc_log_info "UFW IPv6 disabled or ip6tables unavailable; skipping ${after6_rules} DOCKER-USER injection."
    fi
  fi
  return 0
}

# lxc_verify_docker_user_rules — prove the IPv4 DOCKER-USER rules are
# actually in the kernel, not just in /etc/ufw/after.rules. A `ufw enable`
# can report success while ufw-init short-circuits ("already started")
# without re-applying after.rules, so check the chain and the jump to
# ufw-user-forward directly. Dies when the protection is absent.
lxc_verify_docker_user_rules() {
  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd iptables -L DOCKER-USER -n
    return 0
  fi
  if ! command -v iptables >/dev/null 2>&1; then
    lxc_log_warn "iptables unavailable; could not verify DOCKER-USER rules in the kernel."
    return 0
  fi
  local rules=""
  rules="$(iptables -S DOCKER-USER 2>/dev/null || true)"
  if [[ -z "$rules" ]] || ! grep -q "^-A DOCKER-USER -j ufw-user-forward" <<< "$rules"; then
    # If UFW was already active, ufw --force enable can skip reloading after.rules;
    # try an explicit reload (and disable+enable fallback) before failing.
    lxc_ufw_exec_safe reload >/dev/null 2>&1 || true
    rules="$(iptables -S DOCKER-USER 2>/dev/null || true)"
  fi
  if [[ -z "$rules" ]] || ! grep -q "^-A DOCKER-USER -j ufw-user-forward" <<< "$rules"; then
    lxc_ufw_exec_safe --force disable >/dev/null 2>&1 || true
    lxc_ufw_exec_safe --force enable >/dev/null 2>&1 || true
    rules="$(iptables -S DOCKER-USER 2>/dev/null || true)"
  fi
  if [[ -z "$rules" ]] || ! grep -q "^-A DOCKER-USER -j ufw-user-forward" <<< "$rules"; then
    lxc_die "DOCKER-USER rules are not in the kernel after enabling UFW (chain missing or jump to ufw-user-forward absent); firewall protection could not be verified."
  fi
  lxc_log_info "DOCKER-USER rules verified in the kernel."
}

lxc_ufw_exec_safe() {
  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd ufw "$@"
    return 0
  fi
  local err_out=""
  if ! err_out="$(ufw "$@" 2>&1)"; then
    lxc_log_warn "UFW command failed ('ufw $*'): ${err_out}"
    return 1
  fi
  return 0
}

# lxc_ensure_locale — container-side mirror of ensure_host_locale: generate
# the locale named by LXC_WANT_LOCALE (captured from LANG in
# lxc_payload_main) when missing. Best-effort: warns and returns 1, never
# dies; the LC_ALL export in lxc_payload_main already keeps the payload
# run quiet. The `locales` package is installed by lxc_harden before this
# is called, so locale-gen is expected to exist.
lxc_ensure_locale() {
  local want="${LXC_WANT_LOCALE:-}"
  [[ -n "$want" ]] || return 0
  case "${want,,}" in
    c|c.utf-8|c.utf8|posix) return 0 ;;
  esac
  [[ "$want" =~ ^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z0-9-]+)?(@[A-Za-z0-9-]+)?$ ]] || return 0
  local want_norm="" have_norm=""
  want_norm="$(printf '%s' "$want" | tr '[:upper:]' '[:lower:]' | tr -d '-')"
  have_norm="$(locale -a 2>/dev/null | tr '[:upper:]' '[:lower:]' | tr -d '-' || true)"
  if grep -qxF "$want_norm" <<< "$have_norm"; then
    return 0
  fi
  lxc_log_info "Locale '${want}' is not generated in this container; generating it so perl/apt stop warning."
  if ! command -v locale-gen >/dev/null 2>&1; then
    if ! lxc_run_cmd env DEBIAN_FRONTEND=noninteractive apt-get install -y locales; then
      lxc_log_warn "Could not install 'locales'; locale '${want}' stays ungenerated (cosmetic warnings may continue)."
      return 1
    fi
  fi
  if ! lxc_run_cmd locale-gen "$want"; then
    lxc_log_warn "locale-gen '${want}' failed; locale stays ungenerated (cosmetic warnings may continue)."
    return 1
  fi
  if command -v update-locale >/dev/null 2>&1; then
    lxc_run_cmd update-locale "LANG=$want" || lxc_log_warn "update-locale failed; the generated locale still works for new shells."
  fi
  return 0
}

# lxc_report_failed_units — list failed systemd units by name at WARN
# level so the next run can identify a failed job (systemctl's own
# "Job failed" message names no unit). Best-effort and quiet when
# nothing failed.
lxc_report_failed_units() {
  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd systemctl --failed --no-legend --no-pager
    return 0
  fi
  command -v systemctl >/dev/null 2>&1 || return 0
  local failed_units=""
  failed_units="$(systemctl --failed --no-legend --no-pager 2>/dev/null | awk '{print $1}' | tr '\n' ' ' || true)"
  failed_units="${failed_units%"${failed_units##*[![:space:]]}"}"
  if [[ -n "$failed_units" ]]; then
    lxc_log_warn "Failed systemd units after hardening: ${failed_units} (see 'systemctl status <unit>' and 'journalctl -xe')."
  fi
  return 0
}

lxc_harden() {
  lxc_log_info "Hardening LXC container..."
  export DEBIAN_FRONTEND=noninteractive
  lxc_run_cmd apt-get update
  lxc_apt_install --no-install-recommends \
    sudo ufw fail2ban nftables unattended-upgrades apt-listchanges \
    curl ca-certificates gnupg jq openssh-server openssl locales

  lxc_ensure_locale || true

  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_apt_install --no-install-recommends python3-systemd
  elif apt-cache show python3-systemd >/dev/null 2>&1; then
    lxc_apt_install --no-install-recommends python3-systemd || \
      lxc_log_warn "Failed to install python3-systemd; fail2ban will check rsyslog fallback."
  fi

  lxc_fix_networkd_wait_online

  # Journald disk cap (prevent logs exhausting rootfs)
  lxc_write_file "/etc/systemd/journald.conf.d/99-lxc.conf" 0644 <<'EOF'
[Journal]
SystemMaxUse=200M
EOF
  if [[ "${DRY_RUN}" != "1" ]] && command -v systemctl >/dev/null 2>&1; then
    systemctl restart systemd-journald || true
  fi

  # Timezone alignment
  if [[ -n "$AIO_TIMEZONE" ]]; then
    if [[ "${DRY_RUN}" == "1" ]]; then
      lxc_run_cmd timedatectl set-timezone "$AIO_TIMEZONE"
    elif command -v timedatectl >/dev/null 2>&1 && timedatectl set-timezone "$AIO_TIMEZONE" >/dev/null 2>&1; then
      lxc_log_info "Container timezone set to ${AIO_TIMEZONE}."
    elif [[ -f "/usr/share/zoneinfo/${AIO_TIMEZONE}" ]]; then
      ln -snf "/usr/share/zoneinfo/${AIO_TIMEZONE}" /etc/localtime
      printf '%s\n' "$AIO_TIMEZONE" > /etc/timezone
      lxc_log_info "Container timezone linked to ${AIO_TIMEZONE}."
    fi
  fi

  # Admin user
  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd useradd -m -s /bin/bash -G sudo "$ADMIN_USER"
    lxc_log_info "[DRY-RUN] Would write /etc/sudoers.d/90-${ADMIN_USER} (mode 0440)"
  else
    if id "$ADMIN_USER" >/dev/null 2>&1; then
      local existing_uid=""
      existing_uid="$(id -u "$ADMIN_USER" 2>/dev/null || echo 1000)"
      if (( existing_uid < 1000 )) && [[ "$existing_uid" -ne 0 ]]; then
        lxc_die "ADMIN_USER '${ADMIN_USER}' is an existing system account (UID ${existing_uid} < 1000)."
      fi
      usermod -aG sudo "$ADMIN_USER"
    else
      useradd -m -s /bin/bash -G sudo "$ADMIN_USER"
    fi
    if [[ "$WITH_WOLF_INPUT" == "1" ]]; then
      getent group input >/dev/null 2>&1 || groupadd -r input
      usermod -aG input "$ADMIN_USER"
    fi
    local sudoers_file="/etc/sudoers.d/90-${ADMIN_USER}"
    lxc_write_file "$sudoers_file" 0440 <<EOF
${ADMIN_USER} ALL=(ALL) NOPASSWD:ALL
EOF
    if command -v visudo >/dev/null 2>&1; then
      if ! visudo -cf "$sudoers_file" >/dev/null 2>&1; then
        rm -f "$sudoers_file"
        lxc_die "Generated sudoers file failed visudo validation."
      fi
    fi
  fi

  # OpenSSH hardening (00-hardening.conf for OpenSSH first-match-wins!)
  local admin_home="/home/${ADMIN_USER}"
  if [[ "${DRY_RUN}" != "1" ]] && getent passwd "$ADMIN_USER" >/dev/null 2>&1; then
    admin_home="$(getent passwd "$ADMIN_USER" | cut -d: -f6)"
  fi
  local admin_auth="${admin_home}/.ssh/authorized_keys"
  local root_auth="/root/.ssh/authorized_keys"
  local password_auth="no"
  local permit_root="no"
  local allow_users_line=""

  if [[ "${DRY_RUN}" == "1" ]]; then
    if [[ -z "$SSH_PUBKEY" ]] && ! lxc_has_authorized_ssh_key "$root_auth" "$admin_auth"; then
      password_auth="yes"
      permit_root="prohibit-password"
    fi
    lxc_log_info "[DRY-RUN] Would write /etc/ssh/sshd_config.d/00-hardening.conf (PasswordAuthentication ${password_auth}, PermitRootLogin ${permit_root})"
    lxc_run_cmd sshd -T
    lxc_run_cmd systemctl reload ssh
  else
    install -d -m 0700 -o "$ADMIN_USER" -g "$ADMIN_USER" "${admin_home}/.ssh"
    touch "$admin_auth"
    chown "${ADMIN_USER}:${ADMIN_USER}" "$admin_auth"
    chmod 0600 "$admin_auth"

    if [[ -n "$SSH_PUBKEY" ]]; then
      local pk_line=""
      while IFS= read -r pk_line || [[ -n "$pk_line" ]]; do
        pk_line="${pk_line%$'\r'}"
        if lxc_is_valid_ssh_pubkey_line "$pk_line"; then
          lxc_append_unique_key "$pk_line" "$admin_auth"
        fi
      done <<< "$SSH_PUBKEY"
    fi
    if [[ -r "$root_auth" ]]; then
      local line=""
      while IFS= read -r line || [[ -n "$line" ]]; do
        line="${line%$'\r'}"
        if lxc_is_valid_ssh_pubkey_line "$line"; then
          lxc_append_unique_key "$line" "$admin_auth"
        fi
      done < "$root_auth"
    fi

    if ! lxc_has_authorized_ssh_key "$admin_auth"; then
      lxc_log_warn "No SSH authorized keys found; keeping 'PasswordAuthentication yes' (PermitRootLogin prohibit-password). Enter via 'pct enter <ctid>' and run 'passwd ${ADMIN_USER}' to enable SSH login."
      password_auth="yes"
      permit_root="prohibit-password"
    else
      permit_root="no"
      allow_users_line="AllowUsers ${ADMIN_USER}"$'\n'
    fi

    lxc_write_file "/etc/ssh/sshd_config.d/00-hardening.conf" 0644 <<EOF
PasswordAuthentication ${password_auth}
KbdInteractiveAuthentication no
PermitRootLogin ${permit_root}
${allow_users_line}PubkeyAuthentication yes
X11Forwarding no
MaxAuthTries 3
EOF

    install -d -m 0755 /run/sshd
    if command -v sshd >/dev/null 2>&1; then
      sshd -t || lxc_die "sshd configuration validation failed."
      local effective_sshd=""
      effective_sshd="$(sshd -T 2>/dev/null | grep -E '^(permitrootlogin|passwordauthentication|pubkeyauthentication|allowusers) ' || true)"
      lxc_log_info "Effective sshd settings: ${effective_sshd//$'\n'/; }"
      if ! grep -qiE "^passwordauthentication[[:space:]]+${password_auth}$" <<< "$effective_sshd"; then
        lxc_die "sshd -T mismatch: expected passwordauthentication ${password_auth} (check /etc/ssh/sshd_config Include order)."
      fi
      if ! grep -qiE "^permitrootlogin[[:space:]]+${permit_root}$" <<< "$effective_sshd"; then
        lxc_die "sshd -T mismatch: expected permitrootlogin ${permit_root} (check /etc/ssh/sshd_config Include order)."
      fi
    fi

    if command -v systemctl >/dev/null 2>&1; then
      if systemctl is-enabled ssh.socket >/dev/null 2>&1 || systemctl is-active ssh.socket >/dev/null 2>&1; then
        systemctl restart ssh.socket || true
        systemctl try-reload-or-restart ssh || true
      elif systemctl list-unit-files ssh.service 2>/dev/null | grep -q 'ssh\.service'; then
        systemctl enable --now ssh || true
        systemctl reload ssh || systemctl restart ssh || true
      elif systemctl list-unit-files sshd.service 2>/dev/null | grep -q 'sshd\.service'; then
        systemctl enable --now sshd || true
        systemctl reload sshd || systemctl restart sshd || true
      fi
    fi
  fi

  # UFW + DOCKER-USER chain restriction
  if [[ "$ENABLE_UFW" == "1" ]] && { [[ "${DRY_RUN}" == "1" ]] || command -v ufw >/dev/null 2>&1; }; then
    lxc_log_info "Configuring UFW + DOCKER-USER LAN rules..."
    if [[ "${DRY_RUN}" != "1" ]]; then
      lxc_strip_docker_user_block /etc/ufw/after.rules
      lxc_strip_docker_user_block /etc/ufw/after6.rules
    fi
    if lxc_ufw_exec_safe default deny incoming && \
       lxc_ufw_exec_safe default allow outgoing && \
       lxc_ufw_exec_safe allow 22/tcp comment "SSH"; then
      local -a subnets=()
      local subnet=""
      IFS=',' read -ra subnets <<< "$LAN_SUBNETS"
      for subnet in "${subnets[@]}"; do
        subnet="${subnet#"${subnet%%[![:space:]]*}"}"
        subnet="${subnet%"${subnet##*[![:space:]]}"}"
        [[ -z "$subnet" ]] && continue
        if ! lxc_is_valid_ipv4_cidr "$subnet" && ! lxc_is_valid_ipv6_cidr "$subnet"; then
          lxc_log_warn "Skipping invalid UFW LAN subnet '${subnet}'."
          continue
        fi
        lxc_ufw_exec_safe allow from "$subnet" to any port "$DOCKTUN_PORT" proto tcp comment "DockTun LAN" || \
          lxc_log_warn "Failed adding UFW rule for ${subnet}; continuing."
        lxc_ufw_exec_safe allow from "$subnet" to any port "${PORT_PORTAL:-8088}" proto tcp comment "AIOStreams Setup Portal LAN" || \
          lxc_log_warn "Failed adding UFW portal rule for ${subnet}; continuing."
        if [[ "$WITH_ZEROCONF" == "1" ]]; then
          lxc_ufw_exec_safe allow from "$subnet" to any port 80 proto tcp comment "DockTun ZeroConf HTTP" || true
          lxc_ufw_exec_safe allow from "$subnet" to any port 5353 proto udp comment "DockTun ZeroConf mDNS" || true
        fi
      done
      if [[ "$ENABLE_WIREGUARD_PORT" == "1" ]]; then
        lxc_ufw_exec_safe allow 51820/udp comment "DockTun WireGuard" || true
      fi
      lxc_configure_ufw_docker_user
      if ! lxc_ufw_exec_safe --force enable; then
        if [[ -f /etc/ufw/after6.rules.bak.pre-docktun ]]; then
          mv -f /etc/ufw/after6.rules.bak.pre-docktun /etc/ufw/after6.rules
          if lxc_ufw_exec_safe --force enable; then
            lxc_log_warn "IPv6 DOCKER-USER rules were rejected by ip6tables/ufw; reverted after6.rules and kept IPv4 DOCKER-USER protection."
          else
            [[ -f /etc/ufw/after.rules.bak.pre-docktun ]] && mv -f /etc/ufw/after.rules.bak.pre-docktun /etc/ufw/after.rules
            lxc_ufw_exec_safe --force enable || true
            lxc_die "UFW failed to enable with DOCKER-USER rules; firewall protection could not be verified."
          fi
        else
          [[ -f /etc/ufw/after.rules.bak.pre-docktun ]] && mv -f /etc/ufw/after.rules.bak.pre-docktun /etc/ufw/after.rules
          lxc_ufw_exec_safe --force enable || true
          lxc_die "UFW failed to enable with DOCKER-USER rules; firewall protection could not be verified."
        fi
      fi
      lxc_ufw_exec_safe reload || true
      lxc_verify_docker_user_rules
    else
      lxc_die "Failed configuring base UFW policy."
    fi
  fi

  # Fail2ban with backend = systemd (or rsyslog fallback) and banaction = nftables-multiport (or iptables fallback)
  local f2b_backend="systemd"
  local f2b_banaction="nftables-multiport"
  if [[ "${DRY_RUN}" != "1" ]]; then
    if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import systemd.journal' >/dev/null 2>&1; then
      lxc_log_warn "python3-systemd unavailable; installing rsyslog and falling back fail2ban backend to 'auto'."
      lxc_apt_install --no-install-recommends rsyslog || true
      command -v systemctl >/dev/null 2>&1 && systemctl enable --now rsyslog >/dev/null 2>&1 || true
      f2b_backend="auto"
    fi
    if ! command -v nft >/dev/null 2>&1; then
      lxc_log_warn "nft binary unavailable; falling back fail2ban banaction to 'iptables-multiport'."
      f2b_banaction="iptables-multiport"
    fi
  fi

  local f2b_backend_line="backend = systemd"
  if [[ "$f2b_backend" != "systemd" ]]; then
    f2b_backend_line="backend = auto"
  fi
  local f2b_banaction_line="banaction = nftables-multiport"
  if [[ "$f2b_banaction" != "nftables-multiport" ]]; then
    f2b_banaction_line="banaction = iptables-multiport"
  fi
  local f2b_ignoreip="127.0.0.1/8 ::1"
  local -a f2b_subnets=()
  local f2b_sub=""
  IFS=',' read -ra f2b_subnets <<< "$LAN_SUBNETS"
  for f2b_sub in "${f2b_subnets[@]}"; do
    f2b_sub="${f2b_sub#"${f2b_sub%%[![:space:]]*}"}"
    f2b_sub="${f2b_sub%"${f2b_sub##*[![:space:]]}"}"
    [[ -n "$f2b_sub" ]] && f2b_ignoreip+=" ${f2b_sub}"
  done

  lxc_write_file "/etc/fail2ban/jail.d/99-sshd.local" 0644 <<EOF
[DEFAULT]
ignoreip = ${f2b_ignoreip}
bantime = 1h
findtime = 10m
maxretry = 5
${f2b_banaction_line}

[sshd]
enabled = true
port = ssh
${f2b_backend_line}
${f2b_banaction_line}
EOF
  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd systemctl enable --now fail2ban
  else
    if ! systemctl enable --now fail2ban; then
      lxc_log_warn "fail2ban failed to start inside LXC; continuing."
    else
      systemctl reload fail2ban 2>/dev/null || systemctl restart fail2ban 2>/dev/null || true
    fi
  fi

  # Unattended upgrades: pre-seed & dpkg-reconfigure BEFORE writing 20auto-upgrades
  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd dpkg-reconfigure -f noninteractive unattended-upgrades
  else
    if command -v debconf-set-selections >/dev/null 2>&1; then
      printf 'unattended-upgrades unattended-upgrades/enable_auto_updates boolean true\n' | debconf-set-selections || true
    fi
    DEBIAN_FRONTEND=noninteractive dpkg-reconfigure -f noninteractive unattended-upgrades </dev/null || true
  fi
  lxc_write_file "/etc/apt/apt.conf.d/20auto-upgrades" 0644 <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
EOF
  lxc_write_file "/etc/apt/apt.conf.d/52unattended-upgrades-local" 0644 <<'EOF'
Unattended-Upgrade::Package-Blacklist {
    "^nvidia-";
    "^libnvidia-";
    "^libcuda";
    "^libnvcuvid";
    "^cuda-";
};
EOF

  # PAM shell limits (ssh/su/sudo) and systemd DefaultLimitNOFILE for LXC services (e.g. Nginx)
  lxc_write_file "/etc/security/limits.d/99-lxc-media.conf" 0644 <<'EOF'
* soft nofile 65536
* hard nofile 65536
root soft nofile 65536
root hard nofile 65536
EOF
  lxc_write_file "/etc/systemd/system.conf.d/99-lxc-media.conf" 0644 <<'EOF'
[Manager]
DefaultLimitNOFILE=65536:524288
EOF
  if [[ "${DRY_RUN}" != "1" ]] && command -v systemctl >/dev/null 2>&1; then
    systemctl daemon-reexec >/dev/null 2>&1 || systemctl daemon-reload >/dev/null 2>&1 || true
  fi

  # LXC network-namespace sysctls
  lxc_write_file "/etc/sysctl.d/99-lxc-media.conf" 0644 <<'EOF'
net.ipv4.ip_forward = 1
net.ipv4.conf.all.src_valid_mark = 1
net.ipv4.conf.all.rp_filter = 2
net.ipv4.conf.default.rp_filter = 2
EOF
  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd sysctl -p /etc/sysctl.d/99-lxc-media.conf
  else
    sysctl -p /etc/sysctl.d/99-lxc-media.conf >/dev/null 2>&1 || \
      lxc_log_warn "One or more sysctls in /etc/sysctl.d/99-lxc-media.conf are read-only/unsupported in LXC; continuing."
  fi
  # Name any failed units: a bare systemctl "Job failed" names no unit,
  # so a failed ssh/journald/fail2ban job is otherwise unidentifiable.
  lxc_report_failed_units
  return 0
}

# --- Stage 2: Docker CE + ZFS Guard + CVE-2025-52881 Smoke Test -------------

lxc_is_zfs_or_lxc_quirk_present() {
  local root_fs=""
  root_fs="$(stat -f -c '%T' / 2>/dev/null || true)"
  if [[ "$root_fs" == "zfs" || -e /dev/zfs ]]; then
    return 0
  fi
  if [[ -r /run/systemd/container ]] && grep -qi 'lxc' /run/systemd/container 2>/dev/null; then
    return 0
  fi
  if command -v systemd-detect-virt >/dev/null 2>&1 && [[ "$(systemd-detect-virt -c 2>/dev/null || true)" == "lxc" ]]; then
    return 0
  fi
  return 1
}

lxc_apply_containerd_zfs_guard() {
  if ! lxc_is_zfs_or_lxc_quirk_present; then
    lxc_log_info "No LXC/ZFS containerd quirk detected; skipping snapshotter disable."
    return 0
  fi

  lxc_log_info "Applying Proxmox ZFS-in-LXC containerd hang guard in ${CONTAINERD_CONFIG}..."
  local snapshotters_json='["io.containerd.snapshotter.v1.zfs","io.containerd.snapshotter.v1.btrfs","io.containerd.snapshotter.v1.aufs","io.containerd.snapshotter.v1.devmapper"]'

  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_log_info "[DRY-RUN] Would ensure disabled_plugins includes zfs/btrfs/aufs/devmapper snapshotters in ${CONTAINERD_CONFIG}"
    return 0
  fi

  install -d -m 0755 "$(dirname "$CONTAINERD_CONFIG")"
  if [[ ! -f "$CONTAINERD_CONFIG" ]]; then
    local ct_ver_line="" cfg_ver=2
    if command -v containerd >/dev/null 2>&1; then
      ct_ver_line="$(containerd --version 2>/dev/null || true)"
      if [[ "$ct_ver_line" =~ [[:space:]]v?2\.[0-9]+ ]]; then
        cfg_ver=3
      fi
    fi
    printf 'version = %d\ndisabled_plugins = %s\n' "$cfg_ver" "$snapshotters_json" > "$CONTAINERD_CONFIG"
    chmod 0644 "$CONTAINERD_CONFIG"
    return 0
  fi

  if [[ ! -f "${CONTAINERD_CONFIG}.bak.pre-docktun" ]]; then
    cp -a "$CONTAINERD_CONFIG" "${CONTAINERD_CONFIG}.bak.pre-docktun"
  fi
  local tmp_cfg=""
  lxc_mktemp tmp_cfg "${CONTAINERD_CONFIG}.XXXXXX"

  local has_top_dp=0
  if awk '
    /^[[:space:]]*\[/ { exit 1 }
    /^[[:space:]]*disabled_plugins[[:space:]]*=/ { found=1; exit 0 }
    END { exit !found }
  ' "$CONTAINERD_CONFIG"; then
    has_top_dp=1
  fi

  if (( has_top_dp )); then
    local existing_array="" normalized_array="" merged_array=""
    existing_array="$(awk '
      function strip_toml_comment(s,    i, c, in_dq, in_sq, esc) {
        in_dq = 0; in_sq = 0; esc = 0
        for (i = 1; i <= length(s); i++) {
          c = substr(s, i, 1)
          if (esc) { esc = 0; continue }
          if (in_dq) {
            if (c == "\\") esc = 1
            else if (c == "\"") in_dq = 0
          } else if (in_sq) {
            if (c == "'"'"'") in_sq = 0
          } else {
            if (c == "\"") in_dq = 1
            else if (c == "'"'"'") in_sq = 1
            else if (c == "#") return substr(s, 1, i - 1)
          }
        }
        return s
      }
      BEGIN { in_dp=0; in_sec=0; buf="" }
      !in_dp && !in_sec && /^[[:space:]]*\[/ { in_sec=1; next }
      !in_dp && !in_sec && /^[[:space:]]*disabled_plugins[[:space:]]*=/ {
        line = $0
        sub(/^[[:space:]]*disabled_plugins[[:space:]]*=[[:space:]]*/, "", line)
        line = strip_toml_comment(line)
        buf = line
        if (index(line, "]") > 0) { print buf; exit }
        in_dp = 1
        next
      }
      in_dp {
        line = strip_toml_comment($0)
        buf = buf " " line
        if (index(line, "]") > 0) { print buf; exit }
      }
    ' "$CONTAINERD_CONFIG")"
    normalized_array="$(sed -E "s/'([^']*)'/\"\\1\"/g; s/,[[:space:]]*\\]/]/g" <<< "$existing_array")"
    if ! merged_array="$(jq -c --argjson add "$snapshotters_json" '. + $add | unique' <<< "$normalized_array" 2>/dev/null)"; then
      merged_array="$snapshotters_json"
    fi

    awk -v repl="disabled_plugins = ${merged_array}" '
      function strip_toml_comment(s,    i, c, in_dq, in_sq, esc) {
        in_dq = 0; in_sq = 0; esc = 0
        for (i = 1; i <= length(s); i++) {
          c = substr(s, i, 1)
          if (esc) { esc = 0; continue }
          if (in_dq) {
            if (c == "\\") esc = 1
            else if (c == "\"") in_dq = 0
          } else if (in_sq) {
            if (c == "'"'"'") in_sq = 0
          } else {
            if (c == "\"") in_dq = 1
            else if (c == "'"'"'") in_sq = 1
            else if (c == "#") return substr(s, 1, i - 1)
          }
        }
        return s
      }
      BEGIN { in_dp=0; in_sec=0; done=0 }
      !in_dp && !in_sec && /^[[:space:]]*\[/ { in_sec=1 }
      !done && !in_dp && !in_sec && /^[[:space:]]*disabled_plugins[[:space:]]*=/ {
        print repl
        done = 1
        code = strip_toml_comment($0)
        if (index(code, "]") == 0) in_dp = 1
        next
      }
      in_dp {
        code = strip_toml_comment($0)
        if (index(code, "]") > 0) in_dp = 0
        next
      }
      { print }
    ' "$CONTAINERD_CONFIG" > "$tmp_cfg"
  else
    {
      printf 'disabled_plugins = %s\n' "$snapshotters_json"
      cat "$CONTAINERD_CONFIG"
    } > "$tmp_cfg"
  fi
  chmod 0644 "$tmp_cfg"
  mv -f "$tmp_cfg" "$CONTAINERD_CONFIG"

  if command -v containerd >/dev/null 2>&1; then
    if ! containerd --config "$CONTAINERD_CONFIG" config dump >/dev/null 2>&1; then
      cp -a "${CONTAINERD_CONFIG}.bak.pre-docktun" "$CONTAINERD_CONFIG"
      lxc_die "Generated containerd config failed 'containerd --config ${CONTAINERD_CONFIG} config dump'; restored backup."
    fi
  fi
  return 0
}

lxc_merge_daemon_json() {
  local extra_jq="${1:-.}"
  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_log_info "[DRY-RUN] Would merge ulimits/log-driver/log-opts/live-restore/userland-proxy/icc/storage-driver into ${DOCKER_DAEMON_JSON}"
    return 0
  fi

  install -d -m 0755 "$(dirname "$DOCKER_DAEMON_JSON")"
  if [[ ! -s "$DOCKER_DAEMON_JSON" ]]; then
    printf '{}\n' > "$DOCKER_DAEMON_JSON"
  fi
  if ! jq empty "$DOCKER_DAEMON_JSON" >/dev/null 2>&1; then
    cp "$DOCKER_DAEMON_JSON" "${DOCKER_DAEMON_JSON}.bak.$(date +%s)"
    printf '{}\n' > "$DOCKER_DAEMON_JSON"
  fi

  local tmp_json=""
  lxc_mktemp tmp_json "${DOCKER_DAEMON_JSON}.XXXXXX"
  jq --argjson base_ulimit '{"Name":"nofile","Hard":65536,"Soft":65536}' \
     --argjson base_log_opts '{"max-size":"10m","max-file":"3"}' \
     --argjson base_pools '[{"base":"172.24.0.0/14","size":24}]' \
    '
      .["default-ulimits"] = ((.["default-ulimits"] // {}) * {"nofile": $base_ulimit}) |
      .["log-driver"] = "json-file" |
      .["log-opts"] = ((.["log-opts"] // {}) * $base_log_opts) |
      .["live-restore"] = true |
      .["userland-proxy"] = false |
      .["icc"] = false |
      .["storage-driver"] = (.["storage-driver"] // "overlay2") |
      .["default-address-pools"] = (.["default-address-pools"] // $base_pools)
    ' "$DOCKER_DAEMON_JSON" | jq "$extra_jq" > "$tmp_json"
  chmod 0644 "$tmp_json"
  mv -f "$tmp_json" "$DOCKER_DAEMON_JSON"
}

lxc_docker_ready() {
  docker info >/dev/null 2>&1
}

lxc_enable_fuse_overlayfs_fallback() {
  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_log_info "[DRY-RUN] Would install fuse-overlayfs, update ${DOCKER_DAEMON_JSON}, and restart docker"
    return 0
  fi
  lxc_log_warn "Docker overlay2 failed or fell back to vfs; attempting fuse-overlayfs fallback..."
  if [[ ! -e /dev/fuse ]]; then
    lxc_log_error "/dev/fuse is not available in this LXC (enable Proxmox feature fuse=1 via --with-fuse)."
    return 1
  fi
  lxc_apt_install --no-install-recommends fuse-overlayfs || return 1
  lxc_merge_daemon_json '.["storage-driver"] = "fuse-overlayfs"' || return 1
  systemctl restart docker || return 1
  lxc_wait_for 30 "Docker daemon readiness" lxc_docker_ready || return 1
}

lxc_install_docker_prune_timer() {
  lxc_log_info "Installing weekly Docker image/build-cache prune timer (never prunes volumes)..."
  lxc_write_file "/etc/systemd/system/docktun-docker-prune.service" 0644 <<'EOF'
[Unit]
Description=Prune unused Docker images and build cache older than 7 days (never volumes)
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
ExecStart=/usr/bin/docker image prune -af --filter "until=168h"
ExecStart=/usr/bin/docker builder prune -af --filter "until=168h"
EOF

  lxc_write_file "/etc/systemd/system/docktun-docker-prune.timer" 0644 <<'EOF'
[Unit]
Description=Weekly Docker image and build-cache prune

[Timer]
OnCalendar=weekly
RandomizedDelaySec=1h
Persistent=true

[Install]
WantedBy=timers.target
EOF

  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd systemctl enable docktun-docker-prune.timer
  elif command -v systemctl >/dev/null 2>&1; then
    systemctl daemon-reload || true
    systemctl enable --now docktun-docker-prune.timer || systemctl enable docktun-docker-prune.timer || true
  fi
}

lxc_install_docker() {
  lxc_detect_os || lxc_die "Failed to detect OS from /etc/os-release."
  local docker_distro=""
  case "$LXC_OS_ID" in
    debian|ubuntu) docker_distro="$LXC_OS_ID" ;;
    *) lxc_die "Unsupported OS '${LXC_OS_ID}'." ;;
  esac
  [[ -n "${LXC_OS_CODENAME:-}" ]] || lxc_die "Could not determine OS codename for ${LXC_OS_ID}."

  local arch=""
  arch="$(dpkg --print-architecture 2>/dev/null || uname -m)"
  [[ "$arch" == "x86_64" ]] && arch="amd64"
  [[ "$arch" == "aarch64" ]] && arch="arm64"

  lxc_log_info "Installing official Docker CE for ${docker_distro} (${LXC_OS_CODENAME}, ${arch})..."
  export DEBIAN_FRONTEND=noninteractive
  lxc_run_cmd apt-get update
  lxc_apt_install --no-install-recommends ca-certificates curl gnupg jq

  local keyring="/etc/apt/keyrings/docker.asc"
  local gpg_url="https://download.docker.com/linux/${docker_distro}/gpg"
  local repo_url="https://download.docker.com/linux/${docker_distro}"
  local repo_file="/etc/apt/sources.list.d/docker.list"

  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd install -m 0755 -d /etc/apt/keyrings
    lxc_run_cmd curl -fsSL --proto '=https' "$gpg_url" -o "$keyring"
    lxc_log_info "[DRY-RUN] Would write ${repo_file} and install docker-ce + docker-compose-plugin"
  else
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL --proto '=https' "$gpg_url" -o "$keyring"
    chmod a+r "$keyring"
    printf 'deb [arch=%s signed-by=%s] %s %s stable\n' \
      "$arch" "$keyring" "$repo_url" "$LXC_OS_CODENAME" > "$repo_file"
    apt-get update
    lxc_apt_install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  fi

  lxc_apply_containerd_zfs_guard

  # Pin overlay2 on PVE 8.1+/9 (or install/use fuse-overlayfs BEFORE starting Docker on older PVE + ZFS)
  local root_fs=""
  root_fs="$(stat -f -c '%T' / 2>/dev/null || true)"
  if [[ "$root_fs" == "zfs" && -n "$PVE_MAJOR" && -n "$PVE_MINOR" ]] && { (( PVE_MAJOR < 8 )) || (( PVE_MAJOR == 8 && PVE_MINOR < 1 )); }; then
    if [[ "${DRY_RUN}" != "1" ]]; then
      [[ -e /dev/fuse ]] || lxc_die "ZFS on PVE < 8.1 requires /dev/fuse for fuse-overlayfs (pass --with-fuse)."
      lxc_apt_install --no-install-recommends fuse-overlayfs
    fi
    lxc_merge_daemon_json '.["storage-driver"] = "fuse-overlayfs"'
  else
    lxc_merge_daemon_json '.["storage-driver"] = "overlay2"'
  fi

  # Relocate Docker's data root (--docker-data-dir), merged into daemon.json
  # alongside the storage-driver key, before Docker first starts.
  if [[ -n "${DOCKER_DATA_DIR:-}" ]]; then
    local data_root_json=""
    data_root_json="$(printf '%s' "$DOCKER_DATA_DIR" | jq -Rs .)"
    lxc_merge_daemon_json ".[\"data-root\"] = ${data_root_json}"
    lxc_log_info "Docker data root set to ${DOCKER_DATA_DIR} (daemon.json data-root)."
  fi

  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd usermod -aG docker "$ADMIN_USER"
    lxc_run_cmd systemctl daemon-reload
    lxc_run_cmd systemctl enable --now containerd
    lxc_run_cmd systemctl enable --now docker
    lxc_run_cmd docker run --rm hello-world
    lxc_install_docker_prune_timer
    return 0
  fi

  getent group docker >/dev/null 2>&1 || groupadd -r docker
  if id "$ADMIN_USER" >/dev/null 2>&1; then
    usermod -aG docker "$ADMIN_USER"
  fi

  systemctl daemon-reload
  systemctl enable --now containerd
  systemctl restart containerd
  systemctl enable docker

  if ! systemctl start docker; then
    lxc_enable_fuse_overlayfs_fallback || lxc_die "Docker failed to start with both overlay2 and fuse-overlayfs."
  fi
  lxc_wait_for 30 "Docker daemon readiness" lxc_docker_ready || lxc_die "Docker daemon did not become ready."

  local driver=""
  driver="$(docker info --format '{{.Driver}}' 2>/dev/null || true)"
  if [[ "$driver" == "vfs" ]]; then
    lxc_enable_fuse_overlayfs_fallback || true
    driver="$(docker info --format '{{.Driver}}' 2>/dev/null || true)"
    if [[ "$driver" == "vfs" ]]; then
      lxc_die "Docker remained on 'vfs' storage driver (enable --with-fuse or upgrade Proxmox VE to 8.1+ for overlay2)."
    fi
  fi
  lxc_log_info "Docker storage driver: ${driver:-unknown}"

  # Post-install smoke test detecting CVE-2025-52881 ip_unprivileged_port_start AppArmor error
  local smoke_out=""
  if ! smoke_out="$(docker run --rm hello-world 2>&1)"; then
    if grep -qiE 'ip_unprivileged_port_start|reopen fd .*permission denied' <<< "$smoke_out"; then
      lxc_log_error "Docker container start blocked by Proxmox host AppArmor profile (CVE-2025-52881):"
      lxc_log_error "  ${smoke_out}"
      lxc_log_error "Action required on Proxmox host: run 'apt update && apt full-upgrade' to install patched 'lxc-pve' (PVE 8.4/9.1+)."
      lxc_log_error "Temporary opt-in workaround if host cannot be updated immediately: recreate with --allow-unconfined-apparmor."
      lxc_die "Docker smoke test failed due to unpatched host lxc-pve AppArmor profile."
    fi
    lxc_log_warn "Docker hello-world smoke test could not complete (offline or registry unreachable): ${smoke_out}"
  else
    lxc_log_success "Docker CE smoke test passed (CVE-2025-52881 check OK)."
  fi
  lxc_install_docker_prune_timer
}

# --- Stage 3: Shared GPU Inside LXC -----------------------------------------

lxc_apt_pkg_exists() {
  local pkg="$1"
  local cand=""
  cand="$(apt-cache policy "$pkg" 2>/dev/null | awk '/Candidate:/ {print $2; exit}' || true)"
  [[ -n "$cand" && "$cand" != "(none)" ]]
}

lxc_apt_exact_version_spec() {
  local pkg="$1" host_ver="$2"
  local exact=""
  exact="$(apt-cache madison "$pkg" 2>/dev/null | awk -v v="$host_ver" '
    BEGIN { gsub(/\./, "\\.", v) }
    $3 ~ ("(^|:)" v "([-~+]|$)") { print $3; exit }
  ' || true)"
  [[ -n "$exact" ]] || return 1
  printf '%s=%s\n' "$pkg" "$exact"
}

lxc_enable_debian_nonfree() {
  local f=""
  local -a list_files=() extra_list_files=() source_files=()
  [[ -f /etc/apt/sources.list ]] && list_files+=(/etc/apt/sources.list)
  glob_matches extra_list_files "/etc/apt/sources.list.d/*.list"
  list_files+=(${extra_list_files[@]+"${extra_list_files[@]}"})
  glob_matches source_files "/etc/apt/sources.list.d/*.sources"
  for f in ${list_files[@]+"${list_files[@]}"}; do
    enable_nonfree_in_list_file "$f"
  done
  for f in ${source_files[@]+"${source_files[@]}"}; do
    enable_nonfree_in_sources_file "$f"
  done
}

lxc_setup_nvidia() {
  local host_ver=""
  if [[ -n "$HOST_NVIDIA_VERSION" ]]; then
    host_ver="$HOST_NVIDIA_VERSION"
  elif [[ -r "$NVIDIA_PROC_VERSION_FILE" ]]; then
    local content=""
    content="$(cat "$NVIDIA_PROC_VERSION_FILE" 2>/dev/null || true)"
    if [[ "$content" =~ Kernel[[:space:]]+Module([[:space:]]+for[[:space:]]+[^[:space:]]+)?[[:space:]]+([0-9]+(\.[0-9]+)+) ]]; then
      host_ver="${BASH_REMATCH[2]}"
    fi
  fi
  if [[ -z "$host_ver" ]]; then
    if [[ "${DRY_RUN}" == "1" ]]; then
      host_ver="000.00.00"
    else
      lxc_die "Cannot read host NVIDIA driver version from ${NVIDIA_PROC_VERSION_FILE}."
    fi
  fi

  lxc_detect_os || lxc_die "Failed to detect OS from /etc/os-release."
  local cuda_repo="debian12"
  case "${LXC_OS_ID,,}" in
    debian)
      case "${LXC_OS_CODENAME,,}" in
        trixie|13) cuda_repo="debian13" ;;
        *) cuda_repo="debian12" ;;
      esac
      ;;
    ubuntu)
      case "${LXC_OS_CODENAME,,}" in
        noble) cuda_repo="ubuntu2404" ;;
        jammy) cuda_repo="ubuntu2204" ;;
        *) cuda_repo="ubuntu2404" ;;
      esac
      ;;
  esac

  local keyring_url="https://developer.download.nvidia.com/compute/cuda/repos/${cuda_repo}/x86_64/cuda-keyring_1.1-1_all.deb"
  local repo_url="https://developer.download.nvidia.com/compute/cuda/repos/${cuda_repo}/x86_64"
  local list_file="/etc/apt/sources.list.d/cuda-${cuda_repo}-x86_64.list"
  local sources_file="/etc/apt/sources.list.d/cuda-${cuda_repo}-x86_64.sources"
  local major="${host_ver%%.*}"

  lxc_log_info "Configuring NVIDIA userspace + container-toolkit (host driver ${host_ver}, repo ${cuda_repo})..."

  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd curl -fsSL --proto '=https' "$keyring_url" -o /tmp/cuda-keyring.deb
    lxc_run_cmd dpkg -i /tmp/cuda-keyring.deb
    lxc_apt_install --no-install-recommends --allow-downgrades --allow-change-held-packages \
      "libnvidia-compute-${major}" "nvidia-utils-${major}" "libnvidia-encode-${major}" "libnvidia-decode-${major}"
    lxc_run_cmd systemctl mask nvidia-persistenced.service
    lxc_run_cmd apt-mark hold "nvidia-*" "libnvidia-*" "libcuda*" "libnvcuvid*"
    lxc_run_cmd nvidia-ctk config --in-place --set nvidia-container-cli.no-cgroups=true
    lxc_run_cmd nvidia-ctk runtime configure --runtime=docker
    lxc_run_cmd nvidia-ctk cdi generate --output="$NVIDIA_CDI_OUTPUT"
    return 0
  fi

  if [[ "${LXC_OS_ID,,}" == "debian" ]]; then
    lxc_enable_debian_nonfree
  fi

  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  lxc_apt_install --no-install-recommends curl ca-certificates gnupg jq

  local tmp_deb=""
  lxc_mktemp tmp_deb --suffix=.deb
  curl -fsSL --proto '=https' "$keyring_url" -o "$tmp_deb"
  dpkg -i "$tmp_deb"
  rm -f "$tmp_deb"
  local -a old_cuda_files=()
  glob_matches old_cuda_files "/etc/apt/sources.list.d/cuda-debian*.list" "/etc/apt/sources.list.d/cuda-debian*.sources" "/etc/apt/sources.list.d/cuda-ubuntu*.list" "/etc/apt/sources.list.d/cuda-ubuntu*.sources"
  local f=""
  for f in ${old_cuda_files[@]+"${old_cuda_files[@]}"}; do
    if [[ "$f" != "$list_file" && "$f" != "$sources_file" ]]; then
      rm -f "$f"
    fi
  done
  if [[ ! -f "$list_file" && ! -f "$sources_file" ]]; then
    printf 'deb [signed-by=/usr/share/keyrings/cuda-archive-keyring.gpg] %s/ /\n' "$repo_url" > "$list_file"
    chmod 0644 "$list_file"
  fi
  apt-get update

  local -a pkgs=()
  local chosen="" candidate="" have_compute=0 have_utils=0
  for candidate in "libnvidia-compute-${major}" "libnvidia-compute" "libcuda1"; do
    if lxc_apt_pkg_exists "$candidate" && chosen="$(lxc_apt_exact_version_spec "$candidate" "$host_ver")"; then
      pkgs+=("$chosen"); have_compute=1; break
    fi
  done
  for candidate in "nvidia-utils-${major}" "nvidia-utils" "nvidia-smi"; do
    if lxc_apt_pkg_exists "$candidate" && chosen="$(lxc_apt_exact_version_spec "$candidate" "$host_ver")"; then
      pkgs+=("$chosen"); have_utils=1; break
    fi
  done
  for candidate in "libnvidia-encode-${major}" "libnvidia-encode1" "libnvidia-encode"; do
    if lxc_apt_pkg_exists "$candidate" && chosen="$(lxc_apt_exact_version_spec "$candidate" "$host_ver")"; then
      pkgs+=("$chosen"); break
    fi
  done
  for candidate in "libnvidia-decode-${major}" "libnvidia-decode1" "libnvidia-decode" "libnvcuvid1"; do
    if lxc_apt_pkg_exists "$candidate" && chosen="$(lxc_apt_exact_version_spec "$candidate" "$host_ver")"; then
      pkgs+=("$chosen"); break
    fi
  done
  if (( ! have_compute || ! have_utils || ${#pkgs[@]} == 0 )); then
    lxc_die "Exact NVIDIA userspace packages matching host driver '${host_ver}' were not found in APT repos (${LXC_OS_ID} ${LXC_OS_CODENAME:-unknown}). Ensure matching CUDA or Debian non-free packages exist for ${host_ver}, or match guest OS to host driver repo."
  fi
  lxc_apt_install --no-install-recommends --allow-downgrades --allow-change-held-packages "${pkgs[@]}"

  systemctl mask nvidia-persistenced.service || true
  local modconf=""
  for modconf in /etc/modprobe.d/nvidia*.conf; do
    [[ -e "$modconf" ]] && : > "$modconf"
  done
  lxc_write_file "/etc/modprobe.d/blacklist-nvidia.conf" 0644 <<'EOF'
blacklist nvidia
blacklist nvidia_drm
blacklist nvidia_modeset
blacklist nvidia_uvm
blacklist nouveau
EOF

  local -a installed_nv_pkgs=()
  mapfile -t installed_nv_pkgs < <(
    dpkg-query -W -f='${Status}\t${Package}\n' 'nvidia-*' 'libnvidia-*' 'libcuda*' 'libnvcuvid*' 2>/dev/null \
      | awk -F'\t' '$1 == "install ok installed" && $2 !~ /^(nvidia-container-toolkit|libnvidia-container)/ {print $2}'
  )
  if [[ "${#installed_nv_pkgs[@]}" -gt 0 ]]; then
    apt-mark hold "${installed_nv_pkgs[@]}"
  fi

  local nv_keyring="/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg"
  local nv_list="/etc/apt/sources.list.d/nvidia-container-toolkit.list"
  install -d -m 0755 /usr/share/keyrings
  curl -fsSL --proto '=https' https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor --yes -o "$nv_keyring"
  chmod a+r "$nv_keyring"
  curl -fsSL --proto '=https' https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
    | sed "s#deb https://#deb [signed-by=${nv_keyring}] https://#g" > "$nv_list"
  apt-get update
  lxc_apt_install --allow-change-held-packages nvidia-container-toolkit

  nvidia-ctk config --in-place --set nvidia-container-cli.no-cgroups=true
  nvidia-ctk runtime configure --runtime=docker
  install -d -m 0755 "$(dirname "$NVIDIA_CDI_OUTPUT")"
  if nvidia-ctk cdi generate --output="$NVIDIA_CDI_OUTPUT" && [[ -s "$NVIDIA_CDI_OUTPUT" ]]; then
    lxc_merge_daemon_json '.features = ((.features // {}) * {"cdi": true})'
  else
    lxc_log_warn "nvidia-ctk cdi generate failed or produced empty ${NVIDIA_CDI_OUTPUT}; skipping features.cdi=true (runtime=nvidia/--gpus all will still work)."
  fi

  systemctl daemon-reload
  systemctl restart docker
  nvidia-smi || lxc_die "nvidia-smi failed inside LXC."
  local nv_smoke_err=""
  if ! nv_smoke_err="$(docker run --rm --gpus all -e NVIDIA_DISABLE_REQUIRE=1 "$NVIDIA_SMOKE_IMAGE" nvidia-smi 2>&1)"; then
    lxc_log_warn "Docker GPU smoke test (${NVIDIA_SMOKE_IMAGE}) failed (offline or image unavailable): ${nv_smoke_err}"
  else
    lxc_log_success "Docker NVIDIA GPU smoke test passed."
  fi
  return 0
}

lxc_setup_intel_amd_vaapi() {
  local want_intel="$1" want_amd="$2"
  lxc_log_info "Configuring Intel/AMD VA-API drivers and video/render group access..."
  lxc_detect_os || true
  if [[ "${DRY_RUN}" != "1" && "${LXC_OS_ID,,}" == "debian" ]] && (( want_intel == 1 )); then
    lxc_enable_debian_nonfree
  fi

  export DEBIAN_FRONTEND=noninteractive
  lxc_run_cmd apt-get update

  local -a pkgs=("vainfo" "va-driver-all")
  if (( want_intel == 1 )); then
    if [[ "${DRY_RUN}" == "1" ]] || lxc_apt_pkg_exists "intel-media-va-driver-non-free"; then
      pkgs+=("intel-media-va-driver-non-free")
    elif lxc_apt_pkg_exists "intel-media-va-driver"; then
      if [[ "${LXC_OS_ID,,}" == "ubuntu" ]]; then
        lxc_log_warn "intel-media-va-driver-non-free unavailable (Ubuntu 'multiverse' may be disabled); falling back to free intel-media-va-driver (low-power HuC/GuC encoders for Intel Arc/Gen11+ require multiverse)."
      else
        lxc_log_warn "intel-media-va-driver-non-free unavailable; falling back to intel-media-va-driver."
      fi
      pkgs+=("intel-media-va-driver")
    fi
  fi
  if (( want_amd == 1 )); then
    if [[ "${DRY_RUN}" == "1" ]] || lxc_apt_pkg_exists "mesa-va-drivers"; then
      pkgs+=("mesa-va-drivers")
    fi
  fi

  lxc_apt_install --no-install-recommends "${pkgs[@]}"

  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd groupadd -r render
    lxc_run_cmd usermod -aG video,render "$ADMIN_USER"
    lxc_run_cmd vainfo --display drm --device /dev/dri/renderD128
    return 0
  fi

  getent group video >/dev/null 2>&1 || groupadd -r video
  getent group render >/dev/null 2>&1 || groupadd -r render
  if id "$ADMIN_USER" >/dev/null 2>&1; then
    usermod -aG video,render "$ADMIN_USER"
  fi

  local render_gid="" node_gid="" render_dev="" render_name="" render_vendor=""
  render_gid="$(getent group render 2>/dev/null | cut -d: -f3 || true)"
  for render_dev in /dev/dri/renderD*; do
    [[ -c "$render_dev" ]] || continue
    render_name="${render_dev##*/}"
    render_vendor="$(tr -d '[:space:]' < "${SYS_CLASS_DRM}/${render_name}/device/vendor" 2>/dev/null || true)"
    if [[ "${render_vendor,,}" == "0x10de" ]]; then
      lxc_log_info "Skipping VA-API vainfo check on NVIDIA DRM node ${render_dev}."
      continue
    fi
    node_gid="$(stat -c '%g' "$render_dev" 2>/dev/null || true)"
    if [[ -n "$render_gid" && -n "$node_gid" && "$node_gid" != "$render_gid" ]]; then
      lxc_log_warn "GID mismatch on ${render_dev} (node GID=${node_gid}, container render GID=${render_gid}); non-root VA-API access may fail."
    fi
    if id "$ADMIN_USER" >/dev/null 2>&1 && command -v runuser >/dev/null 2>&1; then
      runuser -u "$ADMIN_USER" -- vainfo --display drm --device "$render_dev" </dev/null >/dev/null 2>&1 && \
        lxc_log_success "vainfo --display drm passed as ${ADMIN_USER} on ${render_dev}." || \
        lxc_log_warn "vainfo --display drm failed as ${ADMIN_USER} on ${render_dev} (check video/render group GID mapping)."
    else
      vainfo --display drm --device "$render_dev" >/dev/null 2>&1 && \
        lxc_log_success "vainfo --display drm passed on ${render_dev}." || \
        lxc_log_warn "vainfo --display drm returned non-zero on ${render_dev}."
    fi
  done
  return 0
}

lxc_setup_gpu() {
  if [[ "$GPU_MODE" == "none" ]]; then
    lxc_log_info "GPU_MODE=none; skipping LXC GPU setup."
    return 0
  fi

  local do_nvidia=0 do_intel=0 do_amd=0
  case "$GPU_MODE" in
    nvidia) do_nvidia=1 ;;
    intel) do_intel=1 ;;
    amd) do_amd=1 ;;
    all) do_nvidia=1; do_intel=1; do_amd=1 ;;
    *,*)
      local -a mode_parts=()
      local mp=""
      IFS=',' read -ra mode_parts <<< "$GPU_MODE"
      for mp in "${mode_parts[@]}"; do
        case "$mp" in
          nvidia) do_nvidia=1 ;;
          intel) do_intel=1 ;;
          amd) do_amd=1 ;;
        esac
      done
      ;;
    auto)
      if [[ -e /dev/nvidiactl ]] || compgen -G "/dev/nvidia[0-9]*" >/dev/null 2>&1; then
        do_nvidia=1
      fi
      if compgen -G "/dev/dri/renderD*" >/dev/null 2>&1 || [[ -e /dev/kfd ]]; then
        [[ -e /dev/kfd ]] && do_amd=1
        local vf="" vid="" saw_nvidia_dri=0 saw_unknown_dri=0
        for vf in /sys/class/drm/renderD*/device/vendor; do
          [[ -r "$vf" ]] || continue
          vid="$(tr -d '[:space:]' < "$vf" 2>/dev/null || true)"
          case "${vid,,}" in
            0x8086) do_intel=1 ;;
            0x1002) do_amd=1 ;;
            0x10de) saw_nvidia_dri=1 ;;
            *) saw_unknown_dri=1 ;;
          esac
        done
        if (( do_nvidia == 0 && do_intel == 0 && do_amd == 0 && saw_nvidia_dri == 0 )); then
          do_intel=1; do_amd=1
        elif (( saw_unknown_dri == 1 && do_nvidia == 0 && do_intel == 0 && do_amd == 0 )); then
          do_intel=1; do_amd=1
        fi
      fi
      ;;
  esac

  if (( do_nvidia == 1 )); then lxc_setup_nvidia; fi
  if (( do_intel == 1 || do_amd == 1 )); then lxc_setup_intel_amd_vaapi "$do_intel" "$do_amd"; fi
  return 0
}

# --- Stage 4: Pre-installed DockTun -----------------------------------------

lxc_yaml_compose_scalar() {
  local val="$1"
  val="${val//\$/\$\$}"
  val="${val//\'/\'\'}"
  printf "'%s'" "$val"
}

lxc_find_existing_compose() {
  local dir="$1"
  local -a found=()
  local f=""
  for f in compose.yml compose.yaml docker-compose.yml docker-compose.yaml; do
    if [[ -f "${dir}/${f}" ]]; then
      found+=("${dir}/${f}")
    fi
  done
  if (( ${#found[@]} > 1 )); then
    lxc_log_warn "Multiple compose files found in ${dir}: ${found[*]}. Keep only one."
    return 2
  fi
  if (( ${#found[@]} == 1 )); then
    printf '%s\n' "${found[0]}"
    return 0
  fi
  return 1
}

lxc_render_docktun_compose() {
  cat <<EOF
name: docktun
services:
  docktun:
    image: ${DOCKTUN_IMAGE}
    container_name: docktun
    restart: unless-stopped
    ports:
      - "${DOCKTUN_PORT}:3001"
    environment:
      PORT: ${DOCKTUN_PORT}
      DOCKER_NETWORK: docktun
      TAILSCALE_STATE_VOLUME: docktun-tailscale-state
      TAILSCALE_NETWORK: docktun
      WIREGUARD_PORT: 51820
      DB_PATH: /app/data/app.db
      CLOUDFLARED_CONFIG_PATH: /etc/cloudflared/config.yml
      CLOUDFLARED_CONTAINER: docktun-cloudflared
      CLOUDFLARED_METRICS: http://docktun-cloudflared:2000/metrics
      SELF_PATH: /opt/projects/docktun
EOF
  if [[ -n "$DOCKTUN_ADMIN_USER" ]]; then
    printf '      ADMIN_USERNAME: %s\n' "$(lxc_yaml_compose_scalar "$DOCKTUN_ADMIN_USER")"
  fi
  if [[ -n "$DOCKTUN_ADMIN_PASSWORD" && "${TEMPLATE_HYGIENE:-0}" != "1" ]]; then
    printf '      ADMIN_PASSWORD: %s\n' "$(lxc_yaml_compose_scalar "$DOCKTUN_ADMIN_PASSWORD")"
  fi
  cat <<EOF
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - docktun-data:/app/data
      - docktun-cloudflared:/etc/cloudflared
      - docktun-wireguard:/app/data/wireguard
      - $(lxc_yaml_compose_scalar "${DOCKTUN_DIR}/projects:/opt/projects")
    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://127.0.0.1:3001/healthz"]
      interval: 30s
      timeout: 5s
      start_period: 30s
      retries: 3
    networks:
      docktun:
        aliases:
          - docktun
          - docktun-backend
          - docktun-frontend
EOF
  if [[ "$WITH_ZEROCONF" == "1" ]]; then
    cat <<EOF

  zeroconf:
    image: ${DOCKTUN_IMAGE}
    container_name: docktun-zeroconf
    restart: unless-stopped
    network_mode: host
    entrypoint: ["/app/zeroconf"]
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
    environment:
      DOMAIN: local
      HTTP_PORT: 80
      DOCKTUN_PORT: ${DOCKTUN_PORT}
EOF
  fi
  cat <<'EOF'

volumes:
  docktun-data:
  docktun-cloudflared:
  docktun-wireguard:

networks:
  docktun:
    name: docktun
    driver: bridge
EOF
}

lxc_docktun_health_probe() {
  docker exec docktun curl -fsS http://127.0.0.1:3001/healthz >/dev/null 2>&1
}

lxc_detect_primary_ip() {
  local ip=""
  if command -v ip >/dev/null 2>&1; then
    ip="$(ip -4 -o addr show dev eth0 scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -n1 || true)"
    if [[ -z "$ip" ]]; then
      ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") {print $(i+1); exit}}' || true)"
    fi
  fi
  if [[ -z "$ip" ]] && command -v hostname >/dev/null 2>&1; then
    ip="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
  fi
  printf '%s' "${ip:-127.0.0.1}"
}

lxc_is_existing_docktun_on_port() {
  local port="$1"
  command -v docker >/dev/null 2>&1 || return 1
  local running=""
  running="$(docker inspect -f '{{.State.Running}}' docktun 2>/dev/null || true)"
  [[ "$running" == "true" ]] || return 1
  local mapped=""
  mapped="$(docker port docktun 3001/tcp 2>/dev/null || true)"
  grep -qE ":${port}([[:space:]]|$)" <<< "$mapped"
}

lxc_is_existing_zeroconf_running() {
  command -v docker >/dev/null 2>&1 || return 1
  local running=""
  running="$(docker inspect -f '{{.State.Running}}' docktun-zeroconf 2>/dev/null || true)"
  [[ "$running" == "true" ]]
}

lxc_install_docktun() {
  local projects_dir="${DOCKTUN_DIR}/projects"
  lxc_run_cmd install -d -m 0755 "$DOCKTUN_DIR" "$projects_dir"
  lxc_run_cmd chmod 0775 "$projects_dir"

  if [[ "${DRY_RUN}" != "1" ]] && id "$ADMIN_USER" >/dev/null 2>&1; then
    local target_group="$ADMIN_USER"
    getent group docker >/dev/null 2>&1 && target_group="docker"
    chown "${ADMIN_USER}:${target_group}" "$projects_dir"
    chmod 2775 "$projects_dir"
  fi

  if [[ "$DOCKTUN_PORT" == "8080" ]]; then
    lxc_log_warn "DockTun is on port 8080, which collides with Wolf Den (defaults to 8080); Docker treats 0.0.0.0:8080 as overlapping, so Wolf Den will fail to start if you run it in this LXC. Keeping INTERNAL_BIND_IP=127.0.0.1 does NOT prevent this - only moving DockTun's port does. Re-run with --docktun-port 8081."
  fi

  if [[ "${DRY_RUN}" != "1" ]] && lxc_port_in_use "$DOCKTUN_PORT"; then
    if lxc_is_existing_docktun_on_port "$DOCKTUN_PORT"; then
      lxc_log_info "Port ${DOCKTUN_PORT} is already held by running 'docktun' container (idempotent update)."
    else
      lxc_die "Port ${DOCKTUN_PORT} is already bound by another service inside the LXC. Re-run with --docktun-port 8081."
    fi
  fi

  local zeroconf_fallback=0
  if [[ "${DRY_RUN}" != "1" && "$WITH_ZEROCONF" == "1" ]] && lxc_port_in_use 80; then
    if lxc_is_existing_zeroconf_running; then
      lxc_log_info "Port 80 is already held by running 'docktun-zeroconf' container (idempotent update)."
    else
      lxc_log_warn "Port 80 is already bound inside the LXC by another non-docktun-zeroconf service; disabling ZeroConf mDNS and falling back to core DockTun only."
      WITH_ZEROCONF=0
      zeroconf_fallback=1
    fi
  fi

  local compose_file="" rc=0 preserved_compose=0
  if compose_file="$(lxc_find_existing_compose "$DOCKTUN_DIR")"; then
    preserved_compose=1
    lxc_log_info "Preserving existing compose file: ${compose_file}"
  else
    rc=$?
    if (( rc == 2 )); then
      lxc_die "Multiple compose files found in ${DOCKTUN_DIR}; keep only one."
    fi
    compose_file="${DOCKTUN_DIR}/compose.yml"
    if [[ "${DRY_RUN}" == "1" ]]; then
      lxc_log_info "[DRY-RUN] Would write ${compose_file} (port=${DOCKTUN_PORT}, zeroconf=${WITH_ZEROCONF}, SELF_PATH=/opt/projects/docktun, TAILSCALE_NETWORK=docktun)"
    else
      local tmp_file=""
      lxc_mktemp tmp_file "${DOCKTUN_DIR}/.compose.yml.XXXXXX"
      lxc_render_docktun_compose > "$tmp_file"
      if [[ -n "$DOCKTUN_ADMIN_PASSWORD" ]]; then
        chmod 0600 "$tmp_file"
      else
        chmod 0644 "$tmp_file"
      fi
      mv -f "$tmp_file" "$compose_file"
      lxc_log_success "Wrote ${compose_file}"
    fi
  fi

  local has_zeroconf_svc="$WITH_ZEROCONF"
  if [[ "${DRY_RUN}" != "1" ]]; then
    docker compose -f "$compose_file" config --quiet
    local services_out=""
    services_out="$(docker compose -f "$compose_file" config --services 2>/dev/null || true)"
    if [[ -n "$services_out" ]]; then
      if (( preserved_compose )) && ! grep -qx 'docktun' <<< "$services_out"; then
        lxc_die "Existing compose file ${compose_file} does not define a 'docktun' service."
      fi
      if grep -qx 'zeroconf' <<< "$services_out"; then
        has_zeroconf_svc=1
      else
        has_zeroconf_svc=0
      fi
    elif (( preserved_compose )); then
      if ! grep -qE '^[[:space:]]*docktun:' "$compose_file"; then
        lxc_die "Existing compose file ${compose_file} does not define a 'docktun' service."
      fi
      if grep -qE '^[[:space:]]*(zeroconf:|container_name:[[:space:]]*docktun-zeroconf)' "$compose_file"; then
        has_zeroconf_svc=1
      else
        has_zeroconf_svc=0
      fi
    fi
  fi

  local zc_active=0
  if [[ "$WITH_ZEROCONF" == "1" && "$has_zeroconf_svc" == "1" ]]; then
    zc_active=1
    lxc_run_cmd docker compose -f "$compose_file" pull
    lxc_run_cmd docker compose -f "$compose_file" up -d
  else
    if [[ "$WITH_ZEROCONF" == "1" && "$has_zeroconf_svc" == "0" && "$preserved_compose" == "1" ]]; then
      lxc_log_info "Preserved compose file ${compose_file} does not include 'zeroconf'; ZeroConf mDNS will remain inactive."
    fi
    if [[ "$WITH_ZEROCONF" == "0" && "${DRY_RUN}" != "1" ]] && lxc_is_existing_zeroconf_running; then
      lxc_log_info "Stopping running 'docktun-zeroconf' container (--no-zeroconf)..."
      docker stop docktun-zeroconf >/dev/null 2>&1 || true
      docker rm -f docktun-zeroconf >/dev/null 2>&1 || true
    fi
    lxc_run_cmd docker compose -f "$compose_file" pull docktun
    lxc_run_cmd docker compose -f "$compose_file" up -d --no-deps docktun
    zc_active=0
  fi

  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_log_info "[DRY-RUN] Would poll DockTun /healthz and display setup.token"
    return 0
  fi

  WITH_ZEROCONF="$zc_active"
  if ! lxc_wait_for "$DOCKTUN_HEALTH_TIMEOUT" "DockTun /healthz" lxc_docktun_health_probe; then
    docker logs --tail 50 docktun >&2 || true
    lxc_die "DockTun healthcheck failed."
  fi

  local host_ip=""
  host_ip="$(lxc_detect_primary_ip)"
  printf '[LXC STATE] DOCKTUN_ZEROCONF_ACTIVE=%s\n' "$zc_active"
  if (( zeroconf_fallback )); then
    printf '[LXC STATE] DOCKTUN_ZEROCONF_FALLBACK=port80\n'
  fi
  if [[ "$zc_active" == "1" ]]; then
    lxc_log_success "DockTun is healthy and reachable at http://${host_ip}:${DOCKTUN_PORT} (or http://docktun.local via mDNS)"
  else
    lxc_log_success "DockTun is healthy and reachable at http://${host_ip}:${DOCKTUN_PORT}"
  fi
  if [[ -z "$DOCKTUN_ADMIN_PASSWORD" ]]; then
    local setup_token=""
    setup_token="$(docker exec docktun sh -c 'if [ -f /app/data/setup.token ]; then cat /app/data/setup.token; fi' 2>/dev/null || true)"
    if [[ -n "$setup_token" ]]; then
      lxc_log_info "DockTun first-run setup token (/app/data/setup.token): ${setup_token}"
    fi
  fi
  return 0
}

# --- Stage 5: AIOStreams Readiness ------------------------------------------

lxc_generate_hex_secret() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 32
    return 0
  fi
  if [[ -r /dev/urandom ]] && command -v od >/dev/null 2>&1; then
    od -An -tx1 -N32 /dev/urandom | tr -d ' \n'
    printf '\n'
    return 0
  fi
  lxc_die "Neither openssl nor od is available to generate SECRET_KEY."
}

lxc_resolve_aio_urls() {
  local _lru_out_base="$1" _lru_out_meta="$2"
  local _lru_meta="" _lru_base=""
  if [[ "$AIO_DOMAIN" == "aio.example.com" ]]; then
    # No real domain given: use the LXC's detected IP so the first-boot URLs
    # actually work instead of pointing at the placeholder domain. Falls back
    # to the placeholder when the IP cannot be detected (or is loopback).
    local _lru_ip=""
    _lru_ip="$(lxc_detect_primary_ip)"
    if [[ -n "$_lru_ip" && "$_lru_ip" != "127.0.0.1" ]]; then
      _lru_base="http://${_lru_ip}:3001"
      _lru_meta="http://${_lru_ip}:4005"
    fi
  fi
  if [[ -z "$_lru_base" ]]; then
    _lru_base="https://${AIO_DOMAIN}"
    if [[ "$AIO_DOMAIN" == *.*.* ]]; then
      _lru_meta="https://aiometa.${AIO_DOMAIN#*.}"
    else
      _lru_meta="https://aiometa.${AIO_DOMAIN}"
    fi
  fi
  printf -v "$_lru_out_base" '%s' "$_lru_base"
  printf -v "$_lru_out_meta" '%s' "$_lru_meta"
}

lxc_render_aio_env() {
  local mode_or_val="$1"
  local addon_pw="" secret_key="" pg_pw="" prowl_key="" pictorium_token="" bttrsubs_secret="" control_token=""
  if [[ "$mode_or_val" == "generate" ]]; then
    addon_pw="$(lxc_generate_hex_secret)"
    secret_key="$(lxc_generate_hex_secret)"
    pg_pw="$(lxc_generate_hex_secret)"
    prowl_key="$(lxc_generate_hex_secret)"
    pictorium_token="$(lxc_generate_hex_secret)"
    bttrsubs_secret="$(lxc_generate_hex_secret)"
    control_token="$(lxc_generate_hex_secret)"
  else
    addon_pw="$mode_or_val"
    secret_key="$mode_or_val"
    pg_pw="$mode_or_val"
    prowl_key="$mode_or_val"
    pictorium_token="$mode_or_val"
    bttrsubs_secret="$mode_or_val"
    control_token="$mode_or_val"
  fi
  local anime_replicas="0" enable_anime="false" tunnel_replicas="0"
  case "${AIO_ANIME,,}" in
    1|yes|true|on) anime_replicas="1"; enable_anime="true" ;;
  esac
  if [[ -n "${AIO_PROFILES:-}" ]]; then
    local _prof="${AIO_PROFILES,,}"
    _prof="${_prof//[[:space:]]/}"
    if [[ "$anime_replicas" == "0" ]]; then
      case ",${_prof}," in
        *,anime,*|*,anime-db,*|*,all,*) anime_replicas="1"; enable_anime="true" ;;
      esac
    fi
    case ",${_prof}," in
      *,tunnel,*) tunnel_replicas="1" ;;
    esac
  fi
  local aiometa_host="" base_url=""
  lxc_resolve_aio_urls base_url aiometa_host
  cat <<EOF
# AIOStreams / AIOStreams-All-Local Environment Template
# For source / docker-compose.aio.yml checkouts with compose.setup.yml:
#   SETUP_UID="\$(id -u)" SETUP_GID="\$(id -g)" docker compose -f compose.setup.yml --profile setup run --rm env-init
# Or for standalone/DockTun stacks: cp -n .env.generated .env && chmod 0600 .env
# Note: Never rotate SECRET_KEY or POSTGRES_PASSWORD after data/ has been initialized.

AIO_ANIME_REPLICAS=${anime_replicas}
ENABLE_ANIME_SOURCES=${enable_anime}
AIO_TUNNEL_REPLICAS=${tunnel_replicas}

# Required Secrets (generated uniquely per key; do NOT use default 'admin')
ADDON_PASSWORD=${addon_pw}
SECRET_KEY=${secret_key}
POSTGRES_PASSWORD=${pg_pw}
PROWLARR_API_KEY=${prowl_key}
PICTORIUM_ADMIN_TOKEN=${pictorium_token}
BTTRSUBS_CONFIG_SECRET=${bttrsubs_secret}
AIO_CONTROL_TOKEN=${control_token}

# Public & Internal Endpoints
BASE_URL=${base_url}
AIOMETADATA_HOST=${aiometa_host}

# Keep internal companion services bound to 127.0.0.1
INTERNAL_BIND_IP=127.0.0.1
# The Setup Portal is the LAN-facing entry point installed alongside
# DockTun (same payload), so it binds all interfaces; UFW restricts
# 8088 to LAN_SUBNETS and portal auth is required. Internal services
# above stay loopback-only.
PORTAL_BIND_IP=0.0.0.0
NODE_OPTIONS=--dns-result-order=ipv4first

# Published ports are fixed in the source docker-compose.yml except
# PORT_AIOSTREAMS; PORT_AIOMETADATA and PORT_PORTAL are read by the manager
# compose / all-in-one image and by the portal itself.
PORT_AIOSTREAMS=3001
PORT_AIOMETADATA=4005
# Portal (8088) is the setup hub: keep it on the trusted LAN/VPN only
# (UFW allows LAN_SUBNETS; portal auth is required by default).
PORT_PORTAL=8088
EOF
}

_lxc_decode_b64_to_temp() {
  local __lxc_dec_out_var="$1" __lxc_dec_b64="$2" __lxc_dec_template="$3"
  [[ "$__lxc_dec_out_var" != __lxc_dec_* ]] || lxc_die "_lxc_decode_b64_to_temp: invalid output variable name '${__lxc_dec_out_var}'"
  local -n __lxc_dec_out="$__lxc_dec_out_var"
  __lxc_dec_out=""
  [[ -n "$__lxc_dec_b64" ]] || return 0
  local __lxc_dec_tmp=""
  lxc_mktemp __lxc_dec_tmp "$__lxc_dec_template" || return 0
  chmod 0600 "$__lxc_dec_tmp"
  if ! base64 -d <<< "$__lxc_dec_b64" > "$__lxc_dec_tmp" 2>/dev/null; then
    base64 --decode <<< "$__lxc_dec_b64" > "$__lxc_dec_tmp" 2>/dev/null || { rm -f "$__lxc_dec_tmp"; return 0; }
  fi
  [[ -s "$__lxc_dec_tmp" ]] || { rm -f "$__lxc_dec_tmp"; return 0; }
  __lxc_dec_out="$__lxc_dec_tmp"
}

# Decode the base64 --aio-env-file payload ($AIO_ENV_FILE_B64) to a 0600
# temp file registered in TMP_LXC_FILES and store its path in <out_var>.
# Clears <out_var> when no file was staged. Values are never logged.
lxc_decode_aio_env_file() {
  local out_var="${1:?lxc_decode_aio_env_file requires output variable}"
  _lxc_decode_b64_to_temp "$out_var" "${AIO_ENV_FILE_B64:-}" "/tmp/aio-env-file.XXXXXX"
}

# Decode the base64 --aio-indexers-file staging blob ($AIO_INDEXERS_B64)
# to a 0600 temp file registered in TMP_LXC_FILES holding
# USENET_EXTRA_SERVERS_B64 / USENET_EXTRA_INDEXERS_B64 lines. Stores the
# temp path in <out_var>, or clears <out_var> when there is nothing to
# decode. The file doubles as the --env-from-file for the post-start
# stack-setup run and as the merge source for .env.
lxc_decode_aio_indexers_file() {
  local out_var="${1:?lxc_decode_aio_indexers_file requires output variable}"
  _lxc_decode_b64_to_temp "$out_var" "${AIO_INDEXERS_B64:-}" "/tmp/aio-indexers.XXXXXX"
}

# Merge a KEY=value file ($2) into an .env-format file ($1). The file wins
# over existing values EXCEPT the 6 generated secret keys, which are never
# overwritten (they are the stack's saved secrets). Keys absent from the
# target are appended. Values are written verbatim and never logged — only
# key names are. The target keeps its owner and permissions: the merged
# content is copied over the existing file instead of replacing it.
lxc_merge_aio_env_file() {
  local target="$1" src="$2" source_label="${3:---aio-env-file}"
  [[ -f "$target" && -f "$src" ]] || return 0
  local -a merged_keys=()
  local line="" key="" val="" lineno=0
  while IFS= read -r line || [[ -n "$line" ]]; do
    lineno=$((lineno + 1))
    line="${line%$'\r'}"
    [[ -z "${line//[[:space:]]/}" ]] && continue
    [[ "$line" =~ ^[[:space:]]*# ]] && continue
    if [[ "$line" =~ ^[[:space:]]*export[[:space:]]+(.*)$ ]]; then
      line="${BASH_REMATCH[1]}"
    fi
    if [[ "$line" != *=* ]]; then
      lxc_log_warn "Skipping malformed line ${lineno} in ${source_label} (no '='); only the line number is shown, never its content."
      continue
    fi
    key="${line%%=*}"
    val="${line#*=}"
    key="${key#"${key%%[![:space:]]*}"}"
    key="${key%"${key##*[![:space:]]}"}"
    if [[ ! "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
      lxc_log_warn "Skipping malformed key on line ${lineno} in ${source_label}."
      continue
    fi
    case "$key" in
      ADDON_PASSWORD|SECRET_KEY|POSTGRES_PASSWORD|PROWLARR_API_KEY|PICTORIUM_ADMIN_TOKEN|BTTRSUBS_CONFIG_SECRET)
        lxc_log_info "Keeping generated secret '${key}' (the ${source_label} value for a generated secret is ignored)."
        continue
        ;;
    esac
    local tmp_merged=""
    lxc_mktemp tmp_merged "${target}.merge.XXXXXX" || lxc_die "Cannot create temp file for ${source_label} merge."
    # Replace every active (non-comment) line for the key, or append it.
    # Values pass via the environment so awk never re-interprets backslash
    # escapes in them (awk -v would).
    KEY_NAME="$key" KEY_VALUE="$val" awk '
      BEGIN { k = ENVIRON["KEY_NAME"]; v = ENVIRON["KEY_VALUE"]; replaced = 0 }
      {
        if ($0 ~ ("^[[:space:]]*" k "[[:space:]]*=") && $0 !~ /^[[:space:]]*#/) {
          print k "=" v
          replaced = 1
        } else {
          print $0
        }
      }
      END { if (!replaced) print k "=" v }
    ' "$target" > "$tmp_merged"
    cp "$tmp_merged" "$target"
    rm -f "$tmp_merged"
    [[ " ${merged_keys[*]} " == *" ${key} "* ]] || merged_keys+=("$key")
  done < "$src"
  if (( ${#merged_keys[@]} > 0 )); then
    lxc_log_info "Merged ${#merged_keys[@]} key(s) from ${source_label} into ${target}: ${merged_keys[*]}"
  fi
}

# Migrate any legacy COMPOSE_PROFILES= line inside an existing .env / .env.generated
# into AIO_ANIME_REPLICAS, AIO_TUNNEL_REPLICAS, and ENABLE_ANIME_SOURCES, and remove COMPOSE_PROFILES.
# Also backfill AIO_TUNNEL_REPLICAS=1 when CLOUDFLARE_TUNNEL_TOKEN is non-empty and AIO_TUNNEL_REPLICAS is unset/empty.
lxc_migrate_legacy_aio_env() {
  local target="$1"
  [[ -f "$target" ]] || return 0
  local has_compose_profiles=0
  grep -qE '^[[:space:]]*(export[[:space:]]+)?COMPOSE_PROFILES=' "$target" 2>/dev/null && has_compose_profiles=1
  local cur_anime="" cur_tunnel="" cf_val=""
  cur_anime="$(lxc_read_env_value "$target" "AIO_ANIME_REPLICAS" 2>/dev/null || true)"
  cur_tunnel="$(lxc_read_env_value "$target" "AIO_TUNNEL_REPLICAS" 2>/dev/null || true)"
  cf_val="$(lxc_read_env_value "$target" "CLOUDFLARE_TUNNEL_TOKEN" 2>/dev/null || true)"
  local has_anime=0 has_tunnel=0 has_sources=0 has_cf_token=0
  [[ -n "${cur_anime//[[:space:]]/}" ]] && has_anime=1
  [[ -n "${cur_tunnel//[[:space:]]/}" ]] && has_tunnel=1
  [[ -n "${cf_val//[[:space:]]/}" ]] && has_cf_token=1
  if (( ! has_compose_profiles )) && (( ! has_cf_token || has_tunnel )); then
    return 0
  fi
  local raw_prof="" legacy_anime="0" legacy_tunnel="0"
  if (( has_compose_profiles )); then
    raw_prof="$(grep -E '^[[:space:]]*(export[[:space:]]+)?COMPOSE_PROFILES=' "$target" 2>/dev/null | tail -n1 || true)"
    raw_prof="${raw_prof#*=}"
    raw_prof="${raw_prof%%#*}"
    raw_prof="${raw_prof//\"/}" ; raw_prof="${raw_prof//\'/}" ; raw_prof="${raw_prof//[[:space:]]/}"
    raw_prof="${raw_prof,,}"
    case ",${raw_prof}," in
      *,anime,*|*,anime-db,*|*,all,*) legacy_anime="1" ;;
    esac
    case ",${raw_prof}," in
      *,tunnel,*) legacy_tunnel="1" ;;
    esac
  fi
  grep -qE '^[[:space:]]*(export[[:space:]]+)?ENABLE_ANIME_SOURCES=(true|false)[[:space:]]*($|#)' "$target" 2>/dev/null && has_sources=1
  local tmp_mig=""
  lxc_mktemp tmp_mig "${target}.migrate.XXXXXX" || lxc_die "Cannot create temp file for legacy env migration."
  cp "$target" "$tmp_mig"
  if (( has_compose_profiles )); then
    grep -vE '^[[:space:]]*(export[[:space:]]+)?COMPOSE_PROFILES=' "$tmp_mig" > "${tmp_mig}.step" || true
    mv -f "${tmp_mig}.step" "$tmp_mig"
    if (( ! has_anime )); then
      grep -vE '^[[:space:]]*(export[[:space:]]+)?AIO_ANIME_REPLICAS=[[:space:]]*(#.*)?$' "$tmp_mig" > "${tmp_mig}.step" || true
      mv -f "${tmp_mig}.step" "$tmp_mig"
      printf 'AIO_ANIME_REPLICAS=%s\n' "$legacy_anime" >> "$tmp_mig"
    fi
    if (( legacy_anime && ! has_sources )); then
      printf 'ENABLE_ANIME_SOURCES=true\n' >> "$tmp_mig"
    fi
  fi
  if (( ! has_tunnel )) && (( has_compose_profiles || has_cf_token )); then
    grep -vE '^[[:space:]]*(export[[:space:]]+)?AIO_TUNNEL_REPLICAS=[[:space:]]*(#.*)?$' "$tmp_mig" > "${tmp_mig}.step" || true
    mv -f "${tmp_mig}.step" "$tmp_mig"
    printf 'AIO_TUNNEL_REPLICAS=%s\n' "$(( (legacy_tunnel || has_cf_token) ? 1 : 0 ))" >> "$tmp_mig"
  fi
  cp "$tmp_mig" "$target"
  rm -f "$tmp_mig" "${tmp_mig}.step"
  if (( has_compose_profiles )); then
    lxc_log_info "Migrated legacy COMPOSE_PROFILES to replica flags in ${target}."
  else
    lxc_log_info "Backfilled AIO_TUNNEL_REPLICAS=1 for CLOUDFLARE_TUNNEL_TOKEN in ${target}."
  fi
}

lxc_prepare_aiostreams() {
  lxc_run_cmd install -d -m 0755 "$AIO_DIR"
  lxc_run_cmd chmod 0775 "$AIO_DIR"

  local env_template="${AIO_DIR}/.env.template"
  local env_generated="${AIO_DIR}/.env.generated"
  local aio_readme="${AIO_DIR}/README.md"
  local staged_aio_compose=""

  if [[ "${DRY_RUN}" == "1" ]]; then
    if [[ -n "$AIO_COMPOSE_B64" ]]; then
      lxc_log_info "[DRY-RUN] Would stage ${AIO_DIR}/compose.yml from --aio-compose if absent"
    elif [[ -n "$AIO_REPO_URL" ]]; then
      lxc_log_info "[DRY-RUN] Would install git (if needed) and clone ${AIO_REPO_URL}${AIO_REPO_BRANCH:+ (${AIO_REPO_BRANCH})} into ${AIO_DIR} if absent"
    fi
    lxc_log_info "[DRY-RUN] Would ensure ${AIO_DIR}/data, ${env_template}, ${env_generated} (non-clobbering), nginx-proxy-streaming.conf.example, check-readiness.sh, and README.md (non-clobbering)"
    if [[ -n "${AIO_ENV_FILE_B64:-}" ]]; then
      lxc_log_info "[DRY-RUN] Would merge --aio-env-file keys into ${env_generated} (values never printed; generated secrets kept)"
    fi
    if [[ -n "${AIO_INDEXERS_B64:-}" ]]; then
      lxc_log_info "[DRY-RUN] Would merge --aio-indexers-file vars into ${env_generated} (URLs/hostnames only, never secrets)"
    fi
    return 0
  fi

  local existing_aio_compose="" aio_compose_rc=0
  if existing_aio_compose="$(lxc_find_existing_compose "$AIO_DIR")"; then
    aio_compose_rc=0
  else
    aio_compose_rc=$?
  fi
  if (( aio_compose_rc == 2 )); then
    lxc_die "Multiple compose files found in ${AIO_DIR}; keep only one."
  fi

  if [[ -n "$AIO_COMPOSE_B64" ]]; then
    if (( aio_compose_rc == 0 )); then
      lxc_log_info "Preserving existing AIOStreams compose file: ${existing_aio_compose}"
    else
      local tmp_aio_compose=""
      lxc_mktemp tmp_aio_compose "${AIO_DIR}/.compose.yml.XXXXXX"
      if ! base64 -d <<< "$AIO_COMPOSE_B64" > "$tmp_aio_compose" 2>/dev/null; then
        base64 --decode <<< "$AIO_COMPOSE_B64" > "$tmp_aio_compose"
      fi
      [[ -s "$tmp_aio_compose" ]] || lxc_die "Decoded --aio-compose file is empty."
      local raw_bytes="" clean_bytes=""
      raw_bytes="$(LC_ALL=C wc -c < "$tmp_aio_compose" | tr -d '[:space:]')"
      clean_bytes="$(LC_ALL=C tr -d '\0' < "$tmp_aio_compose" | wc -c | tr -d '[:space:]')"
      [[ "$raw_bytes" == "$clean_bytes" ]] || lxc_die "Decoded --aio-compose file contains NUL bytes."
      if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
        local tmp_val_dir="" val_compose=""
        lxc_mktemp tmp_val_dir -d
        val_compose="${tmp_val_dir}/compose.yml"
        cp "$tmp_aio_compose" "$val_compose"
        if [[ -f "${AIO_DIR}/.env" ]]; then
          cp "${AIO_DIR}/.env" "${tmp_val_dir}/.env"
        else
          : > "${tmp_val_dir}/.env"
        fi
        docker compose -f "$val_compose" --no-interpolate config --quiet || \
          lxc_die "Invalid Compose YAML in --aio-compose (failed 'docker compose config --quiet')."
      fi
      chmod 0644 "$tmp_aio_compose"
      mv -f "$tmp_aio_compose" "${AIO_DIR}/compose.yml"
      staged_aio_compose="${AIO_DIR}/compose.yml"
      lxc_log_success "Staged ${staged_aio_compose} from --aio-compose."
    fi
  elif [[ -n "$AIO_REPO_URL" ]]; then
    if [[ -d "${AIO_DIR}/.git" ]] || (( aio_compose_rc == 0 )); then
      lxc_log_info "Preserving existing AIOStreams project in ${AIO_DIR}; skipping --aio-repo clone."
    else
      if ! command -v git >/dev/null 2>&1; then
        export DEBIAN_FRONTEND=noninteractive
        lxc_run_cmd apt-get update
        lxc_apt_install --no-install-recommends git
      fi
      local tmp_clone=""
      lxc_mktemp tmp_clone -d "$(dirname "$AIO_DIR")/.aio-clone.XXXXXX"
      local -a clone_cmd=(git clone --depth 1)
      [[ -n "$AIO_REPO_BRANCH" ]] && clone_cmd+=(--branch "$AIO_REPO_BRANCH")
      clone_cmd+=(-- "$AIO_REPO_URL" "$tmp_clone")
      GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND="ssh -o BatchMode=yes" "${clone_cmd[@]}" </dev/null || \
        lxc_die "Failed to clone --aio-repo '${AIO_REPO_URL}'."
      local clone_rc=0
      lxc_find_existing_compose "$tmp_clone" >/dev/null || clone_rc=$?
      if (( clone_rc == 2 )); then
        lxc_die "Multiple compose files found in --aio-repo '${AIO_REPO_URL}'; keep only one."
      fi
      if id "$ADMIN_USER" >/dev/null 2>&1; then
        local clone_grp="$ADMIN_USER"
        getent group docker >/dev/null 2>&1 && clone_grp="docker"
        find "$tmp_clone" -exec chown -h "${ADMIN_USER}:${clone_grp}" {} + 2>/dev/null || true
      fi
      shopt -s dotglob nullglob
      local item="" base=""
      for item in "${tmp_clone}"/*; do
        base="${item##*/}"
        if [[ "$base" == "data" && -d "${AIO_DIR}/data" && -z "$(ls -A "${AIO_DIR}/data" 2>/dev/null)" ]]; then
          rmdir "${AIO_DIR}/data" 2>/dev/null || true
        fi
        if [[ -e "${AIO_DIR}/${base}" ]]; then
          lxc_log_info "Preserving existing ${AIO_DIR}/${base} during --aio-repo clone."
          continue
        fi
        mv "$item" "${AIO_DIR}/${base}"
      done
      shopt -u dotglob nullglob
      rm -rf "$tmp_clone"
      if ! git config --system --get-all safe.directory 2>/dev/null | grep -qxF "$AIO_DIR"; then
        git config --system --add safe.directory "$AIO_DIR" || true
      fi
      if staged_aio_compose="$(lxc_find_existing_compose "$AIO_DIR")"; then
        lxc_log_success "Cloned --aio-repo into ${AIO_DIR} (compose: ${staged_aio_compose})."
      else
        lxc_log_success "Cloned --aio-repo into ${AIO_DIR}."
      fi
    fi
  fi

  install -d -m 0755 "${AIO_DIR}/data"
  chmod 0775 "${AIO_DIR}/data"

  if [[ -f "$env_generated" ]]; then
    lxc_log_info "Preserving existing ${env_generated} (will not overwrite saved secrets)."
  else
    if find "${AIO_DIR}/data" -maxdepth 2 -type f ! -name '.env*' -print -quit 2>/dev/null | grep -q .; then
      lxc_log_warn "Saved stack data exists in ${AIO_DIR}/data without ${env_generated}; restore matching .env secrets from backup if re-using existing DBs."
    fi
    local tmp_gen=""
    lxc_mktemp tmp_gen "${AIO_DIR}/.env.generated.XXXXXX"
    lxc_render_aio_env "generate" > "$tmp_gen"
    chmod 0600 "$tmp_gen"
    mv -f "$tmp_gen" "$env_generated"
  fi
  # --aio-env-file: merge the user's keys into .env.generated (and into an
  # existing .env) so a later `cp -n .env.generated .env` carries them.
  # The same merge runs in lxc_aio_up after .env is created (env-init does
  # not read .env.generated), so the keys are there whichever path creates
  # .env. The file wins over generated defaults, never over the 6 secrets.
  if [[ -n "${AIO_ENV_FILE_B64:-}" ]]; then
    local env_file=""
    lxc_decode_aio_env_file env_file
    if [[ -n "$env_file" ]]; then
      lxc_merge_aio_env_file "$env_generated" "$env_file"
      [[ -f "${AIO_DIR}/.env" ]] && lxc_merge_aio_env_file "${AIO_DIR}/.env" "$env_file"
      rm -f "$env_file"
    fi
  fi
  # --aio-indexers-file: merge the converted USENET_EXTRA_*_B64 vars the
  # same way, so a later `cp -n .env.generated .env` carries them and the
  # portal (and later re-pushes) sees the extras.
  if [[ -n "${AIO_INDEXERS_B64:-}" ]]; then
    local idx_file=""
    lxc_decode_aio_indexers_file idx_file
    if [[ -n "$idx_file" ]]; then
      lxc_merge_aio_env_file "$env_generated" "$idx_file"
      [[ -f "${AIO_DIR}/.env" ]] && lxc_merge_aio_env_file "${AIO_DIR}/.env" "$idx_file"
      rm -f "$idx_file"
    fi
  fi
  if [[ -f "${AIO_DIR}/.env" ]]; then
    lxc_migrate_legacy_aio_env "${AIO_DIR}/.env"
  fi
  if [[ -f "${AIO_DIR}/compose.setup.yml" ]]; then
    lxc_log_info "Detected compose.setup.yml in ${AIO_DIR}: run 'SETUP_UID=\"\$(id -u)\" SETUP_GID=\"\$(id -g)\" docker compose -f compose.setup.yml --profile setup run --rm env-init' to create/complete .env from .env.example."
  fi
  local tmp_tpl=""
  lxc_mktemp tmp_tpl "${AIO_DIR}/.env.template.XXXXXX"
  lxc_render_aio_env "REPLACE_WITH_64_HEX_CHARS" > "$tmp_tpl"
  chmod 0644 "$tmp_tpl"
  mv -f "$tmp_tpl" "$env_template"

  lxc_write_file "${AIO_DIR}/nginx-proxy-streaming.conf.example" 0644 <<EOF
# Reverse Proxy Example for AIOStreams BuiltinProxy, Web Player & WebSockets
map \$http_upgrade \$connection_upgrade {
    default upgrade;
    ''      close;
}

server {
    # Note: 'http2 on;' requires Nginx >= 1.25.1 (Debian 13 / Ubuntu 24.04).
    # On Debian 12 (Nginx 1.22), replace these two lines with: listen 443 ssl http2;
    listen 443 ssl;
    http2 on;
    server_name ${AIO_DOMAIN};

    # ssl_certificate     /etc/letsencrypt/live/${AIO_DOMAIN}/fullchain.pem;
    # ssl_certificate_key /etc/letsencrypt/live/${AIO_DOMAIN}/privkey.pem;

    client_max_body_size 64m;

    location / {
        # Use http://127.0.0.1:3001 (never 'localhost', which can resolve to ::1 and fail
        # under Docker userland-proxy: false) when Nginx runs on the LXC host, or
        # http://aiostreams:3001 when Nginx runs inside Docker on the 'docktun' network.
        proxy_pass http://127.0.0.1:3001;
        proxy_http_version 1.1;

        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;

        # Preserve HTTP 206 Partial Content byte-range seeking/scrubbing
        proxy_set_header Range \$http_range;
        proxy_set_header If-Range \$http_if_range;
        proxy_force_ranges on;
        proxy_pass_header Accept-Ranges;
        proxy_pass_header Content-Range;

        proxy_buffering off;
        proxy_request_buffering off;

        proxy_connect_timeout 60s;
        proxy_send_timeout 3600s;
        proxy_read_timeout 3600s;

        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$connection_upgrade;
    }
}
EOF

  lxc_write_file "${AIO_DIR}/check-readiness.sh" 0755 <<EOF
#!/usr/bin/env bash
set -euo pipefail

DOCKTUN_PORT="\${DOCKTUN_PORT:-${DOCKTUN_PORT}}"
WITH_ZEROCONF="\${WITH_ZEROCONF:-${WITH_ZEROCONF}}"
ADMIN_USER="\${ADMIN_USER:-${ADMIN_USER}}"
SYS_CLASS_DRM="\${SYS_CLASS_DRM:-${SYS_CLASS_DRM}}"
STRICT="\${STRICT:-0}"
[[ "\${1:-}" == "--strict" ]] && STRICT=1

PASS_COUNT=0
WARN_COUNT=0
FAIL_COUNT=0

ok()   { PASS_COUNT=\$((PASS_COUNT + 1)); printf '[PASS] %s\n' "\$*"; }
warn() { WARN_COUNT=\$((WARN_COUNT + 1)); printf '[WARN] %s\n' "\$*"; }
fail() { FAIL_COUNT=\$((FAIL_COUNT + 1)); printf '[FAIL] %s\n' "\$*"; }

port_in_use() {
  local p="\$1"
  local ss_out="" ns_out="" dk_ports="" nat_out=""
  if command -v ss >/dev/null 2>&1; then
    ss_out="\$(ss -H -tuln 2>/dev/null || true)"
    if grep -E ":\${p}([[:space:]]|\$)" >/dev/null <<< "\$ss_out"; then
      return 0
    fi
  elif command -v netstat >/dev/null 2>&1; then
    ns_out="\$(netstat -tuln 2>/dev/null || true)"
    if grep -E ":\${p}([[:space:]]|\$)" >/dev/null <<< "\$ns_out"; then
      return 0
    fi
  fi
  if command -v docker >/dev/null 2>&1; then
    dk_ports="\$(docker ps --format '{{.Ports}}' 2>/dev/null || true)"
    if grep -E "(^|[,[:space:]])([^[:space:],]+:)?\${p}->" >/dev/null <<< "\$dk_ports"; then
      return 0
    fi
  fi
  if [[ "\${EUID:-\$(id -u)}" -eq 0 ]] && command -v iptables >/dev/null 2>&1; then
    nat_out="\$(iptables -t nat -S DOCKER 2>/dev/null || true)"
    if grep -E -- "--dport \${p}([[:space:]]|\$)" >/dev/null <<< "\$nat_out"; then
      return 0
    fi
  fi
  return 1
}

echo "=== AIOStreams & Media LXC Readiness Check ==="
[[ -c /dev/net/tun ]] && ok "/dev/net/tun present" || warn "/dev/net/tun missing (required for WireGuard/WARP)"
command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1 && ok "Docker daemon reachable" || fail "Docker daemon unavailable"
command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1 && ok "Docker Compose v2 available" || fail "Docker Compose v2 unavailable"

if [[ -d /dev/shm ]]; then
  shm_mb="\$(df -Pm /dev/shm 2>/dev/null | awk 'NR==2 {for (i=2; i<=NF; i++) if (\$i ~ /^[0-9]+\$/) {print \$i; exit}}' || echo 0)"
  (( \${shm_mb:-0} >= 512 )) && ok "/dev/shm size is \${shm_mb} MiB" || warn "/dev/shm size is \${shm_mb:-0} MiB (< 512 MiB)"
fi

# Root-disk free space: Docker images + volumes grow over time, and a full
# rootfs breaks pulls, DB writes and the stack itself. Warn below 10 GiB
# free so there is time to prune or expand the disk. (The host-side check
# in check_host_storage_and_bridge already warns before creation when the
# target storage cannot fit the requested --disk size; this one watches
# the live LXC afterwards.)
if command -v df >/dev/null 2>&1; then
  root_free_mb="\$(df -Pm / 2>/dev/null | awk 'NR==2 {print \$4}' || echo 0)"
  if [[ "\$root_free_mb" =~ ^[0-9]+\$ ]] && (( root_free_mb >= 10240 )); then
    ok "Root disk has \${root_free_mb} MiB free"
  else
    warn "Root disk has \${root_free_mb:-0} MiB free (< 10 GiB); Docker images + volumes grow over time, free space or expand the disk"
  fi
fi

if [[ -r /etc/docker/daemon.json ]]; then
  if command -v jq >/dev/null 2>&1; then
    if jq -e '.["default-ulimits"].nofile.Soft == 65536 and .["default-ulimits"].nofile.Hard == 65536' /etc/docker/daemon.json >/dev/null 2>&1; then
      ok "Docker daemon.json configures nofile=65536"
    else
      warn "Docker daemon.json missing nofile=65536"
    fi
  elif grep -q '65536' /etc/docker/daemon.json 2>/dev/null; then
    ok "Docker daemon.json configures nofile=65536"
  else
    warn "Docker daemon.json missing nofile=65536"
  fi
else
  warn "Docker daemon.json missing nofile=65536"
fi

if command -v getent >/dev/null 2>&1 && getent ahosts github.com >/dev/null 2>&1; then
  ok "Outbound DNS resolution succeeded"
else
  warn "Outbound DNS resolution failed"
fi

if [[ -e /dev/nvidiactl ]] || compgen -G "/dev/nvidia[0-9]*" >/dev/null 2>&1; then
  if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then
    ok "NVIDIA GPU accessible via nvidia-smi"
  else
    fail "NVIDIA device node(s) present but nvidia-smi failed"
  fi
elif command -v nvidia-smi >/dev/null 2>&1; then
  if nvidia-smi >/dev/null 2>&1; then
    ok "NVIDIA GPU accessible via nvidia-smi"
  else
    warn "nvidia-smi installed but no NVIDIA device accessible"
  fi
fi

if compgen -G "/dev/dri/renderD*" >/dev/null 2>&1; then
  vaapi_ok=0
  non_nv_drm=0
  for node in /dev/dri/renderD*; do
    [[ -c "\$node" ]] || continue
    node_name="\${node##*/}"
    vendor="\$(tr -d '[:space:]' < "\${SYS_CLASS_DRM}/\${node_name}/device/vendor" 2>/dev/null || true)"
    [[ "\${vendor,,}" == "0x10de" ]] && continue
    non_nv_drm=1
    if command -v vainfo >/dev/null 2>&1; then
      if [[ "\${EUID:-\$(id -u)}" -eq 0 ]] && id "\$ADMIN_USER" >/dev/null 2>&1 && command -v runuser >/dev/null 2>&1; then
        if runuser -u "\$ADMIN_USER" -- vainfo --display drm --device "\$node" </dev/null >/dev/null 2>&1; then
          vaapi_ok=1
          break
        fi
      elif vainfo --display drm --device "\$node" >/dev/null 2>&1; then
        vaapi_ok=1
        break
      fi
    fi
  done
  if (( non_nv_drm == 0 )); then
    ok "DRM render node(s) belong to NVIDIA (VA-API check skipped)"
  elif (( vaapi_ok == 1 )); then
    ok "DRM/VAAPI vainfo --display drm succeeded"
  else
    warn "DRM render node(s) present, but vainfo --display drm failed (check video/render GIDs)"
  fi
fi

if [[ "\${EUID:-\$(id -u)}" -eq 0 ]]; then
  if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -qi 'Status: active'; then
    ok "UFW firewall active"
  else
    warn "UFW firewall is not active"
  fi
  if command -v iptables >/dev/null 2>&1 && iptables -S DOCKER-USER 2>/dev/null | grep -q -- "-j DROP"; then
    ok "DOCKER-USER ingress restriction active"
  else
    warn "DOCKER-USER ingress restriction missing or inactive"
  fi
  if [[ -f /etc/ufw/after6.rules ]] && grep -q '^# BEGIN DOCKTUN DOCKER-USER$' /etc/ufw/after6.rules 2>/dev/null \
     && ! grep -qE '^[[:space:]]*IPV6[[:space:]]*=[[:space:]]*["'\'']?[Nn][Oo]["'\'']?' /etc/default/ufw 2>/dev/null \
     && command -v ip6tables >/dev/null 2>&1 && ip6tables -L -n >/dev/null 2>&1; then
    if ip6tables -S DOCKER-USER 2>/dev/null | grep -q -- "-j DROP"; then
      ok "IPv6 DOCKER-USER ingress restriction active"
    else
      warn "IPv6 DOCKER-USER ingress restriction missing or inactive"
    fi
  fi
else
  printf '[SKIP] UFW / DOCKER-USER check requires root\n'
fi

if command -v docker >/dev/null 2>&1 && docker exec docktun curl -fsS http://127.0.0.1:3001/healthz >/dev/null 2>&1; then
  ok "DockTun container /healthz passing"
else
  warn "DockTun /healthz did not respond"
fi

# Stack HTTP endpoints: the services, not just the host. These WARN (never
# FAIL) — on a fresh LXC the stack may not be deployed yet, and readiness
# must not block provisioning on a stack that was never started.
if command -v curl >/dev/null 2>&1; then
  http_status() { curl -s -o /dev/null -w '%{http_code}' --max-time 2 "\$1" 2>/dev/null || true; }
  aio_code="\$(http_status http://127.0.0.1:3001/api/v1/status)"
  if [[ "\$aio_code" == "200" || "\$aio_code" == "401" ]]; then ok "AIOStreams :3001 /api/v1/status responded HTTP \$aio_code"; else warn "AIOStreams :3001 /api/v1/status did not respond (HTTP \$aio_code)"; fi
  meta_code="\$(http_status http://127.0.0.1:4005/health/live)"
  if [[ "\$meta_code" == "200" ]]; then ok "AIOMetadata :4005 /health/live responded HTTP 200"; else warn "AIOMetadata :4005 /health/live did not respond (HTTP \$meta_code)"; fi
  portal_code="\$(http_status http://127.0.0.1:8088/)"
  if [[ "\$portal_code" == "200" ]]; then ok "Setup Portal :8088 / responded HTTP 200"; else warn "Setup Portal :8088 / did not respond (HTTP \$portal_code)"; fi
else
  warn "curl not installed; skipping stack HTTP endpoint checks"
fi

check_ports=(3001 4005 8088 51820 "\${DOCKTUN_PORT}")
if [[ "\${DOCKTUN_PORT}" != "8080" ]]; then
  check_ports=(8080 "\${check_ports[@]}")
fi
if [[ "\${WITH_ZEROCONF}" == "1" ]]; then
  check_ports+=(80 5353)
fi

for check_port in "\${check_ports[@]}"; do
  if port_in_use "\$check_port"; then
    if [[ "\$check_port" == "\$DOCKTUN_PORT" ]]; then
      ok "Port \${check_port} bound (DockTun)"
    elif [[ "\$WITH_ZEROCONF" == "1" && ( "\$check_port" == "80" || "\$check_port" == "5353" ) ]]; then
      ok "Port \${check_port} bound (DockTun ZeroConf)"
    else
      warn "Port \${check_port} is already bound"
    fi
  else
    if [[ "\${WITH_ZEROCONF}" == "1" && "\$check_port" == "80" ]]; then
      warn "Port 80 is free (WITH_ZEROCONF=1 expects docktun-zeroconf on :80)"
    else
      ok "Port \${check_port} is free"
    fi
  fi
done

echo "=== Summary: \${PASS_COUNT} passed, \${WARN_COUNT} warnings, \${FAIL_COUNT} failed ==="
(( FAIL_COUNT > 0 )) && exit 1
(( STRICT == 1 && WARN_COUNT > 0 )) && exit 1
exit 0
EOF

  local backup_state="not enabled for this LXC (re-run with --aio-backup to install a daily backup timer)"
  (( AIO_BACKUP )) && backup_state="enabled for this LXC — daily aio-backup.timer, keeps 7 days of archives in ./backups"
  local autostart_state="off (--no-aio-up; start the stack with 'docker compose up -d' inside the project directory)"
  (( AIO_UP )) && autostart_state="on — 'docker compose up -d' runs after provisioning"

  if [[ -f "$aio_readme" ]]; then
    lxc_log_info "Preserving existing ${aio_readme}."
  else
    lxc_write_file "$aio_readme" 0644 <<EOF
# AIOStreams & Media Stack Directory (${AIO_DIR})

This directory is mounted inside the DockTun container as \`/opt/projects/aiostreams\`.

## What You Need to Place in This Directory

| File / Folder | Required? | Purpose |
|---|---|---|
| \`compose.yml\` *(or \`compose.yaml\`)* | **Yes** | Your AIOStreams / media Docker Compose stack (keep **only one** compose file here; pre-staged automatically if you passed \`--aio-compose\` or \`--aio-repo\`). |
| \`.env\` | **Yes** | Runtime environment secrets. Copy from \`.env.generated\` (\`cp -n .env.generated .env && chmod 0600 .env\`), then add any upstream/provider tokens. **Never commit \`.env\` or \`.env.generated\`.** |
| Extra app config files *(optional)* | Optional | Place stack config files under \`./\` or \`./data/\`. Host-mapped media from Proxmox is mounted at \`/mnt/media\` (and any custom \`--mount\` targets). **Note:** \`--media-dir\` is mounted at \`/mnt/media\` but is NOT consumed by the compose by default (the compose uses Docker volumes / its own paths) — map it explicitly in your compose file if a service should read it. |

## Files Already Created Here by \`proxmox-lxc.sh\`

| File / Folder | Purpose |
|---|---|
| \`data/\` | Persistent application data directory (\`chmod 2775\`, owned by \`${ADMIN_USER}:docker\` when initially empty). |
| \`.env.generated\` | Pre-generated \`0600\` env starter containing unique 64-char hex values for \`ADDON_PASSWORD\`, \`SECRET_KEY\`, \`POSTGRES_PASSWORD\`, \`PROWLARR_API_KEY\`, \`PICTORIUM_ADMIN_TOKEN\`, \`BTTRSUBS_CONFIG_SECRET\`, \`AIO_ANIME_REPLICAS=0|1\`, \`AIO_TUNNEL_REPLICAS=0\`, \`INTERNAL_BIND_IP=127.0.0.1\`, \`BASE_URL=https://${AIO_DOMAIN}\`, \`AIOMETADATA_HOST\`, and \`NODE_OPTIONS=--dns-result-order=ipv4first\`. *(Under \`--template-hygiene\`, regenerated cleanly per key on clone first boot.)* |
| \`.env.template\` | Non-secret reference template (\`REPLACE_WITH_64_HEX_CHARS\` for all 6 secret keys). Safe to keep in Git. |
| \`nginx-proxy-streaming.conf.example\` | TLS reverse proxy config with \`proxy_buffering off\`, HTTP \`206\` byte-range headers, and WebSocket upgrades (includes Debian 12 Nginx 1.22 \`http2\` note). |
| \`check-readiness.sh\` | Diagnostic check for \`/dev/net/tun\`, Docker, \`/dev/shm\`, root-disk free space, \`nofile=65536\`, DNS, GPU (\`nvidia-smi\`/\`vainfo\`), UFW + \`DOCKER-USER\`, DockTun \`/healthz\`, stack HTTP endpoints (AIOStreams \`:3001\`, AIOMetadata \`:4005\`, portal \`:8088\` — warn only, the stack may not be deployed yet), and port conflicts. |
| \`README.md\` | This directory guide (preserved on re-runs or \`--aio-repo\` clones). |

## How \`.env\` & Secrets Work (Docker Compose vs. DockTun vs. Docker Run)

- **Source / AIO Compose with \`compose.setup.yml\` (\`AIOStreams-All-Local\`)**: If your checkout includes \`compose.setup.yml\`, generate/complete \`.env\` (\`0600\`) from \`.env.example\` **before** starting Compose so all 6 secrets are created safely (and never rotated once \`data/\` contains saved files):
  \`\`\`bash
  SETUP_UID="\$(id -u)" SETUP_GID="\$(id -g)" docker compose -f compose.setup.yml --profile setup run --rm env-init
  docker compose up -d --build
  \`\`\`
- **Management-App / DockTun Stack (\`compose.manager.yml\` or DockTun UI)**: DockTun UI deploys Compose stacks without running \`compose.setup.yml\`'s \`env-init\` container. Run \`cp -n .env.generated .env && chmod 0600 .env\` (or run \`env-init\` first), verify \`ADDON_PASSWORD\`, \`SECRET_KEY\`, \`POSTGRES_PASSWORD\`, \`BASE_URL\`, and \`AIOMETADATA_HOST\`, then deploy via DockTun UI (\`/opt/projects/aiostreams\`).
- **Prebuilt All-in-One \`docker run\` (\`ghcr.io/ooflyeyesoo/aiostreams-aio:latest\`)**: Does **not** create or read a host \`.env\` file—pass a unique \`-e ADDON_PASSWORD=...\` (via private \`--env-file\`), \`-e BASE_URL=...\`, and \`-e AIOMETADATA_HOST=...\`, mount \`-v aio-data:/data\` (internal \`prepare_env.py\` persists the remaining 5 secrets in \`/data/.env\` and sets \`INTERNAL_BIND_IP=0.0.0.0\` inside DinD). *Note: standalone \`docker run\` requires \`--privileged\` DinD, so inside this unprivileged Proxmox LXC use standard Docker Compose (\`docker-compose.yml\` / \`compose.manager.yml\`) instead.*

## Important LXC Networking & Port Notes

- **\`userland-proxy: false\` & Loopback**: Host-LXC reverse proxies (Nginx/Caddy) must target \`http://127.0.0.1:3001\` — **never \`localhost\`**, which can resolve to IPv6 \`::1\` and fail with \`Connection refused\`. If your reverse proxy runs in Docker on the \`docktun\` network, target \`http://aiostreams:3001\`.
- **DockTun External Network**: Join containers to DockTun's bridge network when proxying internally:
  \`\`\`yaml
  networks:
    docktun:
      external: true
  \`\`\`
- **Port \`8080\` & \`80\` Collisions**: DockTun runs on host port \`${DOCKTUN_PORT}\` (and ZeroConf \`http://docktun.local\` binds \`:80\` + \`5353/udp\` when enabled). Wolf Den also defaults to \`8080\`, which Docker treats as overlapping with DockTun's port — if DockTun is on \`8080\`, Wolf Den will fail to start. Keeping \`INTERNAL_BIND_IP=127.0.0.1\` does NOT prevent this; only moving DockTun's port does (the script defaults to \`8080\`; if you run Wolf Den in this LXC, override with \`--docktun-port 8081\`).

## Shared GPU Compose Snippets (Host-Driven, Current LXC Mode: \`${GPU_MODE}\`)

- **Intel iGPU / Arc or AMD Radeon / APU**:
  \`\`\`yaml
  devices:
    - /dev/dri:/dev/dri
    # - /dev/kfd:/dev/kfd  # Uncomment for AMD ROCm / compute if present
  \`\`\`
- **NVIDIA GPU** *(uses \`nvidia-container-toolkit\` + host shared nodes)*:
  \`\`\`yaml
  environment:
    - NVIDIA_VISIBLE_DEVICES=all
    - NVIDIA_DRIVER_CAPABILITIES=compute,video,utility
  deploy:
    resources:
      reservations:
        devices:
          - driver: nvidia
            count: all
            capabilities: [gpu]
  \`\`\`
- **Optional Wolf / Purah Cloud Gaming**: Mount \`HOST_APPS_STATE_FOLDER\` at the **exact same path** inside and outside Wolf, expose Moonlight host-network ports (\`47984/tcp\`, \`47989/tcp\`, \`48010/tcp\`, \`47998-48200/udp\`, \`5353/udp\`), provision \`--with-wolf-input\`, and restrict access to trusted LAN/WireGuard/Tailscale (\`docker.sock\` is root-equivalent).

## Sizing

- **Defaults**: 4 cores, 8192 MiB RAM, 2048 MiB swap, 64 GiB root disk (override with \`--cores\` / \`--memory\` / \`--swap\` / \`--disk\`).
- The AIOStreams core stack's per-service \`mem_limit\` caps sum to ~9.6 GiB, so 8 GiB is a working default but tight under full load; pass \`--memory 12288\` (16 GiB with \`--aio-anime yes\`) when the host has room. The script warns if you explicitly request less than 8192 MiB.
- Docker images + volumes grow over time: \`check-readiness.sh\` warns when the root disk has less than 10 GiB free.
- **Growing the disk later**: \`bash proxmox-lxc.sh --resize-disk <ctid> +<N>G\` (e.g. \`+32G\`) grows the root disk on the Proxmox host; the filesystem usually grows on next container start (confirm with \`df -h /\`). Growing needs free space on the storage — check with \`pvesm status\`.

## Watchdog & Backups

- **Watchdog**: the stack watchdog (\`tools/watchdog.py\` in the AIOStreams repo) is wired as the systemd unit \`aio-watchdog.service\` (starts when \`tools/watchdog.py\` exists in this directory; restarts on failure). It probes the stack's HTTP endpoints and restarts unhealthy containers. Check it with \`systemctl status aio-watchdog\`.
- **Disk watch**: \`aio-disk-watch.timer\` (hourly) checks \`/\` and the Docker data dir and alerts at 85% (warn) / 95% (critical) via the stack's \`DISCORD_WEBHOOK_URL\` from the project \`.env\` (at most once per day per level); quiet when no webhook is set. Check it with \`systemctl status aio-disk-watch.timer\`.
- **Backups**: ${backup_state}. The backup script is \`/usr/local/bin/aio-backup.sh\` (timestamped \`aiostreams-<date>.tar.gz\` in \`./backups\`, 7-day retention; archives are \`0600\` because they contain \`.env\` secrets). Restore by stopping the stack and extracting an archive over this directory.
- **Auto-start**: ${autostart_state}.

## Security Notes

- **DockTun admin is docker.sock root-equivalent**: anyone who can reach the DockTun dashboard (port \`${DOCKTUN_PORT}\`) can run arbitrary containers as root on this LXC. Keep it on a trusted LAN / behind a VPN; do not expose it to the internet.
- **fail2ban covers sshd only**: the host fail2ban jail is \`99-sshd.local\`; it does not rate-limit DockTun, the AIOStreams portal, or any other web dashboard. Do not rely on it to protect web UIs.
- **WAN exposure**: AIOStreams \`:3001\`, AIOMetadata \`:4005\` and the portal \`:8088\` publish on 0.0.0.0 by default; UFW + DOCKER-USER are the only network controls in front of them. Put them behind a reverse proxy / VPN if the host is reachable from the internet.

## Releases & Verified Install

- This LXC was provisioned by \`proxmox-lxc.sh\` version \`${SCRIPT_VERSION:-unknown}\` (\`proxmox-lxc.sh --version\` on the host prints the script's version). Releases are cut as tags \`proxmox-lxc-vX.Y.Z\` with a published \`proxmox-lxc.sh.sha256\` checksum — see \`--help\` on the host for the full procedure.
- Verify a download before running it: \`bash proxmox-lxc.sh --verify-checksum proxmox-lxc.sh proxmox-lxc.sh.sha256\` (exit 0 = OK, 1 = mismatch). The recommended one-liner (\`install-proxmox-lxc.sh\`, see \`--help\`) runs this check for you before running anything.

## Quick Launch

\`\`\`bash
cd "${AIO_DIR}"
# Source checkout (has compose.setup.yml): generate/complete .env first;
# env-init also runs the saved-stack-data safety check:
if [ -f compose.setup.yml ]; then SETUP_UID="\$(id -u)" SETUP_GID="\$(id -g)" docker compose -f compose.setup.yml --profile setup run --rm env-init; else cp -n .env.generated .env && chmod 0600 .env; fi
sudo ./check-readiness.sh
docker compose up -d   # or deploy directly in the DockTun Web UI -> Projects
\`\`\`
EOF
  fi

  if id "$ADMIN_USER" >/dev/null 2>&1; then
    local target_group="$ADMIN_USER"
    getent group docker >/dev/null 2>&1 && target_group="docker"
    local -a chown_targets=(
      "$AIO_DIR"
      "$env_generated"
      "$env_template"
      "${AIO_DIR}/nginx-proxy-streaming.conf.example"
      "${AIO_DIR}/check-readiness.sh"
      "$aio_readme"
    )
    [[ -n "$staged_aio_compose" && -f "$staged_aio_compose" ]] && chown_targets+=("$staged_aio_compose")
    chown "${ADMIN_USER}:${target_group}" "${chown_targets[@]}"
    if [[ -z "$(ls -A "${AIO_DIR}/data" 2>/dev/null)" ]]; then
      chown "${ADMIN_USER}:${target_group}" "${AIO_DIR}/data"
    fi
    chmod 2775 "$AIO_DIR" "${AIO_DIR}/data"
    chmod 0600 "$env_generated"
    chmod 0644 "$env_template" "${AIO_DIR}/nginx-proxy-streaming.conf.example" "$aio_readme"
    chmod 0755 "${AIO_DIR}/check-readiness.sh"
  fi

  DOCKTUN_PORT="$DOCKTUN_PORT" WITH_ZEROCONF="$WITH_ZEROCONF" "${AIO_DIR}/check-readiness.sh"
}

lxc_apply_template_hygiene() {
  if [[ "$TEMPLATE_HYGIENE" != "1" ]]; then
    return 0
  fi
  lxc_log_info "Applying template hygiene (first-boot SSH host key regen, docktun-firstboot.sh/.service, stripping live DockTun volumes/.env.generated/random-seed, machine-id)..."

  lxc_write_file "/etc/systemd/system/regenerate-ssh-host-keys.service" 0644 <<'EOF'
[Unit]
Description=Regenerate SSH host keys on first boot if missing
DefaultDependencies=no
ConditionPathExistsGlob=!/etc/ssh/ssh_host_*_key
After=local-fs.target
Before=ssh.service ssh.socket sshd.service sysinit.target shutdown.target
Conflicts=shutdown.target

[Service]
Type=oneshot
ExecStart=/usr/bin/ssh-keygen -A
ExecStartPost=-/bin/systemctl try-reload-or-restart ssh.service sshd.service

[Install]
WantedBy=multi-user.target
EOF

  local compose_file="" rc=0
  if compose_file="$(lxc_find_existing_compose "$DOCKTUN_DIR")"; then
    :
  else
    rc=$?
    if (( rc == 2 )); then
      lxc_die "Multiple compose files found in ${DOCKTUN_DIR}; keep only one."
    fi
    compose_file="${DOCKTUN_DIR}/compose.yml"
  fi
  local sentinel_file="${DOCKTUN_DIR}/.firstboot-pending"
  local firstboot_script="${DOCKTUN_FIRSTBOOT_SCRIPT:-/usr/local/libexec/docktun-firstboot.sh}"
  local unit_exec_start="${firstboot_script}" unit_exec_post="/bin/rm -f ${sentinel_file}"
  if [[ "$firstboot_script" =~ [[:space:]\"\\] ]]; then
    local esc_fb="${firstboot_script//\\/\\\\}"
    esc_fb="${esc_fb//\"/\\\"}"
    unit_exec_start="\"${esc_fb}\""
  fi
  if [[ "$sentinel_file" =~ [[:space:]\"\\] ]]; then
    local esc_sf="${sentinel_file//\\/\\\\}"
    esc_sf="${esc_sf//\"/\\\"}"
    unit_exec_post="/bin/rm -f \"${esc_sf}\""
  fi
  local q_compose="" q_aio_dir="" q_admin_user=""
  printf -v q_compose '%q' "$compose_file"
  printf -v q_aio_dir '%q' "$AIO_DIR"
  printf -v q_admin_user '%q' "$ADMIN_USER"

  lxc_write_file "$firstboot_script" 0755 <<EOF
#!/usr/bin/env bash
set -euo pipefail

COMPOSE_FILE=${q_compose}
AIO_DIR=${q_aio_dir}
ADMIN_USER=${q_admin_user}

tmp_env=""
trap '[[ -n "\${tmp_env:-}" ]] && rm -f "\$tmp_env"' EXIT

if [[ -f "\$COMPOSE_FILE" ]]; then
  /usr/bin/docker compose -f "\$COMPOSE_FILE" up -d
fi

if [[ -f "\${AIO_DIR}/.env.template" && ! -f "\${AIO_DIR}/.env.generated" && ! -f "\${AIO_DIR}/.env" ]]; then
  gen_hex32() {
    if command -v openssl >/dev/null 2>&1; then
      openssl rand -hex 32
    elif [[ -r /dev/urandom ]] && command -v od >/dev/null 2>&1; then
      od -An -tx1 -N32 /dev/urandom | tr -d ' \n'
      printf '\n'
    fi
  }
  tmp_env="\$(mktemp "\${AIO_DIR}/.env.generated.XXXXXX")"
  gen_failed=0
  while IFS= read -r line || [[ -n "\$line" ]]; do
    while [[ "\$line" == *"REPLACE_WITH_64_HEX_CHARS"* ]]; do
      rand_hex="\$(gen_hex32)"
      if [[ -z "\$rand_hex" ]]; then
        gen_failed=1
        break 2
      fi
      line="\${line/REPLACE_WITH_64_HEX_CHARS/\$rand_hex}"
    done
    printf '%s\n' "\$line" >> "\$tmp_env"
  done < "\${AIO_DIR}/.env.template"
  if (( gen_failed == 0 )) && [[ -s "\$tmp_env" ]]; then
    chmod 0600 "\$tmp_env"
    if id "\$ADMIN_USER" >/dev/null 2>&1; then
      target_group="\$ADMIN_USER"
      getent group docker >/dev/null 2>&1 && target_group="docker"
      chown "\${ADMIN_USER}:\${target_group}" "\$tmp_env"
    fi
    mv -f "\$tmp_env" "\${AIO_DIR}/.env.generated"
    tmp_env=""
  fi
fi
EOF

  lxc_write_file "/etc/systemd/system/docktun-firstboot.service" 0644 <<EOF
[Unit]
Description=Start DockTun stack and regenerate clone secrets on first boot
After=docker.service network-online.target
Wants=docker.service network-online.target
ConditionPathExists=${sentinel_file}

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=${unit_exec_start}
ExecStartPost=${unit_exec_post}

[Install]
WantedBy=multi-user.target
EOF

  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd systemctl enable regenerate-ssh-host-keys.service
    lxc_run_cmd systemctl enable docktun-firstboot.service
    lxc_run_cmd touch "$sentinel_file"
    lxc_run_cmd docker compose -f "$compose_file" down -v
    lxc_run_cmd apt-get clean
    lxc_run_cmd rm -rf /var/lib/apt/lists/* /var/lib/docker/engine-id
    lxc_run_cmd rm -f "${AIO_DIR}/.env.generated" /var/lib/systemd/random-seed /etc/ssh/ssh_host_*
    lxc_run_cmd truncate -s 0 /etc/machine-id
    return 0
  fi

  if command -v systemctl >/dev/null 2>&1; then
    systemctl daemon-reload || true
    systemctl enable regenerate-ssh-host-keys.service || true
    systemctl enable docktun-firstboot.service || true
  fi

  if [[ -f "$compose_file" ]] && command -v docker >/dev/null 2>&1; then
    docker compose -f "$compose_file" down -v >/dev/null 2>&1 || true
  fi
  install -d -m 0755 "$DOCKTUN_DIR"
  : > "$sentinel_file"
  chmod 0644 "$sentinel_file"

  if command -v apt-get >/dev/null 2>&1; then
    apt-get clean >/dev/null 2>&1 || true
  fi
  rm -rf /var/lib/apt/lists/* /var/lib/docker/engine-id
  rm -f "${AIO_DIR}/.env.generated" /var/lib/systemd/random-seed /etc/ssh/ssh_host_*
  truncate -s 0 /etc/machine-id
  if [[ -L /var/lib/dbus/machine-id ]]; then
    if [[ "$(readlink /var/lib/dbus/machine-id 2>/dev/null || true)" != "/etc/machine-id" ]]; then
      ln -sf /etc/machine-id /var/lib/dbus/machine-id
    fi
  elif [[ -e /var/lib/dbus/machine-id ]]; then
    ln -sf /etc/machine-id /var/lib/dbus/machine-id
  fi
  return 0
}

# Wire the stack watchdog (tools/watchdog.py) as a systemd unit so it
# actually runs. The unit is always installed; it only starts when the
# watchdog script exists (ConditionPathExists), so a fresh LXC without a
# deployed stack stays quiet until the stack lands.
lxc_install_aio_watchdog_unit() {
  lxc_log_info "Installing AIOStreams watchdog systemd unit (aio-watchdog.service)..."
  lxc_write_file "/etc/systemd/system/aio-watchdog.service" 0644 <<EOF
[Unit]
Description=AIOStreams stack watchdog (health probes + self-healing restarts)
After=docker.service
Requires=docker.service
ConditionPathExists=${AIO_DIR}/tools/watchdog.py

[Service]
Type=simple
WorkingDirectory=${AIO_DIR}
ExecStart=/usr/bin/python3 "${AIO_DIR}/tools/watchdog.py" --daemon --interval 60
Restart=on-failure
RestartSec=30s

[Install]
WantedBy=multi-user.target
EOF

  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd systemctl enable aio-watchdog.service
    return 0
  fi
  if ! command -v systemctl >/dev/null 2>&1; then
    lxc_log_warn "systemctl not available; aio-watchdog.service written but not enabled."
    return 0
  fi
  if ! command -v python3 >/dev/null 2>&1; then
    lxc_apt_install --no-install-recommends python3 || lxc_log_warn "Failed to install python3; the watchdog unit needs it to run."
  fi
  systemctl daemon-reload || true
  if [[ -f "${AIO_DIR}/tools/watchdog.py" ]]; then
    systemctl enable --now aio-watchdog.service || systemctl enable aio-watchdog.service || true
  else
    # Stack not deployed yet: enable so it starts on next boot once the
    # script exists (ConditionPathExists keeps it quiet until then).
    systemctl enable aio-watchdog.service || true
    lxc_log_info "Watchdog script not present yet (${AIO_DIR}/tools/watchdog.py); aio-watchdog.service enabled, will start once the stack is deployed."
  fi
}

# Install the daily AIOStreams project backup (--aio-backup): a timestamped
# tar.gz of the project directory in <aio-dir>/backups, 7-day retention.
lxc_install_aio_backup() {
  if [[ "${AIO_BACKUP:-0}" != "1" ]]; then
    return 0
  fi
  lxc_log_info "Installing daily AIOStreams project backup timer (aio-backup.timer)..."
  # The archive holds .env secrets, so it must be private from the
  # moment it exists: umask 077, a 0700 backup directory, and a mktemp
  # file (0600 from creation) renamed into place — never a world-readable
  # archive waiting for a later chmod, and never a partial archive left
  # behind if tar fails (the trap removes it).
  local q_aio_dir=""
  printf -v q_aio_dir '%q' "$AIO_DIR"
  lxc_write_file "/usr/local/bin/aio-backup.sh" 0755 <<EOF
#!/usr/bin/env bash
set -euo pipefail
# Backs up the AIOStreams project directory (compose + .env + data) to a
# timestamped archive. Run by aio-backup.timer daily. Archives are 0600:
# they contain .env secrets. Keep 7 days of archives.
umask 077
AIO_DIR=${q_aio_dir}
BACKUP_DIR="\${AIO_DIR}/backups"
stamp="\$(date +%Y%m%d-%H%M%S)"
mkdir -p -m 0700 "\$BACKUP_DIR"
tmp_archive="\$(mktemp "\${BACKUP_DIR}/.aiostreams-\${stamp}.XXXXXX")"
trap 'rm -f "\$tmp_archive"' EXIT
tar -czf "\$tmp_archive" -C "\$AIO_DIR" --exclude='./backups' .
archive="\${BACKUP_DIR}/aiostreams-\${stamp}.tar.gz"
mv -f "\$tmp_archive" "\$archive"
trap - EXIT
find "\$BACKUP_DIR" -maxdepth 1 -name 'aiostreams-*.tar.gz' -mtime +7 -delete
printf 'AIOStreams backup written to %s\n' "\$archive"
EOF

  lxc_write_file "/etc/systemd/system/aio-backup.service" 0644 <<'EOF'
[Unit]
Description=Back up the AIOStreams project directory (daily archive)
After=docker.service

[Service]
Type=oneshot
ExecStart=/usr/local/bin/aio-backup.sh
EOF

  lxc_write_file "/etc/systemd/system/aio-backup.timer" 0644 <<'EOF'
[Unit]
Description=Daily AIOStreams project backup

[Timer]
OnCalendar=daily
RandomizedDelaySec=1h
Persistent=true

[Install]
WantedBy=timers.target
EOF

  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd systemctl enable aio-backup.timer
    return 0
  fi
  if ! command -v systemctl >/dev/null 2>&1; then
    lxc_log_warn "systemctl not available; aio-backup.timer written but not enabled."
    return 0
  fi
  systemctl daemon-reload || true
  systemctl enable --now aio-backup.timer || systemctl enable aio-backup.timer || true
}

# Always-on disk watching (aio-disk-watch.timer, hourly): alerts at 85%
# (warn) / 95% (critical) disk usage via the stack's DISCORD_WEBHOOK_URL,
# read fresh from the project .env on every run (so a webhook added later
# via the portal is picked up). Quiet when no webhook is configured — the
# script exits 0 silently — and the unit only starts once the project .env
# exists (ConditionPathExists), same pattern as the watchdog unit. Alerts
# at most once per day per level (state in /var/lib/aio-disk-watch), so a
# full disk does not spam the channel hourly.
lxc_install_aio_disk_watch() {
  lxc_log_info "Installing disk-usage watch (aio-disk-watch.timer, hourly)..."
  local q_aio_dir_dw=""
  printf -v q_aio_dir_dw '%q' "$AIO_DIR"
  {
    printf '#!/usr/bin/env bash\nset -uo pipefail\n'
    printf 'AIO_DIR=%s\n' "$q_aio_dir_dw"
    cat <<'EOF'
# Hourly disk-usage watch for the AIOStreams LXC. Alerts at 85% (warn) /
# 95% (critical) via the stack's DISCORD_WEBHOOK_URL. Exits 0 silently when
# no webhook is configured.
WARN_PCT=85
CRIT_PCT=95
STATE_DIR="/var/lib/aio-disk-watch"
mkdir -p "$STATE_DIR" 2>/dev/null || STATE_DIR="/run/aio-disk-watch"
mkdir -p "$STATE_DIR" 2>/dev/null || true
STATE_FILE="${STATE_DIR}/state"

json_escape() {
  local out=""
  if command -v jq >/dev/null 2>&1; then
    if out="$(printf '%s' "$1" | jq -Rs . 2>/dev/null)" && [[ -n "$out" ]]; then
      printf '%s' "$out"
      return
    fi
  fi
  if command -v python3 >/dev/null 2>&1; then
    if out="$(printf '%s' "$1" | python3 -c 'import json,sys; sys.stdout.write(json.dumps(sys.stdin.read()))' 2>/dev/null)" && [[ -n "$out" ]]; then
      printf '%s' "$out"
      return
    fi
  fi
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//$'\n'/\\n}"
  s="${s//$'\r'/\\r}"
  s="${s//$'\t'/\\t}"
  s="${s//$'\b'/\\b}"
  s="${s//$'\f'/\\f}"
  s="$(printf '%s' "$s" | tr -d '\000-\037')"
  printf '"%s"' "$s"
}

webhook="${DISCORD_WEBHOOK_URL:-}"
if [[ -z "$webhook" && -f "${AIO_DIR}/.env" ]]; then
  line=""
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ "$line" == DISCORD_WEBHOOK_URL=* ]] || continue
    webhook="${line#DISCORD_WEBHOOK_URL=}"
    break
  done < "${AIO_DIR}/.env"
fi
# Strip surrounding whitespace and one layer of quotes.
webhook="${webhook#"${webhook%%[![:space:]]*}"}"
webhook="${webhook%"${webhook##*[![:space:]]}"}"
webhook="${webhook%\"}"
webhook="${webhook#\"}"
webhook="${webhook%\'}"
webhook="${webhook#\'}"
[[ "$webhook" =~ ^https://[^[:space:][:cntrl:]]+$ ]] || exit 0

docker_root="/var/lib/docker"
if command -v docker >/dev/null 2>&1; then
  docker_root="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"
  [[ -n "$docker_root" ]] || docker_root="/var/lib/docker"
fi

level="ok"
details=""
seen=""
for mnt in / "$docker_root"; do
  [[ " $seen " == *" $mnt "* ]] && continue
  seen="$seen $mnt"
  [[ -d "$mnt" ]] || continue
  pct="$(df -P "$mnt" 2>/dev/null | awk 'NR==2 {sub(/%/,"",$5); print $5}' || true)"
  [[ "$pct" =~ ^[0-9]+$ ]] || continue
  if (( pct >= CRIT_PCT )); then this="critical"
  elif (( pct >= WARN_PCT )); then this="warn"
  else this="ok"
  fi
  details="${details}${mnt} at ${pct}% (${this}); "
  if [[ "$this" == "critical" ]]; then level="critical"
  elif [[ "$this" == "warn" && "$level" != "critical" ]]; then level="warn"
  fi
done
if [[ "$level" == "ok" ]]; then
  printf 'ok:%s\n' "$(date +%F)" > "$STATE_FILE" 2>/dev/null || true
  exit 0
fi

today="$(date +%F)"
prev_level=""
prev_date=""
if [[ -r "$STATE_FILE" ]]; then
  IFS=: read -r prev_level prev_date < "$STATE_FILE" || true
fi
if [[ "$prev_level" == "$level" && "$prev_date" == "$today" ]]; then
  exit 0
fi

if [[ "$level" == "critical" ]]; then color=15158332; else color=15844367; fi
host="$(hostname 2>/dev/null || echo unknown)"
title="Disk usage alert (${level}) — ${host}"
desc="Disk usage ${level} on ${host}: ${details}Thresholds: warn ${WARN_PCT}%, critical ${CRIT_PCT}%."
title_json="$(json_escape "$title")"
desc_json="$(json_escape "$desc")"
payload="{\"embeds\":[{\"title\":${title_json},\"description\":${desc_json},\"color\":${color}}]}"
curl -fsSL --proto '=https' --max-time 10 -X POST -H 'Content-Type: application/json' -d "$payload" -- "$webhook" >/dev/null 2>&1 || true
printf '%s:%s\n' "$level" "$today" > "$STATE_FILE" 2>/dev/null || true
exit 0
EOF
  } | lxc_write_file "/usr/local/bin/aio-disk-watch.sh" 0755

  lxc_write_file "/etc/systemd/system/aio-disk-watch.service" 0644 <<EOF
[Unit]
Description=Disk usage watch (alerts at 85%/95% via DISCORD_WEBHOOK_URL)
After=docker.service
ConditionPathExists=${AIO_DIR}/.env

[Service]
Type=oneshot
ExecStart=/usr/local/bin/aio-disk-watch.sh
EOF

  lxc_write_file "/etc/systemd/system/aio-disk-watch.timer" 0644 <<'EOF'
[Unit]
Description=Hourly disk usage watch

[Timer]
OnCalendar=hourly
RandomizedDelaySec=10min
Persistent=true

[Install]
WantedBy=timers.target
EOF

  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_run_cmd systemctl enable aio-disk-watch.timer
    return 0
  fi
  if ! command -v systemctl >/dev/null 2>&1; then
    lxc_log_warn "systemctl not available; aio-disk-watch.timer written but not enabled."
    return 0
  fi
  systemctl daemon-reload || true
  systemctl enable --now aio-disk-watch.timer || systemctl enable aio-disk-watch.timer || true
}

# Optional auto-start: bring the staged AIOStreams project up after
# provisioning. ON by default (AIO_UP=1); --no-aio-up opts out. Best
# effort: a failed `up -d` only warns, so a stack misconfiguration never
# fails provisioning.
# Apply --aio-indexers-file after the stack starts. The extras were already
# merged into .env, but the initial stack-bootstrap run never sees them —
# USENET_EXTRA_*_B64 is not in its compose environment list — so re-run
# the stack's own setup_stack.py via a one-off
# `docker compose run stack-bootstrap` with the vars in --env-from-file.
# That runs the stack's own code: Prowlarr indexer entries, direct
# Newznab presets in the AIOStreams config, and the native Usenet
# provider sync. Warn-only: a failure here never fails provisioning.
# Prints an AIO_INDEXERS_APPLY_RESULT=<value> marker for the host cheat
# sheet. $1 = compose file, $2 = decoded staging file (0600, NOT deleted
# here — the caller owns it).

# Read the last active (non-comment) assignment for $2 from .env file $1,
# stripping surrounding whitespace, matching quotes, and trailing inline
# comments (# preceded by whitespace).
lxc_read_env_value() {
  local env_file="$1" key="$2"
  [[ -f "$env_file" ]] || return 0
  local line="" val=""
  line="$(grep -E "^[[:space:]]*(export[[:space:]]+)?${key}[[:space:]]*=" "$env_file" 2>/dev/null | tail -n1 || true)"
  [[ -n "$line" ]] || return 0
  val="${line#*=}"
  val="${val%$'\r'}"
  val="${val#"${val%%[![:space:]]*}"}"
  val="${val%"${val##*[![:space:]]}"}"
  if [[ "$val" =~ ^\"(([^\"\\]|\\.)*)\"([[:space:]]*#.*)?$ ]]; then
    val="${BASH_REMATCH[1]}"
  elif [[ "$val" =~ ^\'([^\']*)\'([[:space:]]*#.*)?$ ]]; then
    val="${BASH_REMATCH[1]}"
  else
    val="${val%%[[:space:]]#*}"
    if [[ "$val" == \#* ]]; then
      val=""
    fi
    val="${val#"${val%%[![:space:]]*}"}"
    val="${val%"${val##*[![:space:]]}"}"
  fi
  printf '%s' "$val"
}

# Copy active KEY=value entries from $1 to $2 while excluding the 6 generated
# stack secrets so `--env-from-file` never overrides `.env`'s saved secrets.
_lxc_filter_bootstrap_env() {
  local src="$1" dst="$2"
  [[ -f "$src" ]] || return 0
  local line="" key="" val=""
  : > "$dst"
  chmod 0600 "$dst"
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    [[ -z "${line//[[:space:]]/}" ]] && continue
    [[ "$line" =~ ^[[:space:]]*# ]] && continue
    if [[ "$line" =~ ^[[:space:]]*export[[:space:]]+(.*)$ ]]; then
      line="${BASH_REMATCH[1]}"
    fi
    [[ "$line" == *=* ]] || continue
    key="${line%%=*}"
    val="${line#*=}"
    key="${key#"${key%%[![:space:]]*}"}"
    key="${key%"${key##*[![:space:]]}"}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    case "$key" in
      ADDON_PASSWORD|SECRET_KEY|POSTGRES_PASSWORD|PROWLARR_API_KEY|PICTORIUM_ADMIN_TOKEN|BTTRSUBS_CONFIG_SECRET)
        continue
        ;;
    esac
    printf '%s=%s\n' "$key" "$val" >> "$dst"
  done < "$src"
}

# Wait for any in-flight initial stack-bootstrap run and invoke
# `docker compose run --rm -T --no-deps --env-from-file <env_file> stack-bootstrap`.
# Returns: 0 (success), 2 (partial), 10 (no stack-bootstrap service),
#          11 (timed out waiting), or stack-bootstrap's non-zero exit status.
_lxc_run_stack_bootstrap() {
  local compose_file="$1" env_file="$2" log_path="${3:-}"
  if ! (cd "${AIO_DIR}" && docker compose -f "$compose_file" config --services 2>/dev/null) | grep -qx "stack-bootstrap"; then
    return 10
  fi
  # Wait for any initial stack-bootstrap run (started by `up -d`) to
  # finish; two setup_stack runs must never overlap. Use --all so exited
  # one-shot stack-bootstrap containers are detected; if none exists, run
  # stack-bootstrap directly.
  local waited=0 cid="" status=""
  while (( waited < 900 )); do
    cid="$(cd "${AIO_DIR}" && docker compose -f "$compose_file" ps --all -q stack-bootstrap 2>/dev/null | head -n1 || true)"
    if [[ -z "$cid" ]]; then
      break
    fi
    status="$(docker inspect -f '{{.State.Status}}' "$cid" 2>/dev/null || true)"
    if [[ "$status" == "exited" || "$status" == "dead" || -z "$status" ]]; then break; fi
    sleep 10
    waited=$((waited + 10))
  done
  if (( waited >= 900 )); then
    return 11
  fi
  local rc=0
  if [[ -n "$log_path" ]]; then
    (cd "${AIO_DIR}" && docker compose -f "$compose_file" run --rm -T --no-deps --env-from-file "$env_file" stack-bootstrap) 2>&1 | tee "$log_path"
    rc=${PIPESTATUS[0]}
  else
    (cd "${AIO_DIR}" && docker compose -f "$compose_file" run --rm -T --no-deps --env-from-file "$env_file" stack-bootstrap)
    rc=$?
  fi
  return "$rc"
}

_lxc_apply_aio_env_file_bootstrap() {
  local compose_file="$1" env_file="$2"
  [[ -s "$env_file" ]] || return 0
  local env_rc=0
  _lxc_run_stack_bootstrap "$compose_file" "$env_file" || env_rc=$?
  if (( env_rc == 0 )); then
    lxc_log_success "--aio-env-file keys applied via stack setup."
  elif (( env_rc == 2 )); then
    lxc_log_warn "Stack setup exited 2 (partial run) while applying --aio-env-file; check the portal for details."
  elif (( env_rc != 10 )); then
    lxc_log_warn "Stack setup exited ${env_rc} while applying --aio-env-file; keys were saved to .env."
  fi
}

lxc_apply_aio_indexers_file() {
  local compose_file="$1" env_file="$2"
  [[ -f "$env_file" ]] || return 0
  local usenet_enabled="" usenet_host=""
  usenet_enabled="$(lxc_read_env_value "${AIO_DIR}/.env" "USENET_ENABLED" | tr '[:upper:]' '[:lower:]')"
  usenet_host="$(lxc_read_env_value "${AIO_DIR}/.env" "USENET_HOST")"
  if [[ "$usenet_enabled" != "true" || -z "$usenet_host" ]]; then
    lxc_log_warn "--aio-indexers-file saved to .env but Usenet is not enabled with a primary server (USENET_ENABLED=true and USENET_HOST in --aio-env-file); the extra indexers/servers were NOT applied. Enable Usenet and re-run the stack setup, or add them in the portal's Usenet settings."
    printf 'AIO_INDEXERS_APPLY_RESULT=skipped-usenet-disabled\n'
    return 0
  fi
  lxc_log_info "Applying --aio-indexers-file via stack setup (docker compose run stack-bootstrap)..."
  local run_log="" rc=0
  lxc_mktemp run_log /tmp/aio-indexers-apply.XXXXXX || run_log=""
  _lxc_run_stack_bootstrap "$compose_file" "$env_file" "$run_log" || rc=$?
  if (( rc == 10 )); then
    [[ -n "$run_log" ]] && rm -f "$run_log"
    lxc_log_warn "--aio-indexers-file saved to .env but the compose file has no stack-bootstrap service; the extra indexers/servers were NOT applied. Add them in the portal's Usenet settings."
    printf 'AIO_INDEXERS_APPLY_RESULT=skipped-no-bootstrap\n'
    return 0
  elif (( rc == 11 )); then
    [[ -n "$run_log" ]] && rm -f "$run_log"
    lxc_log_warn "stack-bootstrap is still running after 15 minutes; skipping --aio-indexers-file apply to avoid overlapping setup runs (entries saved to .env)."
    printf 'AIO_INDEXERS_APPLY_RESULT=skipped-bootstrap-busy\n'
    return 0
  fi
  if [[ -n "$run_log" ]]; then
    local summary_lines=""
    summary_lines="$(grep -E "Synchronized [0-9]+ native Usenet provider|Configured NZB indexer setting" "$run_log" 2>/dev/null || true)"
    [[ -n "$summary_lines" ]] && lxc_log_info "$summary_lines"
    rm -f "$run_log"
  fi
  if (( rc == 0 )); then
    lxc_log_success "--aio-indexers-file applied via stack setup."
    printf 'AIO_INDEXERS_APPLY_RESULT=ok\n'
  elif (( rc == 2 )); then
    lxc_log_warn "Stack setup exited 2 (partial run) while applying --aio-indexers-file; some indexers/servers may not have applied. Check the portal's Usenet settings."
    printf 'AIO_INDEXERS_APPLY_RESULT=partial\n'
  else
    lxc_log_warn "Stack setup exited ${rc} while applying --aio-indexers-file; the entries were saved to .env but may not have applied. Check the portal's Usenet settings."
    printf 'AIO_INDEXERS_APPLY_RESULT=failed\n'
  fi
}

lxc_aio_up() {
  if [[ "${AIO_UP:-0}" != "1" ]]; then
    if [[ -n "${AIO_INDEXERS_B64:-}" ]]; then
      lxc_log_info "--aio-indexers-file was merged into .env.generated; auto-start is off, so the extras were NOT applied. Start the stack, then add them in the portal's Usenet settings."
      printf 'AIO_INDEXERS_APPLY_RESULT=skipped-no-auto-start\n'
    fi
    return 0
  fi
  if [[ "${DRY_RUN}" == "1" ]]; then
    lxc_log_info "[DRY-RUN] Would run 'docker compose up -d' for the staged AIOStreams project in ${AIO_DIR} (env-init / .env.generated copy first if .env is missing)."
    if [[ -n "${AIO_ENV_FILE_B64:-}" ]]; then
      lxc_log_info "[DRY-RUN] Would merge --aio-env-file keys into ${AIO_DIR}/.env before starting the stack and push them via stack setup (values never printed; generated secrets kept)."
    fi
    return 0
  fi
  local compose_file=""
  compose_file="$(lxc_find_existing_compose "${AIO_DIR}" 2>/dev/null || true)"
  if [[ -z "$compose_file" ]]; then
    lxc_log_warn "auto-start requested but no compose file found in ${AIO_DIR}; skipping auto-start (stage one with --aio-compose or --aio-repo)."
    printf 'AIO_UP_RESULT=skipped-no-compose\n'
    return 0
  fi
  local anime_replicas="0" enable_anime="false" tunnel_replicas="0"
  case "${AIO_ANIME,,}" in
    1|yes|true|on) anime_replicas="1"; enable_anime="true" ;;
  esac
  if [[ -n "${AIO_PROFILES:-}" ]]; then
    local _prof="${AIO_PROFILES,,}"
    _prof="${_prof//[[:space:]]/}"
    if [[ "$anime_replicas" == "0" ]]; then
      case ",${_prof}," in
        *,anime,*|*,anime-db,*|*,all,*) anime_replicas="1"; enable_anime="true" ;;
      esac
    fi
    case ",${_prof}," in
      *,tunnel,*) tunnel_replicas="1" ;;
    esac
  fi
  if [[ ! -f "${AIO_DIR}/.env" ]]; then
    if [[ -f "${AIO_DIR}/compose.setup.yml" ]]; then
      lxc_log_info "auto-start: generating .env via env-init..."
      if ! (cd "${AIO_DIR}" && SETUP_UID="$(id -u "$ADMIN_USER" 2>/dev/null || echo 1000)" SETUP_GID="$(id -g "$ADMIN_USER" 2>/dev/null || echo 1000)" docker compose -f compose.setup.yml --profile setup run --rm env-init); then
        lxc_log_warn "auto-start: env-init failed; skipping auto-start."
        printf 'AIO_UP_RESULT=skipped-env-init\n'
        return 0
      fi
      # env-init creates .env from .env.example (without reading .env.generated),
      # so apply the provisioned domain URLs and anime toggle before merging
      # --aio-env-file (which can still override them).
      local base_url="" aiometa_host="" defaults_file=""
      lxc_resolve_aio_urls base_url aiometa_host
      lxc_mktemp defaults_file /tmp/aio-env-defaults.XXXXXX || defaults_file=""
      if [[ -n "$defaults_file" ]]; then
        chmod 0600 "$defaults_file"
        {
          printf 'AIO_ANIME_REPLICAS=%s\n' "$anime_replicas"
          printf 'ENABLE_ANIME_SOURCES=%s\n' "$enable_anime"
          if [[ "$tunnel_replicas" == "1" ]]; then
            printf 'AIO_TUNNEL_REPLICAS=1\n'
          fi
          printf 'BASE_URL=%s\n' "$base_url"
          printf 'AIOMETADATA_HOST=%s\n' "$aiometa_host"
        } > "$defaults_file"
        lxc_merge_aio_env_file "${AIO_DIR}/.env" "$defaults_file" "provisioned settings"
        rm -f "$defaults_file"
      else
        lxc_log_warn "auto-start: could not create temp file to apply AIO_DOMAIN/AIO_ANIME to ${AIO_DIR}/.env."
      fi
    elif [[ -f "${AIO_DIR}/.env.generated" ]]; then
      cp -n "${AIO_DIR}/.env.generated" "${AIO_DIR}/.env"
      chmod 0600 "${AIO_DIR}/.env"
    else
      lxc_log_warn "auto-start: no .env, compose.setup.yml or .env.generated in ${AIO_DIR}; skipping auto-start."
      printf 'AIO_UP_RESULT=skipped-no-env\n'
      return 0
    fi
  fi
  # --aio-env-file: env-init creates .env from .env.example (it does not
  # read .env.generated), so merge the user's keys here, after .env exists
  # and before the stack starts. Keep a filtered copy (no generated
  # secrets) so stack-bootstrap can also receive all keys on re-provision
  # or in compose.manager.yml where `./` is not bind-mounted into /app.
  local bootstrap_env_file=""
  if [[ -n "${AIO_ENV_FILE_B64:-}" ]]; then
    local env_file=""
    lxc_decode_aio_env_file env_file
    if [[ -n "$env_file" ]]; then
      lxc_merge_aio_env_file "${AIO_DIR}/.env" "$env_file"
      lxc_mktemp bootstrap_env_file /tmp/aio-bootstrap-env.XXXXXX || bootstrap_env_file=""
      if [[ -n "$bootstrap_env_file" ]]; then
        chmod 0600 "$bootstrap_env_file"
        _lxc_filter_bootstrap_env "$env_file" "$bootstrap_env_file"
        [[ -s "$bootstrap_env_file" ]] || { rm -f "$bootstrap_env_file"; bootstrap_env_file=""; }
      fi
      rm -f "$env_file"
    fi
  fi
  # --aio-indexers-file: same merge for the converted USENET_EXTRA_*_B64
  # vars. The decoded file is kept until after `up -d`: it doubles as the
  # --env-from-file for the post-start stack-setup run that applies them.
  local idx_env_file=""
  if [[ -n "${AIO_INDEXERS_B64:-}" ]]; then
    lxc_decode_aio_indexers_file idx_env_file
    if [[ -n "$idx_env_file" ]]; then
      lxc_merge_aio_env_file "${AIO_DIR}/.env" "$idx_env_file" "--aio-indexers-file"
    fi
  fi
  if [[ -f "${AIO_DIR}/.env" ]]; then
    if [[ "${AIO_ANIME_EXPLICIT:-0}" == "1" ]]; then
      local explicit_file=""
      lxc_mktemp explicit_file /tmp/aio-anime-explicit.XXXXXX || explicit_file=""
      if [[ -n "$explicit_file" ]]; then
        chmod 0600 "$explicit_file"
        {
          printf 'AIO_ANIME_REPLICAS=%s\n' "$anime_replicas"
          printf 'ENABLE_ANIME_SOURCES=%s\n' "$enable_anime"
        } > "$explicit_file"
        lxc_merge_aio_env_file "${AIO_DIR}/.env" "$explicit_file" "--aio-anime"
        rm -f "$explicit_file"
      fi
    fi
    lxc_migrate_legacy_aio_env "${AIO_DIR}/.env"
    chown "$ADMIN_USER:docker" "${AIO_DIR}/.env" 2>/dev/null || true
    chmod 0600 "${AIO_DIR}/.env" 2>/dev/null || true
  fi
  lxc_log_info "auto-start: starting the AIOStreams stack (docker compose up -d)..."
  local up_ok=0
  if (cd "${AIO_DIR}" && docker compose -f "$compose_file" up -d --remove-orphans); then
    lxc_log_success "AIOStreams stack started (auto-start)."
    up_ok=1
    printf 'AIO_UP_RESULT=ran\n'
  else
    lxc_log_warn "auto-start: 'docker compose up -d' failed; provisioning is complete but the stack is not running. Check 'docker compose -f ${compose_file} logs' inside the LXC."
    printf 'AIO_UP_RESULT=failed\n'
  fi
  if [[ -n "$idx_env_file" ]]; then
    if (( up_ok )); then
      local idx_source="$idx_env_file"
      if [[ -n "$bootstrap_env_file" ]]; then
        cat "$idx_env_file" >> "$bootstrap_env_file"
        idx_source="$bootstrap_env_file"
      fi
      lxc_apply_aio_indexers_file "$compose_file" "$idx_source"
      # If indexers were skipped because Usenet is disabled, still apply --aio-env-file keys if present.
      if [[ -n "$bootstrap_env_file" ]]; then
        local _usenet_en="" _usenet_h=""
        _usenet_en="$(lxc_read_env_value "${AIO_DIR}/.env" "USENET_ENABLED" | tr '[:upper:]' '[:lower:]')"
        _usenet_h="$(lxc_read_env_value "${AIO_DIR}/.env" "USENET_HOST")"
        if [[ "$_usenet_en" != "true" || -z "$_usenet_h" ]]; then
          _lxc_apply_aio_env_file_bootstrap "$compose_file" "$bootstrap_env_file"
        fi
      fi
    else
      lxc_log_info "--aio-indexers-file saved to .env but the stack did not start; the extras were NOT applied. Start the stack and add them in the portal's Usenet settings."
      printf 'AIO_INDEXERS_APPLY_RESULT=skipped-stack-down\n'
    fi
    rm -f "$idx_env_file"
  elif [[ -n "$bootstrap_env_file" ]] && (( up_ok )); then
    _lxc_apply_aio_env_file_bootstrap "$compose_file" "$bootstrap_env_file"
  fi
  if [[ -n "$bootstrap_env_file" ]]; then
    rm -f "$bootstrap_env_file"
  fi
  return 0
}

lxc_payload_main() {
  # Same locale rationale as the host script top: LANG flows into the
  # container via pct exec / lxc-attach env inheritance, but the minimal
  # Debian container never generated it. LC_ALL inside the container may
  # already be the host script's override, so LANG is the reliable carrier
  # for the wanted locale (captured before overriding).
  LXC_WANT_LOCALE="${LANG:-}"
  if locale -a 2>/dev/null | grep -qxF "C.utf8"; then
    export LC_ALL=C.UTF-8
  else
    export LC_ALL=C
  fi
  if [[ "${DRY_RUN}" != "1" && "${EUID:-$(id -u)}" -ne 0 ]]; then
    lxc_die "Inner LXC payload must run as root."
  fi
  lxc_harden
  lxc_install_docker
  lxc_setup_gpu
  lxc_install_docktun
  lxc_prepare_aiostreams
  lxc_install_aio_watchdog_unit
  lxc_install_aio_backup
  lxc_install_aio_disk_watch
  lxc_aio_up
  lxc_apply_template_hygiene
  lxc_log_success "Inner LXC provisioning complete."
}

lxc_payload_main "$@"
EOF_LXC_PAYLOAD
}

resolve_stream_gpu_mode() {
  if (( GPUS_RESOLVED )) || (( DO_NVIDIA || DO_INTEL || DO_AMD )); then
    if (( DO_NVIDIA && DO_INTEL && DO_AMD )); then
      printf 'all\n'
      return 0
    fi
    local -a parts=()
    (( DO_NVIDIA )) && parts+=("nvidia")
    (( DO_INTEL )) && parts+=("intel")
    (( DO_AMD )) && parts+=("amd")
    if (( ${#parts[@]} == 0 )); then
      printf 'none\n'
    else
      local IFS=','
      printf '%s\n' "${parts[*]}"
    fi
    return 0
  fi
  printf '%s\n' "$GPU_MODE"
}

detect_host_nvidia_version() {
  if [[ -n "${HOST_NVIDIA_VERSION:-}" ]]; then
    printf '%s\n' "$HOST_NVIDIA_VERSION"
    return 0
  fi
  if [[ -r "${HOST_NVIDIA_PROC_VERSION_FILE:-/proc/driver/nvidia/version}" ]]; then
    local content=""
    content="$(cat "${HOST_NVIDIA_PROC_VERSION_FILE:-/proc/driver/nvidia/version}" 2>/dev/null || true)"
    if [[ "$content" =~ Kernel[[:space:]]+Module([[:space:]]+for[[:space:]]+[^[:space:]]+)?[[:space:]]+([0-9]+(\.[0-9]+)+) ]]; then
      printf '%s\n' "${BASH_REMATCH[2]}"
      return 0
    fi
  fi
  if command -v nvidia-smi >/dev/null 2>&1; then
    local smi_ver=""
    smi_ver="$(nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -n1 | tr -d '[:space:]' || true)"
    if [[ "$smi_ver" =~ ^[0-9]+(\.[0-9]+)+$ ]]; then
      printf '%s\n' "$smi_ver"
      return 0
    fi
  fi
  printf '\n'
}

stream_lxc_payload() {
  local resolved_gpu="" host_nv_ver="" aio_compose_b64="" aio_env_file_b64="" aio_indexers_b64=""
  resolved_gpu="$(resolve_stream_gpu_mode)"
  if (( DO_NVIDIA )) || [[ "$resolved_gpu" == *nvidia* ]]; then
    host_nv_ver="$(detect_host_nvidia_version)"
  fi

  if [[ -n "$AIO_ENV_FILE" && -r "$AIO_ENV_FILE" ]]; then
    aio_env_file_b64="$(base64 < "$AIO_ENV_FILE" | tr -d '\r\n')"
  fi

  if [[ -n "$AIO_INDEXERS_STAGING_FILE" && -r "$AIO_INDEXERS_STAGING_FILE" ]]; then
    aio_indexers_b64="$(base64 < "$AIO_INDEXERS_STAGING_FILE" | tr -d '\r\n')"
    rm -f "$AIO_INDEXERS_STAGING_FILE"
    AIO_INDEXERS_STAGING_FILE=""
  fi

  if [[ "${DRY_RUN}" == "1" ]]; then
    log_info "[DRY-RUN] Would stream inner LXC provisioning payload to CT ${CTID} via 'pct exec ${CTID} -- bash -s' (gpu=${resolved_gpu}, secrets quoted via printf '%q', never on argv)."
    if (( AIO_UP )); then
      log_info "[DRY-RUN] Auto-start is on: the stack would start with 'docker compose up -d' after provisioning."
    else
      log_info "[DRY-RUN] Auto-start is off (--no-aio-up): the stack would NOT start after provisioning."
    fi
    if [[ -n "$AIO_ENV_FILE" ]]; then
      log_info "[DRY-RUN] Would stage --aio-env-file ${AIO_ENV_FILE} into the LXC (keys: ${AIO_ENV_FILE_KEYS:-none}; values never printed) and merge it into .env.generated and .env before the stack starts."
    fi
    if [[ -n "$AIO_INDEXERS_FILE" ]]; then
      log_info "[DRY-RUN] Would stage --aio-indexers-file ${AIO_INDEXERS_FILE} into the LXC (${AIO_INDEXERS_SUMMARY:-?}; values never printed) and merge its USENET_EXTRA_*_B64 vars into .env.generated and .env before the stack starts."
      if (( AIO_UP )); then
        log_info "[DRY-RUN] Would apply --aio-indexers-file after the stack starts via 'docker compose run --env-from-file ... stack-bootstrap' (waits for any initial stack-bootstrap run to finish first)."
      else
        log_info "[DRY-RUN] Auto-start is off: --aio-indexers-file would be saved to .env.generated but NOT applied (add the extras in the portal's Usenet settings after starting the stack)."
      fi
      AIO_INDEXERS_APPLY_RESULT="would apply (dry-run)"
    fi
    return 0
  fi

  if [[ -n "$AIO_COMPOSE_FILE" && -r "$AIO_COMPOSE_FILE" ]]; then
    aio_compose_b64="$(base64 < "$AIO_COMPOSE_FILE" | tr -d '\r\n')"
  fi

  EFFECTIVE_ZEROCONF=""
  EFFECTIVE_ZEROCONF_FALLBACK=""
  ensure_tmp_dir
  local payload_out="${TMP_WORK_DIR}/lxc_payload.out"
  log_info "Streaming inner LXC provisioning payload to CT ${CTID} (GPU mode: ${resolved_gpu})..."
  {
    printf 'DRY_RUN=%q\n' "$DRY_RUN"
    printf 'ADMIN_USER=%q\n' "$ADMIN_USER"
    printf 'SSH_PUBKEY=%q\n' "$SSH_PUBKEY"
    printf 'DOCKTUN_PORT=%q\n' "$DOCKTUN_PORT"
    printf 'DOCKTUN_DIR=%q\n' "$DOCKTUN_DIR"
    printf 'DOCKTUN_ADMIN_USER=%q\n' "$DOCKTUN_ADMIN_USER"
    printf 'DOCKTUN_ADMIN_PASSWORD=%q\n' "$DOCKTUN_ADMIN_PASSWORD"
    printf 'LAN_SUBNETS=%q\n' "$LAN_SUBNETS"
    printf 'ENABLE_UFW=%q\n' "1"
    printf 'ENABLE_WIREGUARD_PORT=%q\n' "1"
    printf 'WITH_ZEROCONF=%q\n' "$WITH_ZEROCONF"
    printf 'WITH_WOLF_INPUT=%q\n' "$WITH_WOLF_INPUT"
    printf 'GPU_MODE=%q\n' "$resolved_gpu"
    printf 'AIO_DOMAIN=%q\n' "$AIO_DOMAIN"
    printf 'AIO_TIMEZONE=%q\n' "${AIO_TIMEZONE:-}"
    printf 'PVE_MAJOR=%q\n' "${PVE_MAJOR:-}"
    printf 'PVE_MINOR=%q\n' "${PVE_MINOR:-}"
    printf 'TEMPLATE_HYGIENE=%q\n' "$TEMPLATE_HYGIENE"
    printf 'AIO_ANIME=%q\n' "$AIO_ANIME"
    printf 'AIO_ANIME_EXPLICIT=%q\n' "$( (wizard_was_given aio-anime || wizard_was_given aio-profiles) && echo 1 || echo 0 )"
    printf 'AIO_PROFILES=%q\n' "$AIO_PROFILES"
    printf 'AIO_BACKUP=%q\n' "$AIO_BACKUP"
    printf 'AIO_UP=%q\n' "$AIO_UP"
    printf 'SCRIPT_VERSION=%q\n' "$SCRIPT_VERSION"
    [[ -n "$DOCKER_DATA_DIR" ]] && printf 'DOCKER_DATA_DIR=%q\n' "$DOCKER_DATA_DIR"
    [[ -n "$aio_compose_b64" ]] && printf 'AIO_COMPOSE_B64=%q\n' "$aio_compose_b64"
    [[ -n "$aio_env_file_b64" ]] && printf 'AIO_ENV_FILE_B64=%q\n' "$aio_env_file_b64"
    [[ -n "$aio_indexers_b64" ]] && printf 'AIO_INDEXERS_B64=%q\n' "$aio_indexers_b64"
    [[ -n "$AIO_REPO_URL" ]] && printf 'AIO_REPO_URL=%q\n' "$AIO_REPO_URL"
    [[ -n "$AIO_REPO_BRANCH" ]] && printf 'AIO_REPO_BRANCH=%q\n' "$AIO_REPO_BRANCH"
    [[ -n "$host_nv_ver" ]] && printf 'HOST_NVIDIA_VERSION=%q\n' "$host_nv_ver"
    [[ -n "${DOCKTUN_IMAGE:-}" ]] && printf 'DOCKTUN_IMAGE=%q\n' "$DOCKTUN_IMAGE"
    [[ -n "${NVIDIA_SMOKE_IMAGE:-}" ]] && printf 'NVIDIA_SMOKE_IMAGE=%q\n' "$NVIDIA_SMOKE_IMAGE"
    [[ -n "${DOCKTUN_HEALTH_TIMEOUT:-}" ]] && printf 'DOCKTUN_HEALTH_TIMEOUT=%q\n' "$DOCKTUN_HEALTH_TIMEOUT"
    emit_lxc_payload
  } | pct exec "$CTID" -- bash -s | tee "$payload_out"
  if grep -q 'DOCKTUN_ZEROCONF_ACTIVE=0' "$payload_out" 2>/dev/null; then
    EFFECTIVE_ZEROCONF=0
  elif grep -q 'DOCKTUN_ZEROCONF_ACTIVE=1' "$payload_out" 2>/dev/null; then
    EFFECTIVE_ZEROCONF=1
  fi
  if grep -q 'DOCKTUN_ZEROCONF_FALLBACK=port80' "$payload_out" 2>/dev/null; then
    EFFECTIVE_ZEROCONF_FALLBACK="port80"
  fi
  if grep -q 'AIO_INDEXERS_APPLY_RESULT=' "$payload_out" 2>/dev/null; then
    AIO_INDEXERS_APPLY_RESULT="$(grep 'AIO_INDEXERS_APPLY_RESULT=' "$payload_out" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d '[:space:]')"
  fi
  AIO_UP_RESULT=""
  if grep -q 'AIO_UP_RESULT=' "$payload_out" 2>/dev/null; then
    AIO_UP_RESULT="$(grep 'AIO_UP_RESULT=' "$payload_out" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d '[:space:]')"
  fi
  if [[ -n "$CT_CONSOLE_PASSWORD" && "${DRY_RUN}" != "1" ]]; then
    if printf 'root:%s\n%s:%s\n' "$CT_CONSOLE_PASSWORD" "$ADMIN_USER" "$CT_CONSOLE_PASSWORD" | pct exec "$CTID" -- chpasswd >/dev/null 2>&1; then
      CONSOLE_PASSWORD_SET=1
      log_success "Configured Proxmox Console password for 'root' and '${ADMIN_USER}'."
    else
      log_warn "Failed to apply Proxmox Console password; run 'pct exec ${CTID} -- passwd root' manually."
    fi
    CT_CONSOLE_PASSWORD=""
  fi
}

detect_ct_eth0_ip() {
  local ctid="${1:-$CTID}"
  local raw="" ip=""
  raw="$(pct exec "$ctid" -- bash -c '
    if command -v ip >/dev/null 2>&1; then
      out="$(ip -4 -o addr show dev eth0 scope global 2>/dev/null | awk "{print \$4}" | cut -d/ -f1 | head -n1)"
      [[ -z "$out" ]] && out="$(ip -4 route get 1.1.1.1 2>/dev/null | awk "{for(i=1;i<=NF;i++) if(\$i==\"src\") {print \$(i+1); exit}}")"
      [[ -z "$out" ]] && out="$(ip -4 -o addr show scope global 2>/dev/null | awk "{print \$4}" | cut -d/ -f1 | head -n1)"
      printf "%s\n" "$out"
    elif command -v hostname >/dev/null 2>&1; then
      hostname -I 2>/dev/null | awk "{print \$1}"
    fi
  ' 2>/dev/null || true)"
  if [[ "$raw" =~ ([0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}) ]]; then
    ip="${BASH_REMATCH[1]}"
  fi
  printf '%s' "$ip"
}

detect_ct_docktun_port() {
  local ctid="${1:-$CTID}"
  if [[ "${DRY_RUN}" == "1" ]] || ! command -v pct >/dev/null 2>&1; then
    printf '%s\n' "$DOCKTUN_PORT"
    return 0
  fi
  local port=""
  port="$(pct exec "$ctid" -- bash -c '
    dt_dir="${1:-/opt/docktun}"
    if command -v docker >/dev/null 2>&1; then
      p="$(docker port docktun 3001/tcp 2>/dev/null | head -n1 | awk -F: "{print \$NF}" | tr -d "[:space:]")"
      if [[ "$p" =~ ^[0-9]+$ ]]; then
        printf "%s\n" "$p"
        exit 0
      fi
    fi
    for cf in "${dt_dir}/compose.yml" "${dt_dir}/compose.yaml" "${dt_dir}/docker-compose.yml" "${dt_dir}/docker-compose.yaml"; do
      if [[ -r "$cf" ]]; then
        p="$(awk "!/^[[:space:]]*#/ && /[0-9]+:3001(\\/(tcp|udp))?([\"'\'']|[[:space:]]|#|\$)/ { if (match(\$0, /[0-9]+:3001/)) { s=substr(\$0, RSTART, RLENGTH); sub(/:3001\$/, \"\", s); print s; exit } }" "$cf" 2>/dev/null)"
        if [[ "$p" =~ ^[0-9]+$ ]]; then
          printf "%s\n" "$p"
          exit 0
        fi
        p="$(awk -F: "!/^[[:space:]]*#/ && /^[[:space:]]*PORT:[[:space:]]*[0-9]+/ {sub(/#.*/, \"\", \$2); gsub(/[^0-9]/, \"\", \$2); print \$2; exit}" "$cf" 2>/dev/null)"
        if [[ "$p" =~ ^[0-9]+$ ]]; then
          printf "%s\n" "$p"
          exit 0
        fi
      fi
    done
  ' _ "$DOCKTUN_DIR" 2>/dev/null || true)"
  port="${port//[^0-9]/}"
  if [[ "$port" =~ ^[1-9][0-9]*$ ]] && (( 10#$port >= 1 && 10#$port <= 65535 )); then
    printf '%s\n' "$port"
  else
    printf '%s\n' "$DOCKTUN_PORT"
  fi
}

resolve_ct_display_ip() {
  local ctid="${1:-$CTID}"
  local lxc_ip=""
  if [[ "${DRY_RUN}" != "1" ]] && command -v pct >/dev/null 2>&1; then
    lxc_ip="$(detect_ct_eth0_ip "$ctid")"
  fi
  if [[ -z "$lxc_ip" && "${IP_ADDR,,}" != "dhcp" ]]; then
    lxc_ip="${IP_ADDR%/*}"
  fi
  printf '%s' "${lxc_ip:-<lxc-ip>}"
}

detect_ct_zeroconf_active() {
  local ctid="${1:-$CTID}"
  if [[ -n "${EFFECTIVE_ZEROCONF:-}" ]]; then
    printf '%s\n' "$EFFECTIVE_ZEROCONF"
    return 0
  fi
  if [[ "${WITH_ZEROCONF}" == "0" ]]; then
    printf '0\n'
    return 0
  fi
  if [[ "${DRY_RUN}" == "1" ]] || ! command -v pct >/dev/null 2>&1; then
    printf '%s\n' "$WITH_ZEROCONF"
    return 0
  fi
  local zc_state=""
  zc_state="$(pct exec "$ctid" -- bash -c '
    dt_dir="${1:-/opt/docktun}"
    if command -v docker >/dev/null 2>&1; then
      z_run="$(docker inspect -f "{{.State.Running}}" docktun-zeroconf 2>/dev/null || true)"
      if [[ "$z_run" == "true" ]]; then
        printf "1\n"
        exit 0
      fi
      d_run="$(docker inspect -f "{{.State.Running}}" docktun 2>/dev/null || true)"
      if [[ "$d_run" == "true" ]]; then
        printf "0\n"
        exit 0
      fi
    fi
    for cf in "${dt_dir}/compose.yml" "${dt_dir}/compose.yaml" "${dt_dir}/docker-compose.yml" "${dt_dir}/docker-compose.yaml"; do
      if [[ -r "$cf" ]]; then
        if grep -qE "^[[:space:]]*(zeroconf:|container_name:[[:space:]]*docktun-zeroconf)" "$cf" 2>/dev/null; then
          printf "1\n"
        else
          printf "0\n"
        fi
        exit 0
      fi
    done
  ' _ "$DOCKTUN_DIR" 2>/dev/null || true)"
  zc_state="${zc_state//[^01]/}"
  if [[ "$zc_state" == "0" || "$zc_state" == "1" ]]; then
    printf '%s\n' "$zc_state"
  else
    printf '%s\n' "$WITH_ZEROCONF"
  fi
}

update_lxc_notes() {
  if ! command -v pct >/dev/null 2>&1 && [[ "${DRY_RUN}" != "1" ]]; then
    return 0
  fi
  local lxc_ip="" gpu_summary="" docktun_port="" zc_active="" aio_dir="${DOCKTUN_DIR}/projects/aiostreams"
  gpu_summary="$(resolve_stream_gpu_mode)"
  docktun_port="$(detect_ct_docktun_port "$CTID")"
  zc_active="$(detect_ct_zeroconf_active "$CTID")"

  local mdns_line="Disabled (--no-zeroconf)"
  if [[ "$zc_active" == "1" ]]; then
    mdns_line="http://docktun.local"
  elif [[ "${EFFECTIVE_ZEROCONF_FALLBACK:-}" == "port80" ]]; then
    mdns_line="Disabled (port 80 conflict fallback)"
  elif (( WITH_ZEROCONF )); then
    mdns_line="Disabled (not configured in compose)"
  fi

  local notes=""
  if (( TEMPLATE_HYGIENE )); then
    notes="$(cat <<EOF
DockTun + AIOStreams Media LXC (Template)
=========================================

Template - stripped for cloning; SSH host keys and
.env.generated regenerate on first boot.

ACCESS
  DockTun dashboard : http://<clone-ip>:${docktun_port}
  mDNS              : ${mdns_line}
  Setup Portal      : http://<clone-ip>:8088
                      setup, health, logs, backups, restarts
  SSH               : ssh ${ADMIN_USER}@<clone-ip>

SERVICES
  AIOStreams        : http://<clone-ip>:3001
  AIOMetadata       : http://<clone-ip>:4005
  Yomi API          : http://<clone-ip>:8001 (when enabled)
  Anime Meta        : http://<clone-ip>:7006 (when enabled)

CONFIG
  Admin user        : ${ADMIN_USER}
  GPU mode          : ${gpu_summary}
  AIOStreams dir    : ${aio_dir}

COMMANDS - run inside the booted clone
  ${aio_dir}/check-readiness.sh
  curl -fsS http://127.0.0.1:8088/
  docker ps
  docker exec docktun cat /app/data/setup.token
EOF
)"
  else
    lxc_ip="$(resolve_ct_display_ip "$CTID")"
    local auth_line=""
    if [[ -z "$DOCKTUN_ADMIN_PASSWORD" ]]; then
      auth_line="  pct exec ${CTID} -- docker exec docktun cat /app/data/setup.token"
    else
      auth_line="  # DockTun admin user pre-seeded: ${DOCKTUN_ADMIN_USER:-admin}"
    fi
    notes="$(cat <<EOF
DockTun + AIOStreams Media LXC (CT ${CTID})
=========================================

ACCESS
  DockTun dashboard : http://${lxc_ip}:${docktun_port}
  mDNS              : ${mdns_line}
  Setup Portal      : http://${lxc_ip}:8088
                      setup, health, logs, backups, restarts
  SSH               : ssh ${ADMIN_USER}@${lxc_ip}

SERVICES
  AIOStreams        : http://${lxc_ip}:3001
  AIOMetadata       : http://${lxc_ip}:4005
  Yomi API          : http://${lxc_ip}:8001 (when enabled)
  Anime Meta        : http://${lxc_ip}:7006 (when enabled)

CONFIG
  Admin user        : ${ADMIN_USER}
  GPU mode          : ${gpu_summary}
  AIOStreams dir    : ${aio_dir}

COMMANDS - run on the Proxmox host
  pct exec ${CTID} -- ${aio_dir}/check-readiness.sh
  pct exec ${CTID} -- curl -fsS http://127.0.0.1:8088/
  pct exec ${CTID} -- docker ps
${auth_line}
EOF
)"
  fi
  run_cmd pct set "$CTID" --description "$notes" || \
    log_warn "Could not set Proxmox container notes (--description) for CT ${CTID}."
}

# Warn-only post-provision smoke test. Results land in SMOKE_* for the
# cheat sheet; a WARN never fails provisioning (the stack may still be
# starting, and Docker's first start can be slow). Dry-run prints the
# commands instead of running them.
run_post_provision_smoke_test() {
  SMOKE_DOCKER="SKIP (not run)"
  SMOKE_GPU="SKIP (not run)"
  SMOKE_GPU_VER="SKIP (not run)"
  SMOKE_PORTAL="SKIP (not run)"
  local lxc_ip=""
  lxc_ip="$(resolve_ct_display_ip "$CTID" 2>/dev/null || true)"
  local docker_cmd="pct exec ${CTID} -- docker info"
  local gpu_cmd="" gpu_label=""
  if (( DO_NVIDIA )); then
    gpu_cmd="pct exec ${CTID} -- nvidia-smi -L"
    gpu_label="nvidia-smi"
  fi
  if (( DO_INTEL || DO_AMD )); then
    if [[ -n "$gpu_cmd" ]]; then
      gpu_cmd="${gpu_cmd} && pct exec ${CTID} -- test -e /dev/dri/renderD128"
      gpu_label="${gpu_label} + /dev/dri/renderD128"
    else
      gpu_cmd="pct exec ${CTID} -- test -e /dev/dri/renderD128"
      gpu_label="/dev/dri/renderD128"
    fi
  fi
  local portal_url="http://${lxc_ip}:8088/"
  local portal_cmd="curl -fsS -o /dev/null --max-time 5 ${portal_url}"
  if [[ "${DRY_RUN}" == "1" ]]; then
    log_info "[DRY-RUN] Post-provision smoke test (warn-only) would run:"
    log_info "[DRY-RUN]   ${docker_cmd}"
    if [[ -n "$gpu_cmd" ]]; then
      log_info "[DRY-RUN]   ${gpu_cmd}"
    else
      log_info "[DRY-RUN]   GPU check skipped (--gpu none)"
    fi
    if (( DO_NVIDIA )); then
      log_info "[DRY-RUN]   host: nvidia-smi --query-gpu=driver_version --format=csv,noheader"
      log_info "[DRY-RUN]   pct exec ${CTID} -- nvidia-smi --query-gpu=driver_version --format=csv,noheader"
      log_info "[DRY-RUN]   (host vs LXC driver versions must match; a mismatch only warns)"
    fi
    log_info "[DRY-RUN]   ${portal_cmd}"
    SMOKE_DOCKER="SKIP (dry-run)"
    SMOKE_GPU="SKIP (dry-run)"
    SMOKE_GPU_VER="SKIP (dry-run)"
    SMOKE_PORTAL="SKIP (dry-run)"
    return 0
  fi
  local -a timeout_cmd=()
  command -v timeout >/dev/null 2>&1 && timeout_cmd=(timeout 20)
  # Docker responds inside the LXC.
  if "${timeout_cmd[@]}" pct exec "$CTID" -- docker info >/dev/null 2>&1; then
    SMOKE_DOCKER="PASS"
    log_info "Smoke test: docker responds inside CT ${CTID}."
  else
    SMOKE_DOCKER="WARN: docker did not respond (may still be starting)"
    log_warn "Smoke test: docker did not respond inside CT ${CTID} (it may still be starting — check with: pct exec ${CTID} -- docker info)."
  fi
  # GPU device present per the selected mode (skipped for --gpu none).
  if [[ -z "$gpu_cmd" ]]; then
    SMOKE_GPU="SKIP (--gpu none)"
  else
    local gpu_ok=1
    if (( DO_NVIDIA )) && ! "${timeout_cmd[@]}" pct exec "$CTID" -- nvidia-smi -L >/dev/null 2>&1; then gpu_ok=0; fi
    if (( DO_INTEL || DO_AMD )) && ! "${timeout_cmd[@]}" pct exec "$CTID" -- test -e /dev/dri/renderD128; then gpu_ok=0; fi
    if (( gpu_ok )); then
      SMOKE_GPU="PASS (${gpu_label})"
      log_info "Smoke test: GPU device present inside CT ${CTID} (${gpu_label})."
    else
      SMOKE_GPU="WARN: GPU device not found (${gpu_label}) — check passthrough"
      log_warn "Smoke test: GPU device not found inside CT ${CTID} (${gpu_label}); check the passthrough config."
    fi
  fi
  # NVIDIA driver version inside the LXC must match the host's (the payload
  # installs exact-match userspace for the host driver at provision time, so
  # a mismatch here means the host driver changed afterwards — warn-only).
  if (( DO_NVIDIA )); then
    local host_ver="${HOST_NVIDIA_DRIVER_VERSION:-}"
    if [[ -z "$host_ver" ]] && command -v nvidia-smi >/dev/null 2>&1; then
      host_ver="$(nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -n1 | tr -d '[:space:]' || true)"
    fi
    local lxc_ver=""
    lxc_ver="$("${timeout_cmd[@]}" pct exec "$CTID" -- nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -n1 | tr -d '[:space:]' || true)"
    if [[ -z "$host_ver" || -z "$lxc_ver" ]]; then
      SMOKE_GPU_VER="SKIP (could not read a driver version)"
    elif [[ "$host_ver" == "$lxc_ver" ]]; then
      SMOKE_GPU_VER="PASS (host ${host_ver} = LXC ${lxc_ver})"
      log_info "Smoke test: NVIDIA driver version matches (host ${host_ver} = LXC ${lxc_ver})."
    else
      SMOKE_GPU_VER="WARN: driver version mismatch (host ${host_ver}, LXC ${lxc_ver})"
      log_warn "Smoke test: NVIDIA driver version mismatch (host ${host_ver}, LXC ${lxc_ver}) — the LXC userspace was installed for the host driver at provision time; re-provision or align the host driver."
    fi
  else
    SMOKE_GPU_VER="SKIP (not NVIDIA)"
  fi
  # Setup Portal responds on :8088 (from the host). The stack starts
  # automatically after provisioning (auto-start is on by default), so a
  # WARN here means it is still starting; with --no-aio-up a WARN is
  # expected until the first manual `docker compose up -d`.
  if ! command -v curl >/dev/null 2>&1; then
    SMOKE_PORTAL="SKIP (curl not found)"
  elif [[ -z "$lxc_ip" || "$lxc_ip" == "<lxc-ip>" ]]; then
    SMOKE_PORTAL="SKIP (LXC IP unknown)"
  else
    # The portal container needs a few seconds after `docker compose up -d`
    # returns, so retry briefly when the stack was auto-started instead of
    # warning on a healthy-but-slow first boot. No retry with --no-aio-up:
    # a WARN there is expected until the first manual start.
    local portal_code="" portal_attempts=1
    (( AIO_UP )) && portal_attempts=3
    local attempt=0
    for (( attempt = 1; attempt <= portal_attempts; attempt++ )); do
      portal_code="$(curl -fsS -o /dev/null -w '%{http_code}' --max-time 5 "$portal_url" 2>/dev/null || true)"
      [[ "$portal_code" == "200" ]] && break
      (( attempt < portal_attempts )) && sleep 10
    done
    if [[ "$portal_code" == "200" ]]; then
      SMOKE_PORTAL="PASS (HTTP 200)"
      log_info "Smoke test: Setup Portal responds on ${portal_url} (HTTP 200)."
    else
      SMOKE_PORTAL="WARN: no response on :8088 (stack may still be starting or not deployed yet)"
      log_warn "Smoke test: Setup Portal did not respond on ${portal_url} (HTTP ${portal_code:-none}); the stack may still be starting, or is not deployed yet."
    fi
  fi
}

print_post_install_cheat_sheet() {
  local lxc_ip="" docktun_port="" zc_active="" setup_token=""
  lxc_ip="$(resolve_ct_display_ip "$CTID")"
  docktun_port="$(detect_ct_docktun_port "$CTID")"
  zc_active="$(detect_ct_zeroconf_active "$CTID")"
  if [[ "${DRY_RUN}" != "1" ]] && command -v pct >/dev/null 2>&1; then
    if [[ -z "$DOCKTUN_ADMIN_PASSWORD" && "$TEMPLATE_HYGIENE" != "1" ]]; then
      setup_token="$(pct exec "$CTID" -- docker exec docktun sh -c 'cat /app/data/setup.token 2>/dev/null' 2>/dev/null || true)"
    fi
  fi

  local mdns_suffix=""
  if [[ "$zc_active" == "1" ]]; then
    mdns_suffix="  (mDNS: http://docktun.local)"
  elif [[ "${EFFECTIVE_ZEROCONF_FALLBACK:-}" == "port80" ]]; then
    mdns_suffix="  (mDNS skipped: port 80 in use)"
  elif (( WITH_ZEROCONF )); then
    mdns_suffix="  (mDNS disabled in compose)"
  fi

  local aio_dir="${DOCKTUN_DIR}/projects/aiostreams"
  local gpu_line=""
  if (( DO_NVIDIA || DO_INTEL || DO_AMD )); then
    local -a gpu_on=()
    (( DO_NVIDIA )) && gpu_on+=("nvidia")
    (( DO_INTEL )) && gpu_on+=("intel")
    (( DO_AMD )) && gpu_on+=("amd")
    gpu_line="${gpu_on[*]} (passthrough on)"
    if (( GPU_DRIVER_DEGRADED )); then
      if [[ -n "$HOST_NVIDIA_DRIVER_VERSION" ]]; then
        gpu_line+=" — NVIDIA OFF (driver ${HOST_NVIDIA_DRIVER_VERSION} has no matching userspace — update the host driver and re-run with --gpu nvidia to enable it)"
      else
        gpu_line+=" — NVIDIA OFF (no NVIDIA driver version could be read — install/load the host driver and re-run with --gpu nvidia to enable it)"
      fi
    fi
  elif (( GPU_DRIVER_DEGRADED )); then
    if [[ -n "$HOST_NVIDIA_DRIVER_VERSION" ]]; then
      gpu_line="OFF (driver ${HOST_NVIDIA_DRIVER_VERSION} has no matching userspace — update the host driver and re-run with --gpu nvidia to enable it)"
    else
      gpu_line="OFF (no NVIDIA driver version could be read — install/load the host driver and re-run with --gpu nvidia to enable it)"
    fi
  else
    gpu_line="none (CPU-only)"
  fi
  printf '\n%s=== Post-Install Cheat Sheet (CT %s / %s) ===%s\n' "${_CLR_BOLD}${_CLR_GREEN}" "$CTID" "$HOSTNAME" "${_CLR_RESET}"
  printf '  SSH Access        : ssh %s@%s\n' "$ADMIN_USER" "$lxc_ip"
  printf '  Proxmox Console   : pct enter %s\n' "$CTID"
  if (( CONSOLE_PASSWORD_SET )); then
    printf '  Console Auth      : password set for '\''root'\'' and '\''%s'\''\n' "$ADMIN_USER"
  fi
  if (( TEMPLATE_HYGIENE )); then
    printf '  DockTun (Template): Stopped & stripped for cloning (auto-starts on clone first boot via docktun-firstboot.service)\n'
    printf '  Clone Dashboard   : http://<clone-ip>:%s%s\n' "$docktun_port" "$mdns_suffix"
    printf '  Clone Setup Token : Run on booted clone: docker exec docktun cat /app/data/setup.token\n'
    printf '  Security Note     : "%s" is in the docker group (root-equivalent on this LXC).\n' "$ADMIN_USER"
    printf '  GPU               : %s\n' "$gpu_line"
    printf '  AIOStreams Setup  :\n'
    printf '    1. On booted clone: .env.generated is auto-created with unique secrets; run: cd %s && cp -n .env.generated .env && chmod 0600 .env (or use compose.setup.yml env-init)\n' "$aio_dir"
    printf '    2. Deploy via DockTun UI (/opt/projects/aiostreams) or docker compose up -d\n'
    printf '    3. Verify on booted clone: %s/check-readiness.sh\n' "$aio_dir"
    printf '    4. Reverse proxy & directory guide: %s/nginx-proxy-streaming.conf.example (https://%s) | %s/README.md\n' "$aio_dir" "$AIO_DOMAIN" "$aio_dir"
    printf '  Template Convert  : pct stop %s && pct template %s\n' "$CTID" "$CTID"
  else
    printf '  DockTun Dashboard : http://%s:%s%s\n' "$lxc_ip" "$docktun_port" "$mdns_suffix"
    if [[ -n "$DOCKTUN_ADMIN_PASSWORD" ]]; then
      printf '  DockTun Auth      : pre-seeded username "%s"\n' "${DOCKTUN_ADMIN_USER:-admin}"
    elif [[ -n "$setup_token" ]]; then
      printf '  DockTun Token     : %s\n' "$setup_token"
    else
      printf '  DockTun Token     : pct exec %s -- docker exec docktun cat /app/data/setup.token\n' "$CTID"
    fi
    printf '  Security Note     : "%s" is in the docker group (root-equivalent on this LXC).\n' "$ADMIN_USER"
    printf '  GPU               : %s\n' "$gpu_line"
    printf '  AIOStreams Setup  :\n'
    printf '    1. pct exec %s -- bash -lc '\''cd %s && if [ -f compose.setup.yml ]; then SETUP_UID="$(id -u)" SETUP_GID="$(id -g)" docker compose -f compose.setup.yml --profile setup run --rm env-init; else cp -n .env.generated .env && chmod 0600 .env; fi'\''\n' "$CTID" "$aio_dir"
    printf '    2. Deploy via DockTun UI (/opt/projects/aiostreams) or docker compose up -d\n'
    printf '    3. Re-verify anytime: pct exec %s -- %s/check-readiness.sh\n' "$CTID" "$aio_dir"
    printf '    4. Reverse proxy & directory guide: %s/nginx-proxy-streaming.conf.example (https://%s) | %s/README.md\n' "$aio_dir" "$AIO_DOMAIN" "$aio_dir"
    printf '  Watchdog          : aio-watchdog.service (systemctl status aio-watchdog inside the LXC)\n'
    printf '  Disk watch        : aio-disk-watch.timer, hourly (alerts at 85%%/95%% via DISCORD_WEBHOOK_URL; quiet when unset)\n'
    (( AIO_BACKUP )) && printf '  Backups           : daily aio-backup.timer (archives in %s/backups, 7-day retention)\n' "$aio_dir"
    if (( AIO_UP )); then
      case "${AIO_UP_RESULT:-}" in
        ran) printf '  Auto-start        : on (docker compose up -d ran after provisioning)\n' ;;
        skipped-no-compose) printf '  Auto-start        : skipped (no compose file found in %s)\n' "$aio_dir" ;;
        skipped-env-init) printf '  Auto-start        : skipped (env-init failed inside %s)\n' "$aio_dir" ;;
        skipped-no-env) printf '  Auto-start        : skipped (no .env, compose.setup.yml or .env.generated found)\n' ;;
        failed) printf '  Auto-start        : failed (docker compose up -d failed; check compose logs inside CT %s)\n' "$CTID" ;;
        *) printf '  Auto-start        : on (finished without compose start status)\n' ;;
      esac
    else
      printf '  Auto-start        : off (--no-aio-up; start the stack with: docker compose up -d inside %s)\n' "$aio_dir"
    fi
    [[ -n "$AIO_ENV_FILE" ]] && printf '  Keys file         : %s was merged into the project .env (keys: %s) — remove it from the host if you no longer need it there.\n' "$AIO_ENV_FILE" "${AIO_ENV_FILE_KEYS:-?}"
    if [[ -n "$AIO_INDEXERS_FILE" ]]; then
      printf '  Indexers file     : %s (%s) — apply: %s\n' "$AIO_INDEXERS_FILE" "${AIO_INDEXERS_SUMMARY:-?}" "$AIO_INDEXERS_APPLY_RESULT"
    fi
    [[ -n "$DOCKER_DATA_DIR" ]] && printf '  Docker data root  : %s\n' "$DOCKER_DATA_DIR"
  fi
  printf '  Smoke test        : warn-only (a WARN never fails provisioning)\n'
  printf '    docker          : %s\n' "${SMOKE_DOCKER}"
  printf '    gpu             : %s\n' "${SMOKE_GPU}"
  printf '    gpu driver      : %s\n' "${SMOKE_GPU_VER}"
  printf '    portal          : %s\n' "${SMOKE_PORTAL}"
  printf '%s=====================================================%s\n\n' "${_CLR_BOLD}${_CLR_GREEN}" "${_CLR_RESET}"
}

create_and_provision_lxc() {
  preflight_host_checks
  check_host_storage_and_bridge
  resolve_template

  local features="keyctl=1,nesting=1"
  (( WITH_FUSE )) && features="${features},fuse=1"

  local net0="name=eth0,bridge=${BRIDGE},firewall=1,ip=${IP_ADDR},type=veth"
  if [[ "${IP_ADDR,,}" != "dhcp" && -n "$GW_ADDR" ]]; then
    net0="${net0},gw=${GW_ADDR}"
  fi
  [[ -n "$VLAN_TAG" ]] && net0="${net0},tag=${VLAN_TAG}"
  [[ -n "$MTU_BYTES" ]] && net0="${net0},mtu=${MTU_BYTES}"

  local tags="media;docker;docktun"
  if (( DO_NVIDIA || DO_INTEL || DO_AMD )); then
    tags="${tags};gpu"
  fi

  local -a create_cmd=(
    pct create "$CTID" "$LXC_TEMPLATE"
    --unprivileged 1
    --arch amd64
    --ostype "$LXC_OSTYPE"
    --hostname "$HOSTNAME"
    --cores "$CORES"
    --memory "$MEMORY"
    --swap "$SWAP"
    --rootfs "${STORAGE}:${DISK}"
    --features "$features"
    --onboot 1
    --net0 "$net0"
    --tags "$tags"
  )
  [[ -n "$STARTUP_SPEC" ]] && create_cmd+=(--startup "$STARTUP_SPEC")
  [[ -n "$DNS_ADDR" ]] && create_cmd+=(--nameserver "$DNS_ADDR")
  [[ -n "$SSH_PUBKEY_FILE" ]] && create_cmd+=(--ssh-public-keys "$SSH_PUBKEY_FILE")

  log_info "Creating unprivileged LXC ${CTID} (${HOSTNAME}, ${OS_CHOICE})..."
  run_cmd "${create_cmd[@]}"
  if [[ "${DRY_RUN}" != "1" ]]; then
    CREATED_CTID="$CTID"
    PROVISION_SUCCEEDED=0
  fi

  if (( ALLOW_UNCONFINED_APPARMOR )); then
    log_warn "Applying opt-in --allow-unconfined-apparmor (lxc.apparmor.profile: unconfined) to CT ${CTID}."
    append_lxc_conf_lines "lxc.apparmor.profile: unconfined"
  fi

  if [[ -n "$MEDIA_DIR" ]]; then
    local media_existed=0
    [[ -d "$MEDIA_DIR" ]] && media_existed=1
    if (( ! media_existed )); then
      log_warn "Host --media-dir '${MEDIA_DIR}' does not exist yet (if this is an external/NAS mount, verify it is mounted so mkdir does not write onto the Proxmox rootfs)."
    fi
    if (( ! media_existed )) || (( CHOWN_MEDIA_DIR )); then
      log_info "Preparing host media directory ${MEDIA_DIR} (owner 101000:101000 -> LXC ${ADMIN_USER} UID 1000)..."
      run_cmd mkdir -p "$MEDIA_DIR"
      if ! run_cmd chown 101000:101000 "$MEDIA_DIR"; then
        log_warn "Could not chown 101000:101000 ${MEDIA_DIR} (e.g. root_squash NFS/CIFS); continuing with existing ownership."
      fi
      if ! run_cmd chmod 0775 "$MEDIA_DIR"; then
        log_warn "Could not chmod 0775 ${MEDIA_DIR}; continuing with existing permissions."
      fi
    else
      log_info "Using existing host media directory ${MEDIA_DIR} (preserving existing ownership/permissions; pass --chown-media-dir to chown 101000:101000)."
    fi
    run_cmd pct set "$CTID" "--mp${MP_IDX}" "${MEDIA_DIR},mp=/mnt/media"
    MP_IDX=$((MP_IDX + 1))
  fi

  if (( ${#EXTRA_MOUNTS[@]} > 0 )); then
    local mnt="" host_p="" ct_p="" norm_ct=""
    for mnt in "${EXTRA_MOUNTS[@]}"; do
      host_p="${mnt%%:*}"
      ct_p="${mnt#*:}"
      norm_ct="$(normalize_mount_target "$ct_p")"
      if [[ ! -d "$host_p" ]]; then
        log_warn "Host --mount path '${host_p}' does not exist yet (if this is an external/NAS mount, verify it is mounted before creating directories)."
        run_cmd mkdir -p "$host_p"
      fi
      run_cmd pct set "$CTID" "--mp${MP_IDX}" "${host_p},mp=${norm_ct}"
      MP_IDX=$((MP_IDX + 1))
    done
  fi

  configure_tun_device

  if (( DO_NVIDIA )); then
    configure_nvidia_passthrough
  fi
  if (( WITH_WOLF_INPUT )); then
    configure_wolf_input_passthrough
  fi

  log_info "Starting LXC ${CTID}..."
  run_cmd pct start "$CTID"
  wait_lxc_systemd_ready

  POST_BOOT_DEV_ADDED=0
  configure_dri_and_kfd_after_boot 0
  configure_wolf_input_after_boot 0
  if (( POST_BOOT_DEV_ADDED )) && [[ "${DRY_RUN}" != "1" ]]; then
    log_info "Restarting LXC ${CTID} to activate Proxmox dev[n] device nodes..."
    run_cmd pct reboot "$CTID"
    wait_lxc_systemd_ready
  fi

  wait_lxc_net_ready
  stream_lxc_payload

  if [[ "${DRY_RUN}" != "1" ]]; then
    PROVISION_SUCCEEDED=1
  fi
  run_post_provision_smoke_test
  update_lxc_notes

  if (( TEMPLATE_HYGIENE )); then
    log_warn "Template hygiene applied. To convert CT ${CTID} into a template: pct stop ${CTID} && pct template ${CTID}"
  fi

  print_post_install_cheat_sheet
  log_success "LXC ${CTID} (${HOSTNAME}) created and provisioned successfully."
}

derive_gpu_from_pct_config() {
  local cfg=""
  cfg="$(strip_pct_snapshots "$1")"
  DO_NVIDIA=0
  DO_INTEL=0
  DO_AMD=0
  GPUS_RESOLVED=1

  if grep -qE '/dev/nvidia|nvidia-lxc-prestart' <<< "$cfg"; then
    DO_NVIDIA=1
  fi
  if grep -qE '/dev/kfd' <<< "$cfg"; then
    DO_AMD=1
  fi
  if grep -qE '/dev/dri' <<< "$cfg"; then
    local dri_node="" vendor="" found_dri_vendor=0 pci_bypath=""
    while IFS= read -r dri_node; do
      dri_node="$(basename "$dri_node")"
      if [[ -r "/sys/class/drm/${dri_node}/device/vendor" ]]; then
        vendor="$(tr -d '[:space:]' < "/sys/class/drm/${dri_node}/device/vendor" 2>/dev/null || true)"
        case "${vendor,,}" in
          0x8086) DO_INTEL=1; found_dri_vendor=1 ;;
          0x1002) DO_AMD=1; found_dri_vendor=1 ;;
          0x10de) found_dri_vendor=1 ;;
        esac
      fi
    done < <(grep -oE '/dev/dri/(renderD[0-9]+|card[0-9]+)' <<< "$cfg" || true)
    while IFS= read -r pci_bypath; do
      [[ "$pci_bypath" =~ pci-([0-9a-fA-F:.]+)-(render|card) ]] || continue
      local slot="${BASH_REMATCH[1],,}"
      if [[ -r "/sys/bus/pci/devices/${slot}/vendor" ]]; then
        vendor="$(tr -d '[:space:]' < "/sys/bus/pci/devices/${slot}/vendor" 2>/dev/null || true)"
        case "${vendor,,}" in
          0x8086) DO_INTEL=1; found_dri_vendor=1 ;;
          0x1002) DO_AMD=1; found_dri_vendor=1 ;;
          0x10de) found_dri_vendor=1 ;;
        esac
      fi
    done < <(grep -oE 'pci-[0-9a-fA-F:.]+-(render|card)' <<< "$cfg" || true)
    if (( ! found_dri_vendor && ! DO_NVIDIA )); then
      DO_INTEL="$DETECTED_INTEL"
      DO_AMD="$DETECTED_AMD"
      if (( ! DO_INTEL && ! DO_AMD )); then
        DO_INTEL=1
        DO_AMD=1
      fi
    fi
  fi
}

run_provision_only() {
  log_info "Running --provision-only for existing LXC ${CTID}..."
  if [[ "${DRY_RUN}" != "1" ]]; then
    if ! command -v pct >/dev/null 2>&1; then
      die "'pct' command not found; --provision-only must be run on a Proxmox VE host."
    fi
    local status_out=""
    status_out="$(pct status "$CTID" 2>/dev/null || true)"
    [[ -n "$status_out" ]] || die "CTID ${CTID} does not exist in Proxmox."
    local cfg=""
    cfg="$(strip_pct_snapshots "$(pct config "$CTID" 2>/dev/null || true)")"
    if ! grep -qE '^unprivileged:[[:space:]]*1$' <<< "$cfg"; then
      die "CTID ${CTID} is not an unprivileged LXC (unprivileged: 1 required); refusing to provision."
    fi
    sync_pct_indices_from_config "$cfg"
    if [[ "$GPU_MODE" == "auto" ]]; then
      derive_gpu_from_pct_config "$cfg"
      log_info "Derived GPU mode from CT ${CTID} config: $(resolve_stream_gpu_mode)"
    fi
    if (( GPU_DRIVER_DEGRADED )); then
      DO_NVIDIA=0
      log_warn "GPU driver mismatch: re-provisioning without NVIDIA passthrough (CPU-only; see the validation warning above)."
    fi
    if (( DO_NVIDIA )) && [[ ! -r "${HOST_NVIDIA_PROC_VERSION_FILE:-/proc/driver/nvidia/version}" ]]; then
      die "NVIDIA host kernel driver is not active (/proc/driver/nvidia/version is unreadable); reboot the Proxmox host before provisioning an NVIDIA LXC."
    fi
    local cfg_hostname=""
    cfg_hostname="$(awk -F': ' '/^hostname:/ {print $2; exit}' <<< "$cfg" || true)"
    [[ -n "$cfg_hostname" ]] && HOSTNAME="$cfg_hostname"
    if [[ "$status_out" != *"running"* ]]; then
      log_info "Starting LXC ${CTID}..."
      run_cmd pct start "$CTID"
      wait_lxc_systemd_ready
    fi
  else
    log_info "[DRY-RUN] Would verify CTID ${CTID} exists and is unprivileged, derive GPU mode from pct config, ensure running, and stream payload"
  fi

  wait_lxc_net_ready
  stream_lxc_payload
  run_post_provision_smoke_test
  update_lxc_notes
  print_post_install_cheat_sheet
  log_success "LXC ${CTID} re-provisioned successfully."
}

run_doctor_mode() {
  log_info "Running --doctor health inspection on LXC ${CTID}..."
  if [[ "${DRY_RUN}" == "1" ]]; then
    log_info "[DRY-RUN] Would inspect 'pct config ${CTID}' (unprivileged, keyctl, nesting, TUN, GPU), check inner /dev/net/tun & GPU/input permissions, run ${DOCKTUN_DIR}/projects/aiostreams/check-readiness.sh (incl. stack HTTP endpoints AIOStreams :3001, AIOMetadata :4005, portal :8088), and detect actual DockTun port"
    return 0
  fi

  command -v pct >/dev/null 2>&1 || die "'pct' command not found; --doctor must be run on a Proxmox VE host."
  local status_out="" cfg=""
  status_out="$(pct status "$CTID" 2>/dev/null || true)"
  [[ -n "$status_out" ]] || die "CTID ${CTID} does not exist in Proxmox."
  cfg="$(strip_pct_snapshots "$(pct config "$CTID" 2>/dev/null || true)")"

  local doc_fail=0
  if grep -qE '^unprivileged:[[:space:]]*1$' <<< "$cfg"; then
    log_success "CT ${CTID} is unprivileged (unprivileged: 1)"
  else
    log_error "CT ${CTID} is NOT unprivileged!"
    doc_fail=1
  fi
  if grep -qE '^features:.*nesting=1' <<< "$cfg" && grep -qE '^features:.*keyctl=1' <<< "$cfg"; then
    log_success "CT ${CTID} features include nesting=1 and keyctl=1"
  else
    log_warn "CT ${CTID} features may be missing nesting=1 or keyctl=1"
  fi
  if grep -qE '/dev/net/tun' <<< "$cfg"; then
    log_success "CT ${CTID} configures /dev/net/tun"
  else
    log_warn "CT ${CTID} config has no /dev/net/tun entry"
  fi
  if grep -qE '(/dev/dri|/dev/nvidia|/dev/kfd)' <<< "$cfg"; then
    log_success "CT ${CTID} config includes GPU device entries"
  else
    log_info "CT ${CTID} config has no GPU device entries"
  fi

  if [[ "$status_out" != *"running"* ]]; then
    log_warn "CT ${CTID} is not running (${status_out}); skipping live inner checks."
    (( doc_fail == 0 )) || exit 1
    return 0
  fi

  if pct exec "$CTID" -- test -c /dev/net/tun 2>/dev/null; then
    log_success "Inner /dev/net/tun character device is present"
  else
    log_warn "Inner /dev/net/tun character device is missing or inaccessible"
  fi

  local dev_perm_out=""
  dev_perm_out="$(pct exec "$CTID" -- bash -c '
    for p in /dev/dri/renderD* /dev/dri/card* /dev/nvidia* /dev/nvidia-caps/nvidia-cap* /dev/kfd /dev/uinput /dev/uhid /dev/input/event* /dev/input/js*; do
      [[ -e "$p" && ! -d "$p" ]] || continue
      stat -c "%n mode=%a owner=%u:%g (%U:%G)" "$p" 2>/dev/null || true
    done
  ' 2>/dev/null || true)"
  if [[ -n "$dev_perm_out" ]]; then
    if grep -qE 'mode=[0-7]*[0-5][[:space:]]+(owner=(65534:[0-9]+|[0-9]+:65534)|\(nobody:nogroup\))' <<< "$dev_perm_out"; then
      log_warn "Some inner GPU/input device nodes appear as nobody:nogroup (65534:65534) or unmapped (65534) without world-rw (0666):"
      while IFS= read -r dline; do
        if grep -qE 'mode=[0-7]*[0-5][[:space:]]+(owner=(65534:[0-9]+|[0-9]+:65534)|\(nobody:nogroup\))' <<< "$dline"; then
          log_warn "  ${dline}"
        fi
      done <<< "$dev_perm_out"
    elif grep -qE 'owner=(65534:[0-9]+|[0-9]+:65534)|\(nobody:nogroup\)' <<< "$dev_perm_out"; then
      log_success "Inner GPU/input device node ownership OK (unmapped nodes have world-rw 0666/0777 access)"
    else
      log_success "Inner GPU/input device node ownership OK (no nobody:nogroup mapping errors)"
    fi
  fi

  local readiness_script="${DOCKTUN_DIR}/projects/aiostreams/check-readiness.sh"
  if pct exec "$CTID" -- test -x "$readiness_script" 2>/dev/null; then
    pct exec "$CTID" -- "$readiness_script" || doc_fail=1
  else
    log_warn "${readiness_script} not found inside CT ${CTID}; running basic checks..."
    local ufw_out=""
    ufw_out="$(pct exec "$CTID" -- ufw status 2>/dev/null || true)"
    if grep -qi 'Status:[[:space:]]*active' <<< "$ufw_out"; then
      log_success "UFW firewall is active inside CT ${CTID}"
    else
      log_warn "UFW firewall is not active inside CT ${CTID}"
      doc_fail=1
    fi
    pct exec "$CTID" -- iptables -S DOCKER-USER || doc_fail=1
    if pct exec "$CTID" -- grep -q '^# BEGIN DOCKTUN DOCKER-USER$' /etc/ufw/after6.rules 2>/dev/null && \
       pct exec "$CTID" -- ip6tables -L -n >/dev/null 2>&1; then
      pct exec "$CTID" -- ip6tables -S DOCKER-USER || doc_fail=1
    fi
    pct exec "$CTID" -- docker exec docktun curl -fsS http://127.0.0.1:3001/healthz >/dev/null || doc_fail=1
    # Stack HTTP endpoints (the same three check-readiness.sh probes, run
    # directly when the readiness script is missing). Warn-only: unlike
    # DockTun, the stack may legitimately not be deployed yet.
    local ep_name="" ep_url="" ep_codes="" ep_code=""
    for ep in "AIOStreams|http://127.0.0.1:3001/api/v1/status|200 401" "AIOMetadata|http://127.0.0.1:4005/health/live|200" "Setup Portal|http://127.0.0.1:8088/|200"; do
      ep_name="${ep%%|*}"; ep_url="${ep#*|}"; ep_url="${ep_url%%|*}"; ep_codes="${ep##*|}"
      ep_code="$(pct exec "$CTID" -- curl -s -o /dev/null -w '%{http_code}' --max-time 2 "$ep_url" 2>/dev/null || true)"
      case " $ep_codes " in
        *" $ep_code "*) log_success "${ep_name} endpoint ${ep_url} responded HTTP ${ep_code}" ;;
        *) log_warn "${ep_name} endpoint ${ep_url} did not respond (HTTP ${ep_code:-000}; stack may not be deployed yet)" ;;
      esac
    done
  fi

  local lxc_ip="" actual_port="" zc_active=""
  lxc_ip="$(detect_ct_eth0_ip "$CTID")"
  actual_port="$(detect_ct_docktun_port "$CTID")"
  zc_active="$(detect_ct_zeroconf_active "$CTID")"
  if [[ -n "$lxc_ip" ]]; then
    log_info "Reachable DockTun URL: http://${lxc_ip}:${actual_port}"
  fi
  if [[ "$zc_active" == "1" ]]; then
    log_info "DockTun ZeroConf mDNS: active (http://docktun.local)"
  else
    log_info "DockTun ZeroConf mDNS: inactive"
  fi
  (( doc_fail == 0 )) || exit 1
  log_success "Doctor check completed cleanly for CT ${CTID}."
}

# Print 'ctid|status|name|tags|cfg_ip' lines for all docktun-tagged Proxmox LXCs.
find_docktun_lxcs() {
  command -v pct >/dev/null 2>&1 || return 0
  local list_out=""
  list_out="$(pct list 2>/dev/null || true)"
  [[ -n "$list_out" ]] || return 0
  local vmid="" status="" name="" cfg="" tags="" cfg_ip=""
  while read -r vmid status _; do
    [[ "$vmid" =~ ^[0-9]+$ ]] || continue
    cfg="$(strip_pct_snapshots "$(pct config "$vmid" 2>/dev/null || true)")"
    tags="$(awk -F': ' '/^tags:/ {print $2; exit}' <<< "$cfg" || true)"
    if ! grep -qE '(^|[;,[:space:]])docktun([;,[:space:]]|$)' <<< "$tags"; then
      continue
    fi
    name="$(awk -F': ' '/^hostname:/ {print $2; exit}' <<< "$cfg" || true)"
    cfg_ip="$(sed -nE 's/^net0:.*ip=([^,]+).*/\1/p' <<< "$cfg" | head -n1 || true)"
    printf '%s|%s|%s|%s|%s\n' "$vmid" "$status" "${name:-unknown}" "$tags" "${cfg_ip:-dhcp}"
  done < <(awk 'NR>1 {print $1, $2}' <<< "$list_out")
}

run_list_mode() {
  if [[ "${DRY_RUN}" == "1" ]]; then
    log_info "[DRY-RUN] Would list docktun-tagged Proxmox LXCs via 'pct list' and 'pct config'"
    return 0
  fi
  command -v pct >/dev/null 2>&1 || die "'pct' command not found; --list must be run on a Proxmox VE host."

  local list_out=""
  list_out="$(pct list 2>/dev/null || true)"
  if [[ -z "$list_out" ]]; then
    log_info "No Proxmox LXCs found."
    return 0
  fi

  local entries=""
  entries="$(find_docktun_lxcs)"
  printf '%-8s %-10s %-20s %-18s %s\n' "CTID" "STATUS" "NAME" "IP" "TAGS"
  local vmid="" status="" name="" tags="" cfg_ip="" ip="" found=0
  while IFS='|' read -r vmid status name tags cfg_ip; do
    [[ -n "$vmid" ]] || continue
    found=1
    if [[ "$status" == "running" ]]; then
      ip="$(detect_ct_eth0_ip "$vmid")"
    else
      ip=""
    fi
    [[ -n "$ip" ]] || ip="$cfg_ip"
    printf '%-8s %-10s %-20s %-18s %s\n' "$vmid" "$status" "${name:-unknown}" "${ip:-dhcp}" "$tags"
  done <<< "$entries"

  if (( ! found )); then
    log_info "No docktun-tagged LXCs found."
  fi
  return 0
}

# Print the storage name holding a CT's rootfs (from `pct config`), or nothing.
ct_rootfs_storage() {
  local ctid="$1"
  pct config "$ctid" 2>/dev/null | awk -F': ' '/^rootfs:/ {split($2, p, ":"); print p[1]; exit}' || true
}

# LXC snapshots work on ZFS, LVM-thin, Ceph RBD and BTRFS. They do NOT work
# on dir, NFS, CIFS, thick LVM or iSCSI-backed storage.
storage_supports_lxc_snapshot() {
  local storage="$1"
  [[ -n "$storage" ]] || return 1
  local stype=""
  if command -v pvesm >/dev/null 2>&1; then
    stype="$(pvesm status 2>/dev/null | awk -v s="$storage" 'NR>1 && $1 == s {print $2; exit}' || true)"
  fi
  case "$stype" in
    zfspool|lvmthin|rbd|btrfs) return 0 ;;
    *) return 1 ;;
  esac
}

# Verify a downloaded script against its published .sha256 file.
# Exits 0 on match, 1 on mismatch or missing entry (main() propagates it).
# Latest proxmox-lxc-v* release tag of the AIOStreams-All-Local repo (GitHub releases
# API, newest first). Prints the tag (e.g. proxmox-lxc-v1.1.0) or nothing.
# Returns 1 when the API cannot be reached or no such release exists.
# Unauthenticated API calls are rate-limited to 60/hour — fine for a
# manual check.
latest_proxmox_lxc_release_tag() {
  local timeout_sec="${1:-10}"
  local api_url="https://api.github.com/repos/${UPDATE_REPO}/releases?per_page=30"
  local body=""
  command -v curl >/dev/null 2>&1 || return 1
  body="$(curl -fsSL --proto '=https' --max-time "$timeout_sec" "$api_url" 2>/dev/null || true)"
  [[ -n "$body" ]] || return 1
  local tag=""
  tag="$(grep -o '"tag_name": *"proxmox-lxc-v[0-9][^"]*"' <<< "$body" 2>/dev/null | sed 's/.*"proxmox-lxc-v//; s/"//' | sort -V | tail -n1 || true)"
  [[ -n "$tag" ]] || return 1
  printf 'proxmox-lxc-v%s\n' "$tag"
}

# --check-update: compare SCRIPT_VERSION with the latest proxmox-lxc-v*
# release. Never dies on failure (offline / API error only warns) and
# always exits 0 — it is a check, not a gate.
run_check_update_mode() {
  local latest=""
  latest="$(latest_proxmox_lxc_release_tag || true)"
  if [[ -z "$latest" ]]; then
    log_warn "Could not reach the GitHub releases API for ${UPDATE_REPO} (offline or rate-limited); cannot check for updates."
    log_info "Current version: proxmox-lxc.sh ${SCRIPT_VERSION}."
    return 0
  fi
  local latest_ver="${latest#proxmox-lxc-v}"
  if [[ "$latest_ver" == "$SCRIPT_VERSION" ]]; then
    log_success "Up to date: proxmox-lxc.sh ${SCRIPT_VERSION} is the latest release (${latest})."
  elif [[ "$(printf '%s\n%s\n' "$SCRIPT_VERSION" "$latest_ver" | sort -V | tail -n1)" == "$latest_ver" ]]; then
    log_info "Update available: latest release is ${latest}, you are on ${SCRIPT_VERSION}."
    log_info "Run 'bash proxmox-lxc.sh --self-update' to update (checksum-verified), or download it manually:"
    log_info "  curl -fsSLO https://raw.githubusercontent.com/${UPDATE_REPO}/${latest}/scripts/proxmox-lxc.sh"
  else
    log_info "You are ahead of the latest release: ${SCRIPT_VERSION} vs ${latest} (unreleased development version?)."
  fi
  return 0
}

# --self-update: replace this script file ($0) with the latest
# proxmox-lxc-v* release, verifying the published .sha256 checksum BEFORE
# replacing anything. Dies on download failure, checksum mismatch, or when
# the script was not run from a file (e.g. curl|bash — there is no file to
# replace). The replacement is a same-directory rename (atomic), so the
# running process keeps its own inode.
run_self_update_mode() {
  if [[ "${DRY_RUN}" == "1" ]]; then
    log_info "[DRY-RUN] Would check the latest proxmox-lxc-v* release of ${UPDATE_REPO}, download its proxmox-lxc.sh + proxmox-lxc.sh.sha256, verify the checksum, and replace ${SCRIPT_SOURCE:-$0} with the new version."
    return 0
  fi
  local self_path="${SCRIPT_SOURCE:-$0}"
  [[ -f "$self_path" ]] || die "--self-update needs a script file to replace, but '${self_path}' is not a regular file (were you running via curl|bash? Download the script first, then run --self-update on the file)."
  grep -q '^SCRIPT_VERSION=' "$self_path" || die "--self-update refuses: '${self_path}' does not look like proxmox-lxc.sh (no SCRIPT_VERSION line)."
  local latest=""
  latest="$(latest_proxmox_lxc_release_tag || true)"
  [[ -n "$latest" ]] || die "--self-update could not reach the GitHub releases API for ${UPDATE_REPO} (offline or rate-limited); cannot determine the latest release."
  local latest_ver="${latest#proxmox-lxc-v}"
  if [[ "$latest_ver" == "$SCRIPT_VERSION" ]]; then
    log_success "Already on the latest release: proxmox-lxc.sh ${SCRIPT_VERSION}."
    return 0
  fi
  if [[ "$(printf '%s\n%s\n' "$SCRIPT_VERSION" "$latest_ver" | sort -V | tail -n1)" != "$latest_ver" ]]; then
    log_info "You are ahead of the latest release (${SCRIPT_VERSION} vs ${latest}); --self-update never downgrades."
    return 0
  fi
  local -a sums_cmd=()
  if command -v sha256sum >/dev/null 2>&1; then
    sums_cmd=(sha256sum)
  elif command -v shasum >/dev/null 2>&1; then
    sums_cmd=(shasum -a 256)
  else
    die "--self-update needs sha256sum or shasum to verify the download."
  fi
  local self_dir="" tmp_dir=""
  self_dir="$(dirname -- "$self_path")"
  host_mktemp tmp_dir -d "${self_dir}/.self-update.XXXXXX" || die "Could not create a temporary directory next to ${self_path}."
  log_info "Downloading ${latest} (current ${SCRIPT_VERSION})..."
  if ! curl -fsSL --proto '=https' --max-time 60 -o "${tmp_dir}/proxmox-lxc.sh" "https://raw.githubusercontent.com/${UPDATE_REPO}/${latest}/scripts/proxmox-lxc.sh" 2>/dev/null; then
    rm -rf -- "$tmp_dir"
    die "--self-update failed to download proxmox-lxc.sh for ${latest}."
  fi
  if ! curl -fsSL --proto '=https' --max-time 30 -o "${tmp_dir}/proxmox-lxc.sh.sha256" "https://raw.githubusercontent.com/${UPDATE_REPO}/${latest}/scripts/proxmox-lxc.sh.sha256" 2>/dev/null; then
    rm -rf -- "$tmp_dir"
    die "--self-update failed to download proxmox-lxc.sh.sha256 for ${latest}."
  fi
  # Verify the checksum BEFORE replacing anything (same logic as
  # --verify-checksum).
  local expected="" actual=""
  expected="$(awk '{b=$2; sub(/^\*/, "", b); n=split(b, p, "/"); if (p[n] == "proxmox-lxc.sh") {print $1; exit}}' "${tmp_dir}/proxmox-lxc.sh.sha256" || true)"
  if [[ ! "$expected" =~ ^[[:xdigit:]]{64}$ ]]; then
    rm -rf -- "$tmp_dir"
    die "--self-update: no valid SHA256 checksum entry for 'proxmox-lxc.sh' in the downloaded .sha256 file."
  fi
  expected="${expected,,}"
  actual="$("${sums_cmd[@]}" "${tmp_dir}/proxmox-lxc.sh" | awk '{print $1}')"
  if [[ "$actual" != "$expected" ]]; then
    rm -rf -- "$tmp_dir"
    die "--self-update: checksum MISMATCH for ${latest} (expected ${expected}, got ${actual}); refusing to replace the script."
  fi
  mv -f "${tmp_dir}/proxmox-lxc.sh" "$self_path" || { rm -rf -- "$tmp_dir"; die "--self-update could not replace ${self_path}."; }
  chmod +x "$self_path" || true
  rm -rf -- "$tmp_dir" || true
  local new_ver=""
  new_ver="$(grep -m1 '^SCRIPT_VERSION=' "$self_path" | sed 's/^SCRIPT_VERSION="//; s/"$//' || true)"
  log_success "Updated proxmox-lxc.sh ${SCRIPT_VERSION} -> ${new_ver:-${latest_ver}} (checksum verified)."
}

run_verify_checksum_mode() {
  [[ -f "$VERIFY_SCRIPT" ]] || die "Script file not found: $VERIFY_SCRIPT"
  [[ -f "$VERIFY_SUMS" ]] || die "Checksum file not found: $VERIFY_SUMS"
  local -a sums_cmd=()
  if command -v sha256sum >/dev/null 2>&1; then
    sums_cmd=(sha256sum)
  elif command -v shasum >/dev/null 2>&1; then
    sums_cmd=(shasum -a 256)
  else
    die "Neither sha256sum nor shasum is available to verify the checksum."
  fi
  local script_base="" expected="" actual=""
  script_base="$(basename -- "$VERIFY_SCRIPT")"
  expected="$(awk -v f="$script_base" '{b=$2; sub(/^\*/, "", b); n=split(b, p, "/"); if (p[n] == f) {print $1; exit}}' "$VERIFY_SUMS" || true)"
  if [[ ! "$expected" =~ ^[[:xdigit:]]{64}$ ]]; then
    die "No valid SHA256 checksum entry for '${script_base}' in ${VERIFY_SUMS}"
  fi
  expected="${expected,,}"
  actual="$("${sums_cmd[@]}" "$VERIFY_SCRIPT" | awk '{print $1}')"
  if [[ "$actual" == "$expected" ]]; then
    log_success "Checksum OK: ${VERIFY_SCRIPT} matches ${VERIFY_SUMS} (sha256 ${actual})."
    return 0
  fi
  log_error "Checksum MISMATCH for ${VERIFY_SCRIPT}: expected ${expected}, got ${actual}. Do NOT run it."
  return 1
}

# Grow an existing LXC's root disk (pct resize only grows; --resize-disk
# takes a growth amount like +32G).
run_resize_mode() {
  log_info "Growing LXC ${CTID} root disk by ${RESIZE_SIZE}..."
  if [[ "${DRY_RUN}" == "1" ]]; then
    run_cmd pct resize "$CTID" rootfs "$RESIZE_SIZE"
    return 0
  fi

  command -v pct >/dev/null 2>&1 || die "'pct' command not found; --resize-disk must be run on a Proxmox VE host."
  local status_out=""
  status_out="$(pct status "$CTID" 2>/dev/null || true)"
  [[ -n "$status_out" ]] || die "CTID ${CTID} does not exist in Proxmox."

  if ! pct resize "$CTID" rootfs "$RESIZE_SIZE"; then
    die "Failed to resize LXC ${CTID} root disk by ${RESIZE_SIZE} (storage full, or the storage does not support online growth — stop the container first and retry)."
  fi
  log_success "Resized LXC ${CTID} root disk by ${RESIZE_SIZE}. The filesystem usually grows on next container start; confirm with 'pct exec ${CTID} -- df -h /'."
}

run_destroy_mode() {
  log_info "Destroying LXC ${CTID}..."
  if [[ "${DRY_RUN}" == "1" ]]; then
    log_info "[DRY-RUN] Would take a pre-destroy snapshot 'pre-destroy-<timestamp>' first if the rootfs storage supports LXC snapshots (ZFS/LVM-thin/Ceph/BTRFS); otherwise warn and require explicit confirmation (or --no-snapshot in non-interactive mode)."
    run_cmd pct snapshot "$CTID" "pre-destroy-YYYYMMDD-HHMMSS" --description "Auto snapshot before --destroy"
    run_cmd pct stop "$CTID"
    run_cmd pct unlock "$CTID"
    run_cmd pct destroy "$CTID" --purge
    run_cmd rm -f "/usr/local/libexec/nvidia-lxc-prestart-${CTID}.sh"
    return 0
  fi

  command -v pct >/dev/null 2>&1 || die "'pct' command not found; --destroy must be run on a Proxmox VE host."
  local status_out=""
  status_out="$(pct status "$CTID" 2>/dev/null || true)"
  [[ -n "$status_out" ]] || die "CTID ${CTID} does not exist in Proxmox."

  # Snapshot-before-destroy: take it BEFORE the confirmation prompt, so the
  # user knows whether a rollback exists when they confirm.
  local snap_name="" snap_taken=0 snap_available=0 rootfs_storage=""
  rootfs_storage="$(ct_rootfs_storage "$CTID")"
  if (( NO_SNAPSHOT == 0 )) && storage_supports_lxc_snapshot "$rootfs_storage"; then
    snap_available=1
    snap_name="pre-destroy-$(date +%Y%m%d-%H%M%S)"
    if pct snapshot "$CTID" "$snap_name" --description "Auto snapshot before --destroy" >/dev/null 2>&1; then
      snap_taken=1
      log_success "Pre-destroy snapshot '${snap_name}' taken (storage ${rootfs_storage}). Roll back with: pct rollback ${CTID} ${snap_name}"
    else
      log_warn "Snapshot '${snap_name}' failed on storage '${rootfs_storage}'; proceeding without one."
    fi
  elif (( NO_SNAPSHOT == 0 )); then
    log_warn "Storage '${rootfs_storage:-unknown}' does not support LXC snapshots (needs ZFS/LVM-thin/Ceph/BTRFS); destroying LXC ${CTID} is unrecoverable."
  fi

  local confirm_prompt="Stop and permanently purge LXC ${CTID} and all its data?"
  if (( snap_taken )); then
    confirm_prompt="Stop and permanently purge LXC ${CTID} and all its data? (Snapshot '${snap_name}' exists as a rollback.)"
  elif (( snap_available == 0 )); then
    confirm_prompt="Stop and permanently purge LXC ${CTID} and all its data? (WARNING: no snapshot is possible on this storage — this cannot be undone.)"
  fi

  if [[ "${NON_INTERACTIVE:-0}" != "1" ]]; then
    if ! has_controlling_tty; then
      die "No controlling TTY available for --destroy confirmation; pass -y/--yes."
    fi
    if ! prompt_yn "$confirm_prompt" "n"; then
      die "Aborted by user."
    fi
  elif (( snap_taken == 0 && snap_available == 0 && NO_SNAPSHOT == 0 )); then
    die "Refusing non-interactive destroy of LXC ${CTID} without a snapshot: storage '${rootfs_storage:-unknown}' does not support LXC snapshots. Pass --no-snapshot to confirm you accept unrecoverable destruction."
  fi

  if ! destroy_ct_with_cleanup "$CTID"; then
    die "Failed to destroy LXC ${CTID}."
  fi
  log_success "Destroyed LXC ${CTID} and removed per-CTID NVIDIA prestart hook (if present)."
}

main() {
  trap cleanup EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  ORIG_ARGS=("$@")

  # --config is loaded before parse_args so CLI flags always override it.
  local _arg="" _prev="" _cfg=""
  for _arg in "$@"; do
    if [[ "$_prev" == "--config" ]]; then _cfg="$_arg"; break; fi
    case "$_arg" in
      --config=*) _cfg="${_arg#--config=}" ;;
      --config) _prev="--config" ;;
    esac
  done
  if [[ -n "$_cfg" ]]; then
    load_config_file "$_cfg"
    CONFIG_FILE="$_cfg"
  fi

  parse_args "$@"

  # --verify-checksum needs no root and no Proxmox host; run it first.
  if (( VERIFY_MODE )); then
    run_verify_checksum_mode
    return $?
  fi

  # --check-update / --self-update are standalone modes like
  # --verify-checksum: no root, no Proxmox host, return before validation.
  if (( CHECK_UPDATE_MODE )); then
    run_check_update_mode
    return $?
  fi

  if (( SELF_UPDATE_MODE )); then
    run_self_update_mode
    return $?
  fi

  if [[ "${DRY_RUN}" != "1" ]]; then
    require_root
  elif [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
    log_warn "Running in --dry-run mode as non-root user."
  fi

  validate_early_cli_inputs

  if (( LIST_MODE )); then
    run_list_mode
    return 0
  fi

  if (( DESTROY_MODE )); then
    validate_inputs
    run_destroy_mode
    return 0
  fi

  if (( RESIZE_MODE )); then
    validate_inputs
    run_resize_mode
    return 0
  fi

  if (( DOCTOR_MODE )); then
    validate_inputs
    run_doctor_mode
    return 0
  fi

  auto_detect_defaults
  run_interactive_wizard
  validate_inputs
  wizard_confirm

  if (( RUN_HOST_PREP )); then
    run_host_preparation
  else
    log_info "Skipping Proxmox host preparation (already configured or --skip-host-prep)."
  fi

  if (( HOST_PREP_ONLY )); then
    log_success "Host preparation complete (--host-prep-only)."
    return 0
  fi

  if (( PROVISION_ONLY )); then
    run_provision_only
    return 0
  fi

  if (( DO_NVIDIA )) && [[ "${DRY_RUN}" != "1" && ! -r "${HOST_NVIDIA_PROC_VERSION_FILE:-/proc/driver/nvidia/version}" ]]; then
    log_error "NVIDIA host kernel driver is not active (/proc/driver/nvidia/version is unreadable)."
    log_error "Aborting BEFORE LXC creation/provisioning to avoid leaving an incomplete container."
    log_error "Reboot the Proxmox host ('systemctl reboot') to load the NVIDIA module (and unload nouveau), then re-run this script."
    exit 1
  fi

  create_and_provision_lxc
}

main "$@"
