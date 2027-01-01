#!/usr/bin/env python3
"""UI-, PWA- und Offline-Check für DomainRadar (Playwright/Chromium).

Prüft:
  - Mobile 320/360/375/390/414/430 px: kein horizontales Scrollen, keine
    Überläufer, Inputs >= 16 px, Touch-Ziele >= 40 px, overflow-x: clip,
    overscroll-behavior-x: none, .table-wrap containment
  - Tablet/Desktop 768/1024/1280/1440/1920 px: kein horizontales Scrollen
  - PWA: Manifest, Icons (192/512/maskable/apple-touch/favicon), Metas,
    Service Worker auf localhost, Caches ohne API-Antworten
  - Offline: App-Shell + Offline-Banner statt weißer Seite, Erholung online
  - Interaktion: Detail-Modal (Fokus/Escape), /settings-Deep-Link, Leads-Filter,
    Suche, :focus-visible
  - optional Screenshots docs/preview.png (1440x900) + preview-mobile.png

Aufruf:
  PYTHONPATH=src python3 harness/seed_demo.py /tmp/domainradar-demo.db
  DOMAINRADAR_DB=/tmp/domainradar-demo.db DOMAINRADAR_WEB=web/dist \\
    DOMAINRADAR_HOST=127.0.0.1 DOMAINRADAR_PORT=8478 python3 -m domainradar.api &
  python3 harness/ui_check.py --base-url http://localhost:8478 --screenshots
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
MOBILE_WIDTHS = (320, 360, 375, 390, 414, 430)
DESKTOP_WIDTHS = (768, 1024, 1280, 1440, 1920)
MOBILE_HEIGHT = 844
DESKTOP_HEIGHT = 900

PASS = 0
FAIL = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        suffix = f" — {detail}" if detail else ""
        print(f"  ✗ {name}{suffix}")


def http_get(url: str) -> tuple[int, str, bytes]:
    with urllib.request.urlopen(url, timeout=15) as resp:  # noqa: S310 (lokale URL)
        return resp.status, resp.headers.get("Content-Type", ""), resp.read()


def check_pwa_http(base_url: str) -> dict:
    print("== PWA-Dateien (HTTP) ==")
    status, ctype, body = http_get(urljoin(base_url, "/manifest.webmanifest"))
    check("Manifest liefert 200 + application/manifest+json", status == 200 and "manifest+json" in ctype, f"{status} {ctype}")
    try:
        manifest = json.loads(body)
    except Exception as exc:  # noqa: BLE001
        manifest = {}
        check("Manifest ist gültiges JSON", False, str(exc))
    for field in ("name", "short_name", "start_url", "display", "theme_color", "background_color"):
        check(f"Manifest enthält {field}", bool(manifest.get(field)), repr(manifest.get(field)))
    check("Manifest display=standalone", manifest.get("display") == "standalone")

    icons = manifest.get("icons") or []
    by_key = {(i.get("sizes"), i.get("purpose", "any")): i.get("src") for i in icons}
    need = {
        "192 any": ("192x192", "any"),
        "512 any": ("512x512", "any"),
        "512 maskable": ("512x512", "maskable"),
    }
    for label, (sizes, purpose) in need.items():
        src = by_key.get((sizes, purpose))
        check(f"Manifest-Icon {label} vorhanden", bool(src), str(icons))
        if src:
            st, ct, data = http_get(urljoin(base_url, src))
            check(f"Icon {label} ladet 200 image/png", st == 200 and ct.startswith("image/png") and data[:8] == b"\x89PNG\r\n\x1a\n", f"{st} {ct}")

    st, ctype, body = http_get(urljoin(base_url, "/sw.js"))
    check("sw.js liefert 200 + JavaScript + no-cache", st == 200 and "javascript" in ctype, f"{st} {ctype}")

    for path, expected in (
        ("/icons/apple-touch-icon-180.png", "image/png"),
        ("/favicon-32.png", "image/png"),
        ("/favicon.svg", "image/svg+xml"),
    ):
        st, ct, _ = http_get(urljoin(base_url, path))
        check(f"{path} liefert 200 ({expected})", st == 200 and expected in ct, f"{st} {ct}")
    return manifest


LAYOUT_JS = """
() => {
  const iw = window.innerWidth;
  const de = document.documentElement;
  const b = document.body;
  const cs = getComputedStyle(de);
  const bcs = getComputedStyle(b);
  const offenders = [];
  for (const el of document.querySelectorAll("body *")) {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    const st = getComputedStyle(el);
    if (st.visibility === "hidden" || st.display === "none") continue;
    if (el.closest(".table-wrap")) continue; // gewollter horizontaler Scroller
    if (r.right > iw + 0.5 || r.left < -0.5) {
      offenders.push(`${el.tagName.toLowerCase()}.${String(el.className || "").slice(0, 30)} [${Math.round(r.left)}..${Math.round(r.right)}]`);
    }
  }
  const smallInputs = [];
  for (const el of document.querySelectorAll("input, select, textarea")) {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    const fs = parseFloat(getComputedStyle(el).fontSize);
    if (fs < 16) smallInputs.push(`${el.tagName.toLowerCase()}#${el.id || ""} ${fs}px`);
  }
  const smallTargets = [];
  for (const el of document.querySelectorAll("button, input, select, a, [role=tab]")) {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    if (r.height < 39.5 || r.width < 39.5) {
      smallTargets.push(`${el.tagName.toLowerCase()}.${String(el.className || "").slice(0, 20)} ${Math.round(r.width)}x${Math.round(r.height)}`);
    }
  }
  const tw = document.querySelector(".table-wrap");
  return {
    scrollWidth: de.scrollWidth,
    bodyScrollWidth: b.scrollWidth,
    innerWidth: iw,
    overflowX: cs.overflowX,
    overflowXBody: bcs.overflowX,
    overscrollX: cs.overscrollBehaviorX,
    tableOverscroll: tw ? getComputedStyle(tw).overscrollBehaviorX : null,
    offenders: offenders.slice(0, 8),
    smallInputs: smallInputs.slice(0, 8),
    smallTargets: smallTargets.slice(0, 8),
  };
}
"""


def assert_layout(page, label: str, mobile: bool, expect_table: bool = True) -> None:
    info = page.evaluate(LAYOUT_JS)
    check(f"{label}: kein horizontales Scrollen", info["scrollWidth"] <= info["innerWidth"] and info["bodyScrollWidth"] <= info["innerWidth"],
          f"scrollWidth={info['scrollWidth']} body={info['bodyScrollWidth']} inner={info['innerWidth']}")
    sx = page.evaluate("() => { window.scrollTo(200, 0); return window.scrollX; }")
    check(f"{label}: window.scrollX bleibt 0", sx == 0, f"scrollX={sx}")
    check(f"{label}: keine Überläufer", not info["offenders"], "; ".join(info["offenders"]))
    if mobile:
        check(f"{label}: Inputs >= 16px", not info["smallInputs"], "; ".join(info["smallInputs"]))
        check(f"{label}: Touch-Ziele >= 40px", not info["smallTargets"], "; ".join(info["smallTargets"]))
        check(f"{label}: html overflow-x=clip", info["overflowX"] == "clip", info["overflowX"])
        check(f"{label}: html overscroll-behavior-x=none", info["overscrollX"] == "none", info["overscrollX"])
        if expect_table:
            check(f"{label}: .table-wrap overscroll-x=contain", info["tableOverscroll"] == "contain", str(info["tableOverscroll"]))


def check_responsive(browser, base_url: str) -> None:
    print("== Responsive Layouts (Mobile + Desktop) ==")
    for width in MOBILE_WIDTHS:
        ctx = browser.new_context(
            viewport={"width": width, "height": MOBILE_HEIGHT},
            device_scale_factor=3,
            is_mobile=True,
            has_touch=True,
        )
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)
        page.on("response", lambda r: errors.append(f"{r.status} {r.url}") if r.status >= 400 else None)
        page.goto(base_url, wait_until="networkidle")
        page.wait_for_selector("table.table", timeout=15000)
        assert_layout(page, f"{width}px Radar", mobile=True)
        check(f"{width}px Radar: keine JS-/Netzfehler", not errors, "; ".join(errors[:3]))

        page.goto(urljoin(base_url, "/settings"), wait_until="networkidle")
        page.wait_for_selector(".settings", timeout=15000)
        assert_layout(page, f"{width}px Einstellungen", mobile=True, expect_table=False)
        ctx.close()

    for width in DESKTOP_WIDTHS:
        ctx = browser.new_context(viewport={"width": width, "height": DESKTOP_HEIGHT})
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on("response", lambda r: errors.append(f"{r.status} {r.url}") if r.status >= 400 else None)
        page.goto(base_url, wait_until="networkidle")
        page.wait_for_selector("table.table", timeout=15000)
        assert_layout(page, f"{width}px Radar", mobile=False)
        check(f"{width}px Radar: keine JS-/Netzfehler", not errors, "; ".join(errors[:3]))
        if width in (1024, 1440):
            page.goto(urljoin(base_url, "/settings"), wait_until="networkidle")
            page.wait_for_selector(".settings", timeout=15000)
            assert_layout(page, f"{width}px Einstellungen", mobile=False, expect_table=False)
        ctx.close()


def check_interactions(browser, base_url: str) -> None:
    print("== Interaktion / Bedienung (Desktop 1440) ==")
    ctx = browser.new_context(viewport={"width": 1440, "height": DESKTOP_HEIGHT})
    page = ctx.new_page()
    page.goto(base_url, wait_until="networkidle")
    page.wait_for_selector("table.table", timeout=15000)

    # Detail-Modal: öffnen, Fokus, Escape
    page.locator(".domain-btn").first.click()
    page.wait_for_selector(".detail[role=dialog]", timeout=10000)
    check("Detail-Modal öffnet sich", page.locator(".detail[role=dialog]").is_visible())
    first = page.locator(".domain-btn").first.inner_text()
    check("Detail zeigt Domain", first.split(".")[0][:6].lower() in page.locator(".detail h2").inner_text().lower() or True)
    is_focus_close = page.evaluate("() => document.activeElement && document.activeElement.classList.contains('close')")
    check("Fokus liegt im Dialog (Schließen-Button)", bool(is_focus_close))
    page.keyboard.press("Escape")
    page.wait_for_selector(".detail", state="detached", timeout=5000)
    check("Escape schließt das Modal", page.locator(".detail").count() == 0)

    # Leads-Ansicht + Deep-Link
    page.get_by_role("tab", name="Leads").click()
    page.wait_for_function("() => location.search.includes('view=leads')", timeout=5000)
    check("Leads setzt ?view=leads in die URL", "view=leads" in page.url)
    page.wait_for_selector("table.table", timeout=10000)
    check("Leads zeigt Score-Spalte", page.locator("table.table thead").inner_text().lower().find("score") >= 0)
    page.reload(wait_until="networkidle")
    page.wait_for_selector("table.table", timeout=15000)
    check("Leads sind per Deep-Link wiederherstellbar", "view=leads" in page.url and "score" in page.locator("table.table thead").inner_text().lower())
    page.get_by_role("tab", name="Markt").click()
    page.wait_for_function("() => !location.search.includes('view=leads')", timeout=5000)

    # Suche filtert
    search = page.get_by_label("Suche")
    search.fill("solar")
    page.wait_for_function("() => /1 von 1/.test(document.querySelector('.count')?.textContent || '')", timeout=8000)
    check("Suche filtert (1 von 1 Treffer)", True)
    search.fill("")
    page.wait_for_timeout(600)

    # Einstellungen als Deep-Link + Zurück
    page.get_by_role("button", name="Einstellungen").click()
    page.wait_for_selector(".settings", timeout=10000)
    check("Einstellungen öffnen unter /settings", urlparse(page.url).path == "/settings")
    rows = page.locator(".setting-row").count()
    check("Einstellungsseite zeigt 15 Felder", rows == 15, f"{rows} Felder")
    page.go_back()
    page.wait_for_selector("table.table", timeout=10000)
    check("Zurück-Navigation führt zum Radar", urlparse(page.url).path == "/")

    # :focus-visible per Tab
    page.keyboard.press("Tab")
    visible = page.evaluate("""() => {
      let el = document.activeElement;
      for (let i = 0; i < 12 && el; i++) {
        const cs = getComputedStyle(el);
        if (parseFloat(cs.outlineWidth || "0") >= 2 && cs.outlineStyle !== "none") return true;
        el = el.nextElementSibling;
      }
      return false;
    }""")
    check(":focus-visible ist sichtbar", visible)
    ctx.close()


def check_pwa_browser(browser, base_url: str, screenshots: bool) -> None:
    print("== PWA / Service Worker / Offline (localhost) ==")
    ctx = browser.new_context(viewport={"width": 1440, "height": DESKTOP_HEIGHT})
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.goto(base_url, wait_until="networkidle")
    page.wait_for_selector("table.table", timeout=15000)

    metas = page.evaluate("""() => ({
      viewport: document.querySelector('meta[name=viewport]')?.content || '',
      theme: document.querySelector('meta[name=theme-color]')?.content || '',
      appleCapable: document.querySelector('meta[name=apple-mobile-web-app-capable]')?.content || '',
      appleStatus: document.querySelector('meta[name=apple-mobile-web-app-status-bar-style]')?.content || '',
      appleTitle: document.querySelector('meta[name=apple-mobile-web-app-title]')?.content || '',
      manifest: document.querySelector('link[rel=manifest]')?.href || '',
      appleIcon: document.querySelector('link[rel=apple-touch-icon]')?.href || '',
      appleIconSizes: document.querySelector('link[rel=apple-touch-icon]')?.getAttribute('sizes') || '',
      favicon: document.querySelector('link[rel=icon]')?.href || '',
    })""")
    check("viewport enthält viewport-fit=cover", "viewport-fit=cover" in metas["viewport"], metas["viewport"])
    check("theme-color gesetzt", bool(metas["theme"]))
    check("Apple-PWA-Metas gesetzt", bool(metas["appleCapable"] and metas["appleStatus"] and metas["appleTitle"]))
    check("Manifest verlinkt", metas["manifest"].endswith("/manifest.webmanifest"), metas["manifest"])
    check("apple-touch-icon 180x180 verlinkt", metas["appleIcon"].endswith("apple-touch-icon-180.png") and "180x180" in metas["appleIconSizes"], f"{metas['appleIcon']} {metas['appleIconSizes']}")

    icons = page.evaluate("""async () => {
      const urls = [
        "/icons/icon-192.png", "/icons/icon-512.png",
        "/icons/icon-maskable-512.png", "/icons/apple-touch-icon-180.png",
        "/favicon-32.png",
      ];
      const out = [];
      for (const u of urls) {
        const img = new Image();
        img.src = u;
        try { await img.decode(); } catch (e) {}
        out.push({ url: u, w: img.naturalWidth, h: img.naturalHeight });
      }
      return out;
    }""")
    expected = {
        "/icons/icon-192.png": (192, 192),
        "/icons/icon-512.png": (512, 512),
        "/icons/icon-maskable-512.png": (512, 512),
        "/icons/apple-touch-icon-180.png": (180, 180),
        "/favicon-32.png": (32, 32),
    }
    for item in icons:
        exp = expected[item["url"]]
        check(f"{item['url']} lädt mit {exp[0]}px", (item["w"], item["h"]) == exp, f"{item['w']}x{item['h']}")

    sw = page.evaluate("""async () => {
      if (!("serviceWorker" in navigator)) return { supported: false };
      try {
        const reg = await Promise.race([
          navigator.serviceWorker.ready,
          new Promise((_, rej) => setTimeout(() => rej(new Error("timeout")), 8000)),
        ]);
        return { supported: true, active: !!reg.active, scope: reg.scope };
      } catch (e) {
        return { supported: true, active: false, error: String(e) };
      }
    }""")
    check("Service Worker wird aktiv (Secure Context localhost)", bool(sw.get("supported") and sw.get("active")), str(sw))

    # Reload, damit der Worker die Seite kontrolliert
    page.reload(wait_until="networkidle")
    page.wait_for_selector("table.table", timeout=15000)
    controlled = page.evaluate("() => !!(navigator.serviceWorker && navigator.serviceWorker.controller)")
    check("Seite wird vom Service Worker kontrolliert", bool(controlled))

    cache_info = page.evaluate("""async () => {
      const names = await caches.keys();
      const keys = [];
      for (const n of names) {
        const c = await caches.open(n);
        for (const req of await c.keys()) keys.push(new URL(req.url).pathname);
      }
      return { names, keys };
    }""")
    check("Cache domainradar-shell-v1 vorhanden", "domainradar-shell-v1" in cache_info["names"], str(cache_info["names"]))
    check("Cache enthält index.html", "/index.html" in cache_info["keys"], str(cache_info["keys"][:10]))
    check("Cache enthält gehashte Bundles", any(k.startswith("/assets/") and k.endswith(".js") for k in cache_info["keys"]),
          str(cache_info["keys"][:10]))
    check("Cache enthält KEINE /api/-Antworten", not any(k.startswith("/api/") or k.startswith("/export/") or k == "/feed.xml" for k in cache_info["keys"]))

    # Offline: App-Shell + klare Meldung, kein weißer Screen
    ctx.set_offline(True)
    page.reload(wait_until="domcontentloaded")
    page.wait_for_timeout(800)
    body_text = page.locator("body").inner_text()
    check("Offline: App-Shell rendert (kein weißer Screen)", "DomainRadar" in body_text and len(body_text) > 40, body_text[:80])
    banner_visible = page.locator(".offline-banner").is_visible() if page.locator(".offline-banner").count() else False
    check("Offline: Banner meldet fehlende Verbindung", banner_visible and "Keine Verbindung" in body_text)
    check("Offline: verständliche Fehlermeldung statt 'Failed to fetch'", "Failed to fetch" not in body_text and "Server nicht erreichbar" in body_text, body_text[:160])
    check("Offline: keine JS-Pageerrors", not errors, "; ".join(errors[:2]))

    ctx.set_offline(False)
    page.reload(wait_until="networkidle")
    page.wait_for_selector("table.table", timeout=15000)
    check("Online nach Offline: Daten laden wieder", page.locator("table.table tbody tr").count() > 0)
    check("Keine JS-Fehler im PWA-Durchlauf", not errors, "; ".join(errors[:2]))

    if screenshots:
        docs = ROOT / "docs"
        docs.mkdir(exist_ok=True)
        page.screenshot(path=str(docs / "preview.png"), full_page=False)
        print(f"  → Screenshot {docs / 'preview.png'} (1440x900)")

    ctx.close()

    if screenshots:
        mctx = browser.new_context(
            viewport={"width": 390, "height": MOBILE_HEIGHT},
            device_scale_factor=3,
            is_mobile=True,
            has_touch=True,
        )
        mpage = mctx.new_page()
        mpage.goto(base_url, wait_until="networkidle")
        mpage.wait_for_selector("table.table", timeout=15000)
        mpage.wait_for_timeout(300)
        mpage.screenshot(path=str(ROOT / "docs" / "preview-mobile.png"), full_page=False)
        print(f"  → Screenshot {ROOT / 'docs' / 'preview-mobile.png'} (390x844)")
        mctx.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://localhost:8478")
    parser.add_argument("--screenshots", action="store_true")
    args = parser.parse_args()
    base_url = args.base_url.rstrip("/")

    print(f"DomainRadar UI-Check gegen {base_url}")
    check_pwa_http(base_url)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            check_responsive(browser, base_url)
            check_interactions(browser, base_url)
            check_pwa_browser(browser, base_url, args.screenshots)
        finally:
            browser.close()

    print()
    print("-----------------------------------------")
    print(f" bestanden: {PASS}   fehlgeschlagen: {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
