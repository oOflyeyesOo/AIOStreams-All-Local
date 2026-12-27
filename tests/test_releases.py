import base64,json,tarfile,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from tools import release_manager as releases
from tools.backup import create_backup,latest_backup_status
PIN='ghcr.io/example/service@sha256:'+'1'*64
NEXT='ghcr.io/example/service@sha256:'+'2'*64
class ReleaseTests(unittest.TestCase):
    def test_resolver_reports_missing_image_without_exposing_registry_output(self):
        import subprocess
        result = subprocess.CompletedProcess([], 1, '', 'ERROR: denied token=fixture-private')
        with patch.object(releases.subprocess, 'run', return_value=result) as run, patch.object(releases.time, 'sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError, 'example/missing:latest: registry access denied') as error:
                releases.resolve_image('example/missing:latest')
            self.assertNotIn('fixture-private', str(error.exception))
            self.assertEqual(run.call_count, 1)
            sleep.assert_not_called()

    def test_resolver_retries_transient_failure_and_pins_digest(self):
        import subprocess
        bad = subprocess.CompletedProcess([], 1, '', '503 Service Unavailable')
        good = subprocess.CompletedProcess([], 0, 'Digest: sha256:' + '1'*64, '')
        with patch.object(releases.subprocess, 'run', side_effect=[bad, good]) as run, patch.object(releases.time, 'sleep'):
            self.assertEqual(releases.resolve_image('ghcr.io/example/service:latest'), PIN)
            self.assertEqual(run.call_count, 2)

    def test_resolver_timeout_is_bounded_and_cannot_return_mutable_tag(self):
        import subprocess
        with patch.object(releases.subprocess, 'run', side_effect=subprocess.TimeoutExpired(['docker'], 120)) as run, patch.object(releases.time, 'sleep'):
            with self.assertRaisesRegex(RuntimeError, 'timed out'):
                releases.resolve_image('example/service:latest')
            self.assertEqual(run.call_count, 3)
        with patch.object(releases.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'no digest', '')):
            with self.assertRaisesRegex(RuntimeError, 'No immutable digest'):
                releases.resolve_image('example/service:latest')

    def lock(self,image=PIN):return {'format':'aio-release-v1','release':'fixture-v1','images':{'portal':image}}
    def test_mutable_tags_and_embedded_registry_credentials_are_rejected(self):
        for ref in ('ghcr.io/example/service:latest','https://secret@host/image@sha256:'+'1'*64,'sha256:'+'1'*64):
            with self.assertRaises(ValueError):releases.validate_lock(self.lock(ref))
    def test_lock_roundtrip_and_image_set_coverage(self):
        lock=self.lock();self.assertEqual(releases.decode_lock(releases.encoded_lock(lock)),lock)
        config={'services':{'portal':{'image':'old:latest'}}}
        self.assertEqual(releases.apply_images(config,lock)['services']['portal']['image'],PIN)
        with self.assertRaises(ValueError):releases.apply_images({'services':{'different':{'image':'old'}}},lock)
    def test_release_preview_is_explicit_about_migrations(self):
        result=releases.preview(self.lock(),self.lock(NEXT))
        self.assertEqual(len(result['changes']),1);self.assertTrue(result['backupRequired']);self.assertIn('not inferred',result['migrations'])
    def test_preview_detects_removed_retired_services(self):
        current = {'format': 'aio-release-v1', 'release': 'v1', 'images': {
            'portal': PIN, 'debrid-search': PIN, 'mediafusion': PIN, 'sootio': PIN
        }}
        target = {'format': 'aio-release-v1', 'release': 'v2', 'images': {
            'portal': NEXT
        }}
        res = releases.preview(current, target)
        self.assertEqual(res['removedServices'], ['debrid-search', 'mediafusion', 'sootio'])
        self.assertEqual(len(res['changes']), 1)
        self.assertEqual(res['changes'][0]['service'], 'portal')
    def test_partial_backup_cannot_be_used_for_upgrade(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'.env').write_text('FIXTURE=1')
            with patch('tools.backup.dump_postgres',return_value=False):archive=create_backup(root=root)
            self.assertEqual(latest_backup_status(root/'backups')['status'],'partial')
            with self.assertRaises((RuntimeError,KeyError)):releases.verify_backup(archive)
    def test_upgrade_does_not_pull_or_restart_after_backup_failure(self):
        import argparse
        with tempfile.TemporaryDirectory() as folder:
            args=argparse.Namespace(current='current',target='target',project='fixture',env_file=None,allow_local=False,backup_dir=folder)
            with patch.object(releases,'check_pinned'),patch.object(releases,'portal_id',return_value='portal-id'),patch.object(releases,'command',side_effect=RuntimeError('backup failed')) as command:
                with self.assertRaises(RuntimeError):releases.upgrade(args)
            self.assertEqual(command.call_count,1)
            self.assertNotIn('pull',command.call_args.args[0])
    def test_legacy_backup_is_not_mislabeled_complete(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'aio-backup-fixture.tar.gz').write_bytes(b'not-verified')
            self.assertEqual(latest_backup_status(root)['status'],'unverified')
    def test_sql_without_saved_profile_is_partial_and_blocks_upgrade(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'.env').write_text('FIXTURE=1')
            def dump(path):path.write_text('SELECT 1;');return True
            with patch('tools.backup.dump_postgres',side_effect=dump):archive=create_backup(root=root)
            self.assertEqual(latest_backup_status(root/'backups')['status'],'partial')
            self.assertFalse(latest_backup_status(root/'backups')['profileIncluded'])
            with self.assertRaises(RuntimeError):releases.verify_backup(archive)
    def test_rollback_rejects_project_mismatch_and_checksum_tampering(self):
        import argparse
        with tempfile.TemporaryDirectory() as folder:
            state_file = Path(folder) / "upgrade-state.json"
            archive = Path(folder) / "backup.tar.gz"
            archive.write_bytes(b"dummy")
            state = {
                'format': 'aio-upgrade-v1',
                'project': 'wrong-project',
                'archive': str(archive),
                'backupSha256': 'wrong-sha'
            }
            state_file.write_text(json.dumps(state))
            args = argparse.Namespace(project='my-project', state=str(state_file), allow_local=False, env_file=None)
            with self.assertRaises(ValueError):
                releases.rollback(args)

            state['project'] = 'my-project'
            state_file.write_text(json.dumps(state))
            with patch.object(releases, 'verify_backup', return_value='correct-sha'):
                with self.assertRaises(ValueError):
                    releases.rollback(args)
    def test_rollback_stops_target_services_and_invokes_restore(self):
        import argparse
        with tempfile.TemporaryDirectory() as folder:
            state_file = Path(folder) / "upgrade-state.json"
            archive = Path(folder) / "aio-backup-fixture.tar.gz"
            archive.write_bytes(b"dummy")
            target_compose = Path(folder) / "target.yml"
            target_compose.write_text("services:\n  portal:\n    image: " + NEXT + "\n  aiostreams:\n    image: " + NEXT + "\n")
            prev_compose = Path(folder) / "prev.yml"
            prev_compose.write_text("services:\n  portal:\n    image: " + PIN + "\n")
            state = {
                'format': 'aio-upgrade-v1',
                'project': 'my-proj',
                'previous': str(prev_compose),
                'target': str(target_compose),
                'archive': str(archive),
                'archiveName': 'aio-backup-fixture.tar.gz',
                'backupSha256': 'valid-sha',
                'restoreImage': PIN,
                'status': 'complete'
            }
            state_file.write_text(json.dumps(state))
            args = argparse.Namespace(project='my-proj', state=str(state_file), allow_local=True, env_file=None)
            calls = []
            inspect_payload = json.dumps([{
                'Config': {'Env': ['AIO_CONTROL_TOKEN=fixture-ctrl-secret', 'COMPOSE_CONTROL_SOCKET=/run/ctl.sock']},
                'NetworkSettings': {'Networks': {'stremio-net': {}}},
            }])

            def fake_cmd(cmd, **kw):
                calls.append((cmd, kw))
                if cmd[:2] == ['docker', 'inspect']:
                    return inspect_payload
                return ""

            with patch.object(releases, 'verify_backup', return_value='valid-sha'), \
                 patch.object(releases, 'portal_id', return_value='portal-123'), \
                 patch.object(releases, 'command', side_effect=fake_cmd), \
                 patch.object(releases, 'controller') as ctrl_mock:
                releases.rollback(args)
                self.assertTrue(ctrl_mock.called)
                stop_cmds = [c for c, _ in calls if 'stop' in c]
                self.assertTrue(any('aiostreams' in c for c in stop_cmds))
                run_calls = [(c, kw) for c, kw in calls if c[:2] == ['docker', 'run']]
                self.assertEqual(len(run_calls), 1)
                run_cmd, run_kw = run_calls[0]
                self.assertIn('AIO_CONTROL_TOKEN', run_cmd)
                self.assertFalse(any(arg.startswith('AIO_CONTROL_TOKEN=') for arg in run_cmd))
                self.assertNotIn('fixture-ctrl-secret', ' '.join(run_cmd))
                self.assertEqual(run_kw['env']['AIO_CONTROL_TOKEN'], 'fixture-ctrl-secret')

    def test_rollback_guards_empty_stop_and_validates_archive_and_image(self):
        import argparse
        with tempfile.TemporaryDirectory() as folder:
            state_file = Path(folder) / "upgrade-state.json"
            archive = Path(folder) / "aio-backup-fixture.tar.gz"
            archive.write_bytes(b"dummy")
            target_compose = Path(folder) / "target.yml"
            target_compose.write_text("services:\n  portal:\n    image: " + NEXT + "\n")
            prev_compose = Path(folder) / "prev.yml"
            prev_compose.write_text("services:\n  portal:\n    image: " + PIN + "\n")
            base_state = {
                'format': 'aio-upgrade-v1',
                'project': 'my-proj',
                'previous': str(prev_compose),
                'target': str(target_compose),
                'archive': str(archive),
                'archiveName': 'aio-backup-fixture.tar.gz',
                'backupSha256': 'valid-sha',
                'restoreImage': 'sha256:' + 'a' * 64,
                'status': 'complete'
            }
            args = argparse.Namespace(project='my-proj', state=str(state_file), allow_local=False, env_file=None)

            # Empty stop list (only keep services) must never invoke compose stop
            state_file.write_text(json.dumps(base_state))
            commands = []
            with patch.object(releases, 'verify_backup', return_value='valid-sha'), \
                 patch.object(releases, 'portal_id', return_value='portal-123'), \
                 patch.object(releases, 'command', side_effect=lambda cmd, **kw: commands.append(cmd) or ""), \
                 patch.object(releases, 'controller'):
                releases.rollback(args)
            self.assertFalse(any('stop' in c for c in commands))

            # Invalid archiveName rejected
            bad_name = dict(base_state, archiveName='../evil.tar.gz')
            state_file.write_text(json.dumps(bad_name))
            with patch.object(releases, 'verify_backup', return_value='valid-sha'):
                with self.assertRaises(ValueError):
                    releases.rollback(args)

            # Non-digest restoreImage rejected
            bad_img = dict(base_state, restoreImage='ghcr.io/example/portal:latest')
            state_file.write_text(json.dumps(bad_img))
            with patch.object(releases, 'verify_backup', return_value='valid-sha'):
                with self.assertRaises(ValueError):
                    releases.rollback(args)

            # Symlinked archive rejected
            link = Path(folder) / "link-backup.tar.gz"
            try:
                link.symlink_to(archive)
            except OSError:
                return
            bad_link = dict(base_state, archive=str(link))
            state_file.write_text(json.dumps(bad_link))
            with self.assertRaises(ValueError):
                releases.rollback(args)

    def test_verify_backup_rejects_non_dict_manifest_and_non_file_member(self):
        import io
        with tempfile.TemporaryDirectory() as folder:
            bad_manifest = Path(folder) / "aio-backup-list.tar.gz"
            with tarfile.open(bad_manifest, 'w:gz') as archive:
                payload = b'["not-a-dict"]'
                info = tarfile.TarInfo('backup-manifest.json')
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
            with self.assertRaises(RuntimeError):
                releases.verify_backup(bad_manifest)

            bad_member = Path(folder) / "aio-backup-sym.tar.gz"
            with tarfile.open(bad_member, 'w:gz') as archive:
                payload = json.dumps({'postgresIncluded': True}).encode()
                info = tarfile.TarInfo('backup-manifest.json')
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
                sym = tarfile.TarInfo('postgres_cluster.sql')
                sym.type = tarfile.SYMTYPE
                sym.linkname = '/etc/passwd'
                archive.addfile(sym)
            with self.assertRaises(RuntimeError):
                releases.verify_backup(bad_member)

    def test_fallback_compose_parser_detects_build_directive(self):
        import builtins
        real_import = builtins.__import__

        def block_yaml(name, *args, **kwargs):
            if name == 'yaml':
                raise ImportError('no yaml')
            return real_import(name, *args, **kwargs)

        with tempfile.TemporaryDirectory() as folder:
            compose_path = Path(folder) / "compose.yml"
            compose_path.write_text(
                "services:\n"
                "  portal:\n"
                "    image: " + PIN + "\n"
                "    build: .\n"
            )
            with patch.object(builtins, '__import__', side_effect=block_yaml):
                with self.assertRaises(ValueError):
                    releases.check_pinned(compose_path)

    def test_save_private_writes_atomically_without_temp_leftover(self):
        import os
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "secure" / "upgrade-state.json"
            releases.save_private(target, {'ok': True})
            self.assertEqual(json.loads(target.read_text(encoding='utf-8')), {'ok': True})
            self.assertEqual(list(target.parent.iterdir()), [target])
            if os.name != 'nt':
                self.assertEqual(target.parent.stat().st_mode & 0o777, 0o700)
                self.assertEqual(target.stat().st_mode & 0o777, 0o600)
