"""Authorized Compose controller. Authenticated local operations over a Unix socket."""
import hmac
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
import base64
from collections import deque
from tools.release_manager import LOCAL, PIN, apply_images, decode_lock, save_private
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
RESTART_SERVICES = {'aiostreams', 'transcoder', 'zilean', 'prowlarr', 'aiometadata', 'bttrsubs',
                    'cloudflared', 'shared-postgres', 'shared-redis',
                    'anime-meta', 'lumiere-db', 'pictorium', 'flaresolverr', 'yomi'}
# Logical inventory name -> real Compose service. anime-meta is served by the
# merged Yomi process (yomi) and only remains as a network alias, so
# restart/log lookups must translate before hitting Compose/container labels.
SERVICE_ALIASES = {'anime-meta': 'yomi'}
# Containers whose logs the portal may request. The portal serves its own
# "setup" pseudo-container from the job snapshot, so it is not listed here.
LOG_CONTAINERS = RESTART_SERVICES | {'portal', 'controller'}


def restart_service(service):
    """Restart one existing service in this controller's own Compose project."""
    try:
        if service not in RESTART_SERVICES:
            raise ValueError('Unsupported service')
        if COMPOSE_FILE not in ('docker-compose.yml', 'compose.manager.yml'):
            raise ValueError('Unsupported Compose definition')
        own = command_json(['docker', 'inspect', os.environ['HOSTNAME']])[0]
        project, _ = project_identity(own)
        compose_service = SERVICE_ALIASES.get(service, service)
        log_command(['docker', 'compose', '-p', project, '--project-directory', str(ROOT),
                     '-f', str(ROOT / COMPOSE_FILE), 'restart', '--no-deps', compose_service],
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
        compose_service = SERVICE_ALIASES.get(container, container)
        ids = []
        for ps_flags in (['-q'], ['-aq']):
            found = subprocess.run(['docker', 'ps', *ps_flags,
                                    '--filter', f'label=com.docker.compose.project={project}',
                                    '--filter', f'label=com.docker.compose.service={compose_service}'],
                                   capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=8)
            if found.returncode != 0:
                return 404, {'container': container, 'error': f'No container found for {container} in this project.'}
            ids = found.stdout.split()
            if ids:
                break
        if not ids or not re.fullmatch(r'[a-f0-9]{12,64}', ids[0]):
            return 404, {'container': container, 'error': f'No container found for {container} in this project.'}
        res = subprocess.run(['docker', 'logs', '--tail', str(min(max(tail, 1), 500)), ids[0]],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding='utf-8', errors='replace', timeout=8)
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


# Exact docker command shapes the tools may transport through the
# controller. Anything not matching one of these is refused.
INSPECT_FORMATS = (
    '{{ index .Config.Labels "com.docker.compose.project" }}|'
    '{{ index .Config.Labels "com.docker.compose.service" }}',
    '{{index .Config.Labels "com.docker.compose.project"}}',
    '{{.HostConfig.NetworkMode}}',
    '{{.State.Status}} {{.State.Running}}',
)
PS_PROJECT_SCAN = ['docker', 'ps', '--filter', 'label=com.docker.compose.service=aiostreams',
                   '--format', '{{ .Label "com.docker.compose.project" }}']
PS_ALL_TABLE = ['docker', 'ps', '-a', '--format',
                 '{{.ID}}\t{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.State}}\t{{.Command}}\t{{.Labels}}\t{{.Networks}}']
STATS_FORMATS = ('{{.Name}}\t{{.MemPerc}}',
                  '{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}\t{{.NetIO}}\t{{.PIDs}}')


def _own_project():
    own = command_json(['docker', 'inspect', os.environ['HOSTNAME']])[0]
    return project_identity(own)[0]


def _label_line(name):
    """Return (project, service) labels for one container, or None."""
    if not isinstance(name, str) or not name or name.startswith('-'):
        return None
    res = subprocess.run(['docker', 'inspect', '--format',
                          '{{ index .Config.Labels "com.docker.compose.project" }}|'
                          '{{ index .Config.Labels "com.docker.compose.service" }}', name],
                         capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=10)
    if res.returncode != 0 or '|' not in res.stdout:
        return None
    project, service = (part.strip() for part in res.stdout.strip().split('|', 1))
    if not project or not service:
        return None
    return project, service


def _project_container_ids():
    project = _own_project()
    listing = subprocess.run(['docker', 'ps', '-q', '--filter',
                             f'label=com.docker.compose.project={project}'],
                            capture_output=True, text=True, timeout=12)
    return set(listing.stdout.split()) if listing.returncode == 0 else set()


_DANGEROUS_PSQL_RE = re.compile(
    r'(?:\b(?:pg_read_\w*|pg_ls_\w*|pg_stat_file|pg_sleep|pg_terminate_backend|'
    r'pg_cancel_backend|pg_reload_conf|pg_rotate_logfile|lo_\w*|dblink\w*|'
    r'copy|set_config|create|drop|alter|insert|update|delete|truncate|grant|'
    r'revoke|execute|call|do)\b|--|/\*|\*/|\\)',
    re.IGNORECASE,
)


def _psql_query_ok(query):
    """Only single read-only SELECT statements may ride the psql -c shapes."""
    if not isinstance(query, str):
        return False
    text = query.strip()
    if text.endswith(';'):
        text = text[:-1].rstrip()
    if not text or ';' in text or '\\!' in text:
        return False
    lowered = text.lower()
    if not lowered.startswith('select '):
        return False
    return _DANGEROUS_PSQL_RE.search(lowered) is None


def _exec_argv_ok(args):
    """Exact argv shapes for the postgres maintenance programs.

    Trailing arguments used to be unconstrained, which let a socket caller
    append psql meta-commands or COPY ... TO PROGRAM. Every production
    caller (doctor/backup) uses one of the shapes below.
    """
    stdin = len(args) > 2 and args[2] == '-i'
    offset = 1 if stdin else 0
    if len(args) < 4 + offset:
        return False
    target = args[2 + offset]
    if not isinstance(target, str) or not target or target.startswith('-'):
        return False
    rest = args[3 + offset:]
    if rest == ['pg_isready', '-U', 'postgres', '-d', 'postgres']:
        return not stdin
    if (len(rest) == 10 and rest[:9] == ['pg_dump', '-U', 'postgres', '--clean', '--if-exists',
                                          '--create', '--no-owner', '--no-privileges', '--dbname']
            and re.fullmatch(r'[A-Za-z0-9_.-]+', rest[9])):
        return not stdin
    if rest and rest[0] == 'psql':
        if stdin:
            return rest in (
                ['psql', '-U', 'postgres', '-d', 'postgres', '-v', 'ON_ERROR_STOP=1'],
                ['psql', '-U', 'postgres', '-f', '/docker-entrypoint-initdb.d/01-init-dbs.sql'],
            )
        if len(rest) == 7 and rest[1:6] == ['-U', 'postgres', '-d', 'postgres', '-tAc']:
            return _psql_query_ok(rest[6])
        if len(rest) == 6 and rest[1:5] == ['-U', 'postgres', '-At', '-c']:
            return _psql_query_ok(rest[5])
    return False


def _validate_docker_args(args):
    """Allowlist one exact docker command shape. Returns (ok, error)."""
    if not isinstance(args, list) or len(args) < 3 or args[0] != 'docker':
        return False, 'Only docker commands are transported.'
    if args[1] == 'inspect' and len(args) == 5:
        flag_at = next((i for i, flag in enumerate(args[2:4], start=2)
                        if flag in ('--format', '-f')), None)
        target = args[4] if flag_at == 2 else args[2]
        if flag_at is not None and args[flag_at + 1] in INSPECT_FORMATS and target and not target.startswith('-'):
            return True, None
        return False, 'Unsupported docker inspect invocation.'
    if args[1] == 'ps':
        if args == PS_PROJECT_SCAN or args == PS_ALL_TABLE:
            return True, None
        if '-q' in args and '--filter' in args:
            filters = [args[i + 1] for i, a in enumerate(args) if a == '--filter']
            shaped = (all(re.fullmatch(r'label=com\.docker\.compose\.(project|service)=[\w][\w.-]*', f)
                          for f in filters)
                      and all(a in ('docker', 'ps', '-q', '--filter') or a in filters for a in args)
                      and len(args) == 2 * len(filters) + 2 + 1)
            if shaped:
                return True, None
        return False, 'Unsupported docker ps invocation.'
    if args[1] == 'stats':
        if args[:4] == ['docker', 'stats', '--no-stream', '--format'] and args[4] in STATS_FORMATS:
            if all(re.fullmatch(r'[a-f0-9]{12,64}', arg) for arg in args[5:]):
                return True, None
        return False, 'Unsupported docker stats invocation.'
    if args == ['docker', 'info', '--format', '{{.MemTotal}}']:
        return True, None
    if args[1] == 'restart' and len(args) == 3:
        if isinstance(args[2], str) and args[2] and not args[2].startswith('-'):
            return True, None
        return False, 'Unsupported docker restart invocation.'
    if args[1] == 'logs' and len(args) == 5 and args[2] == '--tail':
        return True, None
    if args[1] == 'exec':
        if _exec_argv_ok(args):
            return True, None
        return False, 'Unsupported docker exec invocation.'
    if args[1] == 'compose':
        if 'ps' not in args:
            return False, 'Only docker compose ps is transported.'
        if len(args) < 6 or args[-1] not in LOG_CONTAINERS:
            return False, 'Unsupported docker compose ps invocation.'
        if args[-2] == 'ps':
            end = len(args) - 2
            seen_quiet = False
        elif len(args) >= 7 and args[-3] == 'ps' and args[-2] == '-q':
            end = len(args) - 3
            seen_quiet = True
        else:
            return False, 'Unsupported docker compose ps invocation.'
        allowed_roots = (Path(ROOT).resolve(), Path('/workspace').resolve())
        directory = None
        i = 2
        while i < end:
            token = args[i]
            if token == '--project-directory':
                if directory is not None or i + 1 >= end:
                    return False, 'Unsupported docker compose invocation.'
                candidate = args[i + 1]
                if candidate not in (str(ROOT), '/workspace'):
                    return False, 'Unsupported compose project directory.'
                directory = candidate
                i += 2
            elif token == '-f':
                if i + 1 >= end:
                    return False, 'Unsupported compose file.'
                compose_file = args[i + 1]
                if (not compose_file or compose_file.startswith('-')
                        or not any(Path(compose_file).resolve().is_relative_to(root) for root in allowed_roots)):
                    return False, 'Unsupported compose file.'
                i += 2
            elif token == '-q' and not seen_quiet:
                seen_quiet = True
                i += 1
            else:
                return False, 'Unsupported docker compose ps invocation.'
        if directory is None or not seen_quiet:
            return False, 'Unsupported docker compose invocation.'
        return True, None
    return False, 'Unsupported docker command.'


def docker_run(args, input_bytes=None, timeout=30):
    """Run one allowlisted docker command, scoped to this Compose project."""
    ok, error = _validate_docker_args(args)
    if not ok:
        return 404, {'error': error}
    try:
        if args[1] == 'restart':
            labels = _label_line(args[2])
            if labels is None or labels[0] != _own_project():
                return 404, {'error': 'Refusing to restart a container outside this stack.'}
            if labels[1] not in RESTART_SERVICES:
                return 400, {'error': f'Unsupported service: {labels[1]}.'}
        elif args[1] == 'inspect':
            target = args[4] if args[2] in ('--format', '-f') else args[2]
            labels = _label_line(target)
            if labels is None or labels[0] != _own_project():
                return 404, {'error': 'Container is outside this Compose project.'}
        elif args[1] == 'logs':
            if not isinstance(args[3], str) or not re.fullmatch(r'[0-9]+', args[3]) or not (1 <= int(args[3]) <= 200):
                return 400, {'error': 'Unsupported log tail.'}
            if args[4] not in _project_container_ids():
                return 404, {'error': 'Container is outside this Compose project.'}
        elif args[1] == 'exec':
            offset = 1 if args[2] == '-i' else 0
            labels = _label_line(args[2 + offset])
            if labels is None or labels[0] != _own_project() or labels[1] != 'shared-postgres':
                return 404, {'error': "Exec is limited to this project's shared-postgres."}
            if input_bytes and args[2] != '-i':
                return 400, {'error': 'Stdin is only accepted for psql restore execs.'}
        res = subprocess.run(args, capture_output=True, input=input_bytes, timeout=timeout)
        return 200, {
            'returncode': res.returncode,
            'stdout': base64.b64encode(res.stdout or b'').decode('ascii'),
            'stderr': base64.b64encode(res.stderr or b'').decode('ascii'),
        }
    except subprocess.TimeoutExpired:
        return 504, {'error': 'Docker command timed out.'}
    except Exception as run_error:
        return 502, {'error': f'Docker command failed: {redact(str(run_error))}'}


def manage_tunnel(action, token=None):
    """Run the local cloudflared lifecycle inside this Compose project."""
    if action not in ('start', 'stop', 'restart', 'status'):
        return 400, {'success': False, 'action': action, 'error': 'Unknown tunnel action.'}
    if action in ('start', 'restart') and not token:
        return 400, {'success': False, 'action': action,
                      'error': 'Cloudflare Tunnel Token is not configured. Enter your tunnel token first.'}
    extras = (token,) if token else ()
    try:
        project = _own_project()
        run_env = dict(os.environ)
        if action in ('start', 'restart'):
            run_env['AIO_TUNNEL_REPLICAS'] = '1'
            run_env['CLOUDFLARE_TUNNEL_TOKEN'] = token
        compose = ['docker', 'compose', '-p', project, '--project-directory', str(ROOT),
                   '-f', str(ROOT / COMPOSE_FILE)]
        if action == 'start':
            cmd = compose + ['up', '-d', 'cloudflared']
        elif action == 'stop':
            cmd = compose + ['stop', 'cloudflared']
        elif action == 'restart':
            cmd = compose + ['up', '-d', '--force-recreate', 'cloudflared']
        else:
            cmd = compose + ['ps', 'cloudflared', '--format', 'json']
        res = subprocess.run(cmd, env=run_env, capture_output=True, text=True,
                             encoding='utf-8', errors='replace', timeout=60)
        output = (res.stdout or res.stderr or '').strip()
        if res.returncode != 0:
            return 502, {'success': False, 'action': action,
                         'output': redact(output, extras), 'error': redact(output, extras) or 'docker compose failed.'}
        if action in ('start', 'restart'):
            time.sleep(1.0)
            selected = subprocess.run(compose + ['ps', '--all', '-q', 'cloudflared'],
                                      capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=15)
            ids = (selected.stdout or '').strip().splitlines()
            if selected.returncode != 0 or len(ids) != 1:
                return 502, {'success': False, 'action': action, 'status': 'unknown',
                             'error': "Could not locate this stack's tunnel container. Check service status and retry."}
            insp = subprocess.run(['docker', 'inspect', '-f', '{{.State.Status}} {{.State.Running}}', ids[0]],
                                  capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=10)
            if (insp.stdout or '').strip().lower() != 'running true':
                logs_res = subprocess.run(['docker', 'logs', '--tail', '6', ids[0]],
                                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=10)
                err_log = (logs_res.stdout or logs_res.stderr or '').strip()
                subprocess.run(compose + ['stop', 'cloudflared'], capture_output=True, timeout=15)
                return 502, {'success': False, 'action': action, 'status': 'failed',
                             'error': redact(f'aio-tunnel container failed to run '
                                             f'({err_log or "container exited immediately"}). '
                                             'Verify your Cloudflare Tunnel Token is valid.', extras)}
            return 200, {'success': True, 'action': action, 'status': 'running',
                         'output': 'aio-tunnel container is running. Cloudflare connectivity has not been verified.'}
        return 200, {'success': True, 'action': action, 'status': 'ok', 'output': redact(output, extras)}
    except Exception as tunnel_error:
        return 502, {'success': False, 'action': action, 'error': redact(str(tunnel_error), extras)}


def host_path(path, host_root):
    if path == '/workspace' or path.startswith('/workspace/'):
        return host_root.rstrip('/') + path[len('/workspace'):]
    return path


def daemon_host_path(path):
    # Bind sources only: the daemon normalizes /run/desktop/mnt/host/... for
    # bind mounts, but its BuildKit rejects that form as a build context
    # ("path not found") while accepting the native Windows path. So bind
    # sources are translated here and build contexts are passed through raw
    # (see rewrite_mount_paths).
    if re.match(r'^[A-Za-z]:[\\/]', path):
        tail = re.sub('/+', '/', path[2:].replace('\\', '/')).lstrip('/')
        return '/run/desktop/mnt/host/' + path[0].lower() + '/' + tail
    return path


def rewrite_mount_paths(config, host_root):
    """Translate host bind sources, never container destinations or environment values.

    Build contexts are deliberately left untouched: the rendered config
    carries them as absolute /workspace paths, and compose inside this
    container streams them client-side from the bind mount. Rewriting them
    to host paths breaks on current Docker Desktop (its BuildKit rejects
    the /run/desktop form, and the Linux compose client treats a Windows
    path as relative).
    """
    for service in config['services'].values():
        for mount in service.get('volumes', []):
            if mount.get('type') == 'bind':
                mount['source'] = daemon_host_path(host_path(mount['source'], host_root))
    return config


def command_json(arguments, env=None):
    try:
        result = subprocess.run(arguments, check=True, capture_output=True, text=True,
                                encoding='utf-8', errors='replace', timeout=30, env=env)
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or error.stdout or '').strip()
        raise RuntimeError(f"{' '.join(arguments)} failed (exit {error.returncode})" + (f": {detail[-2000:]}" if detail else '')) from error
    return json.loads(result.stdout)


