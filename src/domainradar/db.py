"""SQLite-Zugriff für DomainRadar.

Eine Datei, ein Writer, WAL-Mode. Kein Serverdienst – Backup ist `vzdump` bzw.
eine Datei-Kopie.

Das Schema ist absichtlich flach: alles, was ein Filter oder eine Aggregation
braucht, steht als eigene Spalte bereit.

Verbesserungen in v0.2:
- Zusätzliche Indexes für häufige Abfragen (fetched_at, classified_at)
- SQL-Parameter gebunden statt f-string in search()
- VACUUM/ANALYZE helper für Wartung
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS logs (
  id         INTEGER PRIMARY KEY,
  name       TEXT UNIQUE NOT NULL,
  url        TEXT NOT NULL,
  tree_size  INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT,
  state      TEXT NOT NULL DEFAULT 'active',
  last_error TEXT
);

CREATE TABLE IF NOT EXISTS certs (
  id          INTEGER PRIMARY KEY,
  log_id      INTEGER NOT NULL REFERENCES logs(id) ON DELETE CASCADE,
  cert_index  INTEGER NOT NULL,
  not_before  TEXT,
  not_after   TEXT,
  sans        TEXT NOT NULL,
  seen_at     TEXT NOT NULL,
  UNIQUE(log_id, cert_index)
);
CREATE INDEX IF NOT EXISTS idx_certs_seen ON certs(seen_at);

CREATE TABLE IF NOT EXISTS domains (
  domain            TEXT PRIMARY KEY,
  first_seen        TEXT NOT NULL,
  first_cert_index  INTEGER,
  first_log         TEXT,
  country           TEXT,
  last_cert_at      TEXT,
  -- Abruf
  is_parked         INTEGER NOT NULL DEFAULT 0,
  http_status       INTEGER,
  final_url         TEXT,
  title             TEXT,
  meta_description  TEXT,
  lang              TEXT,
  page_hash         TEXT,
  text_len          INTEGER DEFAULT 0,
  fetched_at        TEXT,
  fetch_error       TEXT,
  -- Klassifikation
  category          TEXT,
  segment           TEXT,
  business_type     TEXT,
  sells_own_product INTEGER,
  confidence        REAL,
  summary_de        TEXT,
  classified_at     TEXT,
  classify_provider TEXT,
  classify_model    TEXT,
  -- Betreiber (DSGVO-bewusst minimal)
  company_name      TEXT,
  legal_form        TEXT,
  contact_url       TEXT,
  -- Änderungen
  last_change_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_domains_seen    ON domains(first_seen);
CREATE INDEX IF NOT EXISTS idx_domains_class   ON domains(category, segment);
CREATE INDEX IF NOT EXISTS idx_domains_country ON domains(country);
-- Neu in v0.2: Indexes für Enricher/Classifier-Queries
CREATE INDEX IF NOT EXISTS idx_domains_fetch_pending ON domains(http_status) WHERE http_status IS NULL;
CREATE INDEX IF NOT EXISTS idx_domains_classify_pending ON domains(classified_at) WHERE classified_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_domains_fetched ON domains(fetched_at);

CREATE TABLE IF NOT EXISTS changes (
  id          INTEGER PRIMARY KEY,
  domain      TEXT NOT NULL REFERENCES domains(domain) ON DELETE CASCADE,
  kind        TEXT NOT NULL,
  detected_at TEXT NOT NULL,
  detail      TEXT
);
CREATE INDEX IF NOT EXISTS idx_changes_domain ON changes(domain, detected_at);

CREATE TABLE IF NOT EXISTS page_cache (
  domain     TEXT PRIMARY KEY,
  html       TEXT,
  fetched_at TEXT
);

CREATE TABLE IF NOT EXISTS settings (
  key        TEXT PRIMARY KEY,
  value      TEXT,
  updated_at TEXT
);

CREATE TABLE IF NOT EXISTS notes (
  id         INTEGER PRIMARY KEY,
  domain     TEXT NOT NULL,
  note       TEXT NOT NULL,
  created_at TEXT NOT NULL
);
"""


