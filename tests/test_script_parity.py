"""Parity tests for the portal URL lists in setup.sh and setup.ps1.

The 9 portal URLs are printed by both install scripts (setup.sh's
show_links() and setup.ps1's Show-StremioLinks).
They drifted before, so this test pins them: the two scripts must list
the same services, in the same order, at the same ports and paths, and
the expected list itself is pinned so both scripts cannot drift
together. The intentional differences between the scripts are pinned
too: setup.ps1's menu item 1 ("Open Setup Portal", $ListenPort) and
setup.sh's cli_wizard are each other's only, by design.
"""

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]

# A portal URL bullet line, as rendered by both scripts:
#   • Appliance Hub (Landing Page): http://localhost:8088
# The bullet is required so the Docker image-tag bullets in the
# Build-AllInOneImage functions (no URL) and the bare localhost URLs
# in the ps1 menu / Open-SetupPortal helper (no bullet) are excluded.
PORTAL_URL_RE = re.compile(r"•\s+(.+?):\s+(http://localhost:\d+(?:/[^\s\"\\]*)?)")

EXPECTED_PORTAL_URLS = [
    ("Appliance Hub (Landing Page)", "http://localhost:8088"),
    ("AIOStreams Portal", "http://localhost:3001"),
    ("AIOStreams Web Player", "http://localhost:3001/jellyfin/web/"),
    ("AIOMetadata", "http://localhost:4005"),
    ("SubSense Subtitles", "http://localhost:3100"),
    ("Anime Kitsu", "http://localhost:7005"),
    ("Prowlarr Indexers", "http://localhost:9696"),
    ("Zilean Hash Cache", "http://localhost:8181"),
    ("StremThru Proxy UI", "http://localhost:8080"),
]


def extract_portal_urls(script_text: str) -> list[tuple[str, str]]:
    """Return the ordered (label, url) pairs from the portal URL bullets."""
    return PORTAL_URL_RE.findall(script_text)


class ScriptParityTests(unittest.TestCase):
    def setUp(self):
        self.sh_text = (ROOT / "setup.sh").read_text(encoding="utf-8")
        self.ps1_text = (ROOT / "setup.ps1").read_text(encoding="utf-8")

    def test_each_script_lists_nine_portal_urls(self):
        for label, text in (("setup.sh", self.sh_text), ("setup.ps1", self.ps1_text)):
            with self.subTest(script=label):
                self.assertEqual(len(extract_portal_urls(text)), 9, label)

    def test_portal_url_lists_match(self):
        self.assertEqual(
            extract_portal_urls(self.sh_text),
            extract_portal_urls(self.ps1_text),
            "setup.sh and setup.ps1 portal URL lists have drifted apart",
        )

    def test_portal_urls_match_expected_list(self):
        # Pins the list itself, so changing a port in both scripts at
        # once still fails until this expectation is updated deliberately.
        self.assertEqual(
            extract_portal_urls(self.sh_text),
            EXPECTED_PORTAL_URLS,
        )

    def test_intentional_differences_preserved(self):
        # ps1-only: menu item 1 opens the Setup Portal in the browser.
        self.assertIn("function Open-SetupPortal", self.ps1_text)
        self.assertIn('"1" { Open-SetupPortal -ListenPort $Port; pause }', self.ps1_text)
        # sh-only: the interactive CLI configuration wizard.
        self.assertIn("cli_wizard() {", self.sh_text)
        # And neither feature leaked into the other script.
        self.assertNotIn("Open Setup Portal", self.sh_text)
        self.assertNotIn("cli_wizard", self.ps1_text)

    def test_extractor_ignores_non_portal_bullets(self):
        sample = (
            'Write-Host " 1) Open Setup Portal in Browser (http://localhost:8088)"\n'
            'Write-Host "  • aiostreams-aio:latest"\n'
            'Write-Host "  • AIOMetadata:           http://localhost:4005"\n'
        )
        self.assertEqual(
            extract_portal_urls(sample),
            [("AIOMetadata", "http://localhost:4005")],
        )
        # The same sample with a different port must not compare equal:
        # this is the drift the parity test exists to catch.
        self.assertNotEqual(
            extract_portal_urls(sample),
            [("AIOMetadata", "http://localhost:4006")],
        )


if __name__ == "__main__":
    unittest.main()
