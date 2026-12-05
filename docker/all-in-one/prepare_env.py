"""Persist appliance settings without shell interpolation or credential logging."""
import os
from pathlib import Path
import re
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.usenet_config import form_updates
from tools.env_secrets import (
    INTERNAL_SECRET_DEFAULTS,
    ACTIVE_SETTING,
    has_saved_stack_data,
    missing_secrets,
    normalized_value,
    parse_settings,
    secrets_to_preserve,
)


def prepare(root, data, environment):
    root, data = Path(root), Path(data)
    data.mkdir(parents=True, exist_ok=True)
    target = data / '.env'
    if target.is_symlink():
        raise ValueError('Saved .env is a symlink; restore a regular private configuration file')
    source = target if target.exists() else root / '.env'
    if not source.exists():
        if has_saved_stack_data(data):
            raise ValueError('Saved stack data exists but .env is missing; restore .env from backup before setup')
        source = root / '.env.example'
    lines = source.read_text(encoding='utf-8-sig').splitlines()
    template = (root / '.env.example').read_text(encoding='utf-8')
    allowed = set(re.findall(r'^\s*(?:#\s*)?([A-Z][A-Z0-9_]*)=', template, re.M))
    existing = parse_settings(lines)
    incoming = {key: value for key, value in environment.items() if key in allowed and value}
    if normalized_value(existing.get('AIO_PORTAL_MANAGED_PASSWORD')) == 'true':
        incoming.pop('ADDON_PASSWORD', None)
    updates = form_updates(incoming, existing)
    addon_password = updates.get('ADDON_PASSWORD') or existing.get('ADDON_PASSWORD', '')
    if normalized_value(addon_password) in ('', 'admin'):
        raise ValueError('Set a unique ADDON_PASSWORD before starting the appliance')
    combined_values = {**existing, **updates}
    preserve_keys = secrets_to_preserve(data, combined_values)
    if preserve_keys:
        print(
            '[Setup] Saved stack data exists; preserving default or empty secret values instead of rotating them. '
            'Restore missing or incorrect values from backup.',
            flush=True,
        )
    updates.update(missing_secrets(
        combined_values,
        preserve_keys=preserve_keys,
    ))
    profile_val = updates.get('COMPOSE_PROFILES', existing.get('COMPOSE_PROFILES', ''))
    if profile_val:
        cleaned = profile_val.split('#', 1)[0].strip().strip("\"'")
        profile_parts = [p.strip().strip("\"'") for p in cleaned.split(',') if p.strip().strip("\"'")]
        migrated = []
        for p in profile_parts:
            normalized = 'core' if p == 'scrapers' else ('anime' if p == 'anime-db' else p)
            if normalized not in migrated:
                migrated.append(normalized)
        if migrated:
            updates['COMPOSE_PROFILES'] = ','.join(migrated)
    for key, value in updates.items():
        if any(c in value for c in '\r\n\x00$\'"'):
            raise ValueError(f'{key} contains unsupported configuration characters')
    output, found = [], set()
    for line in lines:
        match = ACTIVE_SETTING.match(line)
        key = match.group(1) if match else None
        if key in updates and not line.lstrip().startswith('#'):
            if key not in found:
                output.append(f'{key}={updates[key]}')
                found.add(key)
        else:
            output.append(line)
    output.extend(f'{key}={value}' for key, value in updates.items() if key not in found)
    fd, temporary = tempfile.mkstemp(dir=data, prefix='.env-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write('\n'.join(output) + '\n')
        os.chmod(temporary, 0o600)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)
    link = root / '.env'
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(target)


if __name__ == '__main__':
    # The outer container's published ports define the appliance boundary.
    # Inner loopback-only bindings cannot receive those forwarded connections.
    prepare('/app', '/data', {'INTERNAL_BIND_IP': '0.0.0.0', **os.environ})
