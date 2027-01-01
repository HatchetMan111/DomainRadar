#!/usr/bin/env python3
"""Füllt eine Demo-Datenbank mit klar fiktiven .de-Domains.

Nur für UI-Checks und Screenshots (docs/preview*.png) – keine echten
Unternehmens- oder Personendaten. Aufruf:
    PYTHONPATH=src python3 harness/seed_demo.py /tmp/domainradar-demo.db
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from domainradar.db import Database  # noqa: E402


def iso_ago(hours: float = 0, days: float = 0) -> str:
    dt = datetime.now(timezone.utc) - timedelta(hours=hours, days=days)
    return dt.replace(microsecond=0).isoformat()


# (domain, title, category, segment, product, confidence, company, legal_form,
#  summary, age_hours, parked, pending_fetch)
DEMO = [
    ("mustersolar.de", "Muster Solar – Photovoltaik & Speicher", "energy", "b2c", 1, 0.94,
     "Muster Solar GmbH", "GmbH",
     "Lokaler Anbieter für Photovoltaikanlagen, Batteriespeicher und Wartung im Raum Musterstadt.",
     2, 0, 0),
    ("beispielcloud.de", "Beispiel Cloud – Backup für kleine Teams", "software", "b2b", 1, 0.91,
     "Beispiel Cloud UG", "UG",
     "SaaS-Backup für kleine Unternehmen mit verschlüsselter Speicherung in Deutschland.",
     6, 0, 0),
    ("demo-waermepumpe.de", "Demo Wärmepumpe – Heizungstausch", "climate", "b2c", 1, 0.88,
     "Demo Wärme GmbH", "GmbH",
     "Beratung und Einbau von Luft-Wasser-Wärmepumpen inklusive Förderhilfe.",
     11, 0, 0),
    ("muster-smarthome.de", "Muster Smart Home – Licht & Heizung", "smart-home", "b2c", 1, 0.86,
     "Muster Elektro GmbH", "GmbH",
     "Smart-Home-Nachrüstung mit lokaler Steuerung, ohne Cloud-Zwang.",
     19, 0, 0),
    ("probe-handwerk.de", "Probe Handwerk – Meisterbetrieb", "crafts", "b2c", 0, 0.78,
     "Probe Handwerk GmbH", "GmbH",
     "Meisterbetrieb für Innenausbau und Renovierung mit regionalem Einsatzgebiet.",
     27, 0, 0),
    ("testfahrrad.de", "Testfahrrad – E-Bikes zur Probefahrt", "mobility", "b2c", 1, 0.82,
     "Testfahrrad UG", "UG",
     "Fahrradladen mit E-Bike-Perspektive, Probefahrten und Service vor Ort.",
     34, 0, 0),
    ("beispielpraxis.de", "Beispielpraxis – Physiotherapie", "health", "b2c", 0, 0.79,
     "Beispielpraxis GmbH", "GmbH",
     "Physiotherapie-Praxis mit Terminbuchung und Hausbesuchen.",
     44, 0, 0),
    ("musterfinanz.de", "Muster Finanz – Baufinanzierung", "finance", "b2c", 0, 0.72,
     "Muster Finanz GmbH", "GmbH",
     "Unabhängige Beratung rund um Baufinanzierung und Anschlussfinanzierung.",
     52, 0, 0),
    ("demo-lernportal.de", "Demo Lernportal – Mathe & Deutsch", "education", "b2c", 1, 0.84,
     "Demo Lernportal GmbH", "GmbH",
     "Online-Lernportal für Grundschulkinder mit Übungsaufgaben und Elternbereich.",
     61, 0, 0),
    ("musterkueche.de", "Muster Küche & Wohnen", "retail", "b2c", 1, 0.80,
     "Muster Küche GmbH", "GmbH",
     "Küchenstudio mit Planung, Aufbau und eigenem Ausstellungsraum.",
     70, 0, 0),
    ("probeback.de", "Probe Back – Sauerteig aus der Region", "food", "b2c", 1, 0.87,
     "Probe Back GmbH", "GmbH",
     "Bäckerei mit Sauerteig-Broten, Hofverkauf und regionalen Zutaten.",
     83, 0, 0),
    ("demo-agentur.de", "Demo Agentur – Web & Kampagnen", "services", "b2b", 0, 0.69,
     "Demo Agentur GbR", "GbR",
     "Kleine Agentur für Webseiten, Kampagnen und laufende Betreuung.",
     96, 0, 0),
    ("musterfoto.de", "Muster Foto – Porträts & Reportagen", "media", "b2c", 0, 0.64,
     "Muster Foto GmbH", "GmbH",
     "Fotostudio für Porträts, Hochzeiten und lokale Reportagen.",
     120, 0, 0),
    ("beispiel-energie.de", "Beispiel Energie – Stromtarife vergleichen", "energy", "b2c", 0, 0.58,
     "Beispiel Energie GmbH", "GmbH",
     "Vergleichsportal für Strom- und Gastarife mit Wechselservice.",
     168, 0, 0),
    ("testgarten.de", "Testgarten – Gartengestaltung", "services", "b2c", 1, 0.75,
     "Testgarten GmbH", "GmbH",
     "Garten- und Landschaftsbau mit Pflegeverträgen.",
     240, 0, 0),
    ("muster-markt.de", "Muster Markt – Regional einkaufen", "retail", "b2c", 0, 0.51,
     "Muster Markt GmbH", "GmbH",
     "Regionale Produkte und Hofläden im Überblick.",
     300, 0, 0),
    # Geparkte Domain ohne Inhalt
    ("geparkt-demo.de", None, None, None, None, None, None, None, None, 48, 1, 0),
    # Noch ohne Klassifikation (Abruf fertig, Einordnung offen)
    ("neu-entdeckt.de", "Neu entdeckt – bald mehr", None, None, None, None, None, None,
     None, 1, 0, 0),
    # Noch ohne Abruf (Warteschlange)
    ("frisch-registriert.de", None, None, None, None, None, None, None, None, 0.5, 0, 1),
    ("wartet-auf-abruf.de", None, None, None, None, None, None, None, None, 0.2, 0, 1),
]


def main() -> None:
    db_path = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/domainradar-demo.db")
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(db_path) + suffix)
        if candidate.exists():
            candidate.unlink()
    db = Database(db_path)
    db.insert_domains(
        [
            {"domain": d[0], "first_seen": iso_ago(hours=d[9]), "log_name": "demo"}
            for d in DEMO
        ]
    )
    for d in DEMO:
        (
            domain, title, category, segment, product, confidence, company,
            legal_form, summary, _age, parked, pending_fetch,
        ) = d
        if pending_fetch:
            continue
        db.update_fetch(
            domain,
            title=title,
            meta_description=summary if not parked else None,
            lang="de",
            text_len=0 if parked else 2400,
            page_hash=f"demo-{domain}",
            is_parked=parked,
            http_status=200,
            final_url=f"https://{domain}/",
        )
        if category:
            db.update_classification(
                domain,
                category=category,
                segment=segment,
                business_type="product" if product else "service",
                sells_own_product=product,
                confidence=confidence,
                summary_de=summary,
                company_name=company,
                legal_form=legal_form,
                classify_provider="fallback",
                classify_model="regelbasiert",
            )
    db.add_change("mustersolar.de", "title", "Titel geändert: „Muster Solar“ → „Muster Solar – Photovoltaik & Speicher“")
    db.add_change("mustersolar.de", "new", "Neu beobachtet")
    db.add_change("beispielcloud.de", "content", "Neue Unterseite /preise erkannt")
    db.add_change("demo-waermepumpe.de", "new", "Neu beobachtet")
    db.close()
    print(f"Demo-Datenbank: {db_path} ({len(DEMO)} Domains)")


if __name__ == "__main__":
    main()
