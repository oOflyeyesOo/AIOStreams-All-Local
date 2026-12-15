import base64,json,unittest
from tools.usenet_config import backbone_warnings,form_updates,provider_config,public_settings

class UsenetConfigTests(unittest.TestCase):
    def test_priorities_survive_saved_secret_edits_and_public_readback(self):
        values = self.settings()
        values.update(form_updates({'USENET_PRIORITY':'2', 'USENET_EXTRA_SERVERS':[
            {'host':'extra.fixture.invalid','username':'user','password':'fixture-pass','priority':'2','backupOnly':False}]}, values))
        public = public_settings(values)
        self.assertEqual(public['USENET_PRIORITY'], '2')
        row = public['USENET_EXTRA_SERVERS'][0]
        self.assertEqual(row['priority'], 2)
        self.assertNotIn('password', row)
        row['priority'] = '4'
        values.update(form_updates({'USENET_EXTRA_SERVERS':[row]}, values))
        self.assertEqual(public_settings(values)['USENET_EXTRA_SERVERS'][0]['priority'], 4)
        self.assertEqual(provider_config(values)['Providers'][1]['Pass'], 'fixture-pass')
        for priority in ('-1','1000','1.5',True,'invalid'):
            with self.subTest(priority=priority), self.assertRaises(ValueError):
                form_updates({'USENET_PRIORITY':priority}, values)
            with self.subTest(extra_priority=priority), self.assertRaises(ValueError):
                form_updates({'USENET_EXTRA_SERVERS':[{**row,'priority':priority}]}, values)


    def test_selected_connection_limits_are_preserved_for_primary_and_extra_servers(self):
        for connections in (1, 50, 100, 1000):
            with self.subTest(connections=connections):
                values = self.settings()
                values.update(form_updates({'USENET_CONNECTIONS': str(connections),
                    'USENET_EXTRA_SERVERS': [{'host': 'extra.fixture.invalid', 'username': 'fixture-user',
                        'password': 'fixture-pass', 'connections': str(connections)}]}, values))
                self.assertEqual([p['MaxConnections'] for p in provider_config(values)['Providers']],
                                 [connections, connections])
                self.assertEqual(form_updates({'TMDB_API_KEY': 'fixture-metadata'}, values),
                                 {'TMDB_API_KEY': 'fixture-metadata'})

    def test_connections_outside_portal_bounds_are_rejected(self):
        for connections in ('0', '-1', '1001', 'invalid'):
            with self.subTest(connections=connections):
                with self.assertRaises(ValueError):
                    form_updates({'USENET_CONNECTIONS': connections}, self.settings())

    def settings(self):
        return form_updates({'USENET_ENABLED':'true','USENET_HOST':'news.fixture.invalid','USENET_USER':'fixture-user',
                             'USENET_PASS':'fixture$pass\'"','USENET_PORT':'563','USENET_SSL':'true','USENET_CONNECTIONS':'10'}, {})
    def test_special_credentials_are_preserved_without_plaintext_dotenv_values(self):
        values=self.settings();self.assertEqual(values['USENET_PASS'],'')
        self.assertEqual(base64.b64decode(values['USENET_PASS_B64']).decode(),'fixture$pass\'"')
        provider=provider_config(values)['Providers'][0]
        self.assertEqual(provider['Type'],1);self.assertEqual(provider['Pass'],'fixture$pass\'"');self.assertTrue(provider['UseSsl'])
        public=public_settings(values)
        self.assertTrue(public['USENET_PASSWORD_SAVED']);self.assertNotIn('fixture$pass',json.dumps(public))
        self.assertNotIn(values['USENET_PASS_B64'],json.dumps(public))
    def test_disabling_managed_usenet_keeps_credentials_but_stops_provider_connections(self):
        values=self.settings();values.update(form_updates({'USENET_ENABLED':'false'},values))
        self.assertTrue(public_settings(values)['USENET_PASSWORD_SAVED'])
        self.assertEqual(provider_config(values),{'Providers':[]})
    def test_incomplete_or_invalid_accounts_fail_without_echoing_secrets(self):
        for change in ({'USENET_HOST':''},{'USENET_PORT':'0'},{'USENET_CONNECTIONS':'0'},{'USENET_SSL':'maybe'},{'USENET_PASS':'bad\nfixture-secret'}):
            values=self.settings()
            with self.assertRaises(ValueError) as error:form_updates(change,values)
            self.assertNotIn('fixture-secret',str(error.exception))

    def test_extra_provider_and_indexer_keep_secrets_on_edit_and_support_removal(self):
        values = self.settings()
        values.update(form_updates({
            'USENET_EXTRA_SERVERS': [{'host': 'backup.fixture.invalid', 'username': 'backup-user',
                                      'password': 'backup$secret', 'backupOnly': True}],
            'USENET_EXTRA_INDEXERS': [{'url': 'https://index.fixture.invalid/', 'apiKey': 'indexer$secret'}],
        }, values))
        public = public_settings(values)
        self.assertNotIn('$secret', json.dumps(public))
        servers = public['USENET_EXTRA_SERVERS']
        indexers = public['USENET_EXTRA_INDEXERS']
        self.assertTrue(servers[0]['secretSaved'])
        self.assertTrue(indexers[0]['secretSaved'])
        servers[0]['connections'] = '3'
        values.update(form_updates({'USENET_EXTRA_SERVERS': servers, 'USENET_EXTRA_INDEXERS': indexers}, values))
        primary, backup = provider_config(values)['Providers']
        self.assertEqual((primary['Type'], backup['Type'], backup['MaxConnections']), (1, 3, 3))
        self.assertEqual(backup['Pass'], 'backup$secret')
        values.update(form_updates({'USENET_EXTRA_SERVERS': []}, values))
        self.assertEqual(len(provider_config(values)['Providers']), 1)

    def test_duplicate_indexer_addresses_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'appears more than once'):
            form_updates({'NZB_INDEXER_URL': 'https://index.fixture.invalid',
                          'USENET_EXTRA_INDEXERS': [{'url': 'https://index.fixture.invalid/', 'apiKey': 'fixture-key'}]}, {})

    def test_equivalent_api_urls_are_duplicates_but_path_case_is_preserved(self):
        for equivalent in ('https://INDEX.fixture.invalid:443/api/', 'https://index.fixture.invalid/api'):
            with self.assertRaisesRegex(ValueError, 'appears more than once'):
                form_updates({'NZB_INDEXER_URL': 'https://index.fixture.invalid',
                              'USENET_EXTRA_INDEXERS': [{'url': equivalent, 'apiKey': 'fixture-key'}]}, {})
        values = form_updates({'USENET_EXTRA_INDEXERS': [
            {'url': 'https://index.fixture.invalid/One', 'apiKey': 'one'},
            {'url': 'https://index.fixture.invalid/one', 'apiKey': 'two'}]}, {})
        self.assertEqual(len(public_settings(values)['USENET_EXTRA_INDEXERS']), 2)

    def test_extra_nntp_credentials_preserve_whitespace_on_save_and_edit(self):
        values = self.settings()
        values.update(form_updates({'USENET_EXTRA_SERVERS': [{
            'host': 'backup.fixture.invalid', 'username': ' user ', 'password': ' pass $ '
        }]}, values))
        rows = public_settings(values)['USENET_EXTRA_SERVERS']
        values.update(form_updates({'USENET_EXTRA_SERVERS': rows}, values))
        provider = provider_config(values)['Providers'][1]
        self.assertEqual(provider['User'], ' user ')
        self.assertEqual(provider['Pass'], ' pass $ ')

    def test_input_boundaries_and_error_hardening(self):
        # Non-dict inputs rejected gracefully
        with self.assertRaisesRegex(ValueError, 'Form updates require dictionaries'):
            form_updates("not a dict", {})
        with self.assertRaisesRegex(ValueError, 'Form updates require dictionaries'):
            form_updates({}, "not a dict")

        # Corrupted base64 credentials handled safely
        from tools.usenet_config import credential, extra_sources
        self.assertEqual(credential({}, 'USENET_USER'), '')
        self.assertEqual(credential("not a dict", 'USENET_USER'), '')
        with self.assertRaisesRegex(ValueError, 'Invalid stored Usenet credential'):
            credential({'USENET_USER_B64': '!!!invalid-base64'}, 'USENET_USER')

        # Corrupted extra sources
        self.assertEqual(extra_sources({}, 'USENET_EXTRA_SERVERS'), [])
        self.assertEqual(extra_sources("not a dict", 'USENET_EXTRA_SERVERS'), [])
        with self.assertRaisesRegex(ValueError, 'Invalid stored Usenet sources'):
            extra_sources({'USENET_EXTRA_SERVERS_B64': 'invalid-b64-content'}, 'USENET_EXTRA_SERVERS')

        # Indexer address boundary validation
        from tools.usenet_config import indexer_address
        with self.assertRaisesRegex(ValueError, 'indexer base address'):
            indexer_address(12345)
        with self.assertRaisesRegex(ValueError, 'indexer base address'):
            indexer_address("http://indexer.test\x00/api")
        with self.assertRaisesRegex(ValueError, 'indexer base address'):
            indexer_address("http://indexer.test:999999/")

        # Mapping support (such as os.environ) across Usenet helpers
        import os
        from tools.usenet_config import newznab_indexers
        test_env = dict(os.environ)
        test_env['USENET_EXTRA_INDEXERS_B64'] = base64.b64encode(b'[{"id":"abc","url":"http://portal:18886","apiKey":"k"}]').decode()
        test_env['NZB_INDEXER_URL'] = 'http://portal:18884'
        test_env['NZB_INDEXER_API_KEY'] = 'main-k'
        os.environ.update(test_env)
        try:
            indexers = newznab_indexers(os.environ)
            self.assertEqual(len(indexers), 2)
            self.assertEqual(indexers[0]['url'], 'http://portal:18884')
            self.assertEqual(indexers[1]['url'], 'http://portal:18886')
            self.assertEqual(len(extra_sources(os.environ, 'USENET_EXTRA_INDEXERS')), 1)
        finally:
            os.environ.pop('USENET_EXTRA_INDEXERS_B64', None)
            os.environ.pop('NZB_INDEXER_URL', None)
            os.environ.pop('NZB_INDEXER_API_KEY', None)

    def _backbone_values(self, primary_host, backup_host, backup_only=True):
        values = self.settings()
        values['USENET_HOST'] = primary_host
        values.update(form_updates({'USENET_EXTRA_SERVERS': [{
            'host': backup_host, 'username': 'backup-user',
            'password': 'backup-pass', 'backupOnly': backup_only}]}, values))
        return values

    def test_backup_on_same_backbone_warns_network_level(self):
        values = self._backbone_values('news.newshosting.com', 'news.usenetserver.com')
        warnings = backbone_warnings(values)
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0]['level'], 'network')
        self.assertEqual(warnings[0]['backupHost'], 'news.usenetserver.com')
        self.assertIn('same backbone', warnings[0]['message'])

    def test_backup_on_same_owner_warns_owner_level(self):
        values = self._backbone_values('news.eweka.nl', 'news.easynews.com')
        self.assertEqual([w['level'] for w in backbone_warnings(values)], ['owner'])

    def test_backup_on_other_backbone_does_not_warn(self):
        values = self._backbone_values('news.eweka.nl', 'reader.xsnews.nl')
        self.assertEqual(backbone_warnings(values), [])

    def test_provider_label_in_hostname_matches_backbone(self):
        values = self._backbone_values('news.astraweb.com', 'news.usenetserver.com')
        self.assertEqual([w['level'] for w in backbone_warnings(values)], ['network'])

    def test_non_backup_extra_and_unknown_hosts_do_not_warn(self):
        values = self._backbone_values('news.newshosting.com', 'news.usenetserver.com', backup_only=False)
        self.assertEqual(backbone_warnings(values), [])
        unknown = self._backbone_values('news.fixture.invalid', 'news.usenetserver.com')
        self.assertEqual(backbone_warnings(unknown), [])
        self.assertEqual(public_settings(unknown)['USENET_BACKBONE_WARNINGS'], [])

    def test_embedded_apikey_in_nzb_url_and_extra_indexer_secret_query_stripping(self):
        from tools.usenet_config import newznab_indexers
        values = {
            'NZB_INDEXER_URL': 'https://index.fixture.invalid/api?t=caps&apikey=embedded-secret',
            'USENET_EXTRA_INDEXERS': [
                {'id': 'ex1', 'url': 'https://extra.fixture.invalid/api?t=search&api_key=k1&key=k2&token=k3&access_token=k4', 'apiKey': 'row-key'},
            ],
        }
        indexers = newznab_indexers(values)
        self.assertEqual(indexers[0], {'id': '', 'url': 'https://index.fixture.invalid/api', 'apiKey': 'embedded-secret'})
        self.assertEqual(indexers[1]['apiKey'], 'row-key')

        # Explicit NZB_INDEXER_API_KEY overrides embedded query key
        with_explicit = {**values, 'NZB_INDEXER_API_KEY': 'explicit-secret'}
        self.assertEqual(newznab_indexers(with_explicit)[0]['apiKey'], 'explicit-secret')

        pub = public_settings(values)
        self.assertEqual(pub['NZB_INDEXER_URL'], 'https://index.fixture.invalid/api?t=caps')
        self.assertTrue(pub['NZB_INDEXER_URL_SAVED'])
        self.assertEqual(pub['USENET_EXTRA_INDEXERS'][0]['url'], 'https://extra.fixture.invalid/api?t=search')
        self.assertNotIn('embedded-secret', json.dumps(pub))
        self.assertNotIn('k1', json.dumps(pub))
        self.assertNotIn('k4', json.dumps(pub))

        # form_updates accepts NZB_INDEXER_URL with embedded apikey while still rejecting duplicates
        clean_values = {
            'NZB_INDEXER_URL': 'https://index.fixture.invalid/api?t=caps&apikey=embedded-secret',
            'USENET_EXTRA_INDEXERS': [{'id': 'ex1', 'url': 'https://extra.fixture.invalid/api', 'apiKey': 'row-key'}],
        }
        updated = form_updates({'TMDB_API_KEY': 'tmdb-1'}, clean_values)
        self.assertEqual(updated['TMDB_API_KEY'], 'tmdb-1')
        with self.assertRaisesRegex(ValueError, 'appears more than once'):
            form_updates({'USENET_EXTRA_INDEXERS': [{'url': 'https://index.fixture.invalid/api', 'apiKey': 'dup'}]}, clean_values)

    def test_usenet_backbones_catalog_invariants(self):
        from tools.usenet_backbones import NETWORKS, PROVIDERS
        self.assertGreater(len(NETWORKS), 0)
        for net_id, entry in NETWORKS.items():
            self.assertIsInstance(net_id, str)
            self.assertEqual(len(entry), 2)
            self.assertTrue(entry[0].strip())
            self.assertTrue(entry[1].strip())
        seen_ids = set()
        for pid, name, nets, host in PROVIDERS:
            self.assertTrue(pid and pid not in seen_ids, f'duplicate or empty provider id: {pid!r}')
            seen_ids.add(pid)
            self.assertTrue(name.strip())
            for net in nets:
                self.assertIn(net, NETWORKS, f'provider {pid} references unknown network {net}')
            self.assertIsInstance(host, str)

    def test_backbone_warnings_owner_overlap_and_edge_cases(self):
        from tools.usenet_config import _host_networks
        # Same owning company (eweka), different backbone (omicron vs ewekais) -> owner warning
        owner_values = self._backbone_values('news.eweka.nl', 'news.usenetserver.com')
        self.assertEqual([w['level'] for w in backbone_warnings(owner_values)], ['owner'])

        # Multi-backbone primary (newshosting: omicron + baseip) covers tweaknews (baseip) -> network warning
        subset_values = self._backbone_values('news.newshosting.com', 'news.tweaknews.eu')
        self.assertEqual([w['level'] for w in backbone_warnings(subset_values)], ['network'])

        # Host normalization (uppercase, whitespace, trailing dot, brackets) and unknown host
        nets, name = _host_networks('  [NEWS.EWEKA.NL.]  ')
        self.assertEqual(nets, frozenset({'ewekais'}))
        self.assertEqual(name, 'Eweka')
        self.assertEqual(_host_networks(''), (frozenset(), ''))
        self.assertEqual(_host_networks('news.unknown-provider.invalid'), (frozenset(), ''))

        # Defensive handling for non-mapping, missing primary, or corrupt extra servers
        self.assertEqual(backbone_warnings(None), [])
        self.assertEqual(backbone_warnings({'USENET_HOST': ''}), [])
        self.assertEqual(
            backbone_warnings({'USENET_HOST': 'news.eweka.nl', 'USENET_EXTRA_SERVERS_B64': 'not-valid-b64!'}),
            [],
        )
