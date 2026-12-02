"""Shared generation rules for private deployment secrets."""
from pathlib import Path
import secrets


INTERNAL_SECRET_DEFAULTS = {
    'SECRET_KEY': {'e2c019d4536f9a039b56f8f1dfba8919634e2c8846bb1999252c79213bc01b09'},
    'POSTGRES_PASSWORD': {'postgres_supersecret_db_pass_2026', 'postgres'},
    'PROWLARR_API_KEY': {'prowlarr_internal_secret_key_99'},
    'POSTERSPLUS_ACCESS_KEY': {'admin'},
    'STREMTHRU_AUTH': {'admin'},
}

ADDON_PASSWORD_DEFAULTS = {'admin'}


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
        normalized = value.strip().strip("\"'") if isinstance(value, str) else ''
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
        normalized = value.strip().strip("\"'") if isinstance(value, str) else ''
        if not normalized or normalized in unsafe_values:
            generated[key] = secrets.token_hex(32)
    return generated
