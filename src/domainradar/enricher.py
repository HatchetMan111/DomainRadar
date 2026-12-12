"""DomainRadar – Webseiten lesen und einordnen.

Was hier passiert, ist bewusst schmal gehalten:

1. `GET http→https://<domain>`, Redirects verfolgen, max. 2 MB
2. Titel, Meta-Description, Sprache, Textmenge, Links auf Impressum
3. **Parking-Erkennung** – bevor ein LLM Geld kostet
4. Ergebnis in `domains` schreiben

Verbesserungen in v0.2:
- TLS-Verifikation standardmäßig AN (mit Opt-out via DOMAINRADAR_INSECURE_TLS=1)
- Kein rekursiver Fallback ohne Backoff, sondern max. 1 Retry mit Pause
- User-Agent konfigurierbar
"""

from __future__ import annotations

import logging
import os
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from .db import Database

log = logging.getLogger("domainradar.enricher")

USER_AGENT = os.environ.get(
    "DOMAINRADAR_USER_AGENT",
    "Mozilla/5.0 (compatible; DomainRadar/0.2; +local research bot) Python-urllib/3",
)
MAX_BYTES = 2_000_000
TIMEOUT = int(os.environ.get("DOMAINRADAR_ENRICH_TIMEOUT", "10"))
# TLS-Verifikation: default AN. Nur mit explizitem Opt-out deaktivieren.
INSECURE_TLS = os.environ.get("DOMAINRADAR_INSECURE_TLS", "0") == "1"
MAX_RETRIES = 1
RETRY_DELAY = 1.0

# Marker für geparkte Domains: Domain-Händler, Baukästen, Halterungen.
PARKING_MARKERS = (
    "domain is for sale",
    "domain zum verkauf",
    "domain zu verkaufen",
    "diese domain steht zum verkauf",
    "buy this domain",
    "powered by sedo",
    "powered by afternic",
    "domain parking",
    "parkingcrew",
    "bodis",
    "dan.com",
    "this domain is registered",
    "diese domain ist registriert",
    "default web site page",
    "web server's default page",
    "apache2 debian default page",
    "nginx welcome page",
    "coming soon",
    "demnächst verfügbar",
    "in construction",
    "im aufbau",
    "domainpark",
    "bitte den rasen nicht betreten",
    "diese domain wurde geparkt",
    "keinem server oder webhosting zugewiesen",
)

# Zweite Klasse: nur gegen den sichtbaren Text prüfen.
PARKING_MARKERS_TEXTONLY = (
    "undef",
    "diese domain kaufen",
    "domain registrieren",
    "jetzt sichern",
)

IMPRESSUM_HINTS = re.compile(
    r"(impressum|anbieterkennzeichnung|about\s*us|über\s*uns|kontakt)", re.I
)
PRICING_HINTS = re.compile(r"(preis|pricing|tarif|abo|subscription)", re.I)
LOGIN_HINTS = re.compile(r"(login|anmelden|sign\s*in|konto|account)", re.I)

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_DESC_RE = re.compile(
    r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']', re.I | re.S
)
_DESC_RE_ALT = re.compile(
    r'<meta[^>]+content=["\'](.*?)["\'][^>]+name=["\']description["\']', re.I | re.S
)
_LANG_RE = re.compile(r'<html[^>]+lang=["\']([a-zA-Z-]+)["\']', re.I)


@dataclass
class FetchResult:
    domain: str
    ok: bool
    final_url: str = ""
    http_status: int | None = None
    title: str = ""
    meta_description: str = ""
    lang: str = ""
    text_len: int = 0
    page_hash: str = ""
    is_parked: bool = False
    parking_reason: str = ""
    links_impressum: bool = False
    hints: dict[str, bool] = field(default_factory=dict)
    error: str = ""
    # Seitentext-Auszug fuer die Klassifikation (max. 8000 Zeichen)
    text: str = ""


def _strip_tags(html: str) -> str:
    text = re.sub(r"<script.*?</script>", " ", html, flags=re.I | re.S)
    text = re.sub(r"<style.*?</style>", " ", text, flags=re.I | re.S)
    text = _TAG_RE.sub(" ", text)
    text = _unescape(text)
    return _WS_RE.sub(" ", text).strip()


def _unescape(text: str) -> str:
    import html as html_mod

    return html_mod.unescape(text)


def _first(patterns, html: str) -> str:
    for pat in patterns:
        m = pat.search(html)
        if m:
            return _WS_RE.sub(" ", _strip_tags(m.group(1))).strip()
    return ""


