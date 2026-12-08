#!/usr/bin/env python3
"""
AIO Local Stack Ephemeral Cache & Storage Cleaner Utility
=========================================================
Safely clears multi-gigabyte scraper dumps, torrent hashlists, IMDb title dumps,
and temporary caches that accumulate in background worker volumes without affecting
user databases, configurations, or credentials.
"""

import argparse
import json
from pathlib import Path
import shutil
import sys

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def get_dir_size(path: Path) -> int:
    """Calculate the total size of files in a directory in bytes."""
    total = 0
    if not path.exists():
        return 0
    try:
        for entry in path.rglob("*"):
            if entry.is_file() and not entry.is_symlink():
                try:
                    total += entry.stat().st_size
                except (OSError, FileNotFoundError):
                    pass
    except Exception:
        pass
    return total


def _has_workspace_symlink(path: Path, allowed_roots: set) -> bool:
    """Return True if path or any intermediate parent below allowed_roots is a symlink."""
    cur = path
    while cur not in allowed_roots and cur.parent != cur:
        if cur.is_symlink():
            return True
        cur = cur.parent
    return cur.is_symlink()


# The appliance intentionally links its source workspace to the mounted data volume.
# Do not generalize this exception to arbitrary workspace or nested cache symlinks.
_APPLIANCE_WORKSPACE = Path("/app")
_APPLIANCE_DATA_ROOT = Path("/data")


def _cache_data_root(repo_root: Path) -> Path:
    data_dir = repo_root / "data"
    if not data_dir.is_symlink():
        return data_dir.resolve() if data_dir.exists() else data_dir
    try:
        if (repo_root == _APPLIANCE_WORKSPACE
                and data_dir.readlink() == _APPLIANCE_DATA_ROOT
                and _APPLIANCE_DATA_ROOT.is_dir()
                and not _APPLIANCE_DATA_ROOT.is_symlink()
                and _APPLIANCE_DATA_ROOT.resolve() == _APPLIANCE_DATA_ROOT):
            return _APPLIANCE_DATA_ROOT
    except (OSError, RuntimeError):
        pass
    # Leave untrusted links unresolved so the normal containment guard rejects them.
    return data_dir


