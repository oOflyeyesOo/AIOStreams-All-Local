"""Authorized Compose controller. Only apply/status are exposed, over a Unix socket."""
import http.server
import json
import os
from pathlib import Path
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from collections import deque
from tools.release_manager import apply_images, decode_lock
from tools.env_secrets import parse_env_line

try:
    from init.service_inventory import derive_replica_flags
except ImportError:
    derive_replica_flags = None
    # Controller runs as /controller.py in its image, so the repo root is
    # not on sys.path by default. The packaged image copies
    # init/service_inventory.py to /init/, and source runs mount the
    # checkout at /workspace — try both before giving up.
    for _candidate in (Path(__file__).resolve().parents[2], Path('/workspace')):
        if str(_candidate) not in sys.path:
            sys.path.insert(0, str(_candidate))
        try:
            from init.service_inventory import derive_replica_flags
            break
        except ImportError:
            continue

ROOT = Path('/workspace')
COMPOSE_FILE = os.environ.get('AIO_COMPOSE_FILE', 'docker-compose.yml')
SOCKET = '/runtime/control.sock'
LOCK = threading.Lock()
JOB = {'status': 'idle', 'step': 'Ready to configure', 'logs': deque(maxlen=80), 'exit_code': None}
RESTART_SERVICES = {'aiostreams', 'zilean', 'prowlarr', 'aiometadata', 'subsense',
                    'cloudflared', 'shared-postgres', 'shared-redis', 'stremthru',
                    'bento', 'anime-kitsu', 'lumiere-db', 'postersplus', 'flaresolverr', 'jikan-api'}
# Containers whose logs the portal may request. The portal serves its own
# "setup" pseudo-container from the job snapshot, so it is not listed here.
LOG_CONTAINERS = RESTART_SERVICES | {'portal', 'controller', 'jikan-mongo'}


def restart_service(service):
    """Restart one existing service in this controller's own Compose project."""
    try:
        if service not in RESTART_SERVICES:
            raise ValueError('Unsupported service')
        if COMPOSE_FILE not in ('docker-compose.yml', 'compose.manager.yml'):
            raise ValueError('Unsupported Compose definition')
        own = command_json(['docker', 'inspect', os.environ['HOSTNAME']])[0]
        project, _ = project_identity(own)
        log_command(['docker', 'compose', '-p', project, '--project-directory', str(ROOT),
                     '-f', str(ROOT / COMPOSE_FILE), 'restart', '--no-deps', service],
                    f'Restarting {service}', timeout=120)
        with LOCK:
            JOB.update(status='complete', step=f'Restarted {service}', exit_code=0)
    except Exception as error:
        with LOCK:
            JOB['logs'].append(redact(str(error)))
            JOB.update(status='failed', step='Restart needs attention', exit_code=1)


def service_logs(container, tail):
    """Return recent logs for one allowlisted service in this Compose project."""
    if container not in LOG_CONTAINERS:
        return 400, {'container': container, 'error': 'Unknown or unsupported container name.'}
    try:
        own = command_json(['docker', 'inspect', os.environ['HOSTNAME']])[0]
        project, _ = project_identity(own)
        found = subprocess.run(['docker', 'ps', '-aq',
                                '--filter', f'label=com.docker.compose.project={project}',
                                '--filter', f'label=com.docker.compose.service={container}'],
                               capture_output=True, text=True, timeout=8)
        ids = found.stdout.split()
        if found.returncode != 0 or not ids or not re.fullmatch(r'[a-f0-9]{12,64}', ids[0]):
            return 404, {'container': container, 'error': f'No container found for {container} in this project.'}
        res = subprocess.run(['docker', 'logs', '--tail', str(min(max(tail, 1), 200)), ids[0]],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             errors='replace', timeout=8)
        if res.returncode != 0:
            return 502, {'container': container, 'error': 'Could not read container logs.'}
        return 200, {'container': container, 'logs': res.stdout[-65536:].strip()}
    except Exception as error:
        return 502, {'container': container, 'error': f'Log lookup failed: {redact(str(error))}'}


