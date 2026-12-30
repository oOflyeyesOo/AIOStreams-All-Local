#!/usr/bin/env python3
"""AIO Local Stack Fast Backup & Restore Utility

Creates clean, lightweight, compressed archives (.tar.gz) of:
  • PostgreSQL databases (atomic pg_dump of zilean, aiometadata)
  • Primary SQLite databases (AIOStreams db.sqlite, Debrid Search)
  • Essential service configurations (Prowlarr, Stremio Web)
  • Environment settings (.env)

Excludes ephemeral cache directories (redis dumps, legacy proxy scrape caches)
by default so backups complete in ~2-3 seconds and remain small and easily portable (~10-20 MB).
Pass --include-cache to include heavy scrape caches.
"""

import argparse
from datetime import datetime, timezone
import os
import json
import hashlib
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import uuid
import zlib

# Force UTF-8 on Windows consoles to prevent charmap encoding errors
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _docker_run(args, timeout=30, check=False, text=True, input=None):
    """Run one docker command.

    Host mode runs the CLI directly; inside the portal container the command
    travels through the Compose controller (the portal has no Docker socket).
    """
    try:
        from tools import docker_transport
    except ImportError:
        import docker_transport
    return docker_transport.run(args, timeout=timeout, check=check, text=text, input=input)

# Directories and patterns to exclude from backups (ephemeral/recreatable caches)
EXCLUDE_PATTERNS = {
    "hashlists",
    "cache",
    "poster-cache",
    "logs",
    "imdb",
    "anime-database",
    "id-mappings",
    "scene-mappings",
    "seadex",
    "postgres",
    "redis",
    ".git"
}


_COMPOSE_CANDIDATES = ("docker-compose.yml", "compose.yml", "compose.yaml", "compose.manager.yml")


def get_project_root() -> Path:
    """Resolve the root folder of the AIO stack."""
    cwd = Path.cwd().resolve()
    if any((cwd / name).is_file() for name in _COMPOSE_CANDIDATES):
        return cwd
    script_parent = Path(__file__).resolve().parent.parent
    if any((script_parent / name).is_file() for name in _COMPOSE_CANDIDATES):
        return script_parent
    return cwd


def _compose_file_args(root: Path) -> list:
    """Return explicit -f <file> args when only compose.manager.yml or compose.yaml exists."""
    for name in _COMPOSE_CANDIDATES:
        candidate = root / name
        if candidate.is_file():
            if name in ("docker-compose.yml", "compose.yml"):
                return []
            return ["-f", str(candidate)]
    return []


try:
    from tools.resources import resolve_compose_project
except ImportError:
    try:
        from resources import resolve_compose_project
    except ImportError:
        def resolve_compose_project() -> str:
            """Resolve the active Compose project name from env or docker container label."""
            proj = os.environ.get("AIO_PROJECT_NAME") or os.environ.get("COMPOSE_PROJECT_NAME")
            if proj:
                return proj.strip()
            hostname = os.environ.get("HOSTNAME")
            if hostname:
                try:
                    inspect_res = _docker_run(
                        ["docker", "inspect", hostname, "--format", '{{index .Config.Labels "com.docker.compose.project"}}'],
                        timeout=5
                    )
                    if inspect_res.returncode == 0:
                        found = inspect_res.stdout.strip()
                        if found and found != "<no value>" and re.fullmatch(r"[a-zA-Z0-9._-]+", found):
                            return found
                except Exception:
                    pass
            return ""


def postgres_container():
    """Resolve only this Compose project's database; never a global container name."""
    project = resolve_compose_project()
    if project:
        command = ["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={project}",
                   "--filter", "label=com.docker.compose.service=shared-postgres"]
    else:
        root = get_project_root()
        command = ["docker", "compose", "--project-directory", str(root), *_compose_file_args(root), "ps", "-q", "shared-postgres"]
    result = _docker_run(command, timeout=15, check=True)
    containers = result.stdout.split()
    if len(containers) != 1:
        raise RuntimeError("Expected one database in this Compose project")
    return containers[0]