def project_identity(inspect):
    project = inspect['Config'].get('Labels', {}).get('com.docker.compose.project')
    host_root = next((mount['Source'] for mount in inspect['Mounts'] if mount['Destination'] == '/workspace'), None)
    if not project or not host_root:
        raise RuntimeError('Controller must be started by the project Compose file')
    # Docker Desktop reports Windows bind sources in its Unix form
    # (/run/desktop/mnt/host/c/... or /mnt/c/...). Convert back to the
    # native Windows path: rewrite_mount_paths re-translates for binds and
    # passes the native form to build contexts, which BuildKit requires.
    match = re.match(r'^/(?:run/desktop/mnt/host|mnt)/([A-Za-z])/(.*)$', host_root)
    if match:
        drive, tail = match.groups()
        host_root = drive.upper() + ':\\' + tail.replace('/', '\\')
    return project, host_root


def read_env_values():
    """Read the workspace .env with the shared parser; {} if unreadable.

    Last occurrence wins, matching parse_env_text(), the portal reader,
    and Docker Compose/dotenv behavior. Commented and malformed lines
    are skipped.
    """
    try:
        lines = (ROOT / '.env').read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return {}
    values = {}
    for line in lines:
        parsed = parse_env_line(line)
        if parsed is not None:
            values[parsed[0]] = parsed[1]
    return values


