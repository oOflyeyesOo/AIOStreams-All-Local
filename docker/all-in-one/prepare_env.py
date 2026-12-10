"""Persist appliance settings without shell interpolation or credential logging."""
import os
from pathlib import Path
import re
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from init.service_inventory import LEGACY_COMPOSE_PROFILES_KEY, migrate_compose_profiles
from tools.usenet_config import form_updates
from tools.env_secrets import (
    INTERNAL_SECRET_DEFAULTS,
    ACTIVE_SETTING,
    SECRET_KEYS,
    has_saved_stack_data,
    missing_secrets,
    normalized_value,
    parse_settings,
    secrets_to_preserve,
)


def _is_password_or_secret_key(key):
    return key in SECRET_KEYS or key.endswith(('_PASSWORD', '_SECRET', '_KEY', '_TOKEN', '_AUTH'))


def _format_env_value(key, value):
    if any(c in value for c in '\r\n\x00'):
        raise ValueError(f'{key} contains unsupported configuration characters')
    if _is_password_or_secret_key(key):
        # Single-quote literal '$' when possible so Compose does not expand passwords.
        if '$' in value:
            if "'" not in value and not (len(value) >= 2 and value.startswith("'") and value.endswith("'")):
                return f"'{value}'"
            if '"' not in value and '\\' not in value:
                escaped = value.replace('$', '$$')
                return f'"{escaped}"'
            raise ValueError(f'{key} contains unsupported configuration characters')
        return value
    if any(c in value for c in '$\'"'):
        raise ValueError(f'{key} contains unsupported configuration characters')
    return value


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
    legacy_incoming_profiles = environment.get(LEGACY_COMPOSE_PROFILES_KEY, '')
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
    migration_incoming = dict(updates)
    if legacy_incoming_profiles:
        migration_incoming[LEGACY_COMPOSE_PROFILES_KEY] = legacy_incoming_profiles
    migrated_updates, remove_keys = migrate_compose_profiles(existing, migration_incoming)
    for mkey, mval in migrated_updates.items():
        if mkey in updates or mkey in remove_keys or normalized_value(existing.get(mkey, '')) != mval or mkey not in existing:
            updates[mkey] = mval
    for key in list(updates):
        updates[key] = _format_env_value(key, updates[key])
    output, found = [], set()
    for line in lines:
        match = ACTIVE_SETTING.match(line)
        key = match.group(1) if match else None
        if key in remove_keys and not line.lstrip().startswith('#'):
            continue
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
    # Keep bind overrides in process environment only; never persist them to /data/.env.
    os.environ.setdefault('INTERNAL_BIND_IP', '0.0.0.0')
    os.environ.setdefault('PORTAL_BIND_IP', '0.0.0.0')
    prepare_env = {k: v for k, v in os.environ.items() if k not in ('INTERNAL_BIND_IP', 'PORTAL_BIND_IP')}
    prepare('/app', '/data', prepare_env)
