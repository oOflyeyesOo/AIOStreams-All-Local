"""Shared generation rules for private deployment secrets."""
from pathlib import Path
import re
import secrets


INTERNAL_SECRET_DEFAULTS = {
    'SECRET_KEY': {'e2c019d4536f9a039b56f8f1dfba8919634e2c8846bb1999252c79213bc01b09'},
    'POSTGRES_PASSWORD': {'postgres_supersecret_db_pass_2026', 'postgres'},
    'PROWLARR_API_KEY': {'prowlarr_internal_secret_key_99'},
    'POSTERSPLUS_ACCESS_KEY': {'admin'},
    'STREMTHRU_AUTH': {'admin'},
}

ADDON_PASSWORD_DEFAULTS = {'admin'}
ACTIVE_SETTING = re.compile(r'^\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=\s*(.*)$')
SECRET_KEYS = set(INTERNAL_SECRET_DEFAULTS) | {'ADDON_PASSWORD'}


def normalized_value(value):
    """Inspect dotenv literals without rewriting saved quoting or interpolation."""
    if not isinstance(value, str):
        return ''
    value = value.strip()
    if value.startswith(('"', "'")):
        quote = value[0]
        end = re.search(r'(?<!\\)' + re.escape(quote), value[1:])
        if end:
            return value[1:end.start() + 1]
    return re.split(r'\s+#', value, maxsplit=1)[0].rstrip()


def parse_settings(lines):
    values = {}
    for line in lines:
        match = ACTIVE_SETTING.match(line)
        if match:
            key, value = match.groups()
            if key in SECRET_KEYS and key in values:
                raise ValueError(f'.env contains duplicate {key} entries; resolve them before setup')
            values[key] = value
    return values


def has_saved_stack_data(data_root):
    root = Path(data_root)
    if not root.is_dir():
        return False
    return any(
        path.is_file() and path.name != '.env' and not path.name.startswith('.env-')
        for path in root.rglob('*')
    )


def secrets_to_preserve(data_root, values, include_addon_password=False):
    if not has_saved_stack_data(data_root):
        return set()
    defaults = dict(INTERNAL_SECRET_DEFAULTS)
    if include_addon_password:
        defaults['ADDON_PASSWORD'] = ADDON_PASSWORD_DEFAULTS
    preserved = set()
    for key, unsafe_values in defaults.items():
        value = values.get(key)
        normalized = normalized_value(value)
        if not normalized or normalized in unsafe_values:
            preserved.add(key)
    return preserved


def missing_secrets(values, include_addon_password=False, preserve_keys=()):
    """Return only absent or known-placeholder secrets, without rotating saved values."""
    defaults = dict(INTERNAL_SECRET_DEFAULTS)
    if include_addon_password:
        defaults['ADDON_PASSWORD'] = ADDON_PASSWORD_DEFAULTS
    preserve_keys = set(preserve_keys)
    generated = {}
    for key, unsafe_values in defaults.items():
        if key in preserve_keys:
            continue
        value = values.get(key)
        normalized = normalized_value(value)
        if not normalized or normalized in unsafe_values:
            generated[key] = secrets.token_hex(32)
    return generated
