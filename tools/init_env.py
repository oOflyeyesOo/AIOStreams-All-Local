"""Create or safely complete a private .env from the repository template."""
from pathlib import Path
import os
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from init.service_inventory import migrate_compose_profiles
from tools.env_secrets import (
    ACTIVE_SETTING, has_saved_stack_data, missing_secrets, normalized_value, parse_settings,
    secrets_to_preserve,
)


WIZARD_KEYS = ('BASE_URL', 'TMDB_API_KEY', 'TVDB_API_KEY', 'REALDEBRID_API_KEY')


def inline_comment(value):
    quote, escaped = None, False
    for index, char in enumerate(value):
        if escaped:
            escaped = False
        elif char == '\\':
            escaped = True
        elif quote:
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char == '#' and index and value[index - 1].isspace():
            start = index
            while start and value[start - 1].isspace():
                start -= 1
            return value[start:]
    return ''


def _normalize_replica_flag(raw):
    val = normalized_value(raw).lower()
    if val in ('1', 'true', 'yes', 'on'):
        return '1'
    return '0'


def initialize(root, updates=None):
    updates = dict(updates or {})
    for key, value in updates.items():
        if key not in WIZARD_KEYS:
            raise ValueError('Unsupported wizard setting')
        if not isinstance(value, str) or any(ord(c) < 32 or ord(c) == 127 or c.isspace() or c in '$\'"#\\' for c in value):
            raise ValueError(f'{key} contains unsupported configuration characters')
    # Empty answers mean keep the saved value, including its original quoting.
    updates = {key: value for key, value in updates.items() if value}
    root = Path(root)
    target = root / '.env'
    if target.is_symlink():
        raise ValueError('.env is a symlink; refusing to replace its target')
    if not target.exists() and has_saved_stack_data(root / 'data'):
        raise ValueError('Saved stack data exists but .env is missing; restore .env from backup before setup')

    source = target if target.exists() else root / '.env.example'
    if not source.is_file():
        raise FileNotFoundError('Neither .env nor .env.example exists')
    lines = source.read_text(encoding='utf-8-sig').splitlines()
    values = parse_settings(lines)

    preserve_keys = secrets_to_preserve(
        root / 'data',
        values,
        include_addon_password=True,
    )
    if preserve_keys:
        print(
            'Saved stack data exists; preserving default or empty secret values instead of rotating them. '
            'Restore missing or incorrect values from backup.',
            file=sys.stderr,
        )
    generated = missing_secrets(
        values,
        include_addon_password=True,
        preserve_keys=preserve_keys,
    )
    migrated_updates, remove_keys = migrate_compose_profiles(values, updates)
    migration_needed = {}
    if remove_keys:
        migration_needed = {
            key: val for key, val in migrated_updates.items()
            if key not in values or normalized_value(values.get(key, '')) != val
        }
    else:
        if 'AIO_ANIME_REPLICAS' in values:
            norm_anime = _normalize_replica_flag(values.get('AIO_ANIME_REPLICAS', ''))
            if normalized_value(values.get('AIO_ANIME_REPLICAS', '')) != norm_anime:
                migration_needed['AIO_ANIME_REPLICAS'] = norm_anime
        if normalized_value(values.get('CLOUDFLARE_TUNNEL_TOKEN', '')):
            if _normalize_replica_flag(values.get('AIO_TUNNEL_REPLICAS', '')) != '1':
                migration_needed['AIO_TUNNEL_REPLICAS'] = '1'
        elif 'AIO_TUNNEL_REPLICAS' in values and normalized_value(values.get('AIO_TUNNEL_REPLICAS', '')) != '0':
            migration_needed['AIO_TUNNEL_REPLICAS'] = '0'
    replacements = {**generated, **migration_needed, **updates}
    has_removed_lines = any(
        not line.lstrip().startswith('#')
        and (match := ACTIVE_SETTING.match(line))
        and match.group(1) in remove_keys
        for line in lines
    )
    if not replacements and not has_removed_lines and target.exists():
        os.chmod(target, 0o600)
        return False

    filtered_lines = []
    for line in lines:
        if not line.lstrip().startswith('#') and (match := ACTIVE_SETTING.match(line)) and match.group(1) in remove_keys:
            continue
        filtered_lines.append(line)
    lines = filtered_lines

    for key, value in replacements.items():
        indices = [
            index for index, line in enumerate(lines)
            if not line.lstrip().startswith('#')
            and (match := ACTIVE_SETTING.match(line))
            and match.group(1) == key
        ]
        if indices:
            for index in indices:
                # Keep comments alongside an edited setting, including quoted old values.
                old = ACTIVE_SETTING.match(lines[index]).group(2)
                suffix = inline_comment(old)
                lines[index] = f'{key}={value}{suffix}'
        else:
            lines.append(f'{key}={value}')

    descriptor, temporary = tempfile.mkstemp(prefix='.env-', dir=root)
    try:
        if hasattr(os, 'fchmod'):
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write('\n'.join(lines) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        if not hasattr(os, 'fchmod'):
            os.chmod(temporary, 0o600)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return True


def main():
    try:
        changed = initialize(Path.cwd())
    except (OSError, ValueError) as error:
        print(f'Environment setup failed: {error}', file=sys.stderr)
        return 1
    print('.env initialized; missing credentials generated.' if changed else '.env already initialized.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
