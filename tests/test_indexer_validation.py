import io
import http.server
import socket
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request
from tools.indexer_validation import validate_indexer, NoIndexerRedirects


class IndexerValidationTests(unittest.TestCase):
    settings = {"NZB_INDEXER_URL": "https://indexer.fixture/base", "NZB_INDEXER_API_KEY": "private-fixture"}

    def test_saved_keys_never_follow_unmatched_endpoints(self):
        for url in ("https://other.fixture", "http://indexer.fixture/base",
                    "https://sub.indexer.fixture/base", "https://indexer.fixture/other",
                    "https://indexer.fixture:8443/base"):
            with self.subTest(url=url), patch("tools.indexer_validation.OPENER.open") as opened:
                result = validate_indexer(self.settings, "saved", url)
                self.assertEqual(result["status"], "invalid")
                opened.assert_not_called()

    def test_id_does_not_override_url_binding(self):
        settings = {"USENET_EXTRA_INDEXERS": [{"id": "one", "url": "https://one.fixture", "apiKey": "private"}]}
        with patch("tools.indexer_validation.OPENER.open") as opened:
            self.assertEqual(validate_indexer(settings, "saved", "https://other.fixture", "one")["status"], "invalid")
            opened.assert_not_called()

    def test_equivalent_api_endpoint_and_xml_caps(self):
        caps = io.BytesIO(b"<caps><searching/></caps>")
        search = io.BytesIO(b'<rss version="2.0"><channel/></rss>')
        with patch("tools.indexer_validation.OPENER.open", side_effect=[caps, search]) as opened:
            result = validate_indexer(self.settings, "saved", "https://INDEXER.fixture:443/base/api/")
        self.assertEqual(result["status"], "valid")
        self.assertTrue(result["searchVerified"])
        self.assertIn("passed a search test", result["detail"])
        self.assertEqual(opened.call_args_list[0].args[0].full_url, "https://indexer.fixture/base/api?t=caps&apikey=private-fixture")
        self.assertEqual(opened.call_args_list[1].args[0].full_url, "https://indexer.fixture/base/api?t=search&q=test&limit=1&apikey=private-fixture")

    def test_html_errors_and_oversized_responses_are_not_valid(self):
        for body in (b"<html>Login</html>", b'<error description="private-fixture"/>',
                     b"not xml", b"x" * 1048577, b'<!DOCTYPE caps><caps/>'):
            with self.subTest(body=body[:30]), patch("tools.indexer_validation.OPENER.open", return_value=io.BytesIO(body)):
                result = validate_indexer(self.settings)
                self.assertNotEqual(result["status"], "valid")
                self.assertNotIn("private-fixture", result["detail"])

    def test_redirect_handler_never_forwards_request(self):
        handler = NoIndexerRedirects()
        for target in ("https://other.fixture/api", "https://indexer.fixture/moved"):
            self.assertIsNone(handler.redirect_request(
                Request("https://indexer.fixture/api?apikey=private"), None, 302, "", {}, target))

    def test_actual_http_redirect_does_not_reach_destination(self):
        requests = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_response(302)
                self.send_header("Location", "/stolen?apikey=private-fixture")
                self.end_headers()
            def log_message(self, *args):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            # Loopback targets must be rejected before making an HTTP request.
            blocked = validate_indexer({}, "private-fixture", f"http://127.0.0.1:{server.server_port}")
            self.assertEqual(blocked["status"], "invalid")
            self.assertEqual(len(requests), 0)

            # With external-host check bypassed for the local test server, OPENER still blocks redirects.
            with (
                patch("tools.usenet_config.validate_external_host"),
                patch("tools.indexer_validation._validate_external_target"),
            ):
                result = validate_indexer({}, "private-fixture", f"http://127.0.0.1:{server.server_port}")
            self.assertEqual(result["status"], "rejected")
            self.assertIn("redirected", result["detail"])
            self.assertEqual(len(requests), 1)
            self.assertTrue(requests[0].startswith("/api?"))
        finally:
            server.shutdown()
            server.server_close()
            worker.join()

    def test_caps_apilimits_report_daily_quotas(self):
        caps = io.BytesIO(b'<caps xmlns="http://www.newznab.com/atomic/2.0"><limits><apilimits apimax="1000" grabmax="5000"/></limits></caps>')
        search = io.BytesIO(b'<rss version="2.0"><channel/></rss>')
        with patch("tools.indexer_validation.OPENER.open", side_effect=[caps, search]):
            result = validate_indexer(self.settings, "fixture-key", "https://indexer.fixture/base")
        self.assertEqual(result["status"], "valid")
        self.assertEqual(result["apiLimit"], 1000)
        self.assertEqual(result["grabLimit"], 5000)
        self.assertIn("1000", result["detail"])

    def test_search_auth_error_rejects_the_key(self):
        for code in ("100", "101", "102"):
            with self.subTest(code=code), patch(
                "tools.indexer_validation.OPENER.open",
                side_effect=[
                    io.BytesIO(b"<caps><searching/></caps>"),
                    io.BytesIO(f'<error code="{code}" description="Invalid API key"/>'.encode()),
                ],
            ):
                result = validate_indexer(self.settings, "fixture-key", "https://indexer.fixture/base")
            self.assertEqual(result["status"], "rejected")
            self.assertIn("API key", result["detail"])
            self.assertNotIn("fixture-key", result["detail"])

    def test_unknown_limits_are_reported_as_none(self):
        with patch(
            "tools.indexer_validation.OPENER.open",
            side_effect=[io.BytesIO(b"<caps><searching/></caps>"), io.BytesIO(b'<rss version="2.0"><channel/></rss>')],
        ):
            result = validate_indexer(self.settings, "fixture-key", "https://indexer.fixture/base")
        self.assertEqual(result["status"], "valid")
        self.assertIsNone(result["apiLimit"])
        self.assertIsNone(result["grabLimit"])

    def test_ssrf_targets_and_private_dns_resolutions_are_blocked(self):
        for bad_url in (
            "http://127.0.0.1:8088",
            "http://[::1]:8088",
            "http://[::ffff:127.0.0.1]:8088",
            "http://169.254.169.254/latest/meta-data",
            "http://10.0.0.1:9696",
            "http://172.16.0.5:3000",
            "http://192.168.1.10:8088",
            "http://[fc00::1]:8088",
            "http://localhost:8088",
            "http://prowlarr:9696",
            "http://metadata.google.internal",
        ):
            with self.subTest(bad_url=bad_url), patch("tools.indexer_validation.OPENER.open") as opened:
                result = validate_indexer({}, "fixture-key", bad_url)
                self.assertEqual(result["status"], "invalid")
                opened.assert_not_called()

        for resolved_ip in ("127.0.0.1", "169.254.169.254", "10.1.2.3", "fc00::1", "fe80::1", "::ffff:169.254.169.254"):
            addr_info = [(socket.AF_INET6 if ":" in resolved_ip else socket.AF_INET, socket.SOCK_STREAM, 0, "", (resolved_ip, 443))]
            with (
                self.subTest(resolved_ip=resolved_ip),
                patch("tools.usenet_config.socket.getaddrinfo", return_value=addr_info),
                patch("tools.indexer_validation.OPENER.open") as opened,
            ):
                result = validate_indexer({}, "fixture-key", "https://rebind.example")
                self.assertEqual(result["status"], "invalid")
                opened.assert_not_called()

        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 443))]
        with (
            patch("tools.usenet_config.socket.getaddrinfo", return_value=public_info),
            patch("tools.indexer_validation.OPENER.open", side_effect=[io.BytesIO(b"<caps><searching/></caps>"), io.BytesIO(b'<rss version="2.0"><channel/></rss>')]) as opened,
        ):
            result = validate_indexer({}, "fixture-key", "https://public-indexer.example")
            self.assertEqual(result["status"], "valid")
            self.assertEqual(opened.call_count, 2)

    def test_indexer_address_blocks_literal_and_resolved_ssrf_targets(self):
        from tools.usenet_config import indexer_address

        for bad_url in (
            "http://127.0.0.1:8088",
            "http://169.254.169.254",
            "http://[::1]:8088",
            "http://[::ffff:127.0.0.1]",
            "http://localhost:3000",
            "http://metadata.google.internal",
            "http://prowlarr.local",
        ):
            with self.subTest(bad_url=bad_url), self.assertRaises(ValueError):
                indexer_address(bad_url)

        for resolved_ip in ("127.0.0.1", "169.254.169.254", "::ffff:169.254.169.254"):
            addr_info = [(socket.AF_INET6 if ":" in resolved_ip else socket.AF_INET, socket.SOCK_STREAM, 0, "", (resolved_ip, None))]
            with self.subTest(resolved_ip=resolved_ip), patch("tools.usenet_config.socket.getaddrinfo", return_value=addr_info):
                with self.assertRaises(ValueError):
                    indexer_address("https://rebind.example")

        lan_info = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("172.18.0.5", 18884))]
        with patch("tools.usenet_config.socket.getaddrinfo", return_value=lan_info):
            self.assertEqual(indexer_address("http://portal:18884/"), "http://portal:18884")

        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", None))]
        with patch("tools.usenet_config.socket.getaddrinfo", return_value=public_info):
            self.assertEqual(indexer_address("https://public.example/"), "https://public.example")

    def test_validate_indexer_supports_embedded_apikey_with_saved_sentinel(self):
        embedded_settings = {"NZB_INDEXER_URL": "https://indexer.fixture/base?t=caps&apikey=embedded-fixture"}
        for url_arg in (None, "https://indexer.fixture/base?t=caps", "https://indexer.fixture/base"):
            caps = io.BytesIO(b"<caps><searching/></caps>")
            search = io.BytesIO(b'<rss version="2.0"><channel/></rss>')
            with self.subTest(url_arg=url_arg), patch("tools.indexer_validation.OPENER.open", side_effect=[caps, search]) as opened:
                result = validate_indexer(embedded_settings, "saved", url_arg)
            self.assertEqual(result["status"], "valid")
            self.assertEqual(opened.call_args_list[0].args[0].full_url, "https://indexer.fixture/base/api?t=caps&apikey=embedded-fixture")