def _restrict_file_mode(path: Path, mode: int = 0o600) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _sorted_archives_by_mtime(directory: Path) -> list[Path]:
    """Return aio-backup-*.tar.gz files newest first, skipping files removed concurrently."""
    dated = []
    for path in directory.glob("aio-backup-*.tar.gz"):
        try:
            mtime = path.stat().st_mtime
        except FileNotFoundError:
            continue
        dated.append((mtime, path))
    dated.sort(key=lambda item: item[0], reverse=True)
    return [path for _, path in dated]


def copy_consistent(source, destination, fallback_warnings=None):
    source, destination = Path(source), Path(destination)
    is_sqlite = False
    try:
        with source.open("rb") as handle:
            is_sqlite = handle.read(16) == b"SQLite format 3\x00"
        if is_sqlite:
            db = None
            try:
                try:
                    db = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
                except Exception:
                    db = sqlite3.connect(str(source))
                output = sqlite3.connect(str(destination))
                try:
                    db.backup(output)
                finally:
                    output.close()
                return str(destination)
            finally:
                if db is not None:
                    db.close()
    except Exception as exc:
        if is_sqlite:
            print(
                f"  [!] Warning: SQLite online backup failed for {source.name} ({type(exc).__name__}); "
                "fell back to raw file copy.",
                file=sys.stderr,
            )
            if fallback_warnings is not None:
                fallback_warnings.append(source.name)
    return shutil.copy2(source, destination)


def dump_postgres(dump_file: Path) -> bool:
    """Dump application databases without dropping/recreating the connected admin role."""
    dump_file = Path(dump_file)
    try:
        container = postgres_container()
        listing = _docker_run(
            ["docker", "exec", container, "psql", "-U", "postgres", "-At", "-c",
             "SELECT datname FROM pg_database WHERE NOT datistemplate AND datname <> 'postgres' ORDER BY datname"],
            timeout=30, check=True, text=False)
        databases = [d.strip() for d in listing.stdout.decode("utf-8", errors="replace").splitlines() if d.strip()]
        if not databases:
            return False
        chunks = []
        for database in databases:
            result = _docker_run(
                ["docker", "exec", container, "pg_dump", "-U", "postgres", "--clean", "--if-exists",
                 "--create", "--no-owner", "--no-privileges", "--dbname", database],
                timeout=600, check=True, text=False)
            chunks.append(result.stdout)
        dump_file.parent.mkdir(parents=True, exist_ok=True)
        dump_file.write_bytes(b"\n".join(chunks))
        _restrict_file_mode(dump_file)
        return True
    except (OSError, RuntimeError, subprocess.SubprocessError):
        # RuntimeError: postgres_container() found zero (stack stopped) or several
        # database containers. Fall back to a partial backup instead of crashing.
        return False


def _with_force_drop_database(sql_data: bytes) -> bytes:
    """Append WITH (FORCE) to DROP DATABASE statements so active sessions do not block live restores."""
    return re.sub(
        rb'(?im)^(\s*DROP\s+DATABASE\s+(?:IF\s+EXISTS\s+)?(?:"[^"]+"|[A-Za-z0-9_.-]+))\s*;',
        rb'\1 WITH (FORCE);',
        sql_data,
    )


def restore_postgres(dump_file: Path) -> bool:
    """Attempt to restore a pg_dump SQL dump into shared-postgres."""
    dump_file = Path(dump_file)
    try:
        if not dump_file.is_file():
            return False
        raw_sql = dump_file.read_bytes()
        if not raw_sql.strip():
            print("[!] PostgreSQL restore skipped: SQL dump file is empty.", file=sys.stderr)
            return False
        sql_data = _with_force_drop_database(raw_sql)
        res = _docker_run(
            ["docker", "exec", "-i", postgres_container(), "psql", "-U", "postgres", "-d", "postgres", "-v", "ON_ERROR_STOP=1"],
            timeout=600, text=False, input=sql_data
        )
        if res.returncode != 0:
            err_text = (res.stderr or b"").decode("utf-8", errors="replace").strip()
            if err_text:
                tail = "\n".join(err_text.splitlines()[-5:])
                print(f"[!] PostgreSQL restore failed: {tail}", file=sys.stderr)
            return False
        return True
    except Exception as exc:
        print(f"[!] PostgreSQL restore unavailable: {exc}", file=sys.stderr)
        return False


