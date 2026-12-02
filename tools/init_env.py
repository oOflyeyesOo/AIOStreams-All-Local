"""Create or safely complete a private .env from the repository template."""
from pathlib import Path
import os
import re
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.env_secrets import missing_secrets, secrets_to_preserve


ACTIVE_SETTING = re.compile(r'^\s*([A-Z][A-Z0-9_]*)\s*=\s*(.*)$')
SECRET_KEYS = {
    'ADDON_PASSWORD', 'SECRET_KEY', 'POSTGRES_PASSWORD', 'PROWLARR_API_KEY',
    'POSTERSPLUS_ACCESS_KEY', 'STREMTHRU_AUTH',
}


def initialize(root):
    root = Path(root)
    target = root / '.env'
    if target.is_symlink():
        raise ValueError('.env is a symlink; refusing to replace its target')

    source = target if target.exists() else root / '.env.example'
    if not source.is_file():
        raise FileNotFoundError('Neither .env nor .env.example exists')
    lines = source.read_text(encoding='utf-8-sig').splitlines()
    values = {}
    for line in lines:
        if line.lstrip().startswith('#'):
            continue
        match = ACTIVE_SETTING.match(line)
        if match:
            key, value = match.groups()
            if key in SECRET_KEYS and key in values:
                raise ValueError(f'.env contains duplicate {key} entries; resolve them before setup')
            values[key] = value.strip().strip("\"'")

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
    if not generated:
        if target.exists():
            os.chmod(target, 0o600)
        return False

    for key in generated:
        indices = [
            index for index, line in enumerate(lines)
            if not line.lstrip().startswith('#')
            and (match := ACTIVE_SETTING.match(line))
            and match.group(1) == key
        ]
        if indices:
            lines[indices[-1]] = f'{key}={generated[key]}'
        else:
            lines.append(f'{key}={generated[key]}')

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
