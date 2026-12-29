"""Generate the paste-and-deploy stack from the source stack (requires PyYAML)."""
import base64
from pathlib import Path
import sys
import re
import yaml

ROOT = Path(__file__).resolve().parents[1]
# yomi is deliberately absent from PACKAGED: the manager stack pulls the published
# Yomi image (ghcr.io/ooflyeyesoo/yomi, carried through from the source
# Compose image) instead of an aio-local retag, and the release bundle pins
# it by digest like every other image.
PACKAGED = {
    'portal': 'portal', 'controller': 'controller', 'aiostreams': 'aiostreams',
    'stack-bootstrap': 'bootstrap', 'stack-check': 'bootstrap',
    'bttrsubs': 'bttrsubs',
}


class UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        keys = [self.construct_object(key, deep=deep) for key, _ in node.value]
        if len(keys) != len(set(keys)):
            raise ValueError('Duplicate YAML mapping key; refusing to generate deployment')
        return super().construct_mapping(node, deep=deep)


def generate(source):
    source.pop('x-runtime-defaults', None)
    volumes = {'aio-config': {}, 'control-socket': {}}
    for name, service in source['services'].items():
        service.pop('container_name', None)
        service.pop('build', None)
        if service.get('pull_policy') == 'build':
            service.pop('pull_policy', None)
        if name in ('portal', 'stack-bootstrap'):
            # Packaged images align the shared env-file owner with the
            # service user, so the source stack's DAC_OVERRIDE grant
            # (needed for root-owned services there) is not carried over.
            service.pop('cap_add', None)
        if name in PACKAGED:
            service['image'] = '${AIO_IMAGE_PREFIX:-ghcr.io/ooflyeyesoo/aio-local}-' + PACKAGED[name] + ':${AIO_IMAGE_TAG:-latest}'
        # Every host port is configurable in a management app's environment editor.
        if service.get('ports'):
            ports = []
            for original in service['ports']:
                target = original.rsplit(':', 1)[-1]
                numbers = re.findall(r'(?:-?)([0-9]+)', original.rsplit(':', 1)[0])
                default = numbers[-1]
                # A service may publish the same container port twice under
                # different host variables (yomi: PORT_YOMI and
                # PORT_ANIME_META both target 8080). Preserve the variable
                # named in the source port when there is one.
                named = re.findall(r'\$\{(PORT_[A-Z0-9_]+):-([0-9]+)\}', original)
                variable = next((var for var, num in named if num == default),
                                'PORT_' + name.upper().replace('-', '_'))
                if name == 'aiostreams':
                    binding = '${AIOSTREAMS_BIND_IP:-${INTERNAL_BIND_IP:-127.0.0.1}}:'
                elif name == 'portal':
                    binding = ''
                else:
                    binding = '${INTERNAL_BIND_IP:-127.0.0.1}:'
                ports.append(binding + '${' + variable + ':-' + default + '}:' + target)
            service['ports'] = ports
        mounts = []
        for original in service.get('volumes', []):
            host, target, *flags = original.split(':')
            if host.startswith('./data/'):
                volume = host.removeprefix('./data/').replace('/', '-') + '-data'
                volumes[volume] = {}
                mounts.append(':'.join([volume, target, *flags]))
            elif original.startswith('${DOCKER_SOCKET:'):
                mounts.append(original)
            elif host == 'control-socket':
                mounts.append(original)
            elif host == './':
                mounts.append(':'.join(['aio-config', target, *flags]))
            # Everything else is code supplied by a packaged image.
        service['volumes'] = mounts
    portal = source['services']['portal']
    portal.pop('depends_on', None)
    portal.pop('command', None)
    portal['ports'] = [
        '${PORTAL_BIND_IP:-127.0.0.1}:${PORT_PORTAL:-8088}:8088',
        '${PORTAL_BIND_IP:-127.0.0.1}:${PORT_PORTAL_PROXY:-8089}:8089',
    ]
    # Maintenance operates on this project's named volumes, never host paths.
    # postgres-data and redis-data are intentionally excluded: backups run
    # via `docker exec pg_dump` and ephemeral Redis state is never archived.
    for volume in volumes:
        if volume.endswith('-data') and volume not in ('postgres-data', 'redis-data'):
            directory = volume.removesuffix('-data')
            portal['volumes'].append(f'{volume}:/app/data/{directory}')
    existing_keys = {entry.split('=', 1)[0] for entry in portal['environment'] if '=' in entry}
    extra_env = [
        'AIO_ANIME_REPLICAS=${AIO_ANIME_REPLICAS:-0}',
        'AIO_TUNNEL_REPLICAS=${AIO_TUNNEL_REPLICAS:-0}',
        'AIO_IMAGE_TAG=${AIO_IMAGE_TAG:-latest}',
        'AIO_IMAGE_PREFIX=${AIO_IMAGE_PREFIX:-ghcr.io/ooflyeyesoo/aio-local}',
        'PORT_PORTAL=${PORT_PORTAL:-8088}',
        'PORT_PORTAL_PROXY=${PORT_PORTAL_PROXY:-8089}',
        'PORTAL_PROXY_PORT=${PORTAL_PROXY_PORT:-8089}',
        'PORTAL_BIND_IP=${PORTAL_BIND_IP:-127.0.0.1}',
        'INTERNAL_BIND_IP=${INTERNAL_BIND_IP:-127.0.0.1}',
        'DOCKER_SOCKET=${DOCKER_SOCKET:-/var/run/docker.sock}',
        'PROWLARR_API_KEY=${PROWLARR_API_KEY:-}',
        'POSTGRES_PASSWORD=${POSTGRES_PASSWORD:-}',
        'PICTORIUM_ADMIN_TOKEN=${PICTORIUM_ADMIN_TOKEN:-}',
        'BTTRSUBS_CONFIG_SECRET=${BTTRSUBS_CONFIG_SECRET:-}',
        'YOMI_INDEXER_ENABLED=${YOMI_INDEXER_ENABLED:-false}',
        'YOMI_PUBLIC_URL=${YOMI_PUBLIC_URL:-}',
        'YOMI_ADMIN_TOKEN=${YOMI_ADMIN_TOKEN:-}',
        'BYPASSARR_HTTP_PROBE_FIRST=${BYPASSARR_HTTP_PROBE_FIRST:-false}',
        'FLARESOLVERR_LOG_LEVEL=${FLARESOLVERR_LOG_LEVEL:-warn}',
        'BTTRSUBS_PUBLIC_URL=${BTTRSUBS_PUBLIC_URL:-}',
        'BTTRSUBS_MANIFEST_URL=${BTTRSUBS_MANIFEST_URL:-}',
        'JIKAN_API_BASE=${JIKAN_API_BASE:-https://api.tenrai.org/v4}',
    ]
    for name, service in source['services'].items():
        if service.get('ports') and name != 'portal':
            # One entry per distinct PORT_* variable (a service can publish
            # two host ports, e.g. yomi on 8001 and 7006).
            seen = set()
            for port in service['ports']:
                for variable, default in re.findall(r'\$\{(PORT_[A-Z0-9_]+):-([0-9]+)\}', port):
                    if variable not in seen:
                        seen.add(variable)
                        extra_env.append(variable + '=${' + variable + ':-' + default + '}')
    for entry in extra_env:
        key = entry.split('=', 1)[0]
        if key not in existing_keys:
            portal['environment'].append(entry)
            existing_keys.add(key)
    controller = source['services']['controller']
    controller['environment'].append('AIO_COMPOSE_FILE=compose.manager.yml')
    existing = {entry.split('=', 1)[0] for entry in controller['environment']}
    for entry in (
        'AIO_IMAGE_TAG=${AIO_IMAGE_TAG:-latest}',
        'AIO_IMAGE_PREFIX=${AIO_IMAGE_PREFIX:-ghcr.io/ooflyeyesoo/aio-local}',
    ):
        key = entry.split('=', 1)[0]
        if key not in existing:
            controller['environment'].append(entry)
            existing.add(key)
    source_text = (ROOT / 'docker-compose.yml').read_text(encoding='utf-8')
    active_source_lines = '\n'.join(
        line for line in source_text.splitlines() if not line.lstrip().startswith('#')
    )
    existing = {entry.split('=', 1)[0] for entry in controller['environment']}
    for variable in sorted(set(re.findall(r'\$\{([A-Za-z_][A-Za-z0-9_]*)', active_source_lines))):
        if variable not in existing:
            controller['environment'].append(variable + '=${' + variable + ':-}')
            existing.add(variable)
    controller['depends_on'] = {'portal': {'condition': 'service_healthy'}}
    init_sql_text = (ROOT / 'init/postgres/01-init-dbs.sql').read_text(encoding='utf-8')
    b64_sql = base64.b64encode(init_sql_text.encode('utf-8')).decode('ascii')
    source['services']['shared-postgres']['entrypoint'] = [
        'sh',
        '-c',
        f'printf %s {b64_sql} | base64 -d > /docker-entrypoint-initdb.d/01-init-dbs.sql && exec docker-entrypoint.sh "$@"',
        '--',
    ]
    bootstrap_deps = source['services']['stack-bootstrap'].get('depends_on')
    if isinstance(bootstrap_deps, list):
        bootstrap_deps.append('controller')
    elif isinstance(bootstrap_deps, dict):
        bootstrap_deps['controller'] = {'condition': 'service_healthy'}
    else:
        source['services']['stack-bootstrap']['depends_on'] = ['controller']
    # The packaged portal seeds the shared configuration file (mode 0600,
    # owned by uid 1000) in the aio-config volume, so manager bootstrap
    # runs as the same uid to update it and to write the install record
    # into the uid-1000-owned AIOStreams volume. The source stack keeps
    # its root bootstrap on the host bind mount, whose ownership belongs
    # to the host user rather than to any container uid.
    source['services']['stack-bootstrap']['user'] = '1000:1000'
    source['volumes'] = volumes
    return source


class Dumper(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True


def main():
    config = generate(yaml.load((ROOT / 'docker-compose.yml').read_text(encoding='utf-8'), Loader=UniqueLoader))
    text = '# Generated by scripts/generate_manager_compose.py. See DEPLOYMENT.md.\n'
    text += '# Paste this entire file into a Docker Compose stack editor.\n'
    text += yaml.dump(config, Dumper=Dumper, sort_keys=False, width=120)
    target = ROOT / 'compose.manager.yml'
    if '--check' in sys.argv:
        if not target.exists() or target.read_text(encoding='utf-8').replace('\r\n', '\n').strip() != text.replace('\r\n', '\n').strip():
            raise SystemExit('compose.manager.yml is stale; regenerate it')
    else:
        target.write_text(text, encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main()