def _private_env_values():
    """Collect secret values from .env once for log redaction."""
    try:
        lines = (ROOT / '.env').read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        lines = []
    private = set()
    for entry in lines:
        parsed = parse_env_line(entry)
        if parsed is None:
            continue
        key, value = parsed
        if any(item in key for item in ('KEY', 'PASSWORD', 'TOKEN', 'ENCRYPTED', 'SECRET', 'MANIFEST_URL', 'WEBHOOK', 'AIO_LIVE_TV_', 'AIO_LIVE_TV_XTREAM_URL', 'DISCORD_WEBHOOK_URL', 'TORRENTIO_URL', 'NZB_INDEXER_URL', 'USENET_PASS', 'USENET_USER')):
            if len(value) >= 4:
                private.add(value)
            if key.endswith('_B64'):
                try:
                    decoded = base64.b64decode(value).decode('utf-8', 'replace')
                except Exception:
                    decoded = ''
                if len(decoded) >= 4:
                    private.add(decoded)
    return sorted(private, key=len, reverse=True)


def redact(line, extra_secrets=()):
    # Parsed (unquoted) values are what programs actually log, so a quoted
    # secret in .env is now redacted where the old raw-value scan missed
    # it. Every line is considered, including duplicate keys.
    values = list(_private_env_values())
    for secret in extra_secrets or ():
        if isinstance(secret, str) and len(secret) >= 4:
            values.append(secret)
    for value in sorted(set(values), key=len, reverse=True):
        line = line.replace(value, '[REDACTED]').replace(urllib.parse.quote(value, safe=''), '[REDACTED]')
    line = re.sub(r'(/stremio/)[^/\s]+/[^/\s]+', r'\1[REDACTED]', line)
    line = re.sub(r'(/jellyfin/)[^/\s]+/[^/\s]+', r'\1[REDACTED]', line)
    return re.sub(r'([?&](?:api[_-]?key|apikey|access[_-]?(?:key|token)|secret|auth|token|password|key)=)[^&\s]+', r'\1[REDACTED]', line.rstrip(), flags=re.IGNORECASE)


