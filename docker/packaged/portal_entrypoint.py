"""Refresh packaged UI/configuration while preserving saved keys and application data."""
import os
from pathlib import Path
import sys
import tempfile

for _tools_root in (Path(__file__).resolve().parents[2], Path('/opt/aio'), Path('/app')):
    if (_tools_root / 'tools' / 'env_secrets.py').is_file():
        if str(_tools_root) not in sys.path:
            sys.path.insert(0, str(_tools_root))
        break

from tools.env_secrets import (
    ACTIVE_SETTING,
    missing_secrets,
    normalized_value,
    parse_env_text,
    secrets_to_preserve,
)


def atomic_write(target, content, mode=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=target.parent)
    try:
        if mode is not None and hasattr(os, 'fchmod'):
            os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, 'wb') as output:
            output.write(content)
        if mode is not None and not hasattr(os, 'fchmod'):
            os.chmod(temporary, mode)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def seed(source, destination, environment):
    destination.mkdir(parents=True, exist_ok=True)
    for item in source.rglob('*'):
        if item.is_file():
            atomic_write(destination / item.relative_to(source), item.read_bytes())
    env_path = destination / '.env'
    example_path = destination / '.env.example'
    if env_path.exists():
        lines = env_path.read_text(encoding='utf-8-sig').splitlines()
    elif example_path.exists():
        lines = example_path.read_text(encoding='utf-8-sig').splitlines()
    else:
        lines = []
    values = parse_env_text(lines)
    # Manager settings remain authoritative; provider keys are edited in the UI.
    # Reject dotenv syntax in these settings instead of changing its meaning.
    managed_keys = {key for key in environment if key.startswith('PORT_')}
    updates = {}
    for key in managed_keys | {
        'COMPOSE_PROFILES', 'ENABLE_ANIME_SOURCES', 'ADDON_PASSWORD',
        'PORTAL_AUTH_REQUIRED', 'PORTAL_BIND_IP',
        'AIO_RELEASE_LOCK_B64', 'AIO_IMAGE_TAG', 'AIO_IMAGE_PREFIX',
        'PORT_PORTAL', 'INTERNAL_BIND_IP', 'BASE_URL', 'AIOMETADATA_HOST', 'DOCKER_SOCKET',
    }:
        if key == 'ADDON_PASSWORD' and normalized_value(values.get('AIO_PORTAL_MANAGED_PASSWORD')) == 'true':
            continue
        value = environment.get(key)
        if value:
            if any(char in value for char in ('\n', '\r', '$', '"', "'", '#')):
                raise ValueError(f'{key} contains unsupported configuration characters')
            updates[key] = value
            values[key] = value
    # No manager override: retain portal choices across upgrades, with core as
    # the fresh-install default rather than starting every optional integration.
    if not values.get('COMPOSE_PROFILES', '').strip():
        updates['COMPOSE_PROFILES'] = 'core'
        values['COMPOSE_PROFILES'] = 'core'
    preserve_keys = secrets_to_preserve(destination / 'data', values)
    generated = missing_secrets(values, preserve_keys=preserve_keys)
    updates.update(generated)
    values.update(generated)

    # Preserve comments and formatting; if an active key appeared multiple times,
    # keep the final effective entry and remove earlier duplicates.
    last_active_idx = {}
    for idx, line in enumerate(lines):
        if line.lstrip().startswith('#'):
            continue
        match = ACTIVE_SETTING.match(line)
        if match:
            last_active_idx[match.group(1)] = idx

    output = []
    written = set()
    for idx, line in enumerate(lines):
        if line.lstrip().startswith('#'):
            output.append(line)
            continue
        match = ACTIVE_SETTING.match(line)
        if match:
            key = match.group(1)
            if idx != last_active_idx[key]:
                continue
            if key in updates:
                output.append(f'{key}={updates[key]}')
            else:
                output.append(line)
            written.add(key)
        else:
            output.append(line)
    for key, value in updates.items():
        if key not in written:
            output.append(f'{key}={value}')
    content = ('\n'.join(output) + '\n') if output else ''
    atomic_write(env_path, content.encode('utf-8'), mode=0o600)


if __name__ == '__main__':
    seed(Path('/opt/aio'), Path('/app'), os.environ)
    os.execvp('python3', ['python3', '-u', '/usr/local/lib/aio/portal_server.py'])
