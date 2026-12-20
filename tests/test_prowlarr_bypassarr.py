import unittest
from unittest.mock import patch
from test_bootstrap import bootstrap as b


class BypassarrRoutingTests(unittest.TestCase):
    def test_new_proxy_uses_compatible_api_and_shared_tag(self):
        with patch.object(b, 'make_request', side_effect=[[], [], {'id': 7}, {'id': 2}]) as request:
            self.assertEqual(b.setup_prowlarr_flaresolverr(), 7)
        payload = request.call_args.kwargs['data']
        self.assertEqual(payload['implementation'], 'FlareSolverr')
        self.assertEqual(payload['name'], 'Bypassarr Local')
        self.assertEqual(payload['tags'], [7])
        self.assertEqual(payload['fields'][0]['value'], b.FLARESOLVERR_URL)
        self.assertEqual(payload['fields'][1], {'name': 'requestTimeout', 'value': 120})

    def test_legacy_proxy_preserves_custom_fields_and_tags(self):
        proxy = {'id': 2, 'name': 'FlareSolverr Local', 'implementation': 'FlareSolverr', 'enable': True,
                 'tags': [4], 'fields': [{'name': 'host', 'value': b.FLARESOLVERR_URL}, {'name': 'requestTimeout', 'value': 90}]}
        with patch.object(b, 'make_request', side_effect=[[proxy], [{'id': 7, 'label': 'aio-bypassarr'}], {'id': 2}]) as request:
            self.assertEqual(b.setup_prowlarr_flaresolverr(), 7)
        payload = request.call_args.kwargs['data']
        self.assertEqual(request.call_args.kwargs['method'], 'PUT')
        self.assertEqual(payload['tags'], [4, 7])
        self.assertEqual(payload['fields'], proxy['fields'])
        self.assertEqual(proxy['tags'], [4])

    def test_custom_proxy_and_read_error_are_not_overwritten(self):
        for response in ([{'id': 1, 'name': 'Custom', 'implementation': 'FlareSolverr'}], {'error': 503}):
            with self.subTest(response=response), patch.object(b, 'make_request', return_value=response) as request:
                self.assertIsNone(b.setup_prowlarr_flaresolverr())
                self.assertEqual(request.call_count, 1)

    def test_existing_disabled_proxy_stays_disabled(self):
        proxy = {'id': 2, 'name': 'Solverr Local', 'implementation': 'FlareSolverr', 'enable': False,
                 'tags': [7], 'fields': [{'name': 'host', 'value': b.FLARESOLVERR_URL}]}
        # Name migrates Solverr Local -> Bypassarr Local, so one PUT happens;
        # the proxy must still report disabled (None) and stay disabled.
        with patch.object(b, 'make_request', side_effect=[[proxy], [{'id': 7, 'label': 'aio-bypassarr'}], {'id': 2}]) as request:
            self.assertIsNone(b.setup_prowlarr_flaresolverr())
            self.assertEqual(request.call_count, 3)
            payload = request.call_args.kwargs['data']
            self.assertEqual(payload['name'], 'Bypassarr Local')
            self.assertFalse(payload['enable'])

    def test_managed_proxy_without_enable_field_is_treated_as_enabled(self):
        # Prowlarr indexerproxy GET responses omit 'enable' entirely; an
        # unchanged managed proxy must still return its routing tag.
        proxy = {'id': 2, 'name': 'Bypassarr Local', 'implementation': 'FlareSolverr',
                 'tags': [7], 'fields': [{'name': 'host', 'value': b.FLARESOLVERR_URL},
                                          {'name': 'requestTimeout', 'value': 120}]}
        with patch.object(b, 'make_request', side_effect=[[proxy], [{'id': 7, 'label': 'aio-bypassarr'}]]) as request:
            self.assertEqual(b.setup_prowlarr_flaresolverr(), 7)
        self.assertEqual(request.call_count, 2)

    def test_solverr_proxy_is_renamed_to_bypassarr(self):
        # Live migration: the deployed proxy is named 'Solverr Local';
        # setup must PUT it once with the Bypassarr name (tags/timeout
        # preserved) and return the routing tag.
        proxy = {'id': 2, 'name': 'Solverr Local', 'implementation': 'FlareSolverr', 'enable': True,
                 'tags': [7], 'fields': [{'name': 'host', 'value': b.FLARESOLVERR_URL},
                                          {'name': 'requestTimeout', 'value': 120}]}
        with patch.object(b, 'make_request', side_effect=[[proxy], [{'id': 7, 'label': 'aio-bypassarr'}], {'id': 2}]) as request:
            self.assertEqual(b.setup_prowlarr_flaresolverr(), 7)
            self.assertEqual(request.call_count, 3)
            self.assertEqual(request.call_args.kwargs['method'], 'PUT')
            self.assertEqual(request.call_args.kwargs['data']['name'], 'Bypassarr Local')
            self.assertEqual(request.call_args.kwargs['data']['tags'], [7])

    def test_bypassarr_local_low_timeout_is_raised_without_mutating_original(self):
        # Managed Bypassarr Local with matching name/tags but low timeout must be PUT once.
        # The original object must not be mutated by the timeout-floor update.
        proxy = {'id': 2, 'name': 'Bypassarr Local', 'implementation': 'FlareSolverr', 'enable': True,
                 'tags': [7], 'fields': [{'name': 'host', 'value': b.FLARESOLVERR_URL},
                                          {'name': 'requestTimeout', 'value': 60}]}
        original_fields = [dict(f) for f in proxy['fields']]
        with patch.object(b, 'make_request', side_effect=[[proxy], [{'id': 7, 'label': 'aio-bypassarr'}], {'id': 2}]) as request:
            self.assertEqual(b.setup_prowlarr_flaresolverr(), 7)
            self.assertEqual(request.call_count, 3)
            payload = request.call_args.kwargs['data']
            self.assertEqual(request.call_args.kwargs['method'], 'PUT')
            self.assertEqual(payload['name'], 'Bypassarr Local')
            self.assertEqual(payload['tags'], [7])
            self.assertEqual(payload['fields'], [{'name': 'host', 'value': b.FLARESOLVERR_URL},
                                                 {'name': 'requestTimeout', 'value': 120}])
        self.assertEqual(proxy['fields'], original_fields)

    def test_reclassified_proxy_migrates_then_idempotent_retry(self):
        # First migration: Reclassified Local -> Bypassarr Local (one PUT).
        proxy = {'id': 2, 'name': 'Reclassified Local', 'implementation': 'FlareSolverr', 'enable': True,
                 'tags': [7, 9], 'fields': [{'name': 'host', 'value': b.FLARESOLVERR_URL},
                                            {'name': 'requestTimeout', 'value': 90}]}
        with patch.object(b, 'make_request', side_effect=[[proxy], [{'id': 7, 'label': 'aio-bypassarr'}], {'id': 2}]) as request:
            self.assertEqual(b.setup_prowlarr_flaresolverr(), 7)
            payload = request.call_args.kwargs['data']
            self.assertEqual(request.call_args.kwargs['method'], 'PUT')
            self.assertEqual(payload['name'], 'Bypassarr Local')
            self.assertEqual(payload['tags'], [7, 9])
            self.assertEqual(payload['fields'], [{'name': 'host', 'value': b.FLARESOLVERR_URL}, {'name': 'requestTimeout', 'value': 120}])
        # Idempotent retry: already Bypassarr Local with matching settings -> no PUT.
        migrated = {'id': 2, 'name': 'Bypassarr Local', 'implementation': 'FlareSolverr', 'enable': True,
                    'tags': [7, 9], 'fields': [{'name': 'host', 'value': b.FLARESOLVERR_URL},
                                               {'name': 'requestTimeout', 'value': 120}]}
        with patch.object(b, 'make_request', side_effect=[[migrated], [{'id': 7, 'label': 'aio-bypassarr'}]]) as request:
            self.assertEqual(b.setup_prowlarr_flaresolverr(), 7)
            self.assertEqual(request.call_count, 2)

    def test_existing_indexer_keeps_disabled_state_and_custom_tags(self):
        indexer = {'id': 3, 'definitionName': 'tokyotosho', 'name': 'Tokyo Toshokan', 'enable': False, 'tags': [4], 'priority': 44}
        with patch.object(b, 'TARGET_INDEXERS', ['tokyotoshokan']), patch.object(b, 'make_request', side_effect=[[indexer], [], {'id': 3}]) as request:
            b.setup_prowlarr_indexers(proxy_tag=7)
        payload = request.call_args.kwargs['data']
        self.assertEqual(payload['tags'], [4, 7])
        self.assertFalse(payload['enable'])
        self.assertEqual(payload['priority'], 44)

    def test_new_indexer_receives_proxy_tag(self):
        schema = {'definitionName': 'tokyotosho', 'name': 'Tokyo Toshokan', 'tags': [4]}
        with patch.object(b, 'TARGET_INDEXERS', ['tokyotoshokan']), patch.object(b, 'make_request', side_effect=[[], [schema], {'id': 3}]) as request:
            b.setup_prowlarr_indexers(proxy_tag=7)
        self.assertEqual(request.call_args.kwargs['data']['tags'], [4, 7])

    def test_empty_template_prowlarr_credentials_are_filled(self):
        # Regression: templates carry "prowlarrApiKey": "" (no literals in
        # source). setdefault() no-ops on existing empty strings, which made
        # AIOStreams reject the profile (USER_INVALID_CONFIG). The builder
        # must fill empty url/prowlarrUrl/prowlarrApiKey from env constants.
        with patch.object(b, 'PROWLARR_API_KEY', 'filled-key'), \
             patch.object(b, 'PROWLARR_URL', 'http://prowlarr:9696'), \
             patch.object(b, 'PREMIUMIZE_API_KEY', 'test-premiumize'):
            cfg = b.build_default_config(probe_services=False)
        prowlarr = [p for p in cfg['presets'] if p.get('type') == 'prowlarr']
        self.assertTrue(prowlarr)
        opts = prowlarr[0]['options']
        self.assertEqual(opts['prowlarrApiKey'], 'filled-key')
        self.assertEqual(opts['prowlarrUrl'], 'http://prowlarr:9696')