def log_command(arguments, step, timeout=900, allowed_codes=(0,)):
    with LOCK:
        JOB['step'] = step
    with tempfile.TemporaryFile(mode='w+t', encoding='utf-8', errors='replace') as output:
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


def render_project():
    own = command_json(['docker', 'inspect', os.environ['HOSTNAME']])[0]
    project, host_root = project_identity(own)
    if COMPOSE_FILE not in ('docker-compose.yml', 'compose.manager.yml'):
        raise RuntimeError('Unsupported Compose definition')
    compose = ['docker', 'compose', '-p', project, '--project-directory', str(ROOT), '-f', str(ROOT / COMPOSE_FILE)]
    env_values = read_env_values()
    replica_flags = derive_replica_flags(env_values) if derive_replica_flags is not None else {}
    # Runtime-saved values in the shared env file (written via the portal
    # save-env endpoint) must win over this container's deployment env:
    # empty auto-collected values here would otherwise shadow them (e.g.
    # NZB_INDEXER_URL saved just before apply). Deployment secrets stay
    # pinned from the deployment env so the render matches stack-up.
    protected = {'SECRET_KEY', 'POSTGRES_PASSWORD', 'PROWLARR_API_KEY',
                 'PICTORIUM_ADMIN_TOKEN', 'BTTRSUBS_CONFIG_SECRET',
                 'ADDON_PASSWORD', 'AIO_RELEASE_LOCK_B64', 'AIO_IMAGE_TAG'}
    runtime_protected = {'AIO_CONTROL_TOKEN', 'AIO_COMPOSE_FILE', 'DOCKER_HOST',
                         'PATH', 'HOME', 'USER', 'LOGNAME', 'SHELL', 'TMPDIR'}
    runtime_protected_prefixes = ('PYTHON', 'LD_')

    def _is_runtime_protected(name):
        upper = name.upper()
        return upper in runtime_protected or upper.startswith(runtime_protected_prefixes)

    render_env = dict(os.environ)
    # The shared env file's parser deliberately keeps inline comments in
    # values (e.g. PORT_PICTORIUM=8090 # host port). Process env takes
    # precedence over compose's own dotenv parsing at render, which strips
    # them — so strip here too, or the raw comment breaks the render
    # (invalid hostPort). Same splitter as tools/env_secrets.py.
    for key, value in env_values.items():
        if value and key not in protected and not _is_runtime_protected(key):
            render_env[key] = re.split(r'\s+#', value, maxsplit=1)[0].rstrip()
    for key in protected:
        if key == 'ADDON_PASSWORD' and env_values.get('AIO_PORTAL_MANAGED_PASSWORD', '').strip().lower() == 'true' and env_values.get(key):
            render_env[key] = re.split(r'\s+#', env_values[key], maxsplit=1)[0].rstrip()
            continue
        if not render_env.get(key) and env_values.get(key):
            render_env[key] = re.split(r'\s+#', env_values[key], maxsplit=1)[0].rstrip()
    for key, value in replica_flags.items():
        if not _is_runtime_protected(key):
            render_env[key] = value
    rendered = rewrite_mount_paths(
        command_json(compose + ['--profile', '*', 'config', '--format', 'json'], env=render_env),
        host_root,
    )
    release_value = os.environ.get('AIO_RELEASE_LOCK_B64', '')
    if not release_value:
        release_value = env_values.get('AIO_RELEASE_LOCK_B64', '')
    if release_value:
        rendered = apply_images(rendered, decode_lock(release_value))
    return project, rendered, env_values


