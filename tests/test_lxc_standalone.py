"""Run the standalone provisioning helpers without touching a Proxmox host."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_script_parity import _find_working_bash


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/proxmox-lxc.sh"


class StandaloneTests(unittest.TestCase):
    def setUp(self):
        self.bash = _find_working_bash()
        if not self.bash:
            self.skipTest("No working bash")

    def test_dry_run_does_not_claim_creation(self):
        result = subprocess.run(
            [self.bash, SCRIPT.as_posix(), "--dry-run", "--non-interactive",
             "--ctid", "777", "--gpu", "none", "--storage", "local-lvm",
             "--bridge", "vmbr0", "--aio-repo", "https://github.com/example/example.git"],
            capture_output=True, text=True, timeout=30,
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("/opt/aiostreams", output)
        self.assertNotIn("created and provisioned successfully", output)
        self.assertNotIn("docktun", output.lower())

    def test_template_rejects_configuration_that_would_be_discarded(self):
        result = subprocess.run(
            [self.bash, SCRIPT.as_posix(), "--dry-run", "--non-interactive",
             "--ctid", "777", "--gpu", "none", "--storage", "local-lvm",
             "--bridge", "vmbr0", "--template-hygiene", "--aio-env-file", "unused"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("configure each clone", result.stdout + result.stderr)

    def test_clone_uses_own_address_and_preserves_secrets_on_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = SCRIPT.read_text(encoding="utf-8")
            outer, marker, _ = source.rpartition('\nmain "$@"')
            self.assertTrue(marker)
            Path(tmp, "loader.sh").write_text(outer, encoding="utf-8", newline="\n")
            result = subprocess.run([self.bash, "-c", r'''
source ./loader.sh
emit_lxc_payload > payload.sh
bash -n payload.sh
grep -qxF 'lxc_payload_main "$@"' payload.sh
sed '/^lxc_payload_main() {/,$d' payload.sh > helpers.sh
source ./helpers.sh
AIO_DIR="$PWD/project"
mkdir "$AIO_DIR"
DRY_RUN=0 TEMPLATE_HYGIENE=1 AIO_UP=0
AIO_REPO_URL="" AIO_COMPOSE_B64="" AIO_ENV_FILE_B64="" AIO_INDEXERS_B64=""
ADMIN_USER=nonexistent_test_admin
AIO_DOMAIN=aio.example.com
lxc_detect_primary_ip() { echo 192.0.2.10; }
lxc_prepare_aiostreams
bash -n "$AIO_DIR/check-readiness.sh"
rm "$AIO_DIR/.env.generated"
DRY_RUN=1
lxc_detect_primary_ip() { echo 192.0.2.11; }
lxc_run_cmd() { :; }
lxc_write_file() {
  if [[ "$1" == */aio-firstboot.sh ]]; then cat > clone.sh; else cat >/dev/null; fi
}
lxc_apply_template_hygiene
bash -n clone.sh
bash clone.sh
cd "$AIO_DIR"
grep -qxF BASE_URL=http://192.0.2.11:3001 .env
grep -qxF INTERNAL_BIND_IP=127.0.0.1 .env
grep -qxF AIOSTREAMS_BIND_IP=0.0.0.0 .env
grep -qxF PORTAL_BIND_IP=0.0.0.0 .env
grep -Eq '^SECRET_KEY=[a-f0-9]{64}$' .env
cp .env previous
bash ../clone.sh
cmp -s previous .env
'''], cwd=tmp, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
    def test_dry_run_noninteractive_uses_wizard_default_repo_when_unspecified(self):
        default_repo = "https://github.com/oOflyeyesOo/AIOStreams-All-Local"
        result = subprocess.run(
            [self.bash, SCRIPT.as_posix(), "--dry-run", "--non-interactive",
             "--ctid", "777", "--gpu", "none", "--storage", "local-lvm",
             "--bridge", "vmbr0"],
            capture_output=True, text=True, timeout=30,
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertIn(default_repo, output)
        self.assertNotIn("docktun", output.lower())

    def test_wait_lxc_net_ready_fails_when_no_ipv4(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = SCRIPT.read_text(encoding="utf-8")
            outer, marker, _ = source.rpartition('\nmain "$@"')
            self.assertTrue(marker)
            Path(tmp, "loader.sh").write_text(outer, encoding="utf-8", newline="\n")
            result = subprocess.run([self.bash, "-c", r'''
source ./loader.sh
DRY_RUN=0
CTID=999
pct() { return 1; }
sleep() { :; }
if wait_lxc_net_ready; then
  echo UNEXPECTED_SUCCESS
  exit 0
else
  rc=$?
  echo EXPECTED_FAILURE:$rc
  exit 7
fi
'''], cwd=tmp, capture_output=True, text=True, timeout=30)
            output = result.stdout + result.stderr
            self.assertNotIn("UNEXPECTED_SUCCESS", output)
            self.assertIn("EXPECTED_FAILURE:", output)
            self.assertEqual(result.returncode, 7, output)
