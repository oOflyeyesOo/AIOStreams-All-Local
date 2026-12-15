# Guided LXC installation

Run `bash scripts/proxmox-lxc.sh` from a trusted checkout on the Proxmox host. The installer detects defaults and asks you to review them before creating the container. Press Enter to keep a displayed default. CLI flags and configuration-file values take precedence over interactive prompts.

## Setup flow

1. Review the container ID, hostname, operating system, CPU, memory, disk, GPU and network defaults.
2. Choose local networking or configure your public domain. A public domain is optional; local use does not require Cloudflare.
3. Choose whether to enable daily project backups.
4. Enter provider credentials through the guided keys option, import an existing private keys file, or skip credentials and configure them later in the portal. Only select the service groups you use. Secret input is hidden; blank optional values are skipped.
5. Add additional indexers and Usenet servers through the existing interactive builder or import their JSON file. Configure a primary Usenet server before relying on additional servers.
6. Review the summary and confirm provisioning. The summary reports key names/counts, not secret values.

After provisioning, open the portal to manage ongoing configuration across **Home**, **Streaming**, **Catalog & playback**, **Extras**, **Access & Network**, **Services & Health**, **People** (`/u/<alias>` links), and **Tools** (including `BACKUP_KEEP_LAST`, `WATCHDOG_INTERVAL`, and host RAM presets `Auto`, `4GB`, `8GB`, `16GB+`).

For unattended installation, use `--non-interactive` with `--aio-env-file` and optionally `--aio-indexers-file`. Keep credentials out of command-line arguments and shell history. Preview infrastructure changes with `--non-interactive --dry-run`; a dry run does not verify live provider authentication or playback.

## Credentials and recovery

The stack needs stored credentials to start again after reboot. Private credential files and backup archives are therefore retained where needed; they are not public downloads. Generated key files must be private from creation and must not overwrite an existing file or follow a symbolic link.

After a successful install, keep host-side input files only if you need them for recovery. If retained, store them in a root-only directory. Delete unnecessary host-side copies after verifying the deployed configuration. Do not remove the running stack's `.env` file.

Daily project backups contain credentials as well as configuration and data. They remain useful for quick recovery, but are plaintext archives restricted to the local owner, not encrypted off-host backups. Copy them only to trusted storage with equivalent access restrictions. A project archive is not a substitute for a tested database-consistent restore procedure.

## Follow-up roadmap

- Validate the guided flow on a disposable Proxmox LXC, including DHCP/local playback and optional public routing.
- Add a post-install checklist separating container readiness, provider authentication and actual playback.
- Offer encrypted off-host backup export with a recovery-key workflow; retain fast local recovery.
- Consolidate configuration parsing before accepting credential syntax that existing stack readers cannot preserve exactly.

No provider key is mandatory just to complete the infrastructure wizard. The selected integrations still need their own valid credentials to work.

Guided credential entry currently rejects apostrophes, backslashes, control characters and leading/trailing double quotes because the existing Compose and portal parsers do not preserve those forms consistently. It reports this without printing the value; skip that entry and use the portal instead. This limitation needs a shared parser fix before the installer can safely accept every password format.