def apply():
    temporary = None
    try:
        project, rendered, env_values = render_project()
        apply_image_holds(project, rendered)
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
        databases = [name for name in ('shared-postgres', 'shared-redis') if name in services]
        up = ['up', '-d', '--no-deps', '--no-build', '--wait', '--wait-timeout', '600']
        if databases:
            log_command(run + up + databases, 'Applying database settings')
        for initializer in ('init-configs',):
            if initializer in rendered['services']:
                log_command(run + ['run', '--rm', '--no-deps', initializer], 'Preparing application storage')
        # --no-deps is essential: portal depends on controller, and following that
        # dependency could replace this very controller halfway through its job.
        applications = [name for name in services if name not in databases]
        if applications:
            try:
                log_command(run + up + applications, 'Applying keys and starting services')
            except (RuntimeError, OSError) as error:
                # One unhealthy service must not stop the apply: bootstrap
                # still runs, and a genuinely dead core service (aiostreams)
                # fails there with a clearer error than this up-step would.
                with LOCK:
                    JOB['logs'].append(redact(f'Warning: {error}. Continuing so bootstrap can still run.'))
        bootstrap_code = log_command(
            run + ['run', '--rm', '--no-deps', 'stack-bootstrap'],
            'Connecting indexers, metadata, subtitles and players',
            allowed_codes=(0, 2),
        )
        # Local Yomi serves AIOMetadata's MAL data. The bootstrap resolves
        # the base URL (local when reachable, Tenrai cloud otherwise) and
        # persists it to .env for the aiometadata container env. Recreate
        # AIOMetadata when the base changed, so its warm-up caches come
        # from the right source in a single apply. Yomi scrapes on demand
        # (Node/SQLite), so there is no database seeding step here.
        # Include zero replicas: switching Yomi off must refresh the fallback too.
        if 'yomi' in candidate_services:
            yomi_base_changed = (
                read_env_values().get('JIKAN_API_BASE', '').rstrip('/')
                != env_values.get('JIKAN_API_BASE', '').rstrip('/'))
            if yomi_base_changed and 'aiometadata' in services:
                # The rendered config baked in the pre-bootstrap env; patch
                # the resolved Yomi base in (mirroring the alias refresh
                # for aiostreams below) so the recreate lands in this apply.
                new_base = read_env_values().get('JIKAN_API_BASE', '').rstrip('/')
                if new_base:
                    aiom_env = rendered['services']['aiometadata'].setdefault('environment', {})
                    aiom_env['JIKAN_API_BASE'] = new_base
                    aiom_env['JIKAN_API_URL'] = new_base
                    Path(temporary).write_text(json.dumps(rendered))
                try:
                    log_command(run + up + ['aiometadata'], 'Refreshing AIOMetadata metadata source')
                except (RuntimeError, OSError) as error:
                    with LOCK:
                        JOB['logs'].append(redact(f'Warning: {error}. AIOMetadata restart skipped; it will pick up the new Yomi base on its next restart.'))
        # AIOStreams caches Prowlarr's indexer list (tier tags included)
        # at startup, so changed aio-main/aio-fallback assignments only
        # take effect after a restart. The bootstrap persists a digest
        # of the assignments to .env; restart when it moved.
        tags_state_changed = (
            read_env_values().get('PROWLARR_TIER_TAGS_STATE', '')
            != env_values.get('PROWLARR_TIER_TAGS_STATE', ''))
        if tags_state_changed and 'aiostreams' in applications:
            try:
                log_command(run + ['restart', 'aiostreams'], 'Refreshing Prowlarr indexer tags')
            except (RuntimeError, OSError) as error:
                with LOCK:
                    JOB['logs'].append(redact(f'Warning: {error}. AIOStreams restart skipped; Prowlarr tier tags apply on its next restart.'))
        aio = rendered['services'].get('aiostreams', {}).get('environment', {})
        if 'aiostreams' in applications and (ROOT / '.env').is_file():
            # Import the refreshed profile link before declaring the stack ready.
            # AIOStreams reads aliases from its environment at startup.
            # Last occurrence wins, as the previous loop over the raw lines did.
            previous_alias = aio.get('ALIASED_CONFIGURATIONS', '')
            for line in (ROOT / '.env').read_text(encoding='utf-8', errors='replace').splitlines():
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
        message = redact(str(error))
        with LOCK:
            JOB['logs'].append(message)
            JOB.update(status='failed', step='Setup needs attention', exit_code=1)
            tail = list(JOB['logs'])[-20:]
        # Fast-fail signal for the all-in-one appliance: the entrypoint only
        # writes this marker for its own failures, so without it a controller
        # setup failure leaves the appliance probe looping until deadline.
        try:
            Path('/runtime/appliance-startup-failed').write_text(
                f'Controller setup failed: {type(error).__name__}: {message}\n')
        except OSError:
            pass  # manager mode: no shared runtime dir, nothing to signal
        print(f"setup failed: {type(error).__name__}: {message}", flush=True)
        for line in tail:
            print(f"setup log: {line}", flush=True)
    finally:
        if temporary:
            Path(temporary).unlink(missing_ok=True)