def now_iso() -> str:
    """UTC-Zeitstempel in ISO 8601, sekundengenau."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Database:
    """Dünner SQLite-Wrapper mit WAL und Thread-localen Verbindungen."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._connect()
            self._local.conn = conn
        return conn

    def _init_schema(self) -> None:
        with self.transaction() as con:
            con.executescript(SCHEMA)
            # Schema-Version aktualisieren (Migrationen können hier ansetzen)
            con.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Transaktion mit Commit, bei Fehler Rollback."""
        conn = self.conn
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    def vacuum(self) -> None:
        """Datenbank komprimieren (nach großen Löschoperationen sinnvoll)."""
        self.conn.execute("VACUUM")

    def analyze(self) -> None:
        """Query-Pläne aktualisieren (nach Schema-Updates sinnvoll)."""
        self.conn.execute("ANALYZE")

    # ---------- Logs ----------

    def upsert_log(self, name: str, url: str) -> int:
        with self.transaction() as con:
            con.execute(
                """INSERT INTO logs(name, url) VALUES(?, ?)
                   ON CONFLICT(name) DO UPDATE SET url=excluded.url""",
                (name, url),
            )
            row = con.execute("SELECT id FROM logs WHERE name=?", (name,)).fetchone()
        return int(row["id"])

    def get_log_progress(self, log_name: str) -> tuple[int, str]:
        row = self.conn.execute(
            "SELECT tree_size, state FROM logs WHERE name=?", (log_name,)
        ).fetchone()
        if row is None:
            return 0, "active"
        return int(row["tree_size"]), str(row["state"])

    def log_exists(self, log_name: str) -> bool:
        """True, wenn der Log schon einmal gesehen wurde.

        Damit unterscheidet der Collector "noch nie gelesen" (Fortschritt 0,
        weil es den Log noch nicht gab) von "gelesen, Fortschritt 0" – nur im
        ersten Fall darf auf den aktuellen Head gesprungen werden.
        """
        row = self.conn.execute(
            "SELECT 1 FROM logs WHERE name=?", (log_name,)
        ).fetchone()
        return row is not None

    def set_log_progress(
        self, log_name: str, tree_size: int, error: str | None = None
    ) -> None:
        state = "error" if error else "active"
        with self.transaction() as con:
            con.execute(
                """UPDATE logs
                      SET tree_size=?, state=?, last_error=?, updated_at=?
                    WHERE name=?""",
                (tree_size, state, error, now_iso(), log_name),
            )

    # ---------- Zertifikate ----------

    def record_certs(self, log_id: int, rows: list[tuple]) -> int:
        """Mehrere Zertifikate einfügen (Batch). Rückgabe: Anzahl neuer Zeilen.

        `rows` ist eine Liste von Tupeln:
        (log_id, cert_index, not_before, not_after, sans_json, seen_at)
        """
        if not rows:
            return 0
        with self.transaction() as con:
            before = con.total_changes
            con.executemany(
                """INSERT OR IGNORE INTO certs
                   (log_id, cert_index, not_before, not_after, sans, seen_at)
                   VALUES(?,?,?,?,?,?)""",
                rows,
            )
            return con.total_changes - before

    def first_cert_index(self, domain: str) -> int | None:
        row = self.conn.execute(
            """SELECT c.cert_index FROM certs c
                 JOIN json_each(c.sans) j ON j.value = ?
                ORDER BY c.seen_at ASC LIMIT 1""",
            (domain,),
        ).fetchone()
        return int(row["cert_index"]) if row else None

    # ---------- Domains ----------

    def insert_domains(self, entries: list[dict[str, Any]]) -> int:
        """Neue Basis-Domains einfügen (Batch). Rückgabe: Anzahl neuer Zeilen."""
        if not entries:
            return 0
        stamp = now_iso()
        with self.transaction() as con:
            before = con.total_changes
            con.executemany(
                """INSERT OR IGNORE INTO domains
                   (domain, first_seen, first_cert_index, first_log)
                   VALUES(?,?,?,?)""",
                [
                    (
                        e["domain"],
                        e.get("first_seen", stamp),
                        e.get("cert_index"),
                        e.get("log_name"),
                    )
                    for e in entries
                ],
            )
            return con.total_changes - before

    def domains_without_fetch(self, limit: int = 200) -> list[str]:
        """Domains, die (erneut) gelesen werden sollen.

        Drei Fälle:
        - noch nie gelesen (`fetched_at IS NULL`) → sofort
        - gelesen, aber fehlerhaft und der Versuch ist über einen Tag alt
          → erneuter Versuch
        - erfolgreich gelesen oder geparkt → nicht mehr

        Die `fetched_at`-Bedingung ist wichtig: ohne sie würden tote Domains
        (DNS-Fehler) bei jedem Lauf ganz vorne in der Warteschlange stehen
        und frische Domains aushungern, weil nach `first_seen` sortiert wird.
        """
        rows = self.conn.execute(
            """SELECT domain FROM domains
                WHERE is_parked = 0
                  AND (
                    fetched_at IS NULL
                    OR (fetch_error IS NOT NULL
                        AND fetched_at < datetime('now', '-1 day'))
                  )
                ORDER BY COALESCE(fetched_at, first_seen) ASC
                LIMIT ?""",
            (limit,),
        ).fetchall()
        return [r["domain"] for r in rows]

    def domains_without_classification(self, limit: int = 100) -> list[str]:
        rows = self.conn.execute(
            """SELECT domain FROM domains
                WHERE classified_at IS NULL
                  AND is_parked = 0
                  AND text_len > 400
                ORDER BY first_seen ASC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [r["domain"] for r in rows]

    def get_domain(self, domain: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM domains WHERE domain=?", (domain,)
        ).fetchone()

    def update_fetch(self, domain: str, **fields: Any) -> None:
        allowed = {
            "is_parked", "http_status", "final_url", "title",
            "meta_description", "lang", "page_hash", "text_len",
            "fetched_at", "fetch_error",
        }
        clean = {k: v for k, v in fields.items() if k in allowed}
        if not clean:
            return
        clean["fetched_at"] = now_iso()
        assignments = ", ".join(f"{k}=?" for k in clean)
        with self.transaction() as con:
            con.execute(
                f"UPDATE domains SET {assignments} WHERE domain=?",
                (*clean.values(), domain),
            )

    def update_classification(self, domain: str, **fields: Any) -> None:
        allowed = {
            "category", "segment", "business_type", "sells_own_product",
            "confidence", "summary_de", "company_name", "legal_form",
            "contact_url", "classify_provider", "classify_model",
        }
        clean = {k: v for k, v in fields.items() if k in allowed}
        if not clean:
            return
        clean["classified_at"] = now_iso()
        assignments = ", ".join(f"{k}=?" for k in clean)
        with self.transaction() as con:
            con.execute(
                f"UPDATE domains SET {assignments} WHERE domain=?",
                (*clean.values(), domain),
            )

    def add_change(self, domain: str, kind: str, detail: str = "") -> None:
        with self.transaction() as con:
            con.execute(
                """INSERT INTO changes(domain, kind, detected_at, detail)
                   VALUES(?,?,?,?)""",
                (domain, kind, now_iso(), detail),
            )
            con.execute(
                "UPDATE domains SET last_change_at=? WHERE domain=?",
                (now_iso(), domain),
            )

    def cache_page(self, domain: str, html: str) -> None:
        with self.transaction() as con:
            con.execute(
                """INSERT INTO page_cache(domain, html, fetched_at) VALUES(?,?,?)
                   ON CONFLICT(domain) DO UPDATE SET
                     html=excluded.html, fetched_at=excluded.fetched_at""",
                (domain, html, now_iso()),
            )

    def get_cached_page(self, domain: str) -> str | None:
        row = self.conn.execute(
            "SELECT html FROM page_cache WHERE domain=?", (domain,)
        ).fetchone()
        return row["html"] if row else None

    # ---------- Lesen für API/Report ----------

    def search(
        self,
        *,
        view: str = "market",
        country: str | None = None,
        category: str | None = None,
        segment: str | None = None,
        q: str | None = None,
        days: int | None = None,
        target_categories: tuple[str, ...] = (),
        limit: int = 50,
        offset: int = 0,
        sort: str = "newest",
    ) -> dict[str, Any]:
        """Gefilterte Liste für die API.

        `view="leads"` blendet geparkte Seiten aus, verlangt ein Produkt und
        sortiert nach `lead_score` – einer erklärbaren Regelrechnung:

            0,35 · eigenes Produkt
          + 0,25 · Konfidenz der Klassifikation
          + 0,20 · Betreiber bekannt (Firmenname im Impressum)
          + 0,10 · Seite in den letzten 30 Tagen geändert ("lebt")
          + 0,10 · Kategorie ist ein Zielkriterium

        Der Score wird in SQL berechnet und als `lead_score` mitgeliefert,
        damit die Oberfläche ihn anzeigen und der CSV-Export ihn mitausgeben
        kann. Er ist bewusst transparent statt einer Blackbox.
        """
        where = ["1=1"]
        params: list[Any] = []

        if view == "leads":
            where.append("is_parked = 0")
            where.append("sells_own_product = 1")
            if segment:
                where.append("segment = ?")
                params.append(segment)
        else:
            if segment:
                where.append("segment = ?")
                params.append(segment)

        if country:
            where.append("country = ?")
            params.append(country)
        if category:
            where.append("category = ?")
            params.append(category)
        if q:
            where.append("(domain LIKE ? OR COALESCE(title,'') LIKE ?)")
            params.extend([f"%{q}%", f"%{q}%"])
        if days is not None and days > 0:
            # Parameter gebunden statt f-string (SQL-Injection-Schutz)
            where.append("first_seen >= datetime('now', ?)")
            params.append(f"-{int(days)} days")

        where_sql = " AND ".join(where)

        # Score-Ausdruck mit gebundenen Werten für die Zielkategorien.
        score_params: list[Any] = []
        if target_categories:
            marks = ",".join("?" for _ in target_categories)
            target_term = f"CASE WHEN category IN ({marks}) THEN 1 ELSE 0 END"
            score_params.extend(target_categories)
        else:
            target_term = "0"
        score_sql = (
            "("
            "0.35 * COALESCE(sells_own_product, 0)"
            " + 0.25 * COALESCE(confidence, 0)"
            " + 0.20 * CASE WHEN company_name IS NOT NULL AND company_name != '' THEN 1 ELSE 0 END"
            " + 0.10 * CASE WHEN last_change_at >= datetime('now', '-30 days') THEN 1 ELSE 0 END"
            f" + 0.10 * {target_term}"
            ")"
        )

        if sort == "oldest":
            order = "first_seen ASC"
        elif sort == "leadscore" or (view == "leads" and sort == "newest"):
            order = "lead_score DESC, first_seen DESC"
        elif sort == "confidence" and view != "leads":
            order = "confidence DESC, first_seen DESC"
        else:
            order = "first_seen DESC"

        total = self.conn.execute(
            f"SELECT COUNT(*) AS n FROM domains WHERE {where_sql}", params
        ).fetchone()["n"]

        rows = self.conn.execute(
            f"SELECT *, {score_sql} AS lead_score FROM domains "
            f"WHERE {where_sql} ORDER BY {order} LIMIT ? OFFSET ?",
            (*score_params, *params, limit, offset),
        ).fetchall()

        return {"total": total, "hits": [dict(r) for r in rows]}

    def stats(self) -> dict[str, Any]:
        """Kennzahlen für /api/stats."""

        def scalar(sql: str, params: tuple = ()) -> Any:
            row = self.conn.execute(sql, params).fetchone()
            if row is None:
                return None
            return list(row)[0]

        return {
            "total_domains": scalar("SELECT COUNT(*) FROM domains") or 0,
            "new_24h": scalar(
                "SELECT COUNT(*) FROM domains WHERE first_seen >= datetime('now','-1 day')"
            ) or 0,
            "new_7d": scalar(
                "SELECT COUNT(*) FROM domains WHERE first_seen >= datetime('now','-7 day')"
            ) or 0,
            "classified": scalar(
                "SELECT COUNT(*) FROM domains WHERE classified_at IS NOT NULL"
            ) or 0,
            "parked": scalar("SELECT COUNT(*) FROM domains WHERE is_parked = 1") or 0,
            "with_product": scalar(
                "SELECT COUNT(*) FROM domains WHERE sells_own_product = 1"
            ) or 0,
            "pending_fetch": scalar(
                "SELECT COUNT(*) FROM domains WHERE http_status IS NULL AND is_parked = 0"
            ) or 0,
            "pending_classify": scalar(
                "SELECT COUNT(*) FROM domains WHERE classified_at IS NULL AND is_parked = 0 AND text_len > 400"
            ) or 0,
            "by_category": [
                dict(r)
                for r in self.conn.execute(
                    """SELECT category, COUNT(*) AS count FROM domains
                        WHERE category IS NOT NULL
                        GROUP BY category ORDER BY count DESC LIMIT 30"""
                ).fetchall()
            ],
            "by_country": [
                dict(r)
                for r in self.conn.execute(
                    """SELECT country, COUNT(*) AS count FROM domains
                        WHERE country IS NOT NULL
                        GROUP BY country ORDER BY count DESC LIMIT 20"""
                ).fetchall()
            ],
            "by_day": [
                dict(r)
                for r in self.conn.execute(
                    """SELECT substr(first_seen,1,10) AS day, COUNT(*) AS count
                         FROM domains
                        WHERE first_seen >= datetime('now','-30 days')
                        GROUP BY day ORDER BY day"""
                ).fetchall()
            ],
        }
