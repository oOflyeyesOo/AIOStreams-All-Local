import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import people


MAIN_UUID = "11111111-2222-3333-4444-555555555555"
MAIN_PW = "stack-password"
BASE = "https://watch.example"


def fake_main_config():
    return {
        "addonName": "AIOStreams (Stack)",
        "accessKey": "owner-secret",
        "presets": [{"instanceId": "main"}],
        "preferredLanguages": ["en"],
    }


class PeopleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.registry = Path(self.tmp.name) / "people_registry.json"
        patcher = patch.object(people, "_pace", lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def _create(self, name="Alex", tier="locked", fields=None):
        patches = [
            patch.object(people, "_fetch_main_config", return_value=fake_main_config()),
            patch.object(people, "_create_child", return_value={
                "uuid": "child-uuid", "encryptedPassword": "child-enc"}),
            patch.object(people, "_create_alias", return_value=("profile-1", "alex")),
            patch.object(people, "_manifest_ok", return_value=True),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return people.create_person(
            MAIN_UUID, MAIN_PW, BASE, name, tier=tier, fields=fields,
            registry_path=self.registry)

    def test_slugify_and_reserved_names(self):
        self.assertEqual(people.slugify("Alex"), "alex")
        self.assertEqual(people.slugify("Mary Jane!"), "mary-jane")
        self.assertEqual(people.slugify("Main"), "main-2")
        self.assertEqual(people.slugify("Local"), "local-2")
        self.assertTrue(people.slugify("Mäx"))

    def test_locked_child_config_overrides_only_personal_fields(self):
        main = fake_main_config()
        child = people.build_child_config(
            main, MAIN_UUID, MAIN_PW, "locked",
            fields={"preferredLanguages": ["en", "de"]})
        self.assertNotIn("accessKey", child)
        self.assertEqual(child["preferredLanguages"], ["en", "de"])
        parent = child["parentConfig"]
        self.assertEqual(parent["uuid"], MAIN_UUID)
        self.assertEqual(parent["password"], MAIN_PW)
        self.assertEqual(
            parent["mergeStrategies"],
            {"fieldOverrides": {f: "override" for f in people.PERSON_FIELDS}})
        # Deepcopy: mutating the child must not touch the main config.
        child["presets"].append({"instanceId": "extra"})
        self.assertEqual(len(main["presets"]), 1)

    def test_customizer_child_config_strategies(self):
        child = people.build_child_config(fake_main_config(), MAIN_UUID, MAIN_PW, "customizer")
        self.assertEqual(child["parentConfig"]["mergeStrategies"], {
            "presets": "extend", "services": "extend", "filters": "override",
            "sorting": "inherit", "formatter": "inherit", "branding": "override",
            "misc": "inherit"})

    def test_unknown_fields_are_rejected(self):
        with self.assertRaises(people.PeopleError):
            people.build_child_config(
                fake_main_config(), MAIN_UUID, MAIN_PW, "locked",
                fields={"notAField": ["x"]})

    def test_create_person_registers_alias_before_verify(self):
        seen = {}

        def fake_create_child(config, password):
            seen["config"] = copy.deepcopy(config)
            seen["password"] = password
            return {"uuid": "child-uuid", "encryptedPassword": "child-enc"}

        with patch.object(people, "_fetch_main_config", return_value=fake_main_config()), \
                patch.object(people, "_create_child", side_effect=fake_create_child), \
                patch.object(people, "_create_alias", return_value=("profile-1", "alex")), \
                patch.object(people, "_manifest_ok", return_value=True):
            result = people.create_person(
                MAIN_UUID, MAIN_PW, BASE, "Alex", registry_path=self.registry)

        self.assertEqual(seen["password"], MAIN_PW)
        self.assertEqual(seen["config"]["parentConfig"]["uuid"], MAIN_UUID)
        self.assertTrue(result["verified"])
        person = result["person"]
        self.assertEqual(person["alias"], "alex")
        self.assertEqual(person["aliasManifestUrl"], f"{BASE}/u/alex/manifest.json")
        self.assertEqual(person["aliasWebPlayerUrl"], f"{BASE}/u/alex/web/")
        self.assertEqual(person["aliasConfigureUrl"], f"{BASE}/u/alex/configure")
        self.assertEqual(person["nativeManifestUrl"], f"{BASE}/stremio/u/alex/manifest.json")
        self.assertEqual(person["nativeWebPlayerUrl"], f"{BASE}/jellyfin/u/alex/web/")
        self.assertEqual(person["nativeConfigureUrl"], f"{BASE}/stremio/u/alex/configure")
        self.assertEqual(person["webPlayerUrl"], f"{BASE}/jellyfin/child-uuid/child-enc/web/")
        self.assertEqual(person["manifestUrl"], f"{BASE}/stremio/child-uuid/child-enc/manifest.json")
        self.assertNotIn("encryptedPassword", person)
        raw = self.registry.read_text(encoding="utf-8")
        self.assertIn('"profileId": "profile-1"', raw)
        self.assertIn('"alias": "alex"', raw)

    def test_create_person_rejects_duplicate_name_and_bad_tier(self):
        self._create("Alex")
        with patch.object(people, "_fetch_main_config", return_value=fake_main_config()):
            with self.assertRaises(people.PeopleError):
                people.create_person(MAIN_UUID, MAIN_PW, BASE, "alex",
                                     registry_path=self.registry)
        with self.assertRaises(people.PeopleError):
            people.create_person(MAIN_UUID, MAIN_PW, BASE, "Sam", tier="admin",
                                 registry_path=self.registry)

    def test_list_people_never_exposes_encrypted_password_key(self):
        self._create("Alex")
        (view,) = people.list_people(BASE, registry_path=self.registry)
        self.assertNotIn("encryptedPassword", view)
        self.assertIn("child-enc", view["manifestUrl"])  # only inside URLs

    def test_delete_person_removes_alias_child_and_registry_entry(self):
        self._create("Alex")
        with patch.object(people, "_delete_alias") as delete_alias, \
                patch.object(people, "_delete_child", return_value=200), \
                patch.object(people, "_manifest_ok", return_value=False):
            result = people.delete_person(
                MAIN_UUID, MAIN_PW, BASE, "alex", registry_path=self.registry)
        delete_alias.assert_called_once_with("profile-1", MAIN_PW)
        self.assertEqual(result["people"], [])
        self.assertEqual(people.list_people(BASE, registry_path=self.registry), [])

    def test_delete_person_keeps_entry_while_manifest_alive(self):
        self._create("Alex")
        with patch.object(people, "_delete_child", return_value=400), \
                patch.object(people, "_manifest_ok", return_value=True), \
                patch.object(people, "_delete_alias") as delete_alias:
            with self.assertRaises(people.PeopleError) as ctx:
                people.delete_person(MAIN_UUID, MAIN_PW, BASE, "alex",
                                     registry_path=self.registry)
        self.assertEqual(ctx.exception.status, 409)
        delete_alias.assert_not_called()
        self.assertEqual(len(people.list_people(BASE, registry_path=self.registry)), 1)

    def test_delete_unknown_person_is_404(self):
        with self.assertRaises(people.PeopleError) as ctx:
            people.delete_person(MAIN_UUID, MAIN_PW, BASE, "nobody",
                                 registry_path=self.registry)
        self.assertEqual(ctx.exception.status, 404)

    def _main_config_with_aiometadata(self):
        config = fake_main_config()
        config["presets"] = [{
            "instanceId": "aiometadata-local",
            "options": {"manifestUrl": "http://aiometadata:4005/stremio/shared/manifest.json"},
        }]
        return config

    def test_create_person_clones_aiometadata_and_rewrites_preset(self):
        seen = {}

        def fake_create_child(config, password):
            seen["config"] = copy.deepcopy(config)
            return {"uuid": "child-uuid", "encryptedPassword": "child-enc"}

        clone_url = "http://aiometadata:4005/stremio/aiom-uuid/manifest.json"
        clone_seen = {}

        def fake_clone(password, shared_uuid=None):
            clone_seen["password"] = password
            clone_seen["shared_uuid"] = shared_uuid
            return "aiom-uuid", clone_url

        with patch.dict(people.os.environ, {"AIOMETADATA_PROFILE_UUID": ""}), \
                patch.object(people, "_fetch_main_config", return_value=self._main_config_with_aiometadata()), \
                patch.object(people, "_clone_aiometadata_profile", side_effect=fake_clone), \
                patch.object(people, "_create_child", side_effect=fake_create_child), \
                patch.object(people, "_create_alias", return_value=("profile-1", "alex")), \
                patch.object(people, "_manifest_ok", return_value=True):
            result = people.create_person(
                MAIN_UUID, MAIN_PW, BASE, "Alex", registry_path=self.registry,
                aiometadata_profile_uuid="shared-uuid")
        self.assertEqual(clone_seen["shared_uuid"], "shared-uuid")

        preset = seen["config"]["presets"][0]
        self.assertEqual(preset["options"]["manifestUrl"], clone_url)
        raw = self.registry.read_text(encoding="utf-8")
        self.assertIn('"aiometadataProfileUuid": "aiom-uuid"', raw)
        self.assertIn(f'"aiometadataManifestUrl": "{clone_url}"', raw)
        person = result["person"]
        self.assertEqual(person["aiometadataProfileUuid"], "aiom-uuid")
        self.assertNotIn("aiometadataManifestUrl", person)

    def test_clone_aiometadata_profile_prefers_explicit_uuid_over_environ(self):
        import io as _io
        calls = []

        class _Resp:
            def __init__(self, body):
                self._body = body

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, *args):
                return self._body

        def fake_urlopen(req, timeout=None):
            calls.append(req.full_url)
            if "/load/" in req.full_url:
                body = json.dumps({"config": {"services": []}}).encode()
            else:
                body = json.dumps({"success": True, "userUUID": "new-uuid"}).encode()
            return _Resp(body)

        with patch.dict(people.os.environ, {"AIOMETADATA_PROFILE_UUID": "env-uuid"}), \
                patch.object(people, "_pace", lambda: None), \
                patch.object(people._pu._OPENER, "open", side_effect=fake_urlopen):
            uuid, url = people._clone_aiometadata_profile("pw", "explicit-uuid")
            self.assertEqual(uuid, "new-uuid")
            self.assertIn("/load/explicit-uuid", calls[0])
            calls.clear()
            uuid, url = people._clone_aiometadata_profile("pw")
            self.assertIn("/load/env-uuid", calls[0])

    def test_create_person_falls_back_to_shared_aiometadata_when_clone_fails(self):
        seen = {}

        def fake_create_child(config, password):
            seen["config"] = copy.deepcopy(config)
            return {"uuid": "child-uuid", "encryptedPassword": "child-enc"}

        with patch.object(people, "_fetch_main_config", return_value=self._main_config_with_aiometadata()), \
                patch.object(people, "_clone_aiometadata_profile", return_value=(None, None)), \
                patch.object(people, "_create_child", side_effect=fake_create_child), \
                patch.object(people, "_create_alias", return_value=("profile-1", "alex")), \
                patch.object(people, "_manifest_ok", return_value=True):
            result = people.create_person(
                MAIN_UUID, MAIN_PW, BASE, "Alex", registry_path=self.registry)

        preset = seen["config"]["presets"][0]
        self.assertEqual(preset["options"]["manifestUrl"],
                         "http://aiometadata:4005/stremio/shared/manifest.json")
        self.assertIsNone(result["person"]["aiometadataProfileUuid"])

    def test_slugify_and_validate_name_reject_non_string_and_del_char(self):
        with self.assertRaises(people.PeopleError):
            people.slugify(None)
        with self.assertRaises(people.PeopleError):
            people._validate_name("Alice\x7f")

    def test_slugify_avoids_reserved_portal_routes(self):
        for name in ("healthz", "ready", "version", "manifest-ready", "main", "local"):
            self.assertEqual(people.slugify(name), f"{name}-2")

    def test_alias_endpoints_quote_profile_id_and_use_no_redirect_opener(self):
        seen_urls = []

        class _Resp:
            def __init__(self, payload):
                self._body = json.dumps(payload).encode()

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, *args):
                return self._body

        def fake_open(req, timeout=None):
            seen_urls.append(req.full_url)
            if req.get_method() == "POST":
                return _Resp({"data": {"profile": {"id": "a/b?c d"}}})
            if req.get_method() == "PATCH":
                return _Resp({"data": {"profile": {"alias": "alex"}}})
            return _Resp({})

        with patch.object(people, "_admin_headers", return_value={}), \
                patch.object(people._pu._OPENER, "open", side_effect=fake_open):
            pid, alias = people._create_alias("child-uuid", "Alex", "alex", MAIN_PW)
            self.assertEqual((pid, alias), ("a/b?c d", "alex"))
            people._delete_alias("a/b?c d", MAIN_PW)

        self.assertTrue(seen_urls[1].endswith("/api/v1/profiles/a%2Fb%3Fc%20d"))
        self.assertTrue(seen_urls[2].endswith("/api/v1/profiles/a%2Fb%3Fc%20d"))

    def test_delete_person_rejects_400_even_when_manifest_check_fails(self):
        self._create("Alex")
        with patch.object(people, "_delete_child", return_value=400), \
                patch.object(people, "_manifest_ok", return_value=False), \
                patch.object(people, "_delete_alias") as delete_alias:
            with self.assertRaises(people.PeopleError) as ctx:
                people.delete_person(MAIN_UUID, MAIN_PW, BASE, "alex",
                                     registry_path=self.registry)
        self.assertEqual(ctx.exception.status, 502)
        delete_alias.assert_not_called()
        self.assertEqual(len(people.list_people(BASE, registry_path=self.registry)), 1)

    def test_save_registry_fsyncs_before_replace(self):
        with patch.object(people.os, "fsync") as mock_fsync:
            people._save_registry(str(self.registry), {"version": 1, "people": []})
        mock_fsync.assert_called_once()

    def test_known_aliases_caches_by_path_and_mtime_ns(self):
        people._ALIAS_CACHE["key"] = None
        people._save_registry(str(self.registry), {
            "version": 1, "people": [{"id": "alex", "alias": "alex", "uuid": "u1"}],
        })
        with patch.object(people, "_load_registry", wraps=people._load_registry) as load_spy:
            self.assertEqual(people.known_aliases(str(self.registry)), {"local", "alex"})
            self.assertEqual(people.known_aliases(str(self.registry)), {"local", "alex"})
            self.assertEqual(load_spy.call_count, 1)
            people._save_registry(str(self.registry), {
                "version": 1, "people": [{"id": "sam", "alias": "sam", "uuid": "u2"}],
            })
            self.assertEqual(people.known_aliases(str(self.registry)), {"local", "sam"})
            self.assertEqual(load_spy.call_count, 2)


if __name__ == "__main__":
    unittest.main()
