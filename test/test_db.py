"""Tests für die Datenbank-Schicht.

Geprüft wird, was im Betrieb schiefgehen kann: Transaktionsabbruch, die
Wiederholungslogik des Enrichers und der Lead-Score.
"""

from __future__ import annotations

import pytest

from domainradar.db import Database, now_iso


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "db.db")
    yield d
    d.close()


class TestTransactionRollback:
    def test_original_exception_propagates(self, db):
        """Früher: conn.cancel() existierte nicht → AttributeError statt Fehler."""
        with pytest.raises(ValueError, match="boom"):
            with db.transaction() as con:
                con.execute("INSERT INTO logs(name, url) VALUES('x','u')")
                raise ValueError("boom")
        # Rollback: die Zeile darf nicht da sein
        row = db.conn.execute("SELECT 1 FROM logs WHERE name='x'").fetchone()
        assert row is None

    def test_commit_on_success(self, db):
        with db.transaction() as con:
            con.execute("INSERT INTO logs(name, url) VALUES('y','u')")
        row = db.conn.execute("SELECT 1 FROM logs WHERE name='y'").fetchone()
        assert row is not None


class TestFetchQueue:
    """Die Warteschlange darf weder hungern noch tote Domains endlos wiederholen."""

    def _domain(self, db, domain, **fields):
        db.insert_domains([{"domain": domain}])
        if fields:
            db.update_fetch(domain, **fields)

    def test_never_fetched_is_queued(self, db):
        self._domain(db, "neu.de")
        assert db.domains_without_fetch() == ["neu.de"]

    def test_successfully_fetched_not_queued(self, db):
        self._domain(db, "ok.de", http_status=200)
        assert db.domains_without_fetch() == []

    def test_recent_error_not_requeued(self, db):
        self._domain(db, "tot.de", fetch_error="URLError")
        assert db.domains_without_fetch() == []

    def test_old_error_is_requeued(self, db):
        self._domain(db, "alt.de", fetch_error="URLError")
        with db.transaction() as con:
            con.execute(
                "UPDATE domains SET fetched_at='2000-01-01T00:00:00+00:00' WHERE domain='alt.de'"
            )
        assert db.domains_without_fetch() == ["alt.de"]

    def test_parked_never_queued(self, db):
        self._domain(db, "park.de", is_parked=1, http_status=200)
        assert db.domains_without_fetch() == []

    def test_failed_domains_do_not_starve_new_ones(self, db):
        """Der alte Bug: tote Domains standen vorn in der Schlange."""
        self._domain(db, "tot.de", fetch_error="URLError")
        self._domain(db, "frisch.de")
        queued = db.domains_without_fetch(limit=10)
        assert queued == ["frisch.de"]


class TestLeadScore:
    def _seed(self, db):
        db.insert_domains([{"domain": "a.de"}, {"domain": "b.de"}, {"domain": "c.de"}])
        db.update_fetch("a.de", text_len=1000, http_status=200)
        db.update_fetch("b.de", text_len=1000, http_status=200)
        db.update_fetch("c.de", text_len=1000, http_status=200)
        db.update_classification(
            "a.de", category="software", segment="b2b",
            sells_own_product=1, confidence=0.9, company_name="A GmbH",
        )
        db.update_classification(
            "b.de", category="other", segment="b2b",
            sells_own_product=1, confidence=0.5,
        )
        db.update_classification(
            "c.de", category="software", segment="b2c",
            sells_own_product=0, confidence=0.95,
        )

    def test_leads_view_orders_by_score(self, db):
        self._seed(db)
        res = db.search(view="leads")
        domains = [h["domain"] for h in res["hits"]]
        # a: Produkt + hohe Konfidenz + Betreiber bekannt → vorn.
        # c fällt raus (kein Produkt).
        assert domains[0] == "a.de"
        assert "c.de" not in domains

    def test_score_is_returned(self, db):
        self._seed(db)
        res = db.search(view="leads")
        for hit in res["hits"]:
            assert "lead_score" in hit
            assert 0.0 <= hit["lead_score"] <= 1.0

    def test_target_category_adds_points(self, db):
        self._seed(db)
        without = {h["domain"]: h["lead_score"] for h in db.search(view="leads")["hits"]}
        with_targets = {
            h["domain"]: h["lead_score"]
            for h in db.search(view="leads", target_categories=("software",))["hits"]
        }
        assert with_targets["a.de"] > without["a.de"]
        # b ist "other" → kein Bonus
        assert with_targets["b.de"] == without["b.de"]

    def test_market_view_still_newest_first(self, db):
        self._seed(db)
        res = db.search(view="market", sort="newest")
        assert res["total"] == 3

    def test_days_filter(self, db):
        self._seed(db)
        with db.transaction() as con:
            con.execute(
                "UPDATE domains SET first_seen='2000-01-01T00:00:00+00:00' WHERE domain='c.de'"
            )
        res = db.search(view="market", days=7)
        domains = {h["domain"] for h in res["hits"]}
        assert "c.de" not in domains
        assert "a.de" in domains

    def test_negative_days_ignored(self, db):
        self._seed(db)
        res = db.search(view="market", days=-5)
        assert res["total"] == 3
