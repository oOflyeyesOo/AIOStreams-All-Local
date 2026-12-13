import os
import unittest
from unittest.mock import patch

from tools.reachability import dns_points_here


class DnsPointsHereTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("CLOUDFLARE_PUBLIC_HOST", None)
        os.environ.pop("BASE_URL", None)

    def test_cloudflare_edge_resolution_is_ok(self):
        verdict = dns_points_here(
            {"CLOUDFLARE_PUBLIC_HOST": "watch.example.com"},
            resolver=lambda host: ["104.21.5.9"],
            public_ip_fetcher=lambda: "203.0.113.7",
        )
        self.assertEqual(verdict["status"], "ok")
        self.assertIn("Cloudflare", verdict["message"])

    def test_direct_resolution_matching_public_ip_is_ok(self):
        verdict = dns_points_here(
            {"BASE_URL": "https://watch.example.com"},
            resolver=lambda host: ["203.0.113.7"],
            public_ip_fetcher=lambda: "203.0.113.7",
        )
        self.assertEqual(verdict["status"], "ok")
        self.assertEqual(verdict["domain"], "watch.example.com")

    def test_resolution_elsewhere_warns(self):
        verdict = dns_points_here(
            {"BASE_URL": "https://watch.example.com"},
            resolver=lambda host: ["198.51.100.4"],
            public_ip_fetcher=lambda: "203.0.113.7",
        )
        self.assertEqual(verdict["status"], "warn")
        self.assertIn("203.0.113.7", verdict["message"])

    def test_unresolvable_domain_is_unknown_not_warn(self):
        def boom(host):
            raise OSError("name or service not known")

        verdict = dns_points_here(
            {"BASE_URL": "https://watch.example.com"},
            resolver=boom,
            public_ip_fetcher=lambda: "203.0.113.7",
        )
        self.assertEqual(verdict["status"], "unknown")

    def test_no_public_domain_skips(self):
        verdict = dns_points_here(
            {"BASE_URL": "http://192.168.1.50:3001"},
            resolver=lambda host: ["203.0.113.7"],
            public_ip_fetcher=lambda: "203.0.113.7",
        )
        self.assertEqual(verdict["status"], "skipped")


if __name__ == "__main__":
    unittest.main()