def default_keep_last(root: Path = None) -> int:
    """Resolve the default backup retention count from BACKUP_KEEP_LAST (1-100, default 7)."""
    raw = os.environ.get("BACKUP_KEEP_LAST", "").strip()
    if not raw:
        env_path = (Path(root) if root is not None else get_project_root()) / ".env"
        if env_path.is_file():
            try:
                try:
                    from tools.env_secrets import parse_env_line
                except ImportError:
                    parse_env_line = None
                for line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    if parse_env_line is not None:
                        parsed = parse_env_line(line)
                        if parsed is not None and parsed[0] == "BACKUP_KEEP_LAST":
                            raw = parsed[1].strip()
                            break
                    elif line.strip().startswith("BACKUP_KEEP_LAST="):
                        raw = line.split("=", 1)[1].strip().strip('"').strip("'")
                        break
            except Exception:
                raw = ""
    if raw:
        try:
            val = int(raw)
            if 1 <= val <= 100:
                return val
        except (TypeError, ValueError):
            pass
    return 7


def create_backup(output_dir: Path = None, root: Path = None, include_cache: bool = False,
                  keep_last: int = None, label: str = None, *, configuration_only=False) -> Path:
    """Create a compressed .tar.gz backup archive.

    `label` (e.g. "manual", "pre-update") is sanitized and embedded in
    the archive name; labeled archives are protected from auto-prune so a
    deliberate snapshot is never silently aged out.
    Scheduled configuration snapshots intentionally omit live databases and caches.
    """
    if root is None:
        root = get_project_root()
    if keep_last is None:
        keep_last = default_keep_last(root)
    if keep_last < 0:
        raise ValueError("keep_last must be non-negative")
    if output_dir is None:
        output_dir = root / "backups"

    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    label_part = "-"
    if label:
        safe_label = "".join(ch if ch.isalnum() or ch == "-" else "-" for ch in str(label).lower()).strip("-")[:24]
        if safe_label:
            label_part = f"-{safe_label}-"
    archive_path = output_dir / f"aio-backup{label_part}{timestamp}-{uuid.uuid4().hex[:12]}.tar.gz"

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        staging_dir = tmp_path / "staging"
        staging_dir.mkdir()

        # 1. Back up .env if present
        env_file = root / ".env"
        if configuration_only and (not env_file.is_file() or not env_file.stat().st_size):
            raise ValueError("Save settings before creating a configuration backup")
        if env_file.is_file():
            shutil.copy2(env_file, staging_dir / ".env")

        # 2. Dump PostgreSQL databases
        pg_dump_file = staging_dir / "postgres_cluster.sql"
        pg_ok = not configuration_only and dump_postgres(pg_dump_file)
        if not pg_ok and not configuration_only:
            print("  [!] Note: shared-postgres container not reachable for pg_dump.", flush=True)

        # 3. Back up essential configuration and database files
        data_dir = root / "data"
        staging_data = staging_dir / "data"
        sqlite_fallback_files = []

        def _copy_item(src_path, dest_path):
            return copy_consistent(src_path, dest_path, fallback_warnings=sqlite_fallback_files)

        # Explicit list of valuable files / directories to copy:
        items_to_backup = [
            ("aiostreams/db.sqlite", False),
            ("aiostreams/aiostreams_install.json", False),
            ("aiostreams/people_registry.json", False),
            ("aiostreams/instance-id", False),
            ("player_preferences.json", False),
            ("prowlarr/config.xml", False),
            ("prowlarr/prowlarr.db", False),
            ("pictorium", True),
            ("bttrsubs", True)
        ]

        if configuration_only:
            items_to_backup = [("player_preferences.json", False)]

        for item_rel, is_dir in items_to_backup:
            src = data_dir / item_rel
            dest = staging_data / item_rel
            if is_dir and src.is_dir():
                def filter_files(directory, contents):
                    # Always skip live SQLite journal files; skip cache subdirs unless include_cache=True.
                    if include_cache:
                        return [c for c in contents if c == ".git" or c.endswith(("-shm", "-wal"))]
                    return [c for c in contents if c in EXCLUDE_PATTERNS or c.endswith(("-shm", "-wal"))]
                shutil.copytree(src, dest, ignore=filter_files, dirs_exist_ok=True, copy_function=_copy_item)
            elif not is_dir and src.is_file():
                dest.parent.mkdir(parents=True, exist_ok=True)
                _copy_item(src, dest)

        sqlite_snapshot_ok = not sqlite_fallback_files
        manifest = {
            "format": "aio-backup-v1",
            "configurationOnly": configuration_only,
            "postgresIncluded": pg_ok,
            "sqliteSnapshot": sqlite_snapshot_ok,
        }
        if sqlite_fallback_files:
            manifest["sqliteFallbackFiles"] = list(sqlite_fallback_files)
        (staging_dir / "backup-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

        # 4. Pack into tar.gz
        descriptor, pending = tempfile.mkstemp(prefix=".aio-backup-", suffix=".tmp", dir=output_dir)
        os.close(descriptor)
        try:
            with tarfile.open(pending, "w:gz") as tar:
                for item in staging_dir.iterdir():
                    tar.add(item, arcname=item.name)
            os.replace(pending, archive_path)
        finally:
            Path(pending).unlink(missing_ok=True)

    digest=hashlib.sha256()
    with archive_path.open('rb') as source:
        for chunk in iter(lambda:source.read(1024*1024),b''):digest.update(chunk)
    with tarfile.open(archive_path,'r:gz') as archive:
        members={m.name:m.size for m in archive.getmembers()}
    profile_ok=all(members.get('data/aiostreams/'+item,0)>0 for item in ('db.sqlite','aiostreams_install.json'))
    status={'archive':archive_path.name,'createdAt':datetime.now(timezone.utc).isoformat(),
            'configurationOnly':configuration_only,
            'sizeBytes':archive_path.stat().st_size,'sha256':digest.hexdigest(),
            'postgresIncluded':pg_ok,'configurationIncluded':env_file.is_file(),
            'profileIncluded':profile_ok,'sqliteSnapshot':sqlite_snapshot_ok,
            'complete':bool(pg_ok and env_file.is_file() and profile_ok and sqlite_snapshot_ok)}
    if sqlite_fallback_files:
        status['sqliteFallbackFiles'] = list(sqlite_fallback_files)
    descriptor, pending = tempfile.mkstemp(prefix='.backup-status-',dir=output_dir)
    try:
        with os.fdopen(descriptor,'w',encoding='utf-8') as output:json.dump(status,output)
        os.replace(pending,archive_path.with_suffix(archive_path.suffix+'.json'))
    finally:Path(pending).unlink(missing_ok=True)
    if keep_last > 0:
        pruned_info = prune_backups(output_dir, keep_last=keep_last, root=root)
        if pruned_info.get("pruned"):
            print(f"  [i] Auto-pruned {len(pruned_info['pruned'])} older backup(s) (retaining last {keep_last}).", flush=True)
    return archive_path


def _newest_complete_archive(archives):
    """Return the newest archive whose integrity sidecar says it is complete.

    `archives` must be sorted newest first. Archives with a missing, stale or
    unreadable sidecar are never treated as complete.
    """
    for archive in archives:
        try:
            data = json.loads(archive.with_suffix(archive.suffix + ".json").read_text(encoding="utf-8"))
            if (data.get("archive") == archive.name
                    and data.get("sizeBytes") == archive.stat().st_size
                    and data.get("complete") is True):
                return archive
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return None


def _is_labeled_backup(name):
    """Labeled archives (manual / pre-update) are prune-protected."""
    return "-manual-" in name or "-pre-update-" in name


def prune_backups(output_dir: Path = None, keep_last: int = None, root: Path = None) -> dict:
    """Prune older backups beyond keep_last, removing both the .tar.gz and .json metadata sidecars.

    The newest *complete* backup is always retained, even when newer partial
    backups (for example taken while Postgres was down) would push it past
    keep_last. Otherwise a run of partial backups could delete the last good one.
    Labeled archives (manual / pre-update) are always retained.
    """
    if keep_last is None:
        keep_last = default_keep_last(root)
    if keep_last < 0:
        raise ValueError("keep_last must be non-negative")
    if output_dir is None:
        if root is None:
            root = get_project_root()
        output_dir = root / "backups"
    output_dir = Path(output_dir)
    if not output_dir.is_dir():
        return {"retained": [], "pruned": [], "keep_last": keep_last, "total_on_disk": 0}

    archives = _sorted_archives_by_mtime(output_dir)
    protected = _newest_complete_archive(archives) if keep_last > 0 else None
    retained = []
    pruned = []

    for i, archive in enumerate(archives):
        if i < keep_last or archive == protected or _is_labeled_backup(archive.name):
            retained.append(archive.name)
        else:
            pruned.append(archive.name)
            archive.unlink(missing_ok=True)
            sidecar = archive.with_suffix(archive.suffix + ".json")
            sidecar.unlink(missing_ok=True)

    return {
        "retained": retained,
        "pruned": pruned,
        "keep_last": keep_last,
        "total_on_disk": len(retained)
    }


def get_backup_telemetry(output_dir: Path = None, root: Path = None) -> dict:
    """Get high-level telemetry on backups for the portal and status displays."""
    if output_dir is None:
        if root is None:
            root = get_project_root()
        output_dir = root / "backups"
    output_dir = Path(output_dir)
    if not output_dir.is_dir():
        return {"count": 0, "total_size_mb": 0.0, "latest": None, "archives": []}

    archives = _sorted_archives_by_mtime(output_dir)
    total_bytes = 0
    items = []
    for arch in archives:
        try:
            stat_info = arch.stat()
        except FileNotFoundError:
            continue
        sz = stat_info.st_size
        total_bytes += sz
        mtime = datetime.fromtimestamp(stat_info.st_mtime, timezone.utc).isoformat()
        pg_inc = None
        configuration_only = False
        complete = None
        status = "unverified"
        sidecar_path = arch.with_suffix(arch.suffix + ".json")
        if sidecar_path.is_file():
            try:
                sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
                if sidecar.get("archive") == arch.name and sidecar.get("sizeBytes") == sz:
                    pg_inc = bool(sidecar.get("postgresIncluded"))
                    complete = bool(sidecar.get("complete"))
                    status = "complete" if complete else "partial"
                    configuration_only = sidecar.get("configurationOnly") is True
                    if configuration_only:
                        status = "configuration"
            except (OSError, ValueError, TypeError):
                pass
        items.append({
            "name": arch.name,
            "size_mb": round(sz / (1024 * 1024), 2),
            "mtime": mtime,
            "postgresIncluded": pg_inc,
            "configurationOnly": configuration_only,
            "complete": complete,
            "status": status,
        })

    return {
        "count": len(items),
        "total_size_mb": round(total_bytes / (1024 * 1024), 2),
        "latest": items[0] if items else None,
        "archives": items
    }


def latest_backup_status(directory):
    directory=Path(directory)
    archives=_sorted_archives_by_mtime(directory)
    if not archives:return {'status':'missing','complete':False}
    archive=archives[0]
    try:
        data=json.loads(archive.with_suffix(archive.suffix+'.json').read_text(encoding='utf-8'))
        if data.get('archive')!=archive.name or data.get('sizeBytes')!=archive.stat().st_size:raise ValueError('Backup changed')
        status = 'configuration' if data.get('configurationOnly') else 'complete' if data.get('complete') else 'partial'
        return {key:data.get(key) for key in ('archive','createdAt','sizeBytes','sha256','postgresIncluded','configurationIncluded','profileIncluded','complete')} | {'status':status}
    except (OSError,ValueError):return {'status':'unverified','complete':False,'archive':archive.name}


def restore_file(source, destination):
    source, destination = Path(source), Path(destination)
    with source.open('rb') as handle:
        sqlite = handle.read(16) == b'SQLite format 3\x00'
    if sqlite:
        # Applications must be stopped; a stale journal must never replay over a snapshot.
        for suffix in ('-wal', '-shm', '-journal'):
            destination.with_name(destination.name + suffix).unlink(missing_ok=True)
    return shutil.copy2(source, destination)


def _restore_members(tar):
    members = tar.getmembers()
    # The tar end marker can precede the gzip checksum and length trailer.
    # Finish reading the compressed stream before trusting any settings.
    while tar.fileobj.read(65536):
        pass
    return members


def _validate_restore_manifest(tar, members, *, required):
    files = {member.name: member for member in members if member.isfile()}
    if "backup-manifest.json" not in files:
        if required or any(m.name == "backup-manifest.json" for m in members):
            raise ValueError("Backup manifest missing; archive was not created by this stack.")
        return  # Direct CLI restores also support legacy, unmanifested archives.
    try:
        with tar.extractfile(files["backup-manifest.json"]) as stream:
            manifest = json.loads(stream.read().decode("utf-8"))
    except (ValueError, RecursionError):
        raise ValueError("Backup manifest is unreadable.") from None
    if not isinstance(manifest, dict) or manifest.get("format") != "aio-backup-v1":
        raise ValueError("Backup manifest format is not recognized (expected aio-backup-v1).")
    if manifest.get("configurationOnly") and (".env" not in files or not files[".env"].size):
        raise ValueError("Settings backup requires a non-empty .env file.")


def preflight_restore(archive_path: Path) -> dict:
    """Validate a backup archive without touching the live stack.

    Mirrors restore_backup's safety checks (member types, escaping paths)
    and additionally verifies the embedded manifest and reports what the
    archive actually contains, so the portal can refuse a doomed restore
    with a precise reason instead of failing halfway through.
    """
    archive_path = Path(archive_path)
    report = {
        "ok": False,
        "archive": archive_path.name,
        "errors": [],
        "warnings": [],
        "members": 0,
        "hasEnv": False,
        "hasPostgres": False,
        "hasProfile": False,
    }
    if not archive_path.is_file():
        report["errors"].append("Backup archive not found.")
        return report
    try:
        with tarfile.open(archive_path, "r:gz") as tar:
            members = _restore_members(tar)
            report["members"] = len(members)
            sizes = {}
            for member in members:
                parts = re.split(r"[/\\]", member.name)
                if (not (member.isfile() or member.isdir())
                        or os.path.isabs(member.name)
                        or member.name.startswith(("/", "\\"))
                        or ".." in parts):
                    report["errors"].append(f"Unsafe archive member: {member.name}")
                    return report
                sizes[member.name] = member.size
            report["hasEnv"] = sizes.get(".env", 0) > 0
            report["hasPostgres"] = sizes.get("postgres_cluster.sql", 0) > 0
            report["hasProfile"] = all(
                sizes.get("data/aiostreams/" + item, 0) > 0
                for item in ("db.sqlite", "aiostreams_install.json")
            )
            _validate_restore_manifest(tar, members, required=True)
    except ValueError as exc:
        report["errors"].append(str(exc))
        return report
    except (tarfile.TarError, EOFError, zlib.error):
        report["errors"].append("Backup archive is corrupt or not a .tar.gz file.")
        return report
    except OSError as exc:
        report["errors"].append(f"Backup archive could not be read: {exc}")
        return report
    if not report["hasPostgres"]:
        report["warnings"].append("Archive has no PostgreSQL dump; databases will not be restored.")
    if not report["hasProfile"]:
        report["warnings"].append("Archive has no complete AIOStreams profile (db.sqlite + install record).")
    if not report["hasEnv"]:
        report["warnings"].append("Archive has no .env; current configuration will be kept.")
    report["ok"] = True
    return report


def restore_backup(archive_path: Path, root: Path = None) -> bool:
    """Restore from a compressed .tar.gz backup archive."""
    if root is None:
        root = get_project_root()
    archive_path = Path(archive_path).resolve()
    if not archive_path.is_file():
        print(f"[!] Error: Archive not found at {archive_path}", file=sys.stderr)
        return False

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir).resolve()
        try:
            with tarfile.open(archive_path, "r:gz") as tar:
                members = _restore_members(tar)
                for member in members:
                    target = (tmp_path / member.name).resolve()
                    if (not (member.isfile() or member.isdir())
                            or (target != tmp_path and tmp_path not in target.parents)):
                        print(f"[!] Error: Unsafe archive member: {member.name}", file=sys.stderr)
                        return False
                _validate_restore_manifest(tar, members, required=False)
                destination = root.resolve()
                for member in members:
                    target = (destination / member.name).resolve()
                    if target != destination and destination not in target.parents:
                        print("[!] Error: Restore destination contains an escaping symbolic link.", file=sys.stderr)
                        return False
                root.mkdir(parents=True, exist_ok=True)
                if hasattr(tarfile, "data_filter"):
                    tar.extractall(tmp_path, members=members, filter="data")
                else:
                    tar.extractall(tmp_path, members=members)
        except (tarfile.TarError, OSError, EOFError, zlib.error, ValueError) as exc:
            print(f"[!] Error: Failed to read backup archive: {exc}", file=sys.stderr)
            return False

        # 1. Restore .env
        env_backup = tmp_path / ".env"
        root_env = root / ".env"
        data_link = root / "data"
        # In the All-in-One container, /app/.env -> /data/.env and /app/data -> /data.
        if (
            root_env.is_symlink()
            and root_env.resolve() == Path("/data/.env")
            and Path("/data").is_dir()
            and not Path("/data").is_symlink()
        ):
            env_target = Path("/data/.env")
        elif env_backup.is_symlink() or (destination / ".env").is_symlink() or root_env.is_symlink():
            print("[!] Error: Refusing to restore .env across a symbolic link.", file=sys.stderr)
            return False
        else:
            env_target = destination / ".env"
        if env_backup.is_file():
            if env_backup.is_symlink() or env_target.is_symlink():
                print("[!] Error: Refusing to restore .env across a symbolic link.", file=sys.stderr)
                return False
            shutil.copy2(env_backup, env_target)
            os.chmod(env_target, 0o600)
            print("  [✓] Restored .env")

        # 2. Restore data directory
        data_backup = tmp_path / "data"
        if data_backup.is_dir():
            if (
                data_link.is_symlink()
                and data_link.resolve() == Path("/data")
                and Path("/data").is_dir()
                and not Path("/data").is_symlink()
            ):
                target_data = Path("/data")
            else:
                target_data = root / "data"
            target_data.mkdir(parents=True, exist_ok=True)
            shutil.copytree(data_backup, target_data, dirs_exist_ok=True, copy_function=restore_file)
            print("  [✓] Restored data/ directory contents (SQLite DBs & configs)")

        # 3. Restore PostgreSQL SQL dump if present
        sql_dump = tmp_path / "postgres_cluster.sql"
        if sql_dump.is_file():
            print("  [i] Restoring PostgreSQL database cluster...")
            if restore_postgres(sql_dump):
                print("  [✓] PostgreSQL databases restored successfully!")
            else:
                restore_sql = root / "backups" / "postgres_restore.sql"
                print("  [!] Note: Could not pipe SQL directly into shared-postgres (container may be stopped).")
                print(f"      Saved SQL dump to {restore_sql} — after starting PostgreSQL, run:")
                print(f"      python3 tools/backup.py --restore-postgres {restore_sql}")
                (root / "backups").mkdir(exist_ok=True)
                shutil.copy2(sql_dump, restore_sql)
                _restrict_file_mode(restore_sql)
                return False

    return True