def clean_stack_cache(repo_root: Path = None, include_poster_cache: bool = False, dry_run: bool = False) -> dict:
    """
    Purge ephemeral scraper dumps and temporary cache stores.
    Returns a dictionary summarizing the actions taken and storage recovered.
    """
    if repo_root is None:
        repo_root = Path(__file__).resolve().parent.parent

    repo_root = Path(repo_root).resolve()
    data_root = _cache_data_root(repo_root)
    allowed_roots = {repo_root, data_root}
    details = []
    total_bytes = 0
    total_files = 0

    # Ephemeral cache paths to purge
    purge_targets = [
        ("StremThru Torrent Hashlists", data_root / "stremthru" / "hashlists"),
        ("StremThru IMDb Dumps", data_root / "stremthru" / "imdb"),
        ("StremThru Internal Cache", data_root / "stremthru" / "cache"),
        ("Prowlarr Logs", data_root / "prowlarr" / "logs"),
        ("Posters+ Logs", data_root / "postersplus" / "logs"),
    ]

    errors = []
    if include_poster_cache:
        # The volume also stores databases. Purge only image files, never the volume.
        poster_root = data_root / "postersplus"
        if poster_root.exists() and not _has_workspace_symlink(poster_root, allowed_roots) and any(r == poster_root.resolve() or r in poster_root.resolve().parents for r in allowed_roots):
            images = [p for p in poster_root.rglob("*") if p.is_file() and not p.is_symlink()
                      and p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".avif", ".gif"}]
            for image in images:
                purge_targets.append(("Posters+ Image Cache", image))
        elif poster_root.exists():
            errors.append("Posters+ cache target escapes workspace")

    # Include bytecode cache across workspace, excluding data and git directories to avoid walking database volumes.
    try:
        for child in repo_root.iterdir():
            if child.is_dir() and not child.is_symlink() and child.name not in ("data", ".git"):
                if child.name == "__pycache__":
                    purge_targets.append(("Python Bytecode Cache", child))
                else:
                    purge_targets.extend(("Python Bytecode Cache", p) for p in child.rglob("__pycache__"))
    except OSError:
        pass

    for label, target_path in purge_targets:
        if not target_path.exists():
            continue
        resolved_target = target_path.resolve()
        if not any(r == resolved_target or r in resolved_target.parents for r in allowed_roots) or _has_workspace_symlink(target_path, allowed_roots):
            errors.append(label + ": target escapes workspace or is a symbolic link")
            continue
        size = target_path.stat().st_size if target_path.is_file() else get_dir_size(target_path)
        count = 1 if target_path.is_file() else sum(p.is_file() and not p.is_symlink() for p in target_path.rglob("*"))
        if not size and not count:
            continue
        failed = None
        if not dry_run:
            try:
                if target_path.is_file():
                    target_path.unlink()
                else:
                    for item in target_path.iterdir():
                        if item.is_symlink() or item.is_file():
                            item.unlink()
                        elif item.is_dir():
                            shutil.rmtree(item)
            except OSError as error:
                failed = type(error).__name__
                errors.append(label + ": " + failed)
        remaining = 0 if not target_path.exists() else (target_path.stat().st_size if target_path.is_file() else get_dir_size(target_path))
        remaining_count = 0 if not target_path.exists() else (1 if target_path.is_file() else sum(p.is_file() and not p.is_symlink() for p in target_path.rglob("*")))
        recovered = size if dry_run else max(0, size - remaining)
        total_bytes += recovered
        total_files += count if dry_run else max(0, count - remaining_count)
        details.append({"target": label, "path": str(target_path), "size_bytes": recovered,
                        "file_count": count, "status": ("partial: " + failed) if failed else ("dry-run" if dry_run else "cleaned")})

    freed_mb = round(total_bytes / (1024 * 1024), 2)
    freed_gb = round(total_bytes / (1024 * 1024 * 1024), 2)

    return {
        "success": not errors,
        "errors": errors,
        "dry_run": dry_run,
        "total_bytes": total_bytes,
        "freed_mb": freed_mb,
        "freed_gb": freed_gb,
        "total_files": total_files,
        "details": details
    }


def main():
    parser = argparse.ArgumentParser(description="Purge ephemeral scraper dumps and temporary cache stores.")
    parser.add_argument("--dry-run", action="store_true", help="Calculate space to be freed without deleting anything")
    parser.add_argument("--all", action="store_true", help="Also purge image poster caches")
    parser.add_argument("--json", action="store_true", help="Output summary in JSON format")
    args = parser.parse_args()

    res = clean_stack_cache(include_poster_cache=args.all, dry_run=args.dry_run)

    if args.json:
        print(json.dumps(res, indent=2))
        return

    mode = "[DRY-RUN] " if args.dry_run else ""
    print("\n====================================================================")
    print(f"  {mode}AIO Local Stack Storage & Cache Cleanup")
    print("====================================================================")

    # Targets skipped by the safety guards (for example a symlinked data/ directory)
    # or that failed to delete are reported in res["errors"]. Never describe the
    # stack as "already clean" while some targets were skipped, and exit non-zero.
    if not res["details"] and not res["errors"]:
        print("[✓] Stack cache is already completely clean. No action required.\n")
        return

    for item in res["details"]:
        mb = round(item["size_bytes"] / (1024 * 1024), 2)
        print(f" • {item['target']}: {mb} MB ({item['file_count']} files) -> {item['status']}")

    if res["details"]:
        print("--------------------------------------------------------------------")
        action_verb = "Calculated recoverable" if args.dry_run else "Successfully recovered"
        print(f"[✓] {action_verb}: {res['freed_mb']} MB (~{res['freed_gb']} GB) across {res['total_files']} files.\n")

    if res["errors"]:
        print("[!] Some targets were skipped or could not be cleaned:", file=sys.stderr)
        for error in res["errors"]:
            print(f"    - {error}", file=sys.stderr)
        print("", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