def rebuild_lumiere():
    """Run the one fixed LumiereDB rebuild command in this Compose project."""
    try:
        own = command_json(['docker', 'inspect', os.environ['HOSTNAME']])[0]
        project, _ = project_identity(own)
        selected = subprocess.run(['docker', 'ps', '--filter',
                                    f'label=com.docker.compose.project={project}',
                                    '--filter', 'label=com.docker.compose.service=lumiere-db',
                                    '--format', '{{.ID}}'],
                                   capture_output=True, text=True, timeout=8)
        targets = selected.stdout.strip().splitlines()
        if selected.returncode != 0 or len(targets) != 1:
            return 503, {'success': False,
                          'error': 'Could not find one running Lumiere service in this stack. Check service status before rebuilding.'}
        res = subprocess.run(['docker', 'exec', targets[0], '/app/api', 'rebuild'],
                             capture_output=True, text=True, timeout=15)
        if res.returncode != 0:
            return 502, {'success': False, 'error': 'Lumiere rejected the rebuild request. Check its service logs.'}
        return 200, {'success': True}
    except Exception as error:
        return 502, {'success': False, 'error': f'Lumiere rebuild failed: {redact(str(error))}'}


_DOCKER_READY = {'value': False, 'at': 0.0}


def docker_ready():
    """Cheap daemon-availability probe for the portal status card, cached 5 s."""
    now = time.monotonic()
    if now - _DOCKER_READY['at'] < 5.0:
        return _DOCKER_READY['value']
    try:
        res = subprocess.run(['docker', 'info'], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, timeout=2)
        value = res.returncode == 0
    except Exception:
        value = False
    _DOCKER_READY.update(value=value, at=now)
    return value


def host_path(path, host_root):
    if path == '/workspace' or path.startswith('/workspace/'):
        return host_root.rstrip('/') + path[len('/workspace'):]
    return path


def daemon_host_path(path):
    # Linux Compose inside the helper needs Docker Desktop's daemon-side path,
    # rather than interpreting a Windows drive as a relative Linux pathname.
    if re.match(r'^[A-Za-z]:[\\/]', path):
        tail = re.sub('/+', '/', path[2:].replace('\\', '/')).lstrip('/')
        return '/run/desktop/mnt/host/' + path[0].lower() + '/' + tail
    return path


def rewrite_mount_paths(config, host_root):
    """Translate host bind sources, never container destinations or environment values."""
    for service in config['services'].values():
        for mount in service.get('volumes', []):
            if mount.get('type') == 'bind':
                mount['source'] = host_path(mount['source'], host_root)
        build = service.get('build')
        if isinstance(build, dict) and build.get('context'):
            build['context'] = host_path(build['context'], host_root)
    return config


def command_json(arguments):
    result = subprocess.run(arguments, check=True, capture_output=True, text=True, timeout=30)
    return json.loads(result.stdout)


def project_identity(inspect):
    project = inspect['Config'].get('Labels', {}).get('com.docker.compose.project')
    host_root = next((mount['Source'] for mount in inspect['Mounts'] if mount['Destination'] == '/workspace'), None)
    if not project or not host_root:
        raise RuntimeError('Controller must be started by the project Compose file')
    return project, daemon_host_path(host_root)


def read_env_values():
    """Read the workspace .env with the shared parser; {} if unreadable.

    First occurrence wins, matching the previous next(...) lookups in
    apply(). Commented and malformed lines are skipped.
    """
    try:
        lines = (ROOT / '.env').read_text().splitlines()
    except OSError:
        return {}
    values = {}
    for line in lines:
        parsed = parse_env_line(line)
        if parsed is not None:
            values.setdefault(parsed[0], parsed[1])
    return values


def redact(line):
    # Parsed (unquoted) values are what programs actually log, so a quoted
    # secret in .env is now redacted where the old raw-value scan missed
    # it. Every line is considered, including duplicate keys.
    try:
        lines = (ROOT / '.env').read_text().splitlines()
    except OSError:
        lines = []
    for entry in lines:
        parsed = parse_env_line(entry)
        if parsed is None:
            continue
        key, value = parsed
        if len(value) >= 6 and any(item in key for item in ('KEY', 'PASSWORD', 'TOKEN', 'ENCRYPTED', 'SECRET', 'MANIFEST_URL', 'USENET_PASS', 'USENET_USER')):
            line = line.replace(value, '[REDACTED]')
    return re.sub(r'(/stremio/)[^/\s]+/[^/\s]+', r'\1[REDACTED]', line.rstrip())