def detect_parking(html_lower: str, text: str, text_len: int) -> str:
    """Leerstring, wenn nicht geparkt – sonst der auslösende Marker."""
    if text_len < 200:
        return "leer" if text_len < 50 else "sehr wenig Text"

    text_lower = text.lower()

    for marker in PARKING_MARKERS:
        if marker in html_lower:
            return marker
    for marker in PARKING_MARKERS_TEXTONLY:
        if marker in text_lower:
            return marker
    return ""


def _make_ssl_context() -> ssl.SSLContext:
    """SSL-Kontext: default mit Verifikation, Opt-out via Env."""
    ctx = ssl.create_default_context()
    if INSECURE_TLS:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        log.warning(
            "TLS-Verifikation ist DEAKTIVIERT (DOMAINRADAR_INSECURE_TLS=1) – "
            "nur für Tests verwenden!"
        )
    return ctx


_SSL_CTX = None


def _get_ssl_context() -> ssl.SSLContext:
    global _SSL_CTX
    if _SSL_CTX is None:
        _SSL_CTX = _make_ssl_context()
    return _SSL_CTX


def _fetch_once(url: str, timeout: int = TIMEOUT) -> tuple[int, str, str]:
    """HTTP holen. Rückgabe: (status, final_url, body)."""
    ctx = _get_ssl_context()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "de,en;q=0.5",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read(MAX_BYTES)
            charset = resp.headers.get_content_charset() or "utf-8"
            body = raw.decode(charset, errors="replace")
            return resp.status, resp.geturl(), body
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(MAX_BYTES).decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            body = ""
        return exc.code, url, body
    except (urllib.error.URLError, socket.timeout, OSError) as exc:
        raise RuntimeError(f"{type(exc).__name__}: {exc}") from exc


# ---------------------------------------------------------------- robots.txt

# Ergebnis-Cache pro Prozess: eine robots.txt pro Domain und Lauf reicht.
_ROBOTS_CACHE: dict[str, bool] = {}


def _robots_blocks_root(robots_text: str) -> bool:
    """True, wenn die robots.txt den Wurzelpfad für uns (oder alle) sperrt.

    Bewusst einfach: Gruppen werden ausgewertet, Disallow-Pfade gegen "/"
    geprüft. Wildcard-Muster in Pfaden werden nicht ausgewertet – für einen
    Wurzel-Abruf (`GET /`) sind nur Disallow-Werte relevant, die genau "/"
    oder "/*" lauten. Lieber eine Seite zu viel lesen als eine zu wenig,
    aber die offensichtlichen Totalverbote werden respektiert.
    """
    if not robots_text:
        return False

    groups: list[tuple[list[str], list[str]]] = []
    agents: list[str] = []
    disallows: list[str] = []
    seen_rule = False

    for raw_line in robots_text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, _, value = line.partition(":")
        field = field.strip().lower()
        value = value.strip()
        if field == "user-agent":
            if seen_rule:
                groups.append((agents, disallows))
                agents, disallows, seen_rule = [], [], False
            agents.append(value.lower())
        elif field == "disallow":
            seen_rule = True
            disallows.append(value)
        elif field == "allow":
            seen_rule = True

    groups.append((agents, disallows))

    # Spezifischste Gruppe gewinnt: eine Gruppe für unseren Agenten schlägt
    # die "*"-Gruppe. Innerhalb der gewählten Klasse genügt ein Treffer.
    specific = [g for g in groups if any("domainradar" in a for a in g[0])]
    starred = [g for g in groups if "*" in g[0]]
    for group_agents, group_disallows in (specific or starred):
        if any(p in ("/", "/*") for p in group_disallows):
            return True
    return False


def _is_disallowed_by_robots(domain: str, *, timeout: int = TIMEOUT) -> bool:
    """robots.txt laden (https, dann http) und prüfen, ob "/" gesperrt ist."""
    if domain in _ROBOTS_CACHE:
        return _ROBOTS_CACHE[domain]

    blocked = False
    for scheme in ("https", "http"):
        try:
            _, _, body = _fetch_once(f"{scheme}://{domain}/robots.txt", timeout=timeout)
        except RuntimeError:
            continue
        blocked = _robots_blocks_root(body)
        break
    _ROBOTS_CACHE[domain] = blocked
    return blocked