# The authenticated API never accepts image references, paths or service names.
# Only these applications can be refreshed, against the deployment's own
# Compose references (or immutable release lock), and only if already healthy.
UPDATE_SERVICES = ('aiostreams', 'aiometadata', 'prowlarr', 'zilean', 'yomi',
                   'pictorium', 'flaresolverr', 'bttrsubs')
UPDATE_FILE = Path('/runtime/updates.json')
UPDATE_WEEK = 7 * 24 * 60 * 60
UPDATE_BUSY = False


def update_state():
    if UPDATE_FILE.is_symlink():
        raise ValueError('Invalid maintenance state')
    if UPDATE_FILE.exists():
        return json.loads(UPDATE_FILE.read_text(encoding='utf-8'))
    return {'next': None, 'last': None, 'results': {}, 'rollback': {}, 'holds': {}}


def update_status():
    with LOCK:
        state = update_state()
        return {'running': UPDATE_BUSY, 'next': state['next'], 'last': state['last'],
                'results': state['results'], 'rollback': sorted(state['rollback'])}


def image_tag(project, name, image_id):
    if name not in UPDATE_SERVICES or not LOCAL.fullmatch(image_id):
        raise ValueError('Invalid recovery image')
    return f'aio-recovery-{project}-{name}:' + image_id.removeprefix('sha256:')


def apply_image_holds(project, config):
    # Normal setup must not immediately reinstall a failed image. A new
    # deployment pin or successful explicit update supersedes this hold.
    for name, hold in update_state()['holds'].items():
        service = config['services'].get(name)
        if service and service.get('image') == hold['target']:
            service['image'] = image_tag(project, name, hold['id'])


