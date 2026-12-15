"""Regression test for the release-bundle bootstrap import failure.

The packaged bootstrap image (docker/packaged/Dockerfile) flattens the
layout: init/bootstrap/setup_stack.py lands at /init/setup_stack.py and
init/service_inventory.py lands at /init/service_inventory.py, with no
checkout mounted at /app and no `init` package. setup_stack.py used to
import SERVICE_PORT_MAP as `from init.service_inventory import ...`,
which raised ModuleNotFoundError in that image and failed the release
bootstrap check (CI run 47698298936 and earlier runs back to the Dec 6
05:48 main push). It now falls back to `from service_inventory import ...`,
which resolves via the script directory on sys.path.

The test rebuilds that flattened layout in a temp dir (the temp dir
itself stands in for /init) and imports the script in a subprocess
whose cwd is the temp dir, so the repo checkout is not on sys.path —
mirroring the container. The layout deliberately has no `init`
subdirectory, so the old import cannot succeed by accident.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# Top-level code only; main() is behind the __main__ guard.
IMPORT_SNIPPET = (
    "import importlib.util, sys; "
    "sys.path.insert(0, r'{flat}'); "
    "spec = importlib.util.spec_from_file_location("
    "'setup_stack_pkg', r'{script}'); "
    "m = importlib.util.module_from_spec(spec); "
    "spec.loader.exec_module(m); "
    "print(len(m.SERVICE_PORT_MAP))"
)


class PackagedBootstrapImportTests(unittest.TestCase):
    def test_setup_stack_imports_from_flattened_packaged_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            flat = Path(directory)
            (flat / "tools").mkdir()
            shutil.copy(REPO_ROOT / "init" / "bootstrap" / "setup_stack.py",
                        flat / "setup_stack.py")
            shutil.copy(REPO_ROOT / "init" / "service_inventory.py",
                        flat / "service_inventory.py")
            shutil.copy(REPO_ROOT / "tools" / "usenet_config.py",
                        flat / "tools" / "usenet_config.py")
            shutil.copy(REPO_ROOT / "tools" / "usenet_backbones.py",
                        flat / "tools" / "usenet_backbones.py")
            shutil.copy(REPO_ROOT / "tools" / "env_secrets.py",
                        flat / "tools" / "env_secrets.py")
            self.assertFalse((flat / "init").exists())
            snippet = IMPORT_SNIPPET.format(
                flat=str(flat), script=str(flat / "setup_stack.py"))
            env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"}
            result = subprocess.run(
                [sys.executable, "-c", snippet],
                cwd=directory, env=env, capture_output=True,
                text=True, timeout=60)
            self.assertEqual(
                result.returncode, 0,
                f"setup_stack.py must import from the flattened packaged "
                f"layout; stderr:\n{result.stderr}")
            self.assertGreater(int(result.stdout.strip()), 0)


if __name__ == "__main__":
    unittest.main()
