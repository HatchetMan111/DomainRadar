"""DomainRadar – Collector.

Folgt Certificate-Transparency-Logs inkrementell:

    get-sth  →  tree_size
      └─ wenn tree_size > gespeichert:  get-entries(start=gespeichert, end=tree_size-1)
            └─ SANs filtern, auf Basis-Domains reduzieren, einfügen
                  └─ tree_size NACH erfolgreichem Commit fortschreiben

Verbesserungen:
- Batch-Insert: Zertifikate und Domains werden pro Chunk gesammelt und mit
  je einem Aufruf geschrieben (statt eine Transaktion pro Cert).
- Beim Erstkontakt mit einem Log wird am aktuellen Head eingestiegen
  (`seed_at_head`, `collect_backfill_entries`) – sonst würde eine frische
  Installation die komplette Log-Historie (Milliarden Einträge) einlesen.
- `.de`-Vorfilter auf den Rohbytes: nur Einträge, die `.de` enthalten,
  werden überhaupt geparst. Das spart ~99 % der DER-Parser-Arbeit.
- Nur Treffer landen in der `certs`-Tabelle. Alle Zertifikate zu speichern
  hieße bei ~12 Mio. Cert/Tag mehrere GB pro Tag zu schreiben.
- Kaputte Einträge werden übersprungen statt den Log zu sperren – ein
  einziger falscher Eintrag würde sonst den Fortschritt für immer blockieren.
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import sys
import time
from dataclasses import dataclass, field

from . import ctlog
from .db import Database, now_iso
from .domains import DomainFilter

log = logging.getLogger("domainradar.collector")

collector_stats = {"certs_read": 0, "certs_new": 0, "certs_with_sans": 0}

# Chunk-Größe für Batch-Commits: alle N gelesenen Einträge committen
COMMIT_CHUNK_SIZE = 500


@dataclass
class CollectResult:
    logs_seen: int = 0
    logs_failed: int = 0
    certs_read: int = 0
    certs_new: int = 0
    certs_with_sans: int = 0
    domains_new: int = 0
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"{self.logs_seen} Logs · {self.certs_read:,} Cert gelesen "
            f"({self.certs_new:,} neu, {self.certs_with_sans:,} mit SAN) · "
            f"{self.domains_new:,} neue Domains"
        )


def _cert_not_before(cert) -> str | None:
    try:
        nb = cert.not_valid_before_utc
    except AttributeError:
        nb = cert.not_valid_before
    return nb.replace(microsecond=0).isoformat()


def _cert_not_after(cert) -> str | None:
    try:
        na = cert.not_valid_after_utc
    except AttributeError:
        na = cert.not_valid_after
    return na.replace(microsecond=0).isoformat()


def collect_log(
    db: Database,
    log_name: str,
    base_url: str,
    domain_filter: DomainFilter,
    *,
    max_entries: int | None = None,
    sleep_between_pages: float = 0.0,
) -> tuple[int, int]:
    """Einen einzelnen Log bis zum aktuellen Head lesen.

    Rückgabe: (gelesene Zertifikate, neue Domains).
    """
    client = ctlog.CTLog(log_name, base_url)
    log_id = db.upsert_log(log_name, base_url)
    stored_size, state = db.get_log_progress(log_name)

    if state == "stale":
        log.warning("%s ist als stale markiert – überspringe", log_name)
        return 0, 0

    sth = client.get_sth()
    tree_size = sth.tree_size

    if tree_size <= stored_size:
        if tree_size < stored_size:
            # Log wurde zurückgesetzt/ersetzt. Nicht selbsttätig von vorn
            # beginnen – das würde Milliarden Einträge erneut einlesen.
            log.warning(
                "%s: tree_size %d < gespeichert %d – Log schrumpft, überspringe",
                log_name, tree_size, stored_size,
            )
        else:
            log.debug("%s: keine neuen Einträge (%d)", log_name, tree_size)
        return 0, 0

    start = stored_size
    log.info(
        "%s: %d → %d (%d neu)",
        log_name, stored_size, tree_size, tree_size - stored_size,
    )

    read = 0
    with_sans = 0
    result_certs_new = 0
    domains_new = 0
    stamp = now_iso()

    # Batch-Puffer: Zertifikate und Domains sammeln, periodisch committen
    cert_batch: list[tuple] = []
    domain_batch: list[dict] = []

    def flush_batches() -> tuple[int, int]:
        """Gesammelte Batches in die DB schreiben. Rückgabe: (certs_new, domains_new)."""
        nonlocal cert_batch, domain_batch
        c_new = 0
        d_new = 0
        if cert_batch:
            c_new = db.record_certs(log_id, cert_batch)
            cert_batch = []
        if domain_batch:
            d_new = db.insert_domains(domain_batch)
            domain_batch = []
        return c_new, d_new

    try:
        for entry in client.iter_entries(start, tree_size):
            cert_index = start + read
            read += 1

            try:
                raw = base64.b64decode(entry.get("extra_data", ""))
            except Exception as exc:  # noqa: BLE001 – kaputter Eintrag darf den Log nicht sperren
                log.warning("%s Index %d: ungültiges Base64 (%s)", log_name, cert_index, exc)
                if max_entries and read >= max_entries:
                    break
                continue

            # Vorfilter: ohne ".de"-Bytefolge kann keine .de-SAN enthalten sein.
            if b".de" not in raw.lower():
                if max_entries and read >= max_entries:
                    break
                continue

            names: list[str] = []
            not_before = None
            not_after = None
            try:
                for cert in ctlog.der_certificates_from_raw(raw):
                    try:
                        names.extend(ctlog.sans_from_cert(cert))
                    except Exception as exc:  # noqa: BLE001 – z. B. doppelte Extensions
                        log.debug(
                            "%s Index %d: SAN-Extraktion fehlgeschlagen (%s)",
                            log_name, cert_index, exc,
                        )
                        continue
                    if not_before is None:
                        try:
                            not_before = _cert_not_before(cert)
                            not_after = _cert_not_after(cert)
                        except Exception:  # noqa: BLE001
                            pass
            except Exception as exc:  # noqa: BLE001
                log.warning("%s Index %d: Parse-Fehler (%s)", log_name, cert_index, exc)
                if max_entries and read >= max_entries:
                    break
                continue

            if names:
                with_sans += 1

            bases = domain_filter.accept_many(names)
            if bases:
                # Nur Treffer speichern – sonst waechst certs um Millionen Zeilen/Tag
                cert_batch.append(
                    (log_id, cert_index, not_before, not_after, json.dumps(names), stamp)
                )
                for b in sorted(bases):
                    domain_batch.append(
                        {
                            "domain": b,
                            "cert_index": cert_index,
                            "log_name": log_name,
                            # Zertifikatszeit als ehrlichste Näherung für first_seen
                            "first_seen": not_before or stamp,
                        }
                    )

            # Periodisch committen (alle COMMIT_CHUNK_SIZE Einträge)
            if read % COMMIT_CHUNK_SIZE == 0:
                c, d = flush_batches()
                result_certs_new += c
                domains_new += d

            if max_entries and read >= max_entries:
                log.info("%s: Limit von %d Einträgen erreicht", log_name, max_entries)
                break
            if sleep_between_pages and read % ctlog.PAGE_SIZE == 0:
                time.sleep(sleep_between_pages)

        # Restliche Batches flushen
        c, d = flush_batches()
        result_certs_new += c
        domains_new += d

    except ctlog.CTLogError as exc:
        # Vor dem Fehlschlag: bereits gelesene Batches sichern
        c, d = flush_batches()
        result_certs_new += c
        domains_new += d
        db.set_log_progress(log_name, stored_size + read, error=str(exc))
        raise

    # Fortschritt nach erfolgreichem Commit schreiben
    db.set_log_progress(log_name, start + read)
    collector_stats["certs_read"] += read
    collector_stats["certs_new"] += result_certs_new
    collector_stats["certs_with_sans"] += with_sans
    return read, domains_new


def seed_at_head(db: Database, log_name: str, base_url: str, backfill_entries: int) -> bool:
    """Beim Erstkontakt mit einem Log am aktuellen Head einsteigen.

    Rückgabe True, wenn gesät wurde. Wirft `CTLogError`, wenn der Log nicht
    erreichbar ist – der Aufrufer zählt das als Fehlschlag dieses Logs.
    """
    if db.log_exists(log_name):
        return False
    client = ctlog.CTLog(log_name, base_url)
    sth = client.get_sth()
    db.upsert_log(log_name, base_url)
    start_at = max(0, sth.tree_size - backfill_entries) if backfill_entries > 0 else sth.tree_size
    db.set_log_progress(log_name, start_at)
    log.info(
        "%s: Erstkontakt – Fortschritt auf %d gesetzt (Head %d, Backfill %d)",
        log_name, start_at, sth.tree_size, backfill_entries,
    )
    return True


def run_once(
    db: Database,
    *,
    only: str | None = None,
    max_entries: int | None = None,
    domain_filter: DomainFilter | None = None,
) -> CollectResult:
    """Ein vollständiger Sammellauf über alle bekannten Logs.

    Ohne `max_entries` gilt `collect_max_entries` aus der Konfiguration
    (0 = unbegrenzt). Beim Erstkontakt mit einem Log wird auf dessen aktuellen
    Head gesprungen, abzüglich `collect_backfill_entries`.
    """
    from . import config

    settings = config.load(db)
    if max_entries is None:
        configured = int(settings.get("collect_max_entries", 0) or 0)
        max_entries = configured or None
    backfill = int(settings.get("collect_backfill_entries", 0) or 0)

    domain_filter = domain_filter or DomainFilter((".de",))
    result = CollectResult()
    collector_stats.update(certs_read=0, certs_new=0, certs_with_sans=0)

    logs = ctlog.discover_logs()
    if only:
        wanted = {w.strip() for w in only.split(",") if w.strip()}
        logs = [(n, u) for n, u in logs if n in wanted]
        if not logs:
            raise SystemExit(f"Kein Log gefunden für Filter: {only}")

    for name, url in logs:
        try:
            seed_at_head(db, name, url, backfill)
            _, domains_new = collect_log(
                db, name, url, domain_filter, max_entries=max_entries
            )
            result.logs_seen += 1
            result.domains_new += domains_new
            log.info("%s: %d neue Domains", name, domains_new)
        except ctlog.CTLogError as exc:
            result.logs_failed += 1
            result.errors.append(f"{name}: {exc}")
            log.error("%s fehlgeschlagen: %s", name, exc)
        except Exception as exc:  # noqa: BLE001
            result.logs_failed += 1
            result.errors.append(f"{name}: {type(exc).__name__}: {exc}")
            log.exception("%s: unerwarteter Fehler", name)

    result.certs_read = collector_stats["certs_read"]
    result.certs_new = collector_stats["certs_new"]
    result.certs_with_sans = collector_stats["certs_with_sans"]
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="domainradar.collect",
        description="Certificate-Transparency-Logs lesen und neue .de-Domains sammeln",
    )
    ap.add_argument(
        "--db",
        default=os.environ.get("DOMAINRADAR_DB", "/opt/domainradar/data/domainradar.db"),
        help="Pfad zur SQLite-Datenbank",
    )
    ap.add_argument("--only", help="Nur bestimmte Logs (Komma-getrennt)")
    ap.add_argument(
        "--max-entries",
        type=int,
        default=None,
        help="Maximal so viele Zertifikate pro Log (Standard: Konfiguration)",
    )
    ap.add_argument("--verbose", "-v", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )

    db = Database(args.db)
    try:
        result = run_once(db, only=args.only, max_entries=args.max_entries)
    finally:
        db.close()

    print(result.summary())
    for err in result.errors:
        print(f"FEHLER: {err}", file=sys.stderr)
    return 1 if result.logs_failed and result.logs_seen == 0 else 0


if __name__ == "__main__":
    sys.exit(main())