def update_command(*args, timeout=600):
    # Never include Docker output or rendered configuration in status/logs.
    return subprocess.run(['docker', *args], capture_output=True, check=True, text=True,
                          encoding='utf-8', errors='replace', timeout=timeout).stdout.strip()


def service_id(project, name):
    args = ['ps', '-q', '--no-trunc',
            '--filter', f'label=com.docker.compose.project={project}',
            '--filter', f'label=com.docker.compose.service={name}']
    ids = update_command(*args, timeout=15).split()
    return ids[0] if len(ids) == 1 else None


def verified_snapshot(project):
    portal = service_id(project, 'portal')
    if not portal:
        raise RuntimeError('Portal unavailable')
    # The full archive streams PostgreSQL through the controller RPC as one
    # response. Avoid buffering a multi-GB database for an image-only rollback.
    script = """from pathlib import Path
import tarfile
from tools.backup import create_backup
path = create_backup(root=Path('/app'), label='pre-update', configuration_only=True)
with tarfile.open(path, 'r:gz') as archive:
    env = archive.getmember('.env')
    if not env.isfile() or not env.size:
        raise RuntimeError('Missing settings')
"""
    update_command('exec', '-w', '/app', portal, 'python3', '-c', script, timeout=1200)


def deploy_image(project, config, name, image):
    # Use an override in the temporary config only. No project files are changed.
    service = config['services'][name]
    rendered = {**config, 'services': {**config['services'], name: {**service, 'image': image}}}
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / 'maintenance.json'
        path.write_text(json.dumps(rendered), encoding='utf-8')
        update_command('compose', '-p', project, '-f', str(path), 'up', '-d', '--no-deps',
                       '--no-build', '--pull', 'never', '--wait', '--wait-timeout', '600',
                       name, timeout=660)


def restore_image(project, config, name, state):
    previous = state['rollback'][name]
    tag = image_tag(project, name, previous['id'])
    if update_command('image', 'inspect', '--format', '{{.Id}}', tag) != previous['id']:
        raise RuntimeError('Recovery image missing')
    deploy_image(project, config, name, tag)
    state['holds'][name] = state['rollback'].pop(name)


def update_application(project, config, name, state):
    service = config['services'][name]
    target = service['image']
    container = service_id(project, name)
    if not container:
        return
    current = command_json(['docker', 'inspect', container])[0]
    if current['State'].get('Health', {}).get('Status') != 'healthy':
        state['results'][name] = 'Skipped because the container is not healthy'
        return
    old = current['Image']
    if not LOCAL.fullmatch(target):
        if PIN.fullmatch(target) and current['Config']['Image'] == target:
            state['results'][name] = 'Up to date'
            return
        update_command('pull', target)
    candidate = update_command('image', 'inspect', '--format', '{{.Id}}', target)
    if candidate == old:
        state['results'][name] = 'Up to date'
        return
    if not LOCAL.fullmatch(candidate):
        raise RuntimeError('Image unavailable')
    if 'backup' not in state['results']:
        state['results']['backup'] = 'Creating and verifying a backup'
        save_private(UPDATE_FILE, state)
        verified_snapshot(project)
        state['results']['backup'] = 'Verified'
    # Pin the previous image before replacement and persist recovery metadata
    # first, so the rollback action survives a controller restart.
    update_command('image', 'tag', old, image_tag(project, name, old))
    state['rollback'][name] = {'id': old, 'target': target}
    state['results'][name] = 'Waiting for health check'
    save_private(UPDATE_FILE, state)
    try:
        deploy_image(project, config, name, target)
    except (OSError, subprocess.SubprocessError, RuntimeError):
        state['next'] = None
        state['holds'][name] = state['rollback'][name]
        try:
            restore_image(project, config, name, state)
        except (OSError, RuntimeError, subprocess.SubprocessError, ValueError):
            state['results'][name] = 'Rollback failed. Check the container logs'
        else:
            state['results'][name] = 'Update failed. Previous image restored'
        return False
    state['holds'].pop(name, None)
    state['results'][name] = 'Updated'


def run_updates(rollback=False):
    global UPDATE_BUSY
    try:
        state = update_state()
        state['results'] = {}
        if state['next']:
            state['next'] = None if rollback else int(time.time()) + UPDATE_WEEK
        save_private(UPDATE_FILE, state)
        try:
            project, config, _ = render_project()
            for name in UPDATE_SERVICES:
                service = config['services'].get(name, {})
                health = service.get('healthcheck', {})
                if (not service.get('image') or service.get('build') or service.get('profiles')
                        or service.get('deploy', {}).get('replicas') == 0 or not health.get('test')
                        or health.get('disable') or health['test'][0] == 'NONE'):
                    continue
                if rollback and name not in state['rollback']:
                    continue
                try:
                    if rollback:
                        restore_image(project, config, name, state)
                        state['results'][name] = 'Restored'
                    else:
                        if update_application(project, config, name, state) is False:
                            break
                except (OSError, RuntimeError, subprocess.SubprocessError, ValueError):
                    if state['results'].get('backup') not in (None, 'Verified'):
                        state['results']['backup'] = 'Backup incomplete. No applications changed'
                        break
                    state['results'].setdefault(name, 'Restore failed' if rollback else 'Image check failed')
                save_private(UPDATE_FILE, state)
        except Exception:
            state['results']['controller'] = 'Maintenance interrupted. Check Compose settings and logs'
        state['last'] = int(time.time())
        save_private(UPDATE_FILE, state)
    finally:
        with LOCK:
            UPDATE_BUSY = False


