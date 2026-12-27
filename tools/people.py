"""People as child AIOStreams configs linked to the main config.

Each person gets their own AIOStreams userData row whose config carries a
parentConfig pointing at the main (owner) config created by bootstrap. The
mergeStrategies decide what the person may customize inside AIOStreams
without the portal ever writing their config again:

- locked: everything inherits from the owner except the personal content
  fields (languages, resolutions, visual tags), which the person may change
  in their own AIOStreams settings.
- customizer: presets and services extend the owner's, filters and branding
  may be overridden locally, sorting/formatter/misc inherit.

Child configs are created with the stack addon password (the same password
the main config uses), authenticated server-side with the admin login flow
bootstrap uses. The encrypted password returned by AIOStreams is the only
per-person credential stored, in a small registry beside
aiostreams_install.json; it is never sent to the browser on its own (it only
appears inside the person's own player/manifest URLs).
"""
import base64
import copy
import json
import os
import re
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

try:
    from tools import player_users as _pu
except ImportError:  # pragma: no cover - direct tools/ on sys.path
    import player_users as _pu

_LOCK = threading.Lock()
_ALIAS_CACHE = {'key': None, 'aliases': None}
_RESERVED_SLUGS = frozenset(('main', 'local', 'healthz', 'ready', 'version', 'manifest-ready'))

PERSON_FIELDS = ('preferredLanguages', 'preferredResolutions',
                 'preferredVisualTags', 'excludedVisualTags')
TIERS = ('locked', 'customizer')
_SLUG_TRANSLIT = {'ä': 'ae', 'ö': 'oe', 'ü': 'ue', 'Ä': 'ae', 'Ö': 'oe',
                  'Ü': 'ue', 'ß': 'ss', 'æ': 'ae', 'œ': 'oe', 'ø': 'o'}

CUSTOMIZER_MERGE_STRATEGIES = {
    'presets': 'extend', 'services': 'extend', 'filters': 'override',
    'sorting': 'inherit', 'formatter': 'inherit', 'branding': 'override',
    'misc': 'inherit',
}


