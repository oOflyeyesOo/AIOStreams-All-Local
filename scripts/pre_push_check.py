#!/usr/bin/env python3
"""Comprehensive pre-push release verification gate.

Runs all local validations before git push:
1. Validates compose.manager.yml freshness
2. Runs check_inventory and check_integrations
3. Executes complete Python unit test suite
4. Executes Node.js UI and browser test suite (if node is installed)
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys


def run_gate(name, cmd):
    print(f"==> [Gate] Running {name}...", flush=True)
    res = subprocess.run(cmd, shell=False)
    if res.returncode != 0:
        print(f"\n==> [ERROR] {name} failed with exit code {res.returncode}!", file=sys.stderr, flush=True)
        return False
    return True


def main():
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    os.environ["AIO_SKIP_ENV_FILE"] = "true"

    # 1. Compose manager freshness
    if not run_gate("Manager Compose Freshness", [sys.executable, "scripts/generate_manager_compose.py", "--check"]):
        print("==> Fix: Run 'python scripts/generate_manager_compose.py' and commit compose.manager.yml", file=sys.stderr)
        return 1

    # 2. Inventory check
    if not run_gate("Service Inventory Check", [sys.executable, "-m", "tests.check_inventory"]):
        return 1

    # 2b. Service-list agreement check (restart / reachability / resources /
    # port-map / watchdog / trace-proxy vs the shared inventory)
    if not run_gate("Service List Agreement Check", [sys.executable, "-m", "tests.check_service_lists"]):
        return 1

    # 3. Integrations check
    if not run_gate("Integrations Check", [sys.executable, "-m", "tests.check_integrations"]):
        return 1

    # 3b. Portal audit check
    if not run_gate("Portal Audit Check", [sys.executable, "scripts/audit_portal.py"]):
        return 1

    # 4. Full Python unit test discovery
    if not run_gate("Full Python Unit Tests", [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"]):
        return 1

    # 5. Node.js browser and UI tests (if node is available)
    if shutil.which("node"):
        if not run_gate("Browser & UI Tests", [
            "node", "--test",
            *[str(path.relative_to(root)) for path in sorted((root / 'tests').glob('*.test.cjs'))]
        ]):
            return 1

    # 6. Compose definitions & profile validation (if docker is available)
    if shutil.which("docker"):
        compose_files = [
            "docker-compose.yml",
            "docker-compose.aio.yml",
            "compose.manager.yml",
            "compose.test.yml",
            "compose.tools.yml",
        ]
        for cf in compose_files:
            if not run_gate(f"Compose Config Validation ({cf})", ["docker", "compose", "--env-file", ".env.example", "-f", cf, "config", "--quiet"]):
                return 1

        if not run_gate("Compose Replica Validation (default replicas=0)", ["docker", "compose", "--env-file", ".env.example", "config", "--quiet"]):
            return 1
        prev_anime = os.environ.get("AIO_ANIME_REPLICAS")
        prev_tunnel = os.environ.get("AIO_TUNNEL_REPLICAS")
        try:
            os.environ["AIO_ANIME_REPLICAS"] = "1"
            os.environ["AIO_TUNNEL_REPLICAS"] = "1"
            if not run_gate("Compose Replica Validation (optional replicas=1)", ["docker", "compose", "--env-file", ".env.example", "config", "--quiet"]):
                return 1
        finally:
            if prev_anime is None:
                os.environ.pop("AIO_ANIME_REPLICAS", None)
            else:
                os.environ["AIO_ANIME_REPLICAS"] = prev_anime
            if prev_tunnel is None:
                os.environ.pop("AIO_TUNNEL_REPLICAS", None)
            else:
                os.environ["AIO_TUNNEL_REPLICAS"] = prev_tunnel
        if not run_gate("Compose Test Profile Validation (test)", ["docker", "compose", "--env-file", ".env.example", "--profile", "test", "config", "--quiet"]):
            return 1

    # 7. Release Manager compose parsing verification
    from tools import release_manager
    try:
        release_manager.load_compose("compose.manager.yml")
        release_manager.load_compose("docker-compose.yml")
    except Exception as e:
        print(f"\n==> [ERROR] Release Manager Compose Parsing failed: {e}!", file=sys.stderr, flush=True)
        return 1

    # 8. Update script checks (Bash + PowerShell)
    bash_candidates = [shutil.which("bash")]
    if sys.platform == "win32":
        bash_candidates.append(r"C:\Program Files\Git\bin\bash.exe")
    bash_exe = None
    for candidate in bash_candidates:
        if not candidate or not Path(candidate).is_file():
            continue
        probe = subprocess.run([candidate, "-c", "exit 0"], capture_output=True)
        if probe.returncode == 0:
            bash_exe = candidate
            break
    if bash_exe:
        bash_env = os.environ.copy()
        bash_env["PATH"] = str(Path(bash_exe).parent) + os.pathsep + bash_env.get("PATH", "")
        print(f"\n==> [Gate] Running Update Scripts Check (Python)...", flush=True)
        if subprocess.run([sys.executable, "tests/check_update_scripts.py"], cwd=Path(__file__).resolve().parents[1], env=bash_env).returncode != 0:
            print(f"\n==> [ERROR] Update Scripts Check (Python) failed!", file=sys.stderr, flush=True)
            return 1
        if not run_gate("Setup Script Syntax Check (bash -n setup.sh)", [bash_exe, "-n", "setup.sh"]):
            return 1
    else:
        print("\n==> [Gate] Skipping Bash Update Scripts Check (no working bash found)", flush=True)
    if shutil.which("pwsh"):
        if not run_gate("PowerShell Update Scripts Check", ["pwsh", "./tests/check_update_scripts.ps1"]):
            return 1

    print("\n==> [SUCCESS] All pre-push release gates passed cleanly!", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