def log_command(arguments, step, timeout=900, allowed_codes=(0,)):
    with LOCK:
        JOB['step'] = step
    with tempfile.TemporaryFile(mode='w+t') as output:
        process = subprocess.Popen(arguments, stdout=output, stderr=subprocess.STDOUT, text=True)
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise RuntimeError('Setup timed out; check service health and retry')
        output.seek(0)
        for line in output:
            with LOCK:
                JOB['logs'].append(redact(line))
        if code not in allowed_codes:
            raise RuntimeError(f'{step} failed; see setup details')
        return code


def apply():
    temporary = None
    try:
        own = command_json(['docker', 'inspect', os.environ['HOSTNAME']])[0]
        project, host_root = project_identity(own)
        if COMPOSE_FILE not in ('docker-compose.yml', 'compose.manager.yml'):
            raise RuntimeError('Unsupported Compose definition')
        compose = ['docker', 'compose', '-p', project, '--project-directory', str(ROOT), '-f', str(ROOT / COMPOSE_FILE)]
        env_values = read_env_values()
        replica_flags = derive_replica_flags(env_values) if derive_replica_flags is not None else {}
        previous_flags = {k: os.environ.get(k) for k in replica_flags}
        for key, value in replica_flags.items():
            os.environ[key] = value
        try:
            rendered = rewrite_mount_paths(command_json(compose + ['--profile', '*', 'config', '--format', 'json']), host_root)
        finally:
            for key, old in previous_flags.items():
                if old is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = old
        release_value = os.environ.get('AIO_RELEASE_LOCK_B64', '')
        if not release_value:
            release_value = env_values.get('AIO_RELEASE_LOCK_B64', '')
        if release_value:
            rendered = apply_images(rendered, decode_lock(release_value))
        descriptor, temporary = tempfile.mkstemp(suffix='.json')
        with os.fdopen(descriptor, 'w') as output:
            json.dump(rendered, output)
        run = ['docker', 'compose', '-p', project, '-f', temporary]
        excluded = {'controller', 'stack-bootstrap'}
        # The manager owns the portal's published port and image version. It also
        # seeds the shared definition; replacing it here would race that write.
        if COMPOSE_FILE == 'compose.manager.yml':
            excluded.add('portal')
        candidate_services = [name for name, service in rendered['services'].items()
                              if name not in excluded and not service.get('profiles')
                              and service.get('restart') != 'no']
        disabled = [name for name in candidate_services
                    if rendered['services'][name].get('deploy', {}).get('replicas') == 0]
        services = [name for name in candidate_services if name not in disabled]
        if disabled:
            log_command(run + ['rm', '-s', '-f'] + disabled, 'Stopping disabled optional services')
        # Some services ship only as a locally built image (anime-kitsu today);
        # no registry copy exists to pull. Build them before the --no-build up
        # steps so enabling them cannot abort the apply with "No such image"
        # on hosts that never ran a build (DockTun / cheat-sheet deployments).
        build_services = [name for name in services
                          if rendered['services'][name].get('build')]
        if build_services:
            log_command(run + ['build'] + build_services, 'Building locally-built images')
        databases = [name for name in ('shared-postgres', 'shared-redis', 'jikan-mongo') if name in services]
        up = ['up', '-d', '--no-deps', '--no-build', '--wait', '--wait-timeout', '600']
        if databases:
            log_command(run + up + databases, 'Applying database settings')
        for initializer in ('init-postgres', 'init-configs'):
            if initializer in rendered['services']:
                log_command(run + ['run', '--rm', '--no-deps', initializer], 'Preparing application storage')
        # --no-deps is essential: portal depends on controller, and following that
        # dependency could replace this very controller halfway through its job.
        applications = [name for name in services if name not in databases and name != 'subsense']
        if applications:
            log_command(run + up + applications, 'Applying keys and starting services')
        if 'subsense' in services:
            try:
                subtitle_up = ['up', '-d', '--no-deps', '--no-build', '--wait', '--wait-timeout', '30']
                log_command(run + subtitle_up + ['subsense'], 'Starting optional SubSense subtitles', timeout=90)
            except (RuntimeError, OSError) as error:
                # Log it now, not only on the success path at the end of
                # apply(): if a later step fails, the warning used to be
                # dropped with it and never reached the portal diagnostics.
                with LOCK:
                    JOB['logs'].append(redact(f'Warning: {error}. Setup can continue without SubSense.'))
        bootstrap_code = log_command(
            run + ['run', '--rm', '--no-deps', 'stack-bootstrap'],
            'Connecting indexers, metadata, subtitles and players',
            allowed_codes=(0, 2),
        )
        aio = rendered['services'].get('aiostreams', {}).get('environment', {})
        if 'aiostreams' in applications and (ROOT / '.env').is_file():
            # Import the refreshed profile link before declaring the stack ready.
            # AIOStreams reads aliases from its environment at startup.
            # Last occurrence wins, as the previous loop over the raw lines did.
            previous_alias = aio.get('ALIASED_CONFIGURATIONS', '')
            for line in (ROOT / '.env').read_text().splitlines():
                parsed = parse_env_line(line)
                if parsed is not None and parsed[0] in ('ALIASED_CONFIGURATIONS', 'DEFAULT_AIO_UUID', 'DEFAULT_AIO_ENCRYPTED_PASSWORD'):
                    aio[parsed[0]] = parsed[1]
            if aio.get('ALIASED_CONFIGURATIONS', '') != previous_alias:
                Path(temporary).write_text(json.dumps(rendered))
                log_command(run + up + ['aiostreams'], 'Refreshing AIOStreams player links')
        with LOCK:
            if bootstrap_code == 2:
                JOB.update(status='partial', step='Your manifest is ready (with warnings)', exit_code=2)
            else:
                JOB.update(status='complete', step='Your manifest is ready', exit_code=0)
    except Exception as error:
        with LOCK:
            JOB['logs'].append(redact(str(error)))
            JOB.update(status='failed', step='Setup needs attention', exit_code=1)
    finally:
        if temporary:
            Path(temporary).unlink(missing_ok=True)


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def respond(self, status, value):
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path == '/status':
            with LOCK:
                snapshot = {**JOB, 'logs': list(JOB['logs'])}
            self.respond(200, snapshot)
            return
        if url.path == '/docker-ready':
            self.respond(200, {'ready': docker_ready()})
            return
        if url.path == '/logs':
            query = urllib.parse.parse_qs(url.query)
            container = (query.get('container') or [''])[0].strip()
            try:
                tail = int((query.get('tail') or ['60'])[0] or 60)
            except ValueError:
                tail = 60
            status, payload = service_logs(container, max(1, min(tail, 500)))
            self.respond(status, payload)
            return
        self.respond(404, {'error': 'Unknown action'})

    def do_POST(self):
        if self.path == '/rebuild-lumiere':
            # Synchronous one-shot: there is no job state to queue behind.
            status, payload = rebuild_lumiere()
            self.respond(status, payload)
            return
        service = self.path.removeprefix('/restart/') if self.path.startswith('/restart/') else None
        if self.path != '/apply' and service not in RESTART_SERVICES:
            self.respond(404, {'error': 'Unknown action'})
            return
        with LOCK:
            if JOB['status'] == 'running':
                self.respond(409, {'success': False, 'message': 'Setup is already running.'})
                return
            JOB.update(status='running', step='Applying configuration', exit_code=None, logs=deque(maxlen=80))
        target = restart_service if service else apply
        threading.Thread(target=target, args=(service,) if service else (), daemon=True).start()
        self.respond(202, {'success': True, 'message': f'Restart queued for {service}.' if service else 'Configuration apply queued.'})


UnixStreamServer = getattr(socketserver, 'UnixStreamServer', socketserver.TCPServer)


class Server(socketserver.ThreadingMixIn, UnixStreamServer):
    daemon_threads = True


if __name__ == '__main__':
    Path('/runtime').mkdir(parents=True, exist_ok=True)
    Path(SOCKET).unlink(missing_ok=True)
    with Server(SOCKET, Handler) as server:
        os.chmod(SOCKET, 0o600)
        server.serve_forever()
