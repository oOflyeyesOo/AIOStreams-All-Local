"""Docker command transport for the stack tools.

Two modes:

- Host mode (systemd watchdog, doctor, developer shell) runs the docker CLI
  directly, exactly as before.
- In-container mode routes the same commands through the Compose
  controller's unix socket (``POST /docker-run``), because the portal
  container has no Docker socket of its own. The controller validates the
  exact command shape against an allowlist and scopes mutating commands
  to its own Compose project.

Anything the controller does not recognize is refused in container mode
rather than silently skipped.
"""
import base64
import http.client
import json
import os
import socket
import subprocess


def controller_available():
    """True when the Compose controller socket is configured."""
    return bool(os.environ.get("COMPOSE_CONTROL_SOCKET"))


def _request(payload, timeout=30):
    class Connection(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.settimeout(timeout)
            self.sock.connect(os.environ["COMPOSE_CONTROL_SOCKET"])

    connection = Connection("controller", timeout=timeout)
    try:
        body = json.dumps(payload).encode("utf-8")
        connection.request(
            "POST", "/docker-run", body,
            {"Content-Type": "application/json",
             "Content-Length": str(len(body)),
             "X-AIO-Control-Token": os.environ.get("AIO_CONTROL_TOKEN", "")},
        )
        response = connection.getresponse()
        data = json.loads(response.read())
        if response.status == 404:
            raise RuntimeError(data.get("error", "Unsupported docker command"))
        if response.status != 200:
            raise OSError(data.get("error", "Docker transport failed"))
        return data
    finally:
        connection.close()


def run(args, timeout=30, text=True, input=None, check=False):
    """subprocess.run() replacement for docker commands.

    Accepts the subset of options the stack tools use: ``timeout``,
    ``text``, ``input``, and ``check``. Container mode never runs a shell
    and only reaches allowlisted command shapes on the controller.
    """
    if not controller_available():
        extra = {"encoding": "utf-8", "errors": "replace"} if text else {}
        return subprocess.run(args, capture_output=True, text=text,
                              input=input, check=check, timeout=timeout, **extra)

    if not isinstance(args, list) or not all(isinstance(a, (str, int)) for a in args):
        raise RuntimeError("Docker transport requires a flat argv list")
    payload = {"args": [str(a) for a in args], "text": bool(text), "timeout": timeout}
    if input is not None:
        raw = input.encode("utf-8") if isinstance(input, str) else bytes(input)
        payload["input"] = base64.b64encode(raw).decode("ascii")

    data = _request(payload, timeout)
    stdout = base64.b64decode(data.get("stdout") or "")
    stderr = base64.b64decode(data.get("stderr") or "")
    if text:
        stdout = stdout.decode("utf-8", errors="replace")
        stderr = stderr.decode("utf-8", errors="replace")
    result = subprocess.CompletedProcess(args, int(data.get("returncode", 1)),
                                         stdout, stderr)
    if check and result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, args,
                                            output=result.stdout,
                                            stderr=result.stderr)
    return result
