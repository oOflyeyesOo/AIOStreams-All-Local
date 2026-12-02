"""Shared generation rules for private deployment secrets."""
import secrets


INTERNAL_SECRET_DEFAULTS = {
    'SECRET_KEY': {'e2c019d4536f9a039b56f8f1dfba8919634e2c8846bb1999252c79213bc01b09'},
    'POSTGRES_PASSWORD': {'postgres_supersecret_db_pass_2026', 'postgres'},
    'PROWLARR_API_KEY': {'prowlarr_internal_secret_key_99'},
    'POSTERSPLUS_ACCESS_KEY': {'admin'},
    'STREMTHRU_AUTH': {'admin'},
}

ADDON_PASSWORD_DEFAULTS = {'admin'}


def missing_secrets(values, include_addon_password=False):
    """Return only absent or known-placeholder secrets, without rotating saved values."""
    defaults = dict(INTERNAL_SECRET_DEFAULTS)
    if include_addon_password:
        defaults['ADDON_PASSWORD'] = ADDON_PASSWORD_DEFAULTS
    generated = {}
    for key, unsafe_values in defaults.items():
        value = values.get(key)
        normalized = value.strip().strip("\"'") if isinstance(value, str) else ''
        if not normalized or normalized in unsafe_values:
            generated[key] = secrets.token_hex(32)
    return generated
