#!/usr/bin/env bash
# install-proxmox-lxc.sh — one-line installer for proxmox-lxc.sh.
#
# Downloads the pinned release plus its published checksum, verifies the
# checksum BEFORE running anything as root, then runs the verified script
# with your arguments from a private temporary directory. Rerun this
# installer for subsequent runs; no downloaded executable is left behind.
#
# Interactive (default human path — no args starts the wizard, which
# asks for hostname, storage, GPU, bridge, network, domain, repo, backups,
# keys file and indexers file, and can build the indexers file entry by
# entry or open the keys/indexers files in your editor mid-install):
#   curl -fsSL https://raw.githubusercontent.com/oOflyeyesOo/AIOStreams-All-Local/proxmox-lxc-v1.5.1/scripts/install-proxmox-lxc.sh | bash -s --
# Fully automatic (no prompts; the same choices as flags):
#   curl -fsSL https://raw.githubusercontent.com/oOflyeyesOo/AIOStreams-All-Local/proxmox-lxc-v1.5.1/scripts/install-proxmox-lxc.sh | bash -s -- --non-interactive [--gpu nvidia|intel|amd] [--domain ...] [--aio-env-file keys.env] [--aio-indexers-file indexers.json]
# Dry run (preview only):
#   curl -fsSL https://raw.githubusercontent.com/oOflyeyesOo/AIOStreams-All-Local/proxmox-lxc-v1.5.1/scripts/install-proxmox-lxc.sh | bash -s -- --non-interactive --dry-run
#
# Env overrides:
#   PROXMOX_LXC_VERSION  release version, with or without a leading 'v'
#                        (default: v1.5.1)
#   PROXMOX_LXC_REPO     owner/repo to download from
#                        (default: oOflyeyesOo/AIOStreams-All-Local)
set -euo pipefail

REPO="${PROXMOX_LXC_REPO:-oOflyeyesOo/AIOStreams-All-Local}"
VERSION="${PROXMOX_LXC_VERSION:-v1.5.1}"
# Accept the version as "1.1.1", "v1.1.1", or the full tag "proxmox-lxc-v1.1.1".
VERSION="${VERSION#proxmox-lxc-v}"
VERSION="${VERSION#v}"
TAG="proxmox-lxc-v${VERSION}"
BASE="https://raw.githubusercontent.com/${REPO}/${TAG}/scripts"

if [[ "$#" -eq 0 ]]; then
  cat <<EOF
No arguments given — starting the interactive wizard (hostname, GPU,
network, domain, backups, keys file, indexers file). The installer
downloads proxmox-lxc.sh + proxmox-lxc.sh.sha256 for ${TAG}, verifies
the checksum, and then runs the verified script with no arguments.

Fully automatic instead (no prompts; the same choices as flags):
  curl -fsSL ${BASE}/install-proxmox-lxc.sh | bash -s -- --non-interactive [--gpu nvidia|intel|amd] [--domain ...] [--aio-env-file keys.env] [--aio-indexers-file indexers.json]

Preview (dry run, changes nothing):
  curl -fsSL ${BASE}/install-proxmox-lxc.sh | bash -s -- --non-interactive --dry-run
EOF
fi

umask 077
stage_dir="$(mktemp -d "${TMPDIR:-/tmp}/aio-lxc-install.XXXXXXXX")"
trap 'rm -rf -- "$stage_dir"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
script_path="${stage_dir}/proxmox-lxc.sh"
checksum_path="${stage_dir}/proxmox-lxc.sh.sha256"
echo "Downloading proxmox-lxc.sh ${TAG} from ${REPO}..."
curl -fsSL --proto '=https' -o "$script_path" "${BASE}/proxmox-lxc.sh"
curl -fsSL --proto '=https' -o "$checksum_path" "${BASE}/proxmox-lxc.sh.sha256"

echo "Verifying checksum before running anything..."
# Verify with sha256sum HERE, in this trusted installer — never by
# executing the downloaded script's own --verify-checksum handler: a
# tampered download could run code before validation.
sums_tool=""
if command -v sha256sum >/dev/null 2>&1; then
  sums_tool="sha256sum"
elif command -v shasum >/dev/null 2>&1; then
  sums_tool="shasum -a 256"
else
  echo "ERROR: neither sha256sum nor shasum is available to verify the checksum." >&2
  exit 1
fi
expected="$(awk '{b=$2; sub(/^\*/, "", b); n=split(b, p, "/"); if (p[n] == "proxmox-lxc.sh") {print $1; exit}}' "$checksum_path" || true)"
if [[ ! "$expected" =~ ^[[:xdigit:]]{64}$ ]]; then
  echo "ERROR: no checksum entry for 'proxmox-lxc.sh' in proxmox-lxc.sh.sha256 — refusing to run it." >&2
  exit 1
fi
expected="${expected,,}"
actual="$($sums_tool "$script_path" | awk '{print $1}')"
actual="${actual,,}"
if [[ "$actual" != "$expected" ]]; then
  echo "ERROR: checksum MISMATCH for proxmox-lxc.sh ${TAG} (expected ${expected}, got ${actual}) — refusing to run it." >&2
  exit 1
fi
echo "Checksum OK: proxmox-lxc.sh matches proxmox-lxc.sh.sha256 (sha256 ${actual})."

# When installed via a pipe, stdin is the installer itself; interactive
# prompts need the terminal. Reattach stdin to /dev/tty when it can
# actually be opened — a plain -r test is not enough, since /dev/tty may
# exist but have no controlling terminal behind it (open then fails).
if : 2>/dev/null < /dev/tty; then
  bash "$script_path" "$@" < /dev/tty
else
  bash "$script_path" "$@"
fi
