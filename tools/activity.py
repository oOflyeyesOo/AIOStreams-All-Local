"""Persistent activity journal (JSONL) for the portal.

Portal actions that matter (backups, restores, prunes) currently vanish
with the page reload. This module appends one JSON object per line so the
Tools page can show a durable, newest-first history. It is deliberately
forgiving: recording never raises, reading tolerates torn last lines, and
the file self-trims to the most recent entries once it grows past ~2 MB.
"""

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

_MAX_DETAIL_CHARS = 500
_ROTATE_BYTES = 2 * 1024 * 1024
_ROTATE_KEEP = 1000


def _candidates(root):
    return [
        root / "data" / "aiostreams" / "activity.jsonl",
        root / "data" / "activity.jsonl",
        Path("/data/aiostreams/activity.jsonl"),
        Path("/data/activity.jsonl"),
    ]


def _journal_path(path=None):
    if path:
        return Path(path)
    env_path = os.environ.get("ACTIVITY_JOURNAL_PATH")
    if env_path:
        return Path(env_path)
    root = Path(__file__).resolve().parent.parent
    candidates = _candidates(root)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def _trim(path):
    """Keep only the newest _ROTATE_KEEP lines once the journal is large."""
    tmp_path = None
    try:
        if path.stat().st_size <= _ROTATE_BYTES:
            return
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        if len(lines) <= _ROTATE_KEEP:
            return
        fd, tmp_path = tempfile.mkstemp(prefix=".activity-", suffix=".tmp", dir=path.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines[-_ROTATE_KEEP:]) + "\n")
        os.replace(tmp_path, path)
        tmp_path = None
    except OSError:
        pass
    finally:
        if tmp_path:
            Path(tmp_path).unlink(missing_ok=True)


def record(event, detail="", path=None):
    """Append one journal entry. Returns True on success, never raises."""
    try:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "event": str(event)[:120],
            "detail": str(detail)[:_MAX_DETAIL_CHARS],
        }
        journal = _journal_path(path)
        journal.parent.mkdir(parents=True, exist_ok=True)
        with journal.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")
        _trim(journal)
        return True
    except (OSError, ValueError, TypeError):
        return False


def read_recent(limit=50, path=None):
    """Return up to `limit` newest entries first. Tolerant of bad lines."""
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 50
    limit = max(1, min(limit, 200))
    journal = _journal_path(path)
    if not journal.is_file():
        return []
    entries = []
    try:
        lines = journal.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and "event" in entry:
            entries.append({
                "ts": str(entry.get("ts", "")),
                "event": str(entry.get("event", ""))[:120],
                "detail": str(entry.get("detail", ""))[:_MAX_DETAIL_CHARS],
            })
        if len(entries) >= limit:
            break
    return entries
