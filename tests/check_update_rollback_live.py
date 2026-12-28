"""Exercise image rollback with local fixture images and an isolated, portless project."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "docker/controller")]
import controller


def main():
    project = "aio-update-test-" + uuid.uuid4().hex[:10]
    candidate = controller.update_command("image", "inspect", "--format", "{{.Id}}", "python:3.15-alpine")
    baseline = controller.update_command("image", "inspect", "--format", "{{.Id}}", "alpine:3.25.1")
    assert candidate != baseline
    app = {
        "image": "alpine:3.25.1", "network_mode": "none", "command": ["sleep", "600"],
        "healthcheck": {"test": ["CMD-SHELL", "! command -v python3"], "interval": "1s", "retries": 2},
    }
    config = {"services": {"aiostreams": app, "portal": {
        "image": os.environ.get("AIO_TEST_PORTAL_IMAGE", "aio-feature-tools"), "network_mode": "none",
        "entrypoint": ["sh", "-ec"], "command": ["cp -r /opt/aio/tools /opt/aio/init /app/; echo TEST=1 > /app/.env; exec sleep 600"],
        "healthcheck": {"test": ["CMD-SHELL", "test -f /app/.env"], "interval": "1s", "retries": 10},
    }}}
    with tempfile.TemporaryDirectory() as tmp:
        controller.UPDATE_FILE = Path(tmp) / "updates.json"
        path = Path(tmp) / "fixture.json"
        path.write_text(json.dumps(config), encoding="utf8")
        compose = ["compose", "-p", project, "-f", str(path)]
        try:
            controller.update_command(*compose, "up", "-d", "--pull", "never", "--wait", "--wait-timeout", "45")
            state = controller.update_state()
            state["next"] = 100
            app["image"] = candidate
            controller.update_application(project, config, "aiostreams", state)
            assert state["results"]["backup"] == "Verified"
            assert state["results"]["aiostreams"] == "Update failed. Previous image restored"
            assert state["next"] is None
            current = controller.service_id(project, "aiostreams")
            assert controller.update_command("inspect", "--format", "{{.Image}}", current) == baseline
            app["healthcheck"]["test"] = ["CMD-SHELL", "exit 0"]
            controller.update_application(project, config, "aiostreams", state)
            assert state["results"]["aiostreams"] == "Updated"
            controller.restore_image(project, config, "aiostreams", state)
            current = controller.service_id(project, "aiostreams")
            assert controller.update_command("inspect", "--format", "{{.Image}}", current) == baseline
            print("PASS: preflight snapshot, failed health check, auto-recovery, successful update and manual rollback")
        finally:
            controller.update_command(*compose, "down")
            subprocess.run(["docker", "image", "rm", controller.image_tag(project, "aiostreams", baseline)],
                           capture_output=True)


if __name__ == "__main__":
    main()
