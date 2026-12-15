import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from tools import activity


class ActivityJournalTests(unittest.TestCase):
    def test_record_and_read_recent_newest_first(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            journal = Path(temp_dir) / "activity.jsonl"
            self.assertTrue(activity.record("backup-created", "aio-backup-a.tar.gz", path=journal))
            self.assertTrue(activity.record("backups-pruned", "kept last 7", path=journal))
            self.assertTrue(activity.record("backup-restored", "aio-backup-b.tar.gz", path=journal))

            entries = activity.read_recent(path=journal)
            self.assertEqual(
                [e["event"] for e in entries],
                ["backup-restored", "backups-pruned", "backup-created"],
            )
            self.assertEqual(entries[0]["detail"], "aio-backup-b.tar.gz")
            self.assertTrue(entries[0]["ts"])

    def test_read_recent_tolerates_torn_lines_and_clamps_limit(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            journal = Path(temp_dir) / "activity.jsonl"
            for index in range(5):
                activity.record(f"event-{index}", path=journal)
            with journal.open("a", encoding="utf-8") as handle:
                handle.write('{"ts": "2026-01-01", "event": "tor')
                handle.write("\nnot json at all\n")

            entries = activity.read_recent(limit=2, path=journal)
            self.assertEqual([e["event"] for e in entries], ["event-4", "event-3"])

            entries = activity.read_recent(limit="bogus", path=journal)
            self.assertEqual(len(entries), 5)
            self.assertEqual(entries[0]["event"], "event-4")

    def test_missing_journal_reads_empty_and_detail_is_truncated(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            journal = Path(temp_dir) / "nested" / "activity.jsonl"
            self.assertEqual(activity.read_recent(path=journal), [])

            self.assertTrue(activity.record("backup-created", "x" * 600, path=journal))
            entries = activity.read_recent(path=journal)
            self.assertEqual(len(entries), 1)
            self.assertLessEqual(len(entries[0]["detail"]), 500)

    def test_trim_rotates_atomically_via_os_replace(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            journal = Path(temp_dir) / "activity.jsonl"
            lines = [json.dumps({"event": f"e-{i}", "detail": "x"}) for i in range(6)]
            journal.write_text("\n".join(lines) + "\n", encoding="utf-8")

            with patch.object(activity, "_ROTATE_BYTES", 10), \
                 patch.object(activity, "_ROTATE_KEEP", 3), \
                 patch.object(activity.os, "replace", wraps=activity.os.replace) as replace_mock:
                activity._trim(journal)

            self.assertEqual(replace_mock.call_count, 1)
            kept = journal.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(kept), 3)
            self.assertEqual([json.loads(line)["event"] for line in kept], ["e-3", "e-4", "e-5"])
            self.assertEqual([p.name for p in Path(temp_dir).iterdir()], ["activity.jsonl"])

    def test_journal_path_prefers_explicit_then_env_then_existing_candidate(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            explicit = Path(temp_dir) / "explicit.jsonl"
            env_file = Path(temp_dir) / "env.jsonl"
            with patch.dict("os.environ", {"ACTIVITY_JOURNAL_PATH": str(env_file)}):
                self.assertEqual(activity._journal_path(explicit), explicit)
                self.assertEqual(activity._journal_path(), env_file)

            existing = Path(temp_dir) / "existing.jsonl"
            existing.write_text("", encoding="utf-8")
            missing = Path(temp_dir) / "missing.jsonl"
            with patch.dict("os.environ", {}, clear=False), \
                 patch.object(activity, "_candidates", return_value=[missing, existing]):
                activity.os.environ.pop("ACTIVITY_JOURNAL_PATH", None)
                self.assertEqual(activity._journal_path(), existing)

    def test_record_never_raises_on_os_error_and_truncates_event(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            journal = Path(temp_dir) / "activity.jsonl"
            self.assertTrue(activity.record("e" * 200, "ok", path=journal))
            self.assertEqual(len(activity.read_recent(path=journal)[0]["event"]), 120)

            with patch.object(Path, "open", side_effect=OSError("disk full")):
                self.assertFalse(activity.record("backup-created", "x", path=journal))

    def test_read_recent_skips_non_event_json_and_clamps_to_200(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            journal = Path(temp_dir) / "activity.jsonl"
            lines = ['[1, 2, 3]', '{"detail": "missing-event"}'] + [
                json.dumps({"event": f"ev-{i}"}) for i in range(210)
            ]
            journal.write_text("\n".join(lines) + "\n", encoding="utf-8")
            entries = activity.read_recent(limit=999, path=journal)
            self.assertEqual(len(entries), 200)
            self.assertEqual(entries[0]["event"], "ev-209")

    def test_trim_cleans_temp_file_on_replace_failure(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            journal = Path(temp_dir) / "activity.jsonl"
            lines = [json.dumps({"event": f"e-{i}"}) for i in range(6)]
            journal.write_text("\n".join(lines) + "\n", encoding="utf-8")

            with patch.object(activity, "_ROTATE_BYTES", 10), \
                 patch.object(activity, "_ROTATE_KEEP", 3), \
                 patch.object(activity.os, "replace", side_effect=OSError("locked")):
                activity._trim(journal)

            self.assertEqual([p.name for p in Path(temp_dir).iterdir()], ["activity.jsonl"])


if __name__ == "__main__":
    unittest.main()
