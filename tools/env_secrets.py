"""Shared generation rules for private deployment secrets."""
import os
from pathlib import Path
import re
import secrets


INTERNAL_SECRET_DEFAULTS = {
    'SECRET_KEY': {'e2c019d4536f9a039b56f8f1dfba8919634e2c8846bb1999252c79213bc01b09'},
    'POSTGRES_PASSWORD': {'postgres_supersecret_db_pass_2026', 'postgres'},
    'PROWLARR_API_KEY': {'prowlarr_internal_secret_key_99'},
    # Pictorium editor/admin token. 'admin' is a known weak placeholder
    # and is rotated on sight; any stronger operator-set value is kept.
    'PICTORIUM_ADMIN_TOKEN': {'admin'},
    # BttrSubs per-config encryption. Empty unsafe set: generated when
    # absent/empty, preserved once set (rotating it breaks install URLs).
    'BTTRSUBS_CONFIG_SECRET': set(),
    # Yomi admin bearer token. Generated automatically on fresh installs,
    # preserved once set (and never rotated on existing stacks).
    'YOMI_ADMIN_TOKEN': set(),
    # Shared secret between the portal and controller on their private
    # control socket. Generated when absent/empty, preserved once set;
    # rotating it requires restarting both services with the new value.
    'AIO_CONTROL_TOKEN': set(),
    # Optional Redis password; generated on fresh installs, preserved empty
    # on existing installs with saved data so live stacks are not broken.
    'REDIS_PASSWORD': set(),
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


def parse_env_line(line):
    """Parse one ``.env`` line into ``(key, value)`` or ``None``.

    The line rule shared by the bootstrap loader
    (``init/bootstrap/setup_stack.py``) and the portal reader
    (``docker/all-in-one/portal_server.py``): blank lines and ``#``
    comments are skipped, the key is split on the first ``=``, and the
    value has surrounding whitespace and at most one matching outer pair
    of quote characters (``"..."`` or ``'...'``) stripped. Inline
    comments and unmatched/nested quotes are kept, so values may contain
    ``#`` or literal quote characters.

    An optional leading ``export `` is removed from the key so
    ``export FOO=bar`` parses identically to ``FOO=bar``.
    """
    if not isinstance(line, str):
        return None
    stripped = line.strip()
    if not stripped or stripped.startswith('#') or '=' not in stripped:
        return None
    key, value = stripped.split('=', 1)
    key = key.strip()
    key = re.sub(r'^export(?:\s+|$)', '', key)
    if not key:
        return None
    val = value.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        val = val[1:-1]
    return key, val


def parse_env_text(lines):
    """Parse ``.env`` lines into a dict with :func:`parse_env_line`.

    Last occurrence wins, matching the portal reader's previous
    behaviour when a key appeared twice.
    """
    values = {}
    for line in lines:
        parsed = parse_env_line(line)
        if parsed is not None:
            values[parsed[0]] = parsed[1]
    return values


def has_saved_stack_data(data_root):
    root = Path(data_root)
    try:
        if not root.is_dir():
            return False
    except OSError:
        return False
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_file(follow_symlinks=True):
                            if entry.name != '.env' and not entry.name.startswith('.env-'):
                                return True
                        elif entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                    except OSError:
                        continue
        except OSError:
            continue
    return False


def secrets_to_preserve(data_root, values, include_addon_password=False):
    if not has_saved_stack_data(data_root):
        return set()
    defaults = dict(INTERNAL_SECRET_DEFAULTS)
    defaults.pop('AIO_CONTROL_TOKEN', None)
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
