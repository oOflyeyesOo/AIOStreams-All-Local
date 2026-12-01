"""Appliance data-volume exception must not weaken cache path containment."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import clean_cache


class ApplianceCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.workspace = self.root / "app"
        self.data = self.root / "data"
        self.outside = self.root / "outside"
        for path in (self.workspace, self.data, self.outside):
            path.mkdir()
        self.addCleanup(patch.stopall)
        patch.object(clean_cache, "_APPLIANCE_WORKSPACE", self.workspace).start()
        patch.object(clean_cache, "_APPLIANCE_DATA_ROOT", self.data).start()

    def link(self, source, target):
        try:
            source.symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("Symlink creation unavailable")

    def cache_file(self, root, relative, content=b"fixture"):
        file = root / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content)
        return file

    def test_appliance_preview_and_cleanup_preserve_databases(self):
        self.link(self.workspace / "data", self.data)
        caches = [self.cache_file(self.data, path) for path in (
            "stremthru/hashlists/hash.txt", "stremthru/imdb/title.tsv",
            "stremthru/cache/query.json", "prowlarr/logs/log.txt",
            "postersplus/logs/log.txt", "postersplus/poster.jpg",
        )]
        database = self.cache_file(self.data, "postersplus/cache.db")
        credentials = self.cache_file(self.data, "prowlarr/config.xml")
        preview = clean_cache.clean_stack_cache(self.workspace, include_poster_cache=True, dry_run=True)
        self.assertTrue(preview["success"], preview["errors"])
        self.assertEqual(preview["total_files"], 6)
        self.assertEqual(preview["total_bytes"], 6 * len(b"fixture"))
        self.assertTrue(all(file.exists() for file in caches))
        result = clean_cache.clean_stack_cache(self.workspace, include_poster_cache=True)
        self.assertTrue(result["success"], result["errors"])
        self.assertEqual(result["total_files"], 6)
        self.assertFalse(any(file.exists() for file in caches))
        self.assertTrue(database.exists())
        self.assertTrue(credentials.exists())

    def test_arbitrary_workspace_data_link_remains_rejected(self):
        self.link(self.workspace / "data", self.outside)
        sentinel = self.cache_file(self.outside, "stremthru/cache/keep.txt")
        result = clean_cache.clean_stack_cache(self.workspace)
        self.assertFalse(result["success"])
        self.assertEqual(result["total_files"], 0)
        self.assertTrue(sentinel.exists())

    def test_nested_cache_symlinks_remain_rejected(self):
        self.link(self.workspace / "data", self.data)
        (self.data / "stremthru").mkdir()
        self.link(self.data / "stremthru/cache", self.outside)
        self.link(self.data / "postersplus", self.outside)
        sentinel = self.cache_file(self.outside, "keep.jpg")
        result = clean_cache.clean_stack_cache(self.workspace, include_poster_cache=True)
        self.assertFalse(result["success"])
        self.assertEqual(result["total_files"], 0)
        self.assertTrue(sentinel.exists())

    def test_data_root_cannot_itself_be_redirected(self):
        self.data.rmdir()
        self.link(self.data, self.outside)
        self.link(self.workspace / "data", self.data)
        sentinel = self.cache_file(self.outside, "prowlarr/logs/keep.txt")
        result = clean_cache.clean_stack_cache(self.workspace)
        self.assertFalse(result["success"])
        self.assertTrue(sentinel.exists())

    def test_another_workspace_cannot_use_appliance_exception(self):
        other = self.root / "other-app"
        other.mkdir()
        self.link(other / "data", self.data)
        sentinel = self.cache_file(self.data, "prowlarr/logs/keep.txt")
        result = clean_cache.clean_stack_cache(other)
        self.assertFalse(result["success"])
        self.assertTrue(sentinel.exists())


if __name__ == "__main__":
    unittest.main()