def list_backups(root: Path = None):
    """List available backups in the backups/ folder."""
    if root is None:
        root = get_project_root()
    backup_dir = root / "backups"
    if not backup_dir.is_dir():
        print("No backups directory found.")
        return

    archives = sorted(backup_dir.glob("aio-backup-*.tar.gz"), reverse=True)
    if not archives:
        print("No backup archives found in backups/.")
        return

    print("\nAvailable AIO Stack Backups:")
    print("-" * 65)
    for arch in archives:
        size_mb = arch.stat().st_size / (1024 * 1024)
        mtime = datetime.fromtimestamp(arch.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        print(f"  • {arch.name}  ({size_mb:.2f} MB, {mtime})")
    print("-" * 65)


def main():
    parser = argparse.ArgumentParser(description="AIO Local Stack Fast Backup & Restore Utility")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--backup", action="store_true", help="Create a clean, lightweight stack backup")
    group.add_argument("--restore", type=str, metavar="ARCHIVE_FILE", help="Restore stack from a backup archive")
    group.add_argument("--dump-postgres", nargs="?", const="", metavar="SQL_FILE", help="Dump PostgreSQL databases cleanly to a standalone SQL file")
    group.add_argument("--restore-postgres", type=str, metavar="SQL_FILE", help="Restore a PostgreSQL SQL dump directly into running shared-postgres")
    group.add_argument("--list", action="store_true", help="List existing backups in backups/ folder")
    group.add_argument("--prune", type=int, nargs="?", const=-1, metavar="KEEP_N", help="Prune older backups keeping last N (default: BACKUP_KEEP_LAST or 7)")
    group.add_argument("--status", action="store_true", help="Show backup telemetry and retention status")
    parser.add_argument("--keep-last", type=int, default=None, help="Number of backups to keep during auto-prune (default: BACKUP_KEEP_LAST or 7, 0 to disable)")
    parser.add_argument("--include-cache", action="store_true", help="Include heavy scrape caches in backup archives")
    parser.add_argument("--project-dir", type=str, default=None, help="Project root directory (defaults to auto-detected root)")
    parser.add_argument("--output-dir", type=str, default=None, help="Directory to save the backup")

    args = parser.parse_args()
    root = Path(args.project_dir).resolve() if args.project_dir else get_project_root()
    out_dir = Path(args.output_dir) if args.output_dir else root / "backups"

    if args.backup:
        print(f"[i] Backing up AIO Local Stack from {root}...", flush=True)
        archive = create_backup(out_dir, root, include_cache=args.include_cache, keep_last=args.keep_last)
        size_mb = archive.stat().st_size / (1024 * 1024)
        print(f"[✓] Backup created successfully:\n    {archive} ({size_mb:.2f} MB)", flush=True)

    elif args.dump_postgres is not None:
        dump_target = Path(args.dump_postgres) if args.dump_postgres else (out_dir / "postgres_cluster.sql")
        print(f"[i] Dumping PostgreSQL databases to {dump_target}...", flush=True)
        if dump_postgres(dump_target):
            _restrict_file_mode(dump_target)
            print(f"[✓] PostgreSQL dump written to {dump_target} ({dump_target.stat().st_size} bytes)", flush=True)
        else:
            print("[✗] PostgreSQL dump failed (ensure shared-postgres is running).", file=sys.stderr)
            sys.exit(1)

    elif args.restore_postgres:
        sql_path = Path(args.restore_postgres)
        print(f"[i] Restoring PostgreSQL databases from {sql_path}...", flush=True)
        if restore_postgres(sql_path):
            print("[✓] PostgreSQL databases restored successfully!", flush=True)
        else:
            print("[✗] PostgreSQL restore failed.", file=sys.stderr)
            sys.exit(1)

    elif args.restore:
        archive_file = Path(args.restore)
        print(f"[i] Restoring AIO Local Stack from {archive_file}...", flush=True)
        if restore_backup(archive_file, root):
            print(f"[✓] Restore completed successfully! Restart stack with 'docker compose up -d'.", flush=True)
        else:
            print("[✗] Restore failed.", file=sys.stderr)
            sys.exit(1)

    elif args.list:
        list_backups(root)

    elif args.prune is not None:
        keep = default_keep_last(root) if args.prune == -1 else int(args.prune)
        print(f"[i] Pruning backups in {out_dir} (retaining last {keep})...", flush=True)
        result = prune_backups(out_dir, keep_last=keep, root=root)
        print(f"[✓] Prune completed. {len(result['retained'])} retained, {len(result['pruned'])} deleted.", flush=True)
        for p in result['pruned']:
            print(f"    - Deleted: {p}")

    elif args.status:
        telemetry = get_backup_telemetry(out_dir, root)
        print("\nAIO Stack Backup Telemetry:")
        print("-" * 55)
        print(f"  Total Backups on Disk : {telemetry['count']}")
        print(f"  Total Backup Footprint: {telemetry['total_size_mb']:.2f} MB")
        if telemetry['latest']:
            print(f"  Latest Archive        : {telemetry['latest']['name']} ({telemetry['latest']['size_mb']} MB)")
        print("-" * 55)


if __name__ == "__main__":
    main()