def fetch_domain(
    domain: str,
    *,
    try_https: bool = True,
    timeout: int = TIMEOUT,
    respect_robots: bool = True,
) -> FetchResult:
    """Eine Domain lesen und auswerten.

    Bei Netzwerkfehlern einmal mit dem anderen Schema wiederholen
    (https→http oder http→https), mit kurzer Pause dazwischen.
    `respect_robots` prüft vorab die robots.txt.
    """
    result = FetchResult(domain=domain, ok=False)

    if respect_robots and _is_disallowed_by_robots(domain, timeout=timeout):
        result.error = "robots.txt verbietet den Zugriff"
        return result

    scheme = "https" if try_https else "http"
    url = f"{scheme}://{domain}/"
    try:
        status, final_url, body = _fetch_once(url, timeout=timeout)
    except RuntimeError as exc:
        # Einmal mit dem anderen Schema versuchen, mit kurzer Pause
        if try_https:
            time.sleep(RETRY_DELAY)
            return fetch_domain(domain, try_https=False, timeout=timeout, respect_robots=respect_robots)
        result.error = str(exc)
        return result

    if status in (401, 403):
        result.error = f"HTTP {status} (Zugang verweigert)"
        result.http_status = status
        result.final_url = final_url
        return result

    if status >= 500:
        result.error = f"HTTP {status}"
        result.http_status = status
        return result

    html_lower = body.lower()
    text = _strip_tags(body)
    text_len = len(text)
    title = _first((_TITLE_RE,), body)

    parking = detect_parking(html_lower, text, text_len)
    if parking:
        result.is_parked = True
        result.parking_reason = parking
        result.http_status = status
        result.final_url = final_url
        result.ok = True
        return result

    import hashlib

    result.ok = True
    result.http_status = status
    result.final_url = final_url
    result.title = title[:300]
    result.meta_description = _first((_DESC_RE, _DESC_RE_ALT), body)[:500]
    lang_match = _LANG_RE.search(body)
    result.lang = (lang_match.group(1)[:20] if lang_match else "").lower()
    result.text_len = text_len
    result.text = text[:8000]
    result.page_hash = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
    result.links_impressum = bool(IMPRESSUM_HINTS.search(html_lower))
    result.hints = {
        "impressum": result.links_impressum,
        "pricing": bool(PRICING_HINTS.search(html_lower)),
        "login": bool(LOGIN_HINTS.search(html_lower)),
    }
    return result


def enrich_one(
    db: Database,
    domain: str,
    *,
    timeout: int = TIMEOUT,
    respect_robots: bool = True,
) -> FetchResult:
    """Eine Domain holen und in die DB schreiben."""
    result = fetch_domain(domain, timeout=timeout, respect_robots=respect_robots)
    if result.ok:
        db.update_fetch(
            domain,
            is_parked=1 if result.is_parked else 0,
            http_status=result.http_status,
            final_url=result.final_url,
            title=result.title,
            meta_description=result.meta_description,
            lang=result.lang,
            page_hash=result.page_hash,
            text_len=result.text_len,
            fetch_error=None,
        )
        # Seitentext für die Klassifikation behalten – Titel und Meta allein
        # sind dafür zu dünn.
        if result.text and not result.is_parked:
            db.cache_page(domain, result.text)
    else:
        db.update_fetch(domain, fetch_error=result.error, http_status=result.http_status)
    return result


def run_once(
    db: Database,
    *,
    limit: int | None = None,
    verbose: bool = False,
) -> dict:
    """Alle offenen Domains bis zum Limit lesen."""
    from . import config

    settings = config.load(db)
    if limit is None:
        limit = int(settings.get("enrich_batch", 100) or 100)
    timeout = int(settings.get("enrich_timeout", 10) or 10)
    respect_robots = int(settings.get("respect_robots", 1) or 0) == 1
    domains = db.domains_without_fetch(limit=limit)
    stats = {"attempted": 0, "ok": 0, "parked": 0, "failed": 0}
    for domain in domains:
        stats["attempted"] += 1
        res = enrich_one(db, domain, timeout=timeout, respect_robots=respect_robots)
        if res.ok and res.is_parked:
            stats["parked"] += 1
        elif res.ok:
            stats["ok"] += 1
        else:
            stats["failed"] += 1
        if verbose:
            log.info(
                "%s: %s%s",
                domain,
                "geparkt" if res.is_parked else ("ok" if res.ok else "FEHLER"),
                f" ({res.parking_reason})" if res.is_parked else "",
            )
    return stats


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(
        prog="domainradar.enrich",
        description="Offene Domains lesen und Attribute in die Datenbank schreiben",
    )
    ap.add_argument(
        "--db",
        default=os.environ.get("DOMAINRADAR_DB", "/opt/domainradar/data/domainradar.db"),
    )
    ap.add_argument("--limit", type=int, default=None,
                    help="Domains pro Lauf (Standard: enrich_batch aus der Konfiguration)")
    ap.add_argument("--verbose", "-v", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    db = Database(args.db)
    try:
        stats = run_once(db, limit=args.limit, verbose=args.verbose)
    finally:
        db.close()
    print(
        f"{stats['attempted']} versucht · {stats['ok']} ok · "
        f"{stats['parked']} geparkt · {stats['failed']} fehlerhaft"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