class PeopleError(RuntimeError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _origin():
    return os.environ.get('AIOSTREAMS_URL', 'http://aiostreams:3000').rstrip('/')


def _pace():
    # Share the player-users pacing window: AIOStreams allows five user-API
    # calls per five seconds, and mutations must never be replayed blindly.
    with _pu._REQUEST_LOCK:
        delay = max(0.0, _pu._NEXT_USER_REQUEST - time.monotonic())
        if delay:
            time.sleep(delay)
        _pu._NEXT_USER_REQUEST = time.monotonic() + 1.1


def slugify(name):
    if not isinstance(name, str):
        raise PeopleError('Enter a name with letters or numbers for this person.')
    text = ''.join(_SLUG_TRANSLIT.get(c, c) for c in name)
    text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')
    slug = re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')[:32].strip('-')
    if not slug:
        raise PeopleError('Enter a name with letters or numbers for this person.')
    if slug in _RESERVED_SLUGS:
        slug += '-2'
    return slug


def _validate_name(name):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 32 or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise PeopleError('Enter a name between 1 and 32 characters.')
    return name.strip()


def _validate_fields(fields):
    if fields is None:
        return {}
    if not isinstance(fields, dict):
        raise PeopleError('Personal preferences must be a list of values per field.')
    clean = {}
    for field, values in fields.items():
        if field not in PERSON_FIELDS:
            raise PeopleError('Unknown person preference field.')
        if (not isinstance(values, list) or len(values) > 20
                or any(not isinstance(v, str) or len(v) > 64 for v in values)):
            raise PeopleError('Each person preference must be a short list of values.')
        clean[field] = list(values)
    return clean


# --- registry ---------------------------------------------------------------

def _registry_path(explicit=None):
    if explicit:
        return explicit
    env_path = os.environ.get('PEOPLE_REGISTRY_PATH')
    if env_path:
        return env_path
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates = [
        os.path.join(root, 'data', 'aiostreams', 'people_registry.json'),
        os.path.join(root, 'data', 'people_registry.json'),
        '/data/aiostreams/people_registry.json',
        '/data/people_registry.json',
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return candidates[0]


def _load_registry(path):
    if not os.path.isfile(path):
        return {'version': 1, 'people': []}
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
    except Exception:
        raise PeopleError('The people registry is unreadable. Fix or remove data/aiostreams/people_registry.json, then refresh.', 500)
    if not isinstance(data, dict) or not isinstance(data.get('people', []), list):
        raise PeopleError('The people registry has an unsupported format.', 500)
    data.setdefault('version', 1)
    data.setdefault('people', [])
    return data


def _save_registry(path, data):
    directory = os.path.dirname(path) or '.'
    os.makedirs(directory, exist_ok=True)
    fd, pending = tempfile.mkstemp(prefix='.people-registry-', dir=directory)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(pending, 0o600)
        except OSError:
            pass
        os.replace(pending, path)
        _ALIAS_CACHE['key'] = None
    except BaseException:
        try:
            os.unlink(pending)
        except OSError:
            pass
        raise


def _view(entry, base):
    uuid = entry.get('uuid', '')
    encrypted = entry.get('encryptedPassword', '')
    alias = entry.get('alias') or None
    view = {
        'id': entry.get('id', ''),
        'name': entry.get('name', entry.get('id', '')),
        'tier': entry.get('tier', 'locked'),
        'uuid': uuid,
        'createdAt': entry.get('createdAt'),
        'alias': alias,
        'aiometadataProfileUuid': entry.get('aiometadataProfileUuid') or None,
        'webPlayerUrl': f"{base}/jellyfin/{uuid}/{encrypted}/web/" if uuid and encrypted else None,
        'manifestUrl': f"{base}/stremio/{uuid}/{encrypted}/manifest.json" if uuid and encrypted else None,
        'aliasWebPlayerUrl': f"{base}/u/{alias}/web/" if alias else None,
        'aliasManifestUrl': f"{base}/u/{alias}/manifest.json" if alias else None,
        'aliasConfigureUrl': f"{base}/u/{alias}/configure" if alias else None,
        'nativeWebPlayerUrl': f"{base}/jellyfin/u/{alias}/web/" if alias else None,
        'nativeManifestUrl': f"{base}/stremio/u/{alias}/manifest.json" if alias else None,
        'nativeConfigureUrl': f"{base}/stremio/u/{alias}/configure" if alias else None,
    }
    return view


def list_people(base_url, registry_path=None):
    base = _pu._base(base_url)
    registry = _load_registry(_registry_path(registry_path))
    return [_view(entry, base) for entry in registry['people'] if isinstance(entry, dict) and entry.get('uuid')]


def known_aliases(registry_path=None):
    """Usernames the portal may answer at bare /{username} and /u/{username}."""
    aliases = {'local'}
    path = _registry_path(registry_path)
    try:
        mtime_ns = os.stat(path).st_mtime_ns if os.path.isfile(path) else None
    except OSError:
        mtime_ns = None
    cache_key = (path, mtime_ns)
    if _ALIAS_CACHE['key'] == cache_key and _ALIAS_CACHE['aliases'] is not None:
        return set(_ALIAS_CACHE['aliases'])
    try:
        registry = _load_registry(path)
    except PeopleError:
        return aliases
    for entry in registry.get('people', []):
        if isinstance(entry, dict):
            alias = entry.get('alias') or entry.get('id')
            if alias:
                aliases.add(str(alias))
    _ALIAS_CACHE['key'] = cache_key
    _ALIAS_CACHE['aliases'] = frozenset(aliases)
    return aliases


# --- AIOStreams calls ---------------------------------------------------------

def _fetch_main_config(uuid, password):
    data = _pu._request(uuid, password, '/api/v1/user?raw=true')
    config = data.get('userData')
    if not isinstance(config, dict):
        raise PeopleError('AIOStreams returned no saved main configuration.', 502)
    return config


def _admin_headers(password):
    auth = base64.b64encode(f'admin:{password}'.encode()).decode()
    headers = {'Authorization': 'Basic ' + auth, 'Content-Type': 'application/json'}
    try:
        login = urllib.request.Request(
            _origin() + '/api/v1/auth/login',
            data=json.dumps({'username': 'admin', 'password': password}).encode(),
            headers={'Content-Type': 'application/json'})
        with _pu._OPENER.open(login, timeout=5) as resp:
            cookies = resp.headers.get_all('Set-Cookie') or [resp.headers.get('Set-Cookie')]
            parts = [c.split(';')[0] for c in cookies if c]
            if parts:
                headers['Cookie'] = '; '.join(parts)
    except Exception:
        pass
    return headers


def _create_child(config, password):
    _pace()
    req = urllib.request.Request(
        _origin() + '/api/v1/user',
        data=json.dumps({'config': config, 'password': password}).encode(),
        headers=_admin_headers(password), method='POST')
    try:
        with _pu._OPENER.open(req, timeout=30) as resp:
            result = json.load(resp)
    except urllib.error.HTTPError as error:
        if error.code == 429:
            raise PeopleError('AIOStreams is limiting profile creation. Wait a minute, then try again.', 429) from None
        if error.code in (401, 403):
            raise PeopleError('The stack addon password was rejected. Apply your stack password in setup first.', 409) from None
        raise PeopleError('AIOStreams rejected the new person. Refresh users before trying again.', 502) from None
    except PeopleError:
        raise
    except Exception:
        raise PeopleError('Could not reach AIOStreams. Check that setup has completed.', 503) from None
    data = result.get('data') if isinstance(result, dict) else None
    if not isinstance(data, dict) or not data.get('uuid') or not data.get('encryptedPassword'):
        raise PeopleError('AIOStreams did not return the new person profile.', 502)
    return data


def _create_alias(child_uuid, name, slug, password):
    """Register a short username alias for a child config.

    Mirrors bootstrap's `local` alias flow (POST profile, PATCH alias) but
    needs no env entry or restart: AIOStreams serves profile aliases from
    its database immediately (proven live on 2.38.1). Best-effort: returns
    (profile_id, alias) on success, (None, None) on any failure — the
    person still works through their long URLs.
    """
    profile_id = None
    try:
        _pace()
        headers = _admin_headers(password)
        req = urllib.request.Request(
            _origin() + '/api/v1/profiles',
            data=json.dumps({'uuid': child_uuid, 'password': password, 'label': name}).encode(),
            headers=headers, method='POST')
        with _pu._OPENER.open(req, timeout=30) as resp:
            result = json.load(resp)
        data = result.get('data') if isinstance(result, dict) else None
        profile = data.get('profile') if isinstance(data, dict) else None
        profile_id = (profile or {}).get('id') if isinstance(profile, dict) else None
        if not profile_id:
            return None, None
        _pace()
        quoted_id = urllib.parse.quote(str(profile_id), safe='')
        req = urllib.request.Request(
            _origin() + f'/api/v1/profiles/{quoted_id}',
            data=json.dumps({'alias': slug}).encode(),
            headers=headers, method='PATCH')
        with _pu._OPENER.open(req, timeout=30) as resp:
            patched = json.load(resp)
        data = patched.get('data') if isinstance(patched, dict) else None
        profile = data.get('profile') if isinstance(data, dict) else None
        if isinstance(profile, dict) and profile.get('alias') == slug:
            return profile_id, slug
    except Exception:
        pass
    return profile_id, None


def _delete_alias(profile_id, password):
    """Best-effort removal of a person's profile/alias record."""
    if not profile_id:
        return
    try:
        _pace()
        quoted_id = urllib.parse.quote(str(profile_id), safe='')
        req = urllib.request.Request(
            _origin() + f'/api/v1/profiles/{quoted_id}',
            headers=_admin_headers(password), method='DELETE')
        with _pu._OPENER.open(req, timeout=30):
            pass
    except Exception:
        pass


def _delete_child(uuid, password):
    _pace()
    auth = base64.b64encode(f'{uuid}:{password}'.encode()).decode()
    req = urllib.request.Request(
        _origin() + '/api/v1/user',
        headers={'Authorization': 'Basic ' + auth}, method='DELETE')
    try:
        with _pu._OPENER.open(req, timeout=15) as resp:
            resp.read()
            return resp.status or 200
    except urllib.error.HTTPError as error:
        return error.code
    except Exception:
        raise PeopleError('Could not reach AIOStreams. The person was not removed.', 503) from None


def _manifest_ok(uuid, encrypted):
    if not uuid or not encrypted:
        return False
    try:
        req = urllib.request.Request(f'{_origin()}/stremio/{uuid}/{encrypted}/manifest.json')
        with _pu._OPENER.open(req, timeout=10) as resp:
            data = json.load(resp)
        return isinstance(data, dict) and bool(data.get('id'))
    except Exception:
        return False


# --- per-person AIOMetadata profiles ------------------------------------------

def _aiometadata_base():
    return os.environ.get('AIOMETADATA_URL', 'http://aiometadata:4005').rstrip('/')


def _clone_aiometadata_profile(password, shared_uuid=None):
    """Clone the shared AIOMetadata profile for one person (best-effort).

    Loads the shared profile's config and saves it as a new profile under
    the stack password, returning (profile_uuid, manifest_url) so the
    child's aiometadata preset can point at their own profile. Any
    failure returns (None, None): person creation then falls back to the
    shared manifest, exactly as before per-person profiles existed.

    ``shared_uuid`` comes from the caller's saved env: bootstrap persists
    AIOMETADATA_PROFILE_UUID to .env, which the long-running portal
    process never sees in its own environment. Falls back to the process
    environment when not supplied (tests, direct CLI use).
    """
    shared_uuid = (shared_uuid or os.environ.get('AIOMETADATA_PROFILE_UUID') or '').strip()
    if not shared_uuid:
        return None, None
    base = _aiometadata_base()
    credentials = {'password': password, 'addonPassword': password}
    try:
        _pace()
        req = urllib.request.Request(
            f'{base}/api/config/load/{shared_uuid}',
            data=json.dumps(credentials).encode(),
            headers={'Content-Type': 'application/json'}, method='POST')
        with _pu._OPENER.open(req, timeout=30) as resp:
            loaded = json.load(resp)
        config = loaded.get('config') if isinstance(loaded, dict) else None
        if not isinstance(config, dict):
            return None, None
        _pace()
        req = urllib.request.Request(
            f'{base}/api/config/save',
            data=json.dumps({'config': config, **credentials}).encode(),
            headers={'Content-Type': 'application/json'}, method='POST')
        with _pu._OPENER.open(req, timeout=30) as resp:
            saved = json.load(resp)
    except Exception:
        return None, None
    if not isinstance(saved, dict) or not saved.get('success'):
        return None, None
    uuid = saved.get('userUUID') or saved.get('uuid') or saved.get('id')
    if saved.get('installUrl'):
        path = urllib.parse.urlsplit(str(saved['installUrl'])).path
        return uuid, f'{base}{path}'
    if uuid:
        return uuid, f'{base}/stremio/{uuid}/manifest.json'
    return None, None


# --- operations ---------------------------------------------------------------

def _merge_strategies(tier):
    if tier == 'locked':
        return {'fieldOverrides': {field: 'override' for field in PERSON_FIELDS}}
    return dict(CUSTOMIZER_MERGE_STRATEGIES)


def build_child_config(main_config, main_uuid, password, tier, fields=None,
                       aiometadata_manifest_url=None):
    child = copy.deepcopy(main_config)
    child.pop('accessKey', None)
    for field, values in _validate_fields(fields).items():
        child[field] = values
    if aiometadata_manifest_url:
        for preset in child.get('presets') or ():
            if not isinstance(preset, dict):
                continue
            pid = str(preset.get('instanceId') or '').lower()
            if pid == 'aiometadata-local' or 'aiometadata' in pid:
                options = preset.get('options')
                if isinstance(options, dict):
                    options['manifestUrl'] = aiometadata_manifest_url
    child['parentConfig'] = {
        'uuid': main_uuid,
        'password': password,
        'mergeStrategies': _merge_strategies(tier),
    }
    return child


def create_person(main_uuid, password, base_url, name, tier='locked', fields=None, registry_path=None,
                  aiometadata_profile_uuid=None):
    if not main_uuid or not password:
        raise PeopleError('Complete stack setup before adding people.', 409)
    name = _validate_name(name)
    if tier not in TIERS:
        raise PeopleError('Choose the locked or customizer access level.')
    person_id = slugify(name)
    base = _pu._base(base_url)
    path = _registry_path(registry_path)
    with _LOCK:
        registry = _load_registry(path)
        if any(str(e.get('id', '')).casefold() == person_id.casefold()
               or str(e.get('name', '')).casefold() == name.casefold()
               for e in registry['people'] if isinstance(e, dict)):
            raise PeopleError('A person with that name already exists.')
        main_config = _fetch_main_config(main_uuid, password)
        aiometadata_uuid, aiometadata_manifest = _clone_aiometadata_profile(
            password, aiometadata_profile_uuid)
        child = build_child_config(main_config, main_uuid, password, tier, fields,
                                   aiometadata_manifest_url=aiometadata_manifest)
        created = _create_child(child, password)
        profile_id, alias = _create_alias(created['uuid'], name, person_id, password)
        entry = {
            'id': person_id,
            'name': name,
            'tier': tier,
            'uuid': created['uuid'],
            'encryptedPassword': created['encryptedPassword'],
            'parentUuid': main_uuid,
            'profileId': profile_id,
            'alias': alias,
            'aiometadataProfileUuid': aiometadata_uuid,
            'aiometadataManifestUrl': aiometadata_manifest,
            'createdAt': datetime.now(timezone.utc).isoformat(),
        }
        registry['people'].append(entry)
        _save_registry(path, registry)
    verified = _manifest_ok(entry['uuid'], entry['encryptedPassword'])
    return {
        'success': True, 'action': 'create', 'verified': verified,
        'person': _view(entry, base),
        'people': [_view(e, base) for e in registry['people'] if isinstance(e, dict) and e.get('uuid')],
    }


def delete_person(main_uuid, password, base_url, person_id, registry_path=None):
    if not main_uuid or not password:
        raise PeopleError('Complete stack setup before removing people.', 409)
    base = _pu._base(base_url)
    path = _registry_path(registry_path)
    with _LOCK:
        registry = _load_registry(path)
        entry = next((e for e in registry['people']
                      if isinstance(e, dict) and e.get('id') == person_id), None)
        if entry is None:
            raise PeopleError('That person is not in the portal registry.', 404)
        status = _delete_child(entry.get('uuid', ''), password)
        alive = _manifest_ok(entry.get('uuid', ''), entry.get('encryptedPassword', ''))
        if alive:
            raise PeopleError(
                'AIOStreams still serves this person, so their entry was kept. '
                'If you rotated the stack password, re-apply setup first.', 409)
        if status not in (200, 404):
            raise PeopleError('AIOStreams did not confirm removal. The entry was kept; refresh and try again.', 502)
        # Only drop the AIOStreams alias once removal is confirmed, so a
        # kept entry never strands a still-live profile (BUG-2).
        _delete_alias(entry.get('profileId'), password)
        registry['people'] = [e for e in registry['people'] if e is not entry]
        _save_registry(path, registry)
    return {
        'success': True, 'action': 'delete', 'personId': person_id,
        'people': [_view(e, base) for e in registry['people'] if isinstance(e, dict) and e.get('uuid')],
    }
