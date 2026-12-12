"""Tests für den Enricher – robots.txt, Text-Extrakt, Parking."""

from __future__ import annotations

import pytest

from domainradar import enricher
from domainradar.enricher import _robots_blocks_root, fetch_domain


class TestRobotsParser:
    def test_star_disallow_all(self):
        assert _robots_blocks_root("User-agent: *\nDisallow: /") is True

    def test_star_disallow_subpath_only(self):
        assert _robots_blocks_root("User-agent: *\nDisallow: /admin") is False

    def test_own_agent_disallow_all(self):
        assert _robots_blocks_root("User-agent: DomainRadar\nDisallow: /") is True

    def test_other_bot_disallow_ignored(self):
        text = (
            "User-agent: Googlebot\nDisallow: /\n\n"
            "User-agent: *\nDisallow: /admin"
        )
        assert _robots_blocks_root(text) is False

    def test_second_group_wins_for_us(self):
        text = (
            "User-agent: *\nDisallow: /alles\n\n"
            "User-agent: DomainRadar\nDisallow: /"
        )
        assert _robots_blocks_root(text) is True

    def test_empty_means_allowed(self):
        assert _robots_blocks_root("User-agent: *\nDisallow:") is False

    def test_empty_text(self):
        assert _robots_blocks_root("") is False

    def test_full_line_comment_ignored(self):
        # Kommentarzeilen werden übersprungen; /admin sperrt die Wurzel nicht
        assert _robots_blocks_root("# alles erlaubt\nUser-agent: *\nDisallow: /admin") is False

    def test_wildcard_root(self):
        assert _robots_blocks_root("User-agent: *\nDisallow: /*") is True


class TestRobotsRespected:
    def test_fetch_skipped_when_disallowed(self, monkeypatch):
        monkeypatch.setattr(enricher, "_is_disallowed_by_robots", lambda d, timeout=10: True)
        # Würde ohne robots-Check ein Netzwerk-Call versuchen
        def boom(*a, **k):
            raise AssertionError("Netzwerk darf nicht angefasst werden")

        monkeypatch.setattr(enricher, "_fetch_once", boom)
        res = fetch_domain("sperrig.de", respect_robots=True)
        assert res.ok is False
        assert "robots" in res.error.lower()

    def test_fetch_proceeds_when_not_disallowed(self, monkeypatch):
        monkeypatch.setattr(enricher, "_is_disallowed_by_robots", lambda d, timeout=10: False)
        monkeypatch.setattr(
            enricher, "_fetch_once",
            lambda url, timeout=10: (200, url, "<html><head><title>Hi</title></head><body>"
                                      + "echter Inhalt " * 200 + "</body></html>"),
        )
        res = fetch_domain("offen.de", respect_robots=True)
        assert res.ok is True
        assert res.title == "Hi"
        assert res.text  # Auszug für die Klassifikation vorhanden

    def test_respect_flag_off_skips_robots(self, monkeypatch):
        def boom(*a, **k):
            raise AssertionError("robots darf nicht geprüft werden")

        monkeypatch.setattr(enricher, "_is_disallowed_by_robots", boom)
        monkeypatch.setattr(
            enricher, "_fetch_once",
            lambda url, timeout=10: (200, url, "<html><body>" + "Text " * 200 + "</body></html>"),
        )
        res = fetch_domain("offen.de", respect_robots=False)
        assert res.ok is True
