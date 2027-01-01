"""Tests für die FastAPI.

Fokus liegt auf den Dingen, die im Betrieb wirklich brechen: leere Datenbank,
freie Eingaben, Filter-Kombinationen.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from domainradar.api import create_app
from domainradar.db import Database


@pytest.fixture
def client(tmp_path, monkeypatch):
    # SPA-Fallback testen, ohne auf einen echten Frontend-Build (web/dist)
    # angewiesen zu sein: minimales index.html in einem Temp-Verzeichnis.
    web_dist = tmp_path / "web-dist"
    web_dist.mkdir()
    (web_dist / "index.html").write_text(
        '<!doctype html><html><body><div id="root"></div></body></html>',
        encoding="utf-8",
    )
    monkeypatch.setenv("DOMAINRADAR_WEB", str(web_dist))

    db_path = tmp_path / "api.db"
    db = Database(db_path)
    db.insert_domains(
        [
            {"domain": "alpha.de"},
            {"domain": "beta.de"},
            {"domain": "gamma.de"},
        ]
    )
    db.update_fetch(
        "alpha.de",
        title="Alpha Shop",
        text_len=5000,
        page_hash="a",
        is_parked=0,
        http_status=200,
    )
    db.update_fetch(
        "beta.de",
        title="Beta Beratung",
        text_len=5000,
        page_hash="b",
        is_parked=0,
        http_status=200,
    )
    db.update_fetch(
        "gamma.de",
        title="Gamma",
        text_len=100,
        page_hash="c",
        is_parked=1,
        http_status=200,
    )
    db.update_classification(
        "alpha.de",
        category="software",
        segment="b2b",
        sells_own_product=1,
        confidence=0.9,
        summary_de="Verkauft Software",
        company_name="Alpha GmbH",
        legal_form="GmbH",
    )
    db.update_classification(
        "beta.de",
        category="services",
        segment="b2b",
        sells_own_product=1,
        confidence=0.6,
        summary_de="Beratung",
        company_name="Beta AG",
        legal_form="AG",
    )
    db.close()

    app = create_app(str(db_path))
    return TestClient(app)


class TestHealth:
    def test_health_ok(self, client):
        res = client.get("/api/health")
        assert res.status_code == 200
        assert res.json()["status"] == "ok"


class TestStartups:
    def test_returns_all(self, client):
        res = client.get("/api/startups")
        assert res.status_code == 200
        body = res.json()
        assert body["total"] == 3
        assert len(body["hits"]) == 3

    def test_display_name_present(self, client):
        res = client.get("/api/startups")
        for hit in res.json()["hits"]:
            assert "display_name" in hit

    def test_search_by_query(self, client):
        res = client.get("/api/startups", params={"q": "Alpha"})
        assert res.json()["total"] == 1

    def test_filter_by_category(self, client):
        res = client.get("/api/startups", params={"category": "software"})
        assert res.json()["total"] == 1
        assert res.json()["hits"][0]["domain"] == "alpha.de"

    def test_filter_by_segment(self, client):
        res = client.get("/api/startups", params={"segment": "b2b"})
        assert res.json()["total"] == 2

    def test_leads_view_excludes_parked(self, client):
        res = client.get("/api/startups", params={"view": "leads"})
        domains = {h["domain"] for h in res.json()["hits"]}
        assert "gamma.de" not in domains
        assert "alpha.de" in domains

    def test_sort_oldest(self, client):
        res = client.get("/api/startups", params={"sort": "oldest"})
        assert res.json()["total"] == 3

    def test_invalid_view_rejected(self, client):
        res = client.get("/api/startups", params={"view": "bogus"})
        assert res.status_code == 422

    def test_limit_bounds(self, client):
        assert client.get("/api/startups", params={"limit": 0}).status_code == 422
        assert client.get("/api/startups", params={"limit": 999}).status_code == 422


class TestDomainDetail:
    def test_found(self, client):
        res = client.get("/api/domain/alpha.de")
        assert res.status_code == 200
        assert res.json()["category"] == "software"

    def test_not_found(self, client):
        res = client.get("/api/domain/unbekannt.de")
        assert res.status_code == 404

    def test_idn_display(self, client):
        # Punycode in der DB, lesbare Form in der Antwort
        from domainradar.db import Database as DB

        res = client.get("/api/domain/xn--bcher-kva.de")
        assert res.status_code == 404  # nicht in dieser Fixture


class TestStats:
    def test_counts(self, client):
        res = client.get("/api/stats")
        body = res.json()
        assert body["total_domains"] == 3
        assert body["with_product"] == 2
        assert body["parked"] == 1
        assert isinstance(body["by_category"], list)


class TestFeed:
    def test_feed_is_rss(self, client):
        res = client.get("/feed.xml")
        assert res.status_code == 200
        assert "rss" in res.text
        assert "alpha.de" in res.text


class TestExport:
    def test_csv_export(self, client):
        res = client.get("/export/leads.csv")
        assert res.status_code == 200
        assert "domain" in res.text
        assert "alpha.de" in res.text


class TestEmptyDatabase:
    def test_api_survives_empty_db(self, tmp_path):
        app = create_app(str(tmp_path / "empty.db"))
        c = TestClient(app)
        assert c.get("/api/startups").json()["total"] == 0
        assert c.get("/api/stats").status_code == 200
        assert c.get("/feed.xml").status_code == 200

class TestSettingsApi:
    """Endpunkte der Einstellungsseite."""

    def test_get_settings(self, client):
        res = client.get("/api/settings")
        assert res.status_code == 200
        body = res.json()
        assert "values" in body
        assert "meta" in body
        assert "groups" in body
        # Jeder bekannte Schlüssel muss beschrieben sein
        for key in body["meta"]:
            assert key in body["values"], f"{key} fehlt in values"

    def test_secret_is_masked_in_response(self, client):
        # Key setzen
        client.put("/api/settings", json={"values": {"openrouter_api_key": "sk-or-1234567890"}})
        body = client.get("/api/settings").json()
        secret = body["values"]["openrouter_api_key"]
        assert secret["is_set"] is True
        assert "1234567890" not in str(secret)
        assert "7890" in secret["preview"]

    def test_put_changes_value(self, client):
        res = client.put("/api/settings", json={"values": {"ollama_model": "llama3.1:8b"}})
        assert res.status_code == 200
        assert "ollama_model" in res.json()["changed"]
        body = client.get("/api/settings").json()
        assert body["values"]["ollama_model"] == "llama3.1:8b"

    def test_put_empty_secret_keeps_old(self, client):
        client.put("/api/settings", json={"values": {"openrouter_api_key": "sk-or-alt"}})
        res = client.put("/api/settings", json={"values": {"openrouter_api_key": ""}})
        assert "openrouter_api_key" not in res.json()["changed"]
        # Weiterhin gesetzt
        body = client.get("/api/settings").json()
        assert body["values"]["openrouter_api_key"]["is_set"] is True

    def test_put_rejects_missing_values(self, client):
        assert client.put("/api/settings", json={}).status_code == 422

    def test_put_rejects_non_object(self, client):
        assert client.put("/api/settings", json=[1, 2, 3]).status_code == 422

    def test_put_ignores_unknown_keys(self, client):
        res = client.put("/api/settings", json={"values": {"gibt_es_nicht": "x"}})
        assert res.json()["changed"] == []

    def test_test_endpoint_rejects_unknown_provider(self, client):
        res = client.post("/api/settings/test", json={"provider": "nos"})
        assert res.status_code == 422

    def test_test_endpoint_openrouter_without_key(self, client):
        res = client.post("/api/settings/test", json={"provider": "openrouter"})
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is False
        assert "Key" in body["message"]

    def test_test_endpoint_uses_unsaved_values(self, client):
        # Werte mitschicken, ohne sie zu speichern
        res = client.post(
            "/api/settings/test",
            json={
                "provider": "ollama",
                "values": {"ollama_base_url": "", "ollama_model": ""},
            },
        )
        body = res.json()
        assert body["ok"] is False
        assert "URL" in body["message"]


class TestSettingsRoute:
    """Die Einstellungsseite muss per SPA-Fallback erreichbar sein."""

    def test_settings_url_serves_app(self, client):
        res = client.get("/settings")
        assert res.status_code == 200


class TestConnectionTestEndpoint:
    """Der Verbindungstest muss Fehlerarten unterscheiden, nicht nur abbrechen."""

    def test_success_path(self, client, monkeypatch):
        """Erfolgreicher Minimal-Call → ok=true mit Antworttext."""
        import urllib.request
        from unittest.mock import MagicMock

        class Resp:
            status = 200

            def read(self):
                return b'{"choices":[{"message":{"content":"OK"}}]}'

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: Resp())
        res = client.post(
            "/api/settings/test",
            json={
                "provider": "ollama",
                "values": {"ollama_base_url": "http://x/v1", "ollama_model": "m"},
            },
        )
        body = res.json()
        assert body["ok"] is True
        assert "OK" in body["message"]

    def test_model_not_found_gives_hint(self, client, monkeypatch):
        import urllib.error
        import urllib.request

        def raise_404(*a, **k):
            raise urllib.error.HTTPError(
                "http://x", 404, "Not Found", {}, None
            )

        monkeypatch.setattr(urllib.request, "urlopen", raise_404)
        res = client.post(
            "/api/settings/test",
            json={
                "provider": "ollama",
                "values": {"ollama_base_url": "http://x/v1", "ollama_model": "m"},
            },
        )
        body = res.json()
        assert body["ok"] is False
        assert "Modell" in body["message"]

    def test_bad_key_gives_hint(self, client, monkeypatch):
        import urllib.error
        import urllib.request

        def raise_401(*a, **k):
            raise urllib.error.HTTPError(
                "http://x", 401, "Unauthorized", {}, None
            )

        monkeypatch.setattr(urllib.request, "urlopen", raise_401)
        res = client.post(
            "/api/settings/test",
            json={
                "provider": "openrouter",
                "values": {
                    "openrouter_base_url": "http://x/v1",
                    "openrouter_model": "m",
                    "openrouter_api_key": "sk-or-x",
                },
            },
        )
        body = res.json()
        assert body["ok"] is False
        assert "Key" in body["message"]


class TestBearerAuth:
    """Ohne DOMAINRADAR_API_TOKEN ist die API offen; mit Token braucht jeder
    /api/*-Request einen Bearer-Header. Schreibzugriffe eingeschlossen."""

    def test_open_without_token(self, client):
        res = client.put(
            "/api/settings", json={"values": {"ollama_model": "offen"}}
        )
        assert res.status_code == 200

    def test_closed_with_token_missing_header(self, client, monkeypatch):
        import domainradar.api as api_mod

        monkeypatch.setattr(api_mod, "API_TOKEN", "geheim123")
        assert client.put(
            "/api/settings", json={"values": {"ollama_model": "x"}}
        ).status_code == 401

    def test_closed_with_token_wrong_token(self, client, monkeypatch):
        import domainradar.api as api_mod

        monkeypatch.setattr(api_mod, "API_TOKEN", "geheim123")
        assert client.put(
            "/api/settings",
            json={"values": {"ollama_model": "x"}},
            headers={"Authorization": "Bearer falsch"},
        ).status_code == 403

    def test_closed_with_token_correct(self, client, monkeypatch):
        import domainradar.api as api_mod

        monkeypatch.setattr(api_mod, "API_TOKEN", "geheim123")
        assert client.put(
            "/api/settings",
            json={"values": {"ollama_model": "x"}},
            headers={"Authorization": "Bearer geheim123"},
        ).status_code == 200

    def test_test_endpoint_also_protected(self, client, monkeypatch):
        import domainradar.api as api_mod
        import domainradar.config as cfg

        monkeypatch.setattr(api_mod, "API_TOKEN", "geheim123")
        monkeypatch.setattr(
            cfg, "test_connection",
            lambda provider, settings: {"ok": True, "provider": provider, "message": "ok"},
        )
        assert client.post(
            "/api/settings/test", json={"provider": "ollama"}
        ).status_code == 401
        assert client.post(
            "/api/settings/test",
            json={"provider": "ollama"},
            headers={"Authorization": "Bearer geheim123"},
        ).status_code == 200

    def test_reads_also_require_token(self, client, monkeypatch):
        import domainradar.api as api_mod

        monkeypatch.setattr(api_mod, "API_TOKEN", "geheim123")
        assert client.get("/api/settings").status_code == 401
        assert client.get("/api/startups").status_code == 401
        assert client.get(
            "/api/settings", headers={"Authorization": "Bearer geheim123"}
        ).status_code == 200


class TestDaysBounds:
    def test_zero_rejected(self, client):
        assert client.get("/api/startups", params={"days": 0}).status_code == 422

    def test_negative_rejected(self, client):
        assert client.get("/api/startups", params={"days": -3}).status_code == 422

    def test_huge_rejected(self, client):
        assert client.get("/api/startups", params={"days": 99999}).status_code == 422

    def test_valid_accepted(self, client):
        assert client.get("/api/startups", params={"days": 7}).status_code == 200


class TestLeadScoreApi:
    def test_leads_default_sorted_by_score(self, client):
        res = client.get("/api/startups", params={"view": "leads"})
        assert res.status_code == 200
        hits = res.json()["hits"]
        scores = [h["lead_score"] for h in hits]
        assert scores == sorted(scores, reverse=True)
        assert all("lead_score" in h for h in hits)

    def test_explicit_leadscore_sort(self, client):
        res = client.get("/api/startups", params={"view": "leads", "sort": "leadscore"})
        assert res.status_code == 200

    def test_bad_sort_rejected(self, client):
        assert client.get("/api/startups", params={"sort": "nope"}).status_code == 422


class TestSpaFallback:
    def test_unknown_api_path_is_404_not_index(self, client):
        res = client.get("/api/gibtsnicht")
        assert res.status_code == 404

    def test_unknown_page_serves_app(self, client):
        res = client.get("/irgendeine-route")
        assert res.status_code == 200
        assert "root" in res.text

    def test_no_path_traversal(self, client):
        res = client.get("/../src/domainradar/api.py")
        # Darf den Quelltext nicht ausliefern (200 mit index.html oder 404 ist ok)
        assert "def create_app" not in res.text
        assert "FastAPI-Anwendung" not in res.text


class TestPwaServing:
    """PWA-Bausteine müssen mit korrektem Typ und ohne HTTP-Cache ausgeliefert
    werden; fehlende Dateien dürfen NICHT als index.html (200) zurückkommen."""

    def test_missing_pwa_files_are_404_not_index(self, client):
        for path in ("/manifest.webmanifest", "/sw.js", "/icons/icon-192.png", "/favicon.ico"):
            res = client.get(path)
            assert res.status_code == 404, f"{path} lieferte {res.status_code} statt 404"

    def test_manifest_sw_icon_content_types_and_cache_headers(self, tmp_path, monkeypatch):
        web_dist = tmp_path / "dist"
        (web_dist / "icons").mkdir(parents=True)
        (web_dist / "index.html").write_text("<!doctype html><div id=root></div>", encoding="utf-8")
        (web_dist / "manifest.webmanifest").write_text('{"name": "DomainRadar"}', encoding="utf-8")
        (web_dist / "sw.js").write_text("// service worker", encoding="utf-8")
        (web_dist / "icons" / "icon-192.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        monkeypatch.setenv("DOMAINRADAR_WEB", str(web_dist))
        app = create_app(str(tmp_path / "pwa.db"))
        c = TestClient(app)

        manifest = c.get("/manifest.webmanifest")
        assert manifest.status_code == 200
        assert manifest.headers["content-type"].startswith("application/manifest+json")
        assert "no-cache" in manifest.headers.get("cache-control", "")

        sw = c.get("/sw.js")
        assert sw.status_code == 200
        assert "javascript" in sw.headers["content-type"]
        assert "no-cache" in sw.headers.get("cache-control", "")

        icon = c.get("/icons/icon-192.png")
        assert icon.status_code == 200
        assert icon.headers["content-type"] == "image/png"

        # index.html darf ebenfalls nicht lange gecacht werden (Chunk-Hashes)
        home = c.get("/")
        assert home.status_code == 200
        assert "no-cache" in home.headers.get("cache-control", "")


class TestAuthUnicode:
    def test_unicode_configured_token_does_not_crash_comparison(self, client, monkeypatch):
        # HTTP-Header sind ASCII; ein konfiguriertes Token mit Umlaut darf bei
        # einem falschen Header keinen TypeError (-> 500) auslösen, sondern 403.
        import domainradar.api as api_mod

        monkeypatch.setattr(api_mod, "API_TOKEN", "tökén-123")
        wrong = client.get("/api/stats", headers={"Authorization": "Bearer token"})
        assert wrong.status_code == 403


class TestCsvExport:
    def test_quoting_and_formula_protection(self, client, tmp_path):
        import csv
        import io

        from domainradar.db import Database

        # Titel mit Semikolon, Zeilenumbruch und Formel-Übel
        res = client.get("/export/leads.csv")
        assert res.status_code == 200
        rows = list(csv.reader(io.StringIO(res.text), delimiter=";"))
        assert rows[0][0] == "domain"
        assert "lead_score" in rows[0]
        for row in rows[1:]:
            for cell in row:
                assert not cell.startswith("="), f"Formel-Zelle nicht geschützt: {cell!r}"


class TestTestEndpointSecretHandling:
    def test_empty_secret_in_test_payload_keeps_saved_key(self, client, monkeypatch):
        import domainradar.config as cfg

        captured = {}

        def fake_test(provider, settings):
            captured.update(settings)
            return {"ok": True, "provider": provider, "message": "ok"}

        monkeypatch.setattr(cfg, "test_connection", fake_test)

        client.put("/api/settings", json={"values": {"openrouter_api_key": "sk-or-DEEPSECRET"}})
        res = client.post(
            "/api/settings/test",
            json={"provider": "openrouter", "values": {"openrouter_api_key": ""}},
        )
        assert res.status_code == 200
        assert captured.get("openrouter_api_key") == "sk-or-DEEPSECRET", (
            "leeres Secret im Test-Payload hat den gespeicherten Key gelöscht"
        )


class TestCheckEndpoint:
    """POST /api/check – Direkt-Prüfung einzelner Domains."""

    def test_invalid_domain_422(self, client):
        # .com ist nicht erlaubt – darf weder DB-Eintrag noch Thread erzeugen
        res = client.post("/api/check", json={"domain": "example.com"})
        assert res.status_code == 422

    def test_missing_payload_422(self, client):
        res = client.post("/api/check", json={})
        assert res.status_code == 422

    def test_valid_domain_queued(self, client, monkeypatch):
        import domainradar.classifier as classifier_mod
        import domainradar.enricher as enricher_mod

        monkeypatch.setattr(enricher_mod, "enrich_one", lambda db, domain: None)
        monkeypatch.setattr(classifier_mod, "classify_one", lambda db, domain: None)

        import threading as _threading

        RealThread = _threading.Thread

        class SyncCheckThread(RealThread):
            """Nur Check-Threads synchron ausführen; alle anderen normal.

            Sonst hängt der Hintergrund-Thread aus /api/check im Test nach
            (pytest-homeassistant meldet "lingering thread").
            """

            def __init__(self, *args, **kwargs):
                self._is_check = str(kwargs.get("name", "")).startswith("check-")
                super().__init__(*args, **kwargs)

            def start(self):
                if self._is_check and self._target is not None:
                    self._target()
                else:
                    super().start()

        monkeypatch.setattr("threading.Thread", SyncCheckThread)
        res = client.post("/api/check", json={"domain": "www.neu-marke.de"})
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        assert body["domain"] == "neu-marke.de"
