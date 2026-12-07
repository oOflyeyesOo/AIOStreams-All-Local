#!/usr/bin/env bash
# install-proxmox-lxc.sh — one-line installer for proxmox-lxc.sh.
#
# Downloads the pinned release plus its published checksum, verifies the
# checksum BEFORE running anything as root, then execs the verified script
# with your arguments. The script stays in the current directory, so later
# runs and --self-update work from there.
#
# Interactive (default human path — no args starts the wizard, which
# asks for hostname, GPU, network, domain, backups, keys file and
# indexers file, and can build the indexers file entry by entry or open
# the keys/indexers files in your editor mid-install):
#   curl -fsSL https://raw.githubusercontent.com/oOflyeyesOo/AIOStreams-All-Local/proxmox-lxc-v1.4.0/scripts/install-proxmox-lxc.sh | bash -s --
# Fully automatic (no prompts; the same choices as flags):
#   curl -fsSL https://raw.githubusercontent.com/oOflyeyesOo/AIOStreams-All-Local/proxmox-lxc-v1.4.0/scripts/install-proxmox-lxc.sh | bash -s -- --non-interactive [--gpu nvidia|intel|amd] [--domain ...] [--aio-env-file keys.env] [--aio-indexers-file indexers.json]
# Dry run (preview only):
#   curl -fsSL https://raw.githubusercontent.com/oOflyeyesOo/AIOStreams-All-Local/proxmox-lxc-v1.4.0/scripts/install-proxmox-lxc.sh | bash -s -- --non-interactive --dry-run
#
# Env overrides:
#   PROXMOX_LXC_VERSION  release version, with or without a leading 'v'
#                        (default: v1.4.0)
#   PROXMOX_LXC_REPO     owner/repo to download from
#                        (default: oOflyeyesOo/AIOStreams-All-Local)
set -euo pipefail

REPO="${PROXMOX_LXC_REPO:-oOflyeyesOo/AIOStreams-All-Local}"
VERSION="${PROXMOX_LXC_VERSION:-v1.4.0}"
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

echo "Downloading proxmox-lxc.sh ${TAG} from ${REPO}..."
curl -fsSLO "${BASE}/proxmox-lxc.sh"
curl -fsSLO "${BASE}/proxmox-lxc.sh.sha256"

echo "Verifying checksum before running anything..."
if ! bash proxmox-lxc.sh --verify-checksum proxmox-lxc.sh proxmox-lxc.sh.sha256; then
  echo "ERROR: checksum verification FAILED for proxmox-lxc.sh ${TAG} — refusing to run it." >&2
  exit 1
fi

# When installed via a pipe, stdin is the installer itself; interactive
# prompts need the terminal. Reattach stdin to /dev/tty when it can
# actually be opened — a plain -r test is not enough, since /dev/tty may
# exist but have no controlling terminal behind it (open then fails).
if : 2>/dev/null < /dev/tty; then
  exec bash proxmox-lxc.sh "$@" < /dev/tty
else
  exec bash proxmox-lxc.sh "$@"
fi
