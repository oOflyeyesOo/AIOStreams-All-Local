import unittest
from unittest.mock import patch
from test_bootstrap import bootstrap as b


class ByparrRoutingTests(unittest.TestCase):
    def test_new_proxy_uses_compatible_api_and_shared_tag(self):
        with patch.object(b, 'make_request', side_effect=[[], [], {'id': 7}, {'id': 2}]) as request:
            self.assertEqual(b.setup_prowlarr_flaresolverr(), 7)
        payload = request.call_args.kwargs['data']
        self.assertEqual(payload['implementation'], 'FlareSolverr')
        self.assertEqual(payload['name'], 'Byparr Local')
        self.assertEqual(payload['tags'], [7])
        self.assertEqual(payload['fields'][0]['value'], b.FLARESOLVERR_URL)

    def test_legacy_proxy_preserves_custom_fields_and_tags(self):
        proxy = {'id': 2, 'name': 'FlareSolverr Local', 'implementation': 'FlareSolverr', 'enable': True,
                 'tags': [4], 'fields': [{'name': 'host', 'value': b.FLARESOLVERR_URL}, {'name': 'requestTimeout', 'value': 90}]}
        with patch.object(b, 'make_request', side_effect=[[proxy], [{'id': 7, 'label': 'aio-byparr'}], {'id': 2}]) as request:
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
        proxy = {'id': 2, 'name': 'Byparr Local', 'implementation': 'FlareSolverr', 'enable': False,
                 'tags': [7], 'fields': [{'name': 'host', 'value': b.FLARESOLVERR_URL}]}
        with patch.object(b, 'make_request', side_effect=[[proxy], [{'id': 7, 'label': 'aio-byparr'}]]) as request:
            self.assertIsNone(b.setup_prowlarr_flaresolverr())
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
