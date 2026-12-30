import io
import sqlite3
from concurrent.futures import ThreadPoolExecutor
import tarfile
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from tools import backup


class BackupTests(unittest.TestCase):
    def test_invalid_settings_archives_fail_before_writing(self):
        valid = b'{"format":"aio-backup-v1","configurationOnly":true}'
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / "fixture.tar.gz"
            settings = root / ".env"
            settings.write_bytes(b"MODE=original\n")
            for manifest, payload in (
                (b"[]", b"MODE=changed\n"), (b"null", b"MODE=changed\n"),
                (b"{", b"MODE=changed\n"), (valid, None), (valid, b""),
            ):
                with self.subTest(manifest=manifest, payload=payload):
                    with tarfile.open(archive, "w:gz") as tar:
                        for name, data in (("backup-manifest.json", manifest), (".env", payload)):
                            if data is not None:
                                info = tarfile.TarInfo(name)
                                info.size = len(data)
                                tar.addfile(info, io.BytesIO(data))
                    report = backup.preflight_restore(archive)
                    self.assertFalse(report["ok"])
                    self.assertTrue(report["errors"])
                    self.assertFalse(backup.restore_backup(archive, root))
                    self.assertEqual(settings.read_bytes(), b"MODE=original\n")

    def test_truncated_snapshot_fails_before_writing(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            settings = root / ".env"
            settings.write_bytes(b"MODE=old\n")
            archive = backup.create_backup(root=root, configuration_only=True)
            original = archive.read_bytes()
            settings.write_bytes(b"MODE=current\n")
            for length in (60, len(original) - 1):
                with self.subTest(length=length):
                    archive.write_bytes(original[:length])
                    self.assertFalse(backup.preflight_restore(archive)["ok"])
                    self.assertFalse(backup.restore_backup(archive, root))
                    self.assertEqual(settings.read_bytes(), b"MODE=current\n")

    def test_configuration_snapshot_round_trip_skips_databases(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(backup, "dump_postgres") as dump:
            root = Path(temp)
            with self.assertRaises(ValueError):
                backup.create_backup(root=root, configuration_only=True)
            (root / ".env").write_text("BASE_URL=http://nas:3001")
            (root / "data/aiostreams").mkdir(parents=True)
            (root / "data/aiostreams/db.sqlite").write_bytes(b"not included")
            (root / "data/player_preferences.json").write_text("{}")
            archive = backup.create_backup(root=root, configuration_only=True)
            dump.assert_not_called()
            self.assertEqual(backup.latest_backup_status(root / "backups")["status"], "configuration")
            meta = backup.get_backup_telemetry(root=root)["latest"]
            self.assertTrue(meta["configurationOnly"])
            self.assertEqual(meta["status"], "configuration")
            self.assertTrue(backup.preflight_restore(archive)["ok"])
            self.assertTrue(backup.restore_backup(archive, root / "restored"))
            self.assertEqual((root / "restored/.env").read_text(), "BASE_URL=http://nas:3001")
            self.assertTrue((root / "restored/data/player_preferences.json").is_file())
            self.assertFalse((root / "restored/data/aiostreams/db.sqlite").exists())

    def test_backup_restore_round_trip_without_postgres(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "source"
            output = root / "backups"
            (root / "data" / "aiostreams").mkdir(parents=True)
            (root / ".env").write_text("ADDON_PASSWORD=test-only\n", encoding="utf-8")
            (root / "data" / "aiostreams" / "db.sqlite").write_bytes(b"sqlite-fixture")

            with patch.object(backup, "dump_postgres", return_value=False):
                archive = backup.create_backup(output_dir=output, root=root)

            restored = Path(temp_dir) / "restored"
            restored.mkdir()
            self.assertTrue(backup.restore_backup(archive, root=restored))
            self.assertEqual(
                (restored / ".env").read_text(encoding="utf-8"),
                "ADDON_PASSWORD=test-only\n",
            )
            self.assertEqual(
                (restored / "data" / "aiostreams" / "db.sqlite").read_bytes(),
                b"sqlite-fixture",
            )

    def test_simultaneous_backups_do_not_overwrite_each_other(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            with patch.object(backup,'dump_postgres',return_value=False), ThreadPoolExecutor(max_workers=2) as pool:
                archives=list(pool.map(lambda _:backup.create_backup(root=root),range(2)))
            self.assertNotEqual(*archives)
            for archive in archives:
                with tarfile.open(archive) as tar:
                    self.assertIn('backup-manifest.json',tar.getnames())
            self.assertEqual(list((root/'backups').glob('*.tmp')),[])

    def test_backup_keeps_prowlarr_database(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'data/prowlarr').mkdir(parents=True)
            (root/'data/prowlarr/prowlarr.db').write_bytes(b'indexer configuration')
            with patch.object(backup, 'dump_postgres', return_value=False):
                archive = backup.create_backup(root=root)
            with tarfile.open(archive) as tar:
                self.assertEqual(tar.extractfile('data/prowlarr/prowlarr.db').read(), b'indexer configuration')

    def test_failed_database_restore_is_not_success(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dump = root/'postgres_cluster.sql'
            dump.write_text('INVALID SQL;')
            archive = root/'fixture.tar.gz'
            with tarfile.open(archive,'w:gz') as tar:
                tar.add(dump,arcname=dump.name)
            with patch.object(backup,'restore_postgres',return_value=False):
                self.assertFalse(backup.restore_backup(archive,root/'restored'))

    def test_existing_destination_symlink_cannot_escape(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source=root/'source';source.mkdir()
            (source/'secret').write_text('preserve')
            target=root/'target';target.mkdir()
            try:
                (target/'data').symlink_to(source,target_is_directory=True)
            except OSError:
                self.skipTest("Symlinks require elevated privileges on Windows")
            fixture=root/'fixture';fixture.mkdir()
            (fixture/'secret').write_text('overwrite')
            archive=root/'fixture.tar.gz'
            with tarfile.open(archive,'w:gz') as tar:tar.add(fixture,arcname='data')
            self.assertFalse(backup.restore_backup(archive,target))
            self.assertEqual((source/'secret').read_text(),'preserve')

    def test_offline_restore_removes_stale_sqlite_journals(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'snapshot.db';target=root/'restored.db'
            db = sqlite3.connect(source)
            try:
                db.execute('CREATE TABLE sentinel(value text)')
            finally:
                db.close()
            for suffix in ('-wal','-shm','-journal'):target.with_name(target.name+suffix).write_bytes(b'stale')
            backup.restore_file(source,target)
            for suffix in ('-wal','-shm','-journal'):self.assertFalse(target.with_name(target.name+suffix).exists())
            chk = sqlite3.connect(target)
            try:
                self.assertEqual(chk.execute('PRAGMA quick_check').fetchone()[0],'ok')
            finally:
                chk.close()

    def test_sqlite_snapshot_includes_live_wal_transaction(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "live.sqlite"
            target = Path(folder) / "snapshot.sqlite"
            db = sqlite3.connect(source)
            try:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("CREATE TABLE saved(value TEXT)")
                db.execute("INSERT INTO saved VALUES ('committed')")
                db.commit()
                backup.copy_consistent(source, target)
                restored = sqlite3.connect(target)
                try:
                    self.assertEqual(restored.execute("SELECT value FROM saved").fetchone()[0], "committed")
                finally:
                    restored.close()
            finally:
                db.close()

    def test_restore_rejects_links_and_special_files(self):
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir) / "root"
                root.mkdir()
                archive = Path(temp_dir) / "unsafe.tar.gz"
                with tarfile.open(archive, "w:gz") as tar:
                    member = tarfile.TarInfo("data/escape")
                    member.type = kind
                    member.linkname = "../../outside"
                    tar.addfile(member)
                self.assertFalse(backup.restore_backup(archive, root=root))
                self.assertEqual(list(root.iterdir()), [])

    def test_restore_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "root"
            root.mkdir()
            archive = Path(temp_dir) / "unsafe.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                member = tarfile.TarInfo("../outside.txt")
                member.size = 0
                tar.addfile(member)

            self.assertFalse(backup.restore_backup(archive, root=root))
            self.assertFalse((Path(temp_dir) / "outside.txt").exists())

    def test_backup_and_restore_includes_player_preferences(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "source"
            (root / "data" / "aiostreams").mkdir(parents=True)
            (root / "data" / "player_preferences.json").write_text('{"audioLanguage":"jpn"}', encoding="utf-8")
            with patch.object(backup, "dump_postgres", return_value=False):
                archive = backup.create_backup(root=root)
            with tarfile.open(archive) as tar:
                self.assertIn("data/player_preferences.json", tar.getnames())
            restored = Path(temp_dir) / "restored"
            restored.mkdir()
            self.assertTrue(backup.restore_backup(archive, root=restored))
            self.assertEqual(
                (restored / "data" / "player_preferences.json").read_text(encoding="utf-8"),
                '{"audioLanguage":"jpn"}',
            )

    def test_postgres_container_uses_resolve_compose_project_fallback(self):
        with patch.object(backup, "resolve_compose_project", return_value="mgr-stack"), \
             patch("subprocess.run") as mock_run:
            mock_run.return_value = unittest.mock.MagicMock(returncode=0, stdout="pg-container-1\n")
            cid = backup.postgres_container()
            self.assertEqual(cid, "pg-container-1")
            cmd = mock_run.call_args[0][0]
            self.assertIn("label=com.docker.compose.project=mgr-stack", cmd)

    def test_restore_postgres_injects_with_force_on_drop_database(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            dump = Path(temp_dir) / "cluster.sql"
            dump.write_text("DROP DATABASE IF EXISTS zilean;\nCREATE DATABASE zilean;\n", encoding="utf-8")
            with patch.object(backup, "postgres_container", return_value="pg-cid"), \
                 patch("subprocess.run") as mock_run:
                mock_run.return_value = unittest.mock.MagicMock(returncode=0)
                self.assertTrue(backup.restore_postgres(dump))
                sent_sql = mock_run.call_args.kwargs["input"]
                self.assertIn(b"DROP DATABASE IF EXISTS zilean WITH (FORCE);", sent_sql)

    def test_get_backup_telemetry_reads_sidecar_completeness(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "data" / "aiostreams").mkdir(parents=True)
            (root / ".env").write_text("ADDON_PASSWORD=test-only\n", encoding="utf-8")
            (root / "data" / "aiostreams" / "db.sqlite").write_bytes(b"db")
            (root / "data" / "aiostreams" / "aiostreams_install.json").write_text('{"uuid":"u"}', encoding="utf-8")
            with patch.object(backup, "dump_postgres", return_value=False):
                archive = backup.create_backup(root=root)
            telemetry = backup.get_backup_telemetry(root=root)
            self.assertEqual(telemetry["count"], 1)
            item = telemetry["archives"][0]
            self.assertEqual(item["name"], archive.name)
            self.assertFalse(item["postgresIncluded"])
            self.assertFalse(item["complete"])
            self.assertEqual(item["status"], "partial")

    def test_restore_resolves_symlinked_tempdir_and_sets_env_mode_0600(self):
        import os

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "source"
            (root / "data" / "aiostreams").mkdir(parents=True)
            (root / ".env").write_text("ADDON_PASSWORD=test-only\n", encoding="utf-8")
            with patch.object(backup, "dump_postgres", return_value=False):
                archive = backup.create_backup(root=root)

            real_tmp = Path(temp_dir) / "real-tmp"
            real_tmp.mkdir()
            link_tmp = Path(temp_dir) / "link-tmp"
            try:
                link_tmp.symlink_to(real_tmp, target_is_directory=True)
            except OSError:
                link_tmp = real_tmp

            class SymlinkTempDir:
                def __enter__(self):
                    return str(link_tmp)

                def __exit__(self, exc_type, exc, tb):
                    return False

            restored = Path(temp_dir) / "restored"
            restored.mkdir()
            with (
                patch.object(backup.tempfile, "TemporaryDirectory", return_value=SymlinkTempDir()),
                patch.object(backup.os, "chmod", wraps=os.chmod) as chmod_mock,
            ):
                self.assertTrue(backup.restore_backup(archive, root=restored))
            chmod_mock.assert_any_call(restored.resolve() / ".env", 0o600)
            self.assertEqual(chmod_mock.call_args.args, (restored.resolve() / ".env", 0o600))
            self.assertEqual((restored / ".env").read_text(encoding="utf-8"), "ADDON_PASSWORD=test-only\n")

    def test_restore_rejects_symlinked_env_target(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "source"
            (root / "data" / "aiostreams").mkdir(parents=True)
            (root / ".env").write_text("ADDON_PASSWORD=test-only\n", encoding="utf-8")
            with patch.object(backup, "dump_postgres", return_value=False):
                archive = backup.create_backup(root=root)

            restored = Path(temp_dir) / "restored"
            restored.mkdir()
            secret_target = restored / "outside_env"
            secret_target.write_text("PRESERVE", encoding="utf-8")
            try:
                (restored / ".env").symlink_to(secret_target)
            except OSError:
                self.skipTest("Symlinks require elevated privileges on Windows")

            self.assertFalse(backup.restore_backup(archive, root=restored))
            self.assertEqual(secret_target.read_text(encoding="utf-8"), "PRESERVE")

    def test_get_project_root_and_compose_args_support_manager_and_standalone(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "compose.manager.yml").write_text("services: {}\n", encoding="utf-8")
            with patch.object(Path, "cwd", return_value=root):
                self.assertEqual(backup.get_project_root(), root.resolve())
            self.assertEqual(backup._compose_file_args(root), ["-f", str(root / "compose.manager.yml")])

    def test_restore_postgres_logs_stderr_on_failure(self):
        import io
        from contextlib import redirect_stderr

        with tempfile.TemporaryDirectory() as temp_dir:
            dump = Path(temp_dir) / "cluster.sql"
            dump.write_text("SELECT 1;\n", encoding="utf-8")
            err_buf = io.StringIO()
            with patch.object(backup, "postgres_container", return_value="pg-cid"), \
                 patch("subprocess.run") as mock_run, \
                 redirect_stderr(err_buf):
                mock_run.return_value = unittest.mock.MagicMock(returncode=1, stderr=b"ERROR: syntax error\n")
                self.assertFalse(backup.restore_postgres(dump))
            self.assertIn("ERROR: syntax error", err_buf.getvalue())

    def test_dump_and_restore_postgres_cli_flags(self):
        import sys

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            sql_file = root / "custom.sql"
            with patch.object(backup, "get_project_root", return_value=root), \
                 patch.object(backup, "dump_postgres", side_effect=lambda p: (p.write_text("CREATE DATABASE zilean;\n", encoding="utf-8"), True)[1]) as mock_dump, \
                 patch.object(backup, "restore_postgres", return_value=True) as mock_restore:
                with patch.object(sys, "argv", ["backup.py", "--dump-postgres", str(sql_file)]):
                    backup.main()
                mock_dump.assert_called_once_with(sql_file)
                with patch.object(sys, "argv", ["backup.py", "--restore-postgres", str(sql_file)]):
                    backup.main()
                mock_restore.assert_called_once_with(sql_file)

    def test_labeled_backup_name_and_prune_protection(self):
        import os
        import time

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "source"
            output = root / "backups"
            (root / "data" / "aiostreams").mkdir(parents=True)
            (root / ".env").write_text("ADDON_PASSWORD=test-only\n", encoding="utf-8")
            (root / "data" / "aiostreams" / "db.sqlite").write_bytes(b"sqlite-fixture")

            with patch.object(backup, "dump_postgres", return_value=False):
                archive = backup.create_backup(output_dir=output, root=root, keep_last=0, label="manual")
            self.assertTrue(archive.name.startswith("aio-backup-manual-"), archive.name)

            # Fabricate an older unlabeled archive plus a newer one, then prune to 1:
            # the labeled archive must survive despite being the oldest.
            now = time.time()
            fixtures = {
                "aio-backup-20260101-000000-aaaaaaaaaaaa.tar.gz": now - 300,
                "aio-backup-20260102-000000-bbbbbbbbbbbb.tar.gz": now - 200,
                "aio-backup-20260103-000000-cccccccccccc.tar.gz": now - 100,
            }
            for name, mtime in fixtures.items():
                path = output / name
                path.write_bytes(b"fixture")
                os.utime(path, (mtime, mtime))
            os.utime(archive, (now - 400, now - 400))

            result = backup.prune_backups(output, keep_last=1, root=root)
            self.assertIn(archive.name, result["retained"])
            self.assertIn("aio-backup-20260103-000000-cccccccccccc.tar.gz", result["retained"])
            self.assertIn("aio-backup-20260101-000000-aaaaaaaaaaaa.tar.gz", result["pruned"])
            self.assertTrue(archive.is_file())

    def test_preflight_accepts_wellformed_archive_and_reports_contents(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "source"
            (root / "data" / "aiostreams").mkdir(parents=True)
            (root / ".env").write_text("ADDON_PASSWORD=test-only\n", encoding="utf-8")
            (root / "data" / "aiostreams" / "db.sqlite").write_bytes(b"sqlite-fixture")
            (root / "data" / "aiostreams" / "aiostreams_install.json").write_bytes(b"{}")

            def fake_dump(path):
                path.write_text("CREATE DATABASE zilean;\n", encoding="utf-8")
                return True

            with patch.object(backup, "dump_postgres", side_effect=fake_dump):
                archive = backup.create_backup(root=root, keep_last=0)

            report = backup.preflight_restore(archive)
            self.assertTrue(report["ok"], report)
            self.assertEqual(report["errors"], [])
            self.assertTrue(report["hasEnv"])
            self.assertTrue(report["hasPostgres"])
            self.assertTrue(report["hasProfile"])

    def test_preflight_refuses_missing_manifest_unsafe_member_and_missing_file(self):
        import io

        def build(folder, members):
            archive = folder / "fixture.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                for name, data in members:
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
            return archive

        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            no_manifest = build(folder, [(".env", b"ADDON_PASSWORD=test-only\n")])
            report = backup.preflight_restore(no_manifest)
            self.assertFalse(report["ok"])
            self.assertTrue(any("manifest" in e.lower() for e in report["errors"]), report)

            unsafe = build(folder, [("../outside.txt", b"escape"), ("backup-manifest.json", b"{}")])
            report = backup.preflight_restore(unsafe)
            self.assertFalse(report["ok"])
            self.assertTrue(any("Unsafe" in e for e in report["errors"]), report)

            report = backup.preflight_restore(folder / "does-not-exist.tar.gz")
            self.assertFalse(report["ok"])

    def test_backup_includes_pictorium_and_excludes_postersplus_and_duplicate_bttrsubs(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / ".env").write_text("ADDON_PASSWORD=test-only\n", encoding="utf-8")
            (root / "data" / "aiostreams").mkdir(parents=True)
            (root / "data" / "aiostreams" / "db.sqlite").write_bytes(b"sqlite")
            (root / "data" / "aiostreams" / "aiostreams_install.json").write_text('{"uuid":"u"}', encoding="utf-8")
            (root / "data" / "pictorium").mkdir(parents=True)
            (root / "data" / "pictorium" / "poster.png").write_bytes(b"png")
            (root / "data" / "postersplus").mkdir(parents=True)
            (root / "data" / "postersplus" / "stale.png").write_bytes(b"old")
            (root / "data" / "bttrsubs").mkdir(parents=True)
            (root / "data" / "bttrsubs" / "sub.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n", encoding="utf-8")

            archive = backup.create_backup(output_dir=root / "backups", root=root, include_cache=True)
            with tarfile.open(archive, "r:gz") as tar:
                names = tar.getnames()
            self.assertIn("data/pictorium/poster.png", names)
            self.assertNotIn("data/postersplus/stale.png", names)
            self.assertEqual(names.count("data/bttrsubs/sub.srt"), 1)

    def test_restore_postgres_rejects_empty_sql_dump(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            sql_file = Path(temp_dir) / "empty.sql"
            sql_file.write_text("   \n\t  ", encoding="utf-8")
            with patch("tools.backup._docker_run") as mock_docker:
                self.assertFalse(backup.restore_postgres(sql_file))
                mock_docker.assert_not_called()

    def test_prune_backups_rejects_negative_keep_last(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaises(ValueError):
                backup.prune_backups(Path(temp_dir), keep_last=-1)

    def test_restore_backup_handles_corrupt_archive_cleanly(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            bad_archive = root / "corrupt.tar.gz"
            bad_archive.write_bytes(b"not a gzip archive")
            self.assertFalse(backup.restore_backup(bad_archive, root=root))

    def test_dump_postgres_and_restore_fallback_restrict_file_mode_0600(self):
        import os
        import sys

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            sql_file = root / "standalone.sql"
            with (
                patch.object(backup, "get_project_root", return_value=root),
                patch.object(backup, "postgres_container", return_value="pg-cid"),
                patch.object(
                    backup,
                    "_docker_run",
                    side_effect=[
                        unittest.mock.MagicMock(returncode=0, stdout=b"zilean\n"),
                        unittest.mock.MagicMock(returncode=0, stdout=b"CREATE DATABASE zilean;\n"),
                    ],
                ),
                patch.object(backup.os, "chmod", wraps=os.chmod) as chmod_mock,
                patch.object(sys, "argv", ["backup.py", "--dump-postgres", str(sql_file)]),
            ):
                backup.main()
            chmod_mock.assert_any_call(sql_file, 0o600)

            dump = root / "postgres_cluster.sql"
            dump.write_text("SELECT 1;\n", encoding="utf-8")
            archive = root / "fixture.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                tar.add(dump, arcname=dump.name)
            restored = root / "restored"
            with (
                patch.object(backup, "restore_postgres", return_value=False),
                patch.object(backup.os, "chmod", wraps=os.chmod) as chmod_mock,
            ):
                self.assertFalse(backup.restore_backup(archive, restored))
            chmod_mock.assert_any_call(restored / "backups" / "postgres_restore.sql", 0o600)

    def test_sorted_archives_skips_concurrently_deleted_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir)
            kept = output / "aio-backup-20260102-000000-bbbbbbbbbbbb.tar.gz"
            vanished = output / "aio-backup-20260101-000000-aaaaaaaaaaaa.tar.gz"
            kept.write_bytes(b"kept")
            vanished.write_bytes(b"vanished")
            orig_stat = Path.stat

            def flaky_stat(self, *args, **kwargs):
                if self == vanished:
                    raise FileNotFoundError(str(self))
                return orig_stat(self, *args, **kwargs)

            with patch.object(Path, "stat", flaky_stat):
                self.assertEqual(backup._sorted_archives_by_mtime(output), [kept])
                telemetry = backup.get_backup_telemetry(output)
                self.assertEqual(telemetry["count"], 1)
                self.assertEqual(telemetry["archives"][0]["name"], kept.name)
                status = backup.latest_backup_status(output)
                self.assertEqual(status["archive"], kept.name)
                pruned = backup.prune_backups(output, keep_last=2)
                self.assertEqual(pruned["retained"], [kept.name])

    def test_include_cache_controls_cache_directory_inclusion(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "data" / "pictorium" / "cache").mkdir(parents=True)
            (root / "data" / "pictorium" / "cache" / "cached.bin").write_bytes(b"cache")
            (root / "data" / "pictorium" / "poster.png").write_bytes(b"png")
            (root / "data" / "pictorium" / "state.db-wal").write_bytes(b"wal")
            (root / "data" / "pictorium" / "state.db-shm").write_bytes(b"shm")

            with patch.object(backup, "dump_postgres", return_value=False):
                no_cache = backup.create_backup(root=root, include_cache=False, keep_last=0)
                with_cache = backup.create_backup(root=root, include_cache=True, keep_last=0)

            with tarfile.open(no_cache, "r:gz") as tar:
                names_no = tar.getnames()
            with tarfile.open(with_cache, "r:gz") as tar:
                names_yes = tar.getnames()

            self.assertIn("data/pictorium/poster.png", names_no)
            self.assertNotIn("data/pictorium/cache/cached.bin", names_no)
            self.assertIn("data/pictorium/cache/cached.bin", names_yes)
            self.assertNotIn("data/pictorium/state.db-wal", names_yes)
            self.assertNotIn("data/pictorium/state.db-shm", names_yes)

    def test_copy_consistent_records_sqlite_fallback_warning_and_flags_manifest(self):
        import io
        import json
        from contextlib import redirect_stderr

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "data" / "aiostreams").mkdir(parents=True)
            (root / ".env").write_text("ADDON_PASSWORD=test-only\n", encoding="utf-8")
            (root / "data" / "aiostreams" / "aiostreams_install.json").write_text('{"uuid":"u"}', encoding="utf-8")
            db_path = root / "data" / "aiostreams" / "db.sqlite"
            conn = sqlite3.connect(db_path)
            try:
                conn.execute("CREATE TABLE t(x TEXT)")
                conn.commit()
            finally:
                conn.close()

            err_buf = io.StringIO()
            with (
                patch.object(backup, "dump_postgres", return_value=True),
                patch.object(backup.sqlite3, "connect", side_effect=sqlite3.DatabaseError("locked")),
                redirect_stderr(err_buf),
            ):
                archive = backup.create_backup(root=root, keep_last=0)

            self.assertIn("db.sqlite", err_buf.getvalue())
            with tarfile.open(archive, "r:gz") as tar:
                manifest = json.loads(tar.extractfile("backup-manifest.json").read().decode("utf-8"))
            sidecar = json.loads(archive.with_suffix(archive.suffix + ".json").read_text(encoding="utf-8"))
            self.assertFalse(manifest["sqliteSnapshot"])
            self.assertEqual(manifest["sqliteFallbackFiles"], ["db.sqlite"])
            self.assertFalse(sidecar["sqliteSnapshot"])
            self.assertFalse(sidecar["complete"])


if __name__ == "__main__":
    unittest.main()