def request_updates(action):
    global UPDATE_BUSY
    with LOCK:
        if UPDATE_BUSY or JOB['status'] == 'running':
            return 409
        state = update_state()
        if action in ('enable', 'disable'):
            state['next'] = int(time.time()) + UPDATE_WEEK if action == 'enable' else None
            save_private(UPDATE_FILE, state)
            return 200
        if action == 'scheduled' and (not state['next'] or state['next'] > time.time()):
            return 204
        if action not in ('scheduled', 'run', 'rollback'):
            return 404
        if action == 'rollback' and not state['rollback']:
            return 409
        UPDATE_BUSY = True
    threading.Thread(target=run_updates, args=(action == 'rollback',), daemon=True).start()
    return 202


def schedule_updates():
    while True:
        time.sleep(60)
        try:
            request_updates('scheduled')
        except (OSError, ValueError, KeyError):
            print('Maintenance state unavailable', flush=True)


def control_authorized(provided):
    expected = os.environ.get('AIO_CONTROL_TOKEN', '')
    return bool(expected) and hmac.compare_digest(str(provided or ''), expected)


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def respond(self, status, value):
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())

    def do_GET(self):
        if not control_authorized(self.headers.get('X-AIO-Control-Token')):
            self.respond(401, {'error': 'unauthorized'})
            return
        url = urllib.parse.urlsplit(self.path)
        if url.path == '/updates':
            try:
                self.respond(200, update_status())
            except (OSError, KeyError, ValueError):
                self.respond(503, {'error': 'Maintenance state unavailable'})
            return
        if url.path == '/status':
            with LOCK:
                snapshot = {**JOB, 'updating': UPDATE_BUSY, 'logs': list(JOB['logs'])}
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
        if not control_authorized(self.headers.get('X-AIO-Control-Token')):
            self.respond(401, {'error': 'unauthorized'})
            return
        if self.path in ('/updates/run', '/updates/rollback', '/updates/enable', '/updates/disable'):
            try:
                status = request_updates(self.path.rsplit('/', 1)[1])
                self.respond(status, update_status())
            except (OSError, KeyError, ValueError):
                self.respond(503, {'error': 'Maintenance state unavailable'})
            return
        if self.path == '/rebuild-lumiere':
            # Synchronous one-shot: there is no job state to queue behind.
            status, payload = rebuild_lumiere()
            self.respond(status, payload)
            return
        if self.path == '/tunnel':
            try:
                length = int(self.headers.get('Content-Length') or 0)
            except (ValueError, TypeError):
                self.respond(400, {'success': False, 'error': 'Invalid tunnel payload.'})
                return
            if length < 0 or length > 8192:
                self.respond(413, {'success': False, 'error': 'Tunnel payload too large.'})
                return
            try:
                body = json.loads(self.rfile.read(length)) if length > 0 else {}
                if not isinstance(body, dict):
                    raise ValueError('Tunnel payload must be an object')
                action = str(body.get('action') or '')
                token = str(body.get('token') or '')
            except Exception:
                self.respond(400, {'success': False, 'error': 'Invalid tunnel payload.'})
                return
            status, payload = manage_tunnel(action, token or None)
            self.respond(status, payload)
            return
        if self.path == '/docker-run':
            try:
                length = int(self.headers.get('Content-Length') or 0)
                if length <= 0 or length > 32 * 1024 * 1024:
                    self.respond(413, {'error': 'Invalid docker-run payload size.'})
                    return
                body = json.loads(self.rfile.read(length))
                args = body.get('args')
                raw_input = body.get('input')
                if raw_input is None or raw_input == '':
                    input_bytes = None
                elif isinstance(raw_input, str):
                    input_bytes = base64.b64decode(raw_input, validate=True) or None
                else:
                    raise ValueError('docker-run input must be base64 text')
                timeout = min(max(int(body.get('timeout') or 30), 1), 600)
            except Exception:
                self.respond(400, {'error': 'Invalid docker-run payload.'})
                return
            status, payload = docker_run(args, input_bytes=input_bytes, timeout=timeout)
            self.respond(status, payload)
            return
        service = self.path.removeprefix('/restart/') if self.path.startswith('/restart/') else None
        if self.path != '/apply' and service not in RESTART_SERVICES:
            self.respond(404, {'error': 'Unknown action'})
            return
        with LOCK:
            if UPDATE_BUSY or JOB['status'] == 'running':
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
        # The packaged portal runs as uid 1000; the socket volume is
        # portal+controller only, so group-writable access confined to
        # that group is safe and lets the non-root portal connect.
        try:
            os.chown(SOCKET, 0, 1000)
            os.chmod(SOCKET, 0o660)
        except OSError:
            # cap_drop ALL removes CAP_CHOWN, so chown fails in the
            # manager bundle and the socket would stay root:root 0660,
            # which the uid1000 portal cannot connect to. The socket
            # volume is mounted only by the controller and portal, so
            # the world-writable fallback is confined to this stack.
            print("control socket chown failed; falling back to 0666", flush=True)
            os.chmod(SOCKET, 0o666)
        threading.Thread(target=schedule_updates, daemon=True).start()
        server.serve_forever()
