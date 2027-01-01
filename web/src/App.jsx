import { Component, useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Loader2,
  Radar,
  RefreshCw,
  Search,
  Settings as SettingsIcon,
  WifiOff,
} from "lucide-react";
import { api } from "./api.js";
import DomainTable from "./DomainTable.jsx";
import DomainDetail from "./DomainDetail.jsx";
import Settings from "./Settings.jsx";

// Error Boundary: fängt Render-Fehler ab, damit die UI nicht weiß bleibt.
class ErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }
  static getDerivedStateFromError(error) {
    return { error };
  }
  componentDidCatch(error, info) {
    console.error("UI-Fehler:", error, info.componentStack);
  }
  render() {
    if (this.state.error) {
      return (
        <div className="error" style={{ margin: "40px auto", maxWidth: 600 }} role="alert">
          <AlertTriangle size={16} aria-hidden="true" />
          <span>
            <strong>Etwas ist schiefgelaufen.</strong>{" "}
            {String(this.state.error.message || this.state.error)}
          </span>
          <button className="linklike" onClick={() => this.setState({ error: null })}>
            Erneut versuchen
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

const PAGE_SIZE = 200;

function viewFromUrl() {
  try {
    return new URLSearchParams(window.location.search).get("view") === "leads"
      ? "leads"
      : "market";
  } catch {
    return "market";
  }
}

function pageFromUrl() {
  return window.location.pathname.startsWith("/settings") ? "settings" : "radar";
}

export default function App() {
  // Direkter Einstieg auf /settings (z. B. Lesezeichen) respektieren
  const [page, setPage] = useState(pageFromUrl);
  const [view, setView] = useState(viewFromUrl);
  const [rows, setRows] = useState([]);
  const [stats, setStats] = useState(null);
  const [categories, setCategories] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [q, setQ] = useState("");
  const [category, setCategory] = useState("");
  const [sort, setSort] = useState(() => (viewFromUrl() === "leads" ? "leadscore" : "newest"));
  const [detail, setDetail] = useState(null);
  const [runBusy, setRunBusy] = useState(false);
  const [runMsg, setRunMsg] = useState("");
  const [days, setDays] = useState(null);
  const [checkQ, setCheckQ] = useState("");
  const [checkBusy, setCheckBusy] = useState(false);
  const [checkMsg, setCheckMsg] = useState("");
  const [total, setTotal] = useState(0);
  const [online, setOnline] = useState(() =>
    typeof navigator === "undefined" ? true : navigator.onLine,
  );
  const requestSeq = useRef(0);
  const rowsRef = useRef([]);
  const wasOffline = useRef(false);
  useEffect(() => {
    rowsRef.current = rows;
  }, [rows]);

  useEffect(() => {
    api
      .stats()
      .then(setStats)
      .catch((e) => setError(e.message));
    api
      .categories()
      .then((r) => setCategories(r.hits || []))
      .catch(() => {});
  }, []);

  const load = useCallback(
    async (append = false) => {
      // Anfrage-Zähler gegen veraltete Antworten: schnelles Tippen erzeugt
      // mehrere Aufrufe, und eine langsame alte Antwort darf die neue nicht
      // überschreiben. Der Offset kommt aus der Ref, damit "Mehr laden"
      // nicht mit einem veralteten rows-Stand arbeitet.
      const seq = ++requestSeq.current;
      setLoading(true);
      setError("");
      try {
        const res = await api.startups({
          view,
          q: q || undefined,
          category: category || undefined,
          sort,
          days: days || undefined,
          limit: PAGE_SIZE,
          offset: append ? rowsRef.current.length : 0,
        });
        if (seq !== requestSeq.current) return; // veraltet, ignorieren
        const hits = res.hits || [];
        setRows((prev) => (append ? [...prev, ...hits] : hits));
        setTotal(res.total ?? hits.length);
      } catch (e) {
        if (seq !== requestSeq.current) return;
        setError(e.message);
        if (!append) setRows([]);
      } finally {
        if (seq === requestSeq.current) setLoading(false);
      }
    },
    [view, q, category, sort, days],
  );

  const loadMore = useCallback(() => load(true), [load]);

  // Debounce, damit Tippen keine Abfragekaskade auslöst.
  useEffect(() => {
    const t = setTimeout(load, 250);
    return () => clearTimeout(t);
  }, [load]);

  // Online/Offline-Status: Banner + automatisches Nachladen nach Verbindung
  useEffect(() => {
    const up = () => {
      setOnline(true);
      if (wasOffline.current) {
        wasOffline.current = false;
        load();
        api.stats().then(setStats).catch(() => {});
      }
    };
    const down = () => {
      wasOffline.current = true;
      setOnline(false);
    };
    window.addEventListener("online", up);
    window.addEventListener("offline", down);
    return () => {
      window.removeEventListener("online", up);
      window.removeEventListener("offline", down);
    };
  }, [load]);

  // Deep-Links: /settings und ?view=leads auch per Zurück/Vor beibehalten
  useEffect(() => {
    const onPop = () => {
      setPage(pageFromUrl());
      setView(viewFromUrl());
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const gotoPage = useCallback((next) => {
    setPage(next);
    const path = next === "settings" ? "/settings" : "/";
    const url = new URL(window.location.href);
    if (url.pathname !== path) {
      url.pathname = path;
      window.history.pushState({}, "", url.pathname + url.search);
    }
  }, []);

  const openDomain = useCallback(async (domain) => {
    setDetail({ domain, __loading: true });
    try {
      const res = await api.domain(domain);
      setDetail(res);
    } catch (e) {
      setDetail(null);
      setError(e.message);
    }
  }, []);

  // Nach dem Speichern der Einstellungen Kennzahlen/Kategorien auffrischen
  const refreshMeta = useCallback(() => {
    api.stats().then(setStats).catch(() => {});
    api.categories().then((r) => setCategories(r.hits || [])).catch(() => {});
  }, []);

  const triggerRun = useCallback(async () => {
    setRunBusy(true);
    setRunMsg("Pipeline wird gestartet …");
    try {
      const res = await api.run("all");
      setRunMsg(`Pipeline läuft (PID ${res.pid}) …`);
      const timer = setInterval(async () => {
        try {
          const st = await api.runs();
          const anyRunning = (st.runs || []).some((r) => r.running);
          if (!anyRunning) {
            clearInterval(timer);
            setRunBusy(false);
            setRunMsg("Abruf fertig – Ansicht aktualisiert.");
            load();
            api.stats().then(setStats).catch(() => {});
          }
        } catch {
          /* nächstes Intervall abwarten */
        }
      }, 5000);
    } catch (e) {
      setRunBusy(false);
      setRunMsg(`Fehler: ${e.message}`);
    }
  }, [load]);
  const checkSubmit = useCallback(async () => {
    const d = checkQ.trim();
    if (!d || checkBusy) return;
    setCheckBusy(true);
    setCheckMsg("");
    try {
      const res = await api.check(d);
      setCheckMsg(`${res.domain}: Abruf + Einordnung laufen …`);
      openDomain(res.domain);
      let tries = 0;
      const timer = setInterval(async () => {
        tries += 1;
        try {
          const det = await api.domain(res.domain);
          setDetail(det);
          if (det.classified_at || tries > 40) {
            clearInterval(timer);
            setCheckBusy(false);
            setCheckMsg(
              det.classified_at
                ? "Fertig – Details geöffnet."
                : "Abruf fertig, Klassifikation läuft noch (Timer 03:00 oder „Jetzt abrufen“).",
            );
            load();
            api.stats().then(setStats).catch(() => {});
          }
        } catch {
          /* Domain noch nicht in der DB – nächster Tick */
        }
      }, 3000);
    } catch (e) {
      setCheckBusy(false);
      setCheckMsg(`Fehler: ${e.message}`);
    }
  }, [checkQ, checkBusy, openDomain, load]);
  const totals = stats;

  const changeView = (next) => {
    setView(next);
    // Leads default auf Score, Markt auf Neueste – die Optionen unterscheiden sich
    setSort(next === "leads" ? "leadscore" : "newest");
    const url = new URL(window.location.href);
    if (next === "leads") url.searchParams.set("view", "leads");
    else url.searchParams.delete("view");
    window.history.replaceState({}, "", url.pathname + url.search);
  };

  return (
    <ErrorBoundary>
      <div className="app">
        {!online ? (
          <div className="offline-banner" role="status">
            <WifiOff size={16} aria-hidden="true" />
            <span>
              Keine Verbindung zum Server. Die Oberfläche bleibt sichtbar; Daten
              erscheinen, sobald wieder Netz da ist.
            </span>
          </div>
        ) : null}

        <header className="head">
          <div>
            <h1>
              <Radar size={24} className="brand-icon" aria-hidden="true" />
              DomainRadar
            </h1>
            <p className="sub">
              Neu beobachtete .de-Domains aus Certificate-Transparency-Logs.
              Vollständig lokal.
            </p>
          </div>

          <nav className="views" aria-label="Bereich">
            <button
              className={page === "radar" ? "tab active" : "tab"}
              onClick={() => gotoPage("radar")}
              aria-current={page === "radar"}
            >
              <Radar size={16} aria-hidden="true" />
              Radar
            </button>
            <button
              className={page === "settings" ? "tab active" : "tab"}
              onClick={() => gotoPage("settings")}
              aria-current={page === "settings"}
            >
              <SettingsIcon size={16} aria-hidden="true" />
              Einstellungen
            </button>
          </nav>
        </header>

        {page === "settings" ? (
          <Settings onSaved={refreshMeta} />
        ) : (
          <>
            <div className="views views-sub" role="tablist" aria-label="Ansicht">
              <button
                className={view === "market" ? "tab active" : "tab"}
                onClick={() => changeView("market")}
                role="tab"
                aria-selected={view === "market"}
              >
                Markt
              </button>
              <button
                className={view === "leads" ? "tab active" : "tab"}
                onClick={() => changeView("leads")}
                role="tab"
                aria-selected={view === "leads"}
              >
                Leads
              </button>
            </div>

            {totals ? (
              <section className="cards">
                <Card label="Domains gesamt" value={fmtNum(totals.total_domains)} />
                <Card label="neu (24 h)" value={fmtNum(totals.new_24h)} />
                <Card label="neu (7 Tage)" value={fmtNum(totals.new_7d)} />
                <Card label="eingeordnet" value={fmtNum(totals.classified)} />
                <Card label="mit Produkt" value={fmtNum(totals.with_product)} />
                <Card label="geparkt" value={fmtNum(totals.parked)} />
                {totals.pending_fetch > 0 ? (
                  <Card label="offen (Abruf)" value={fmtNum(totals.pending_fetch)} />
                ) : null}
                {totals.pending_classify > 0 ? (
                  <Card label="offen (Klass.)" value={fmtNum(totals.pending_classify)} />
                ) : null}
              </section>
            ) : null}

            <section className="filters">
              <input
                type="search"
                placeholder="Domain oder Titel suchen …"
                value={q}
                onChange={(e) => setQ(e.target.value)}
                className="search"
                aria-label="Suche"
              />
              <input
                type="text"
                placeholder="Adresse direkt prüfen (z. B. muster.de) …"
                value={checkQ}
                onChange={(e) => setCheckQ(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && checkSubmit()}
                className="search"
                aria-label="Domain direkt prüfen"
              />
              <button
                className="ghost"
                onClick={checkSubmit}
                disabled={checkBusy || !checkQ.trim()}
                title="Domain wird jetzt abgerufen und eingeordnet"
              >
                {checkBusy ? (
                  <Loader2 size={15} className="spin" aria-hidden="true" />
                ) : (
                  <Search size={15} aria-hidden="true" />
                )}
                {checkBusy ? "prüft …" : "Prüfen"}
              </button>
              <select
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                aria-label="Kategorie"
              >
                <option value="">Alle Kategorien</option>
                {categories.map((c) => (
                  <option key={c.category} value={c.category}>
                    {c.category} ({c.count})
                  </option>
                ))}
              </select>
              <select
                value={sort}
                onChange={(e) => setSort(e.target.value)}
                aria-label="Sortierung"
              >
                {view === "leads" ? (
                  <>
                    <option value="leadscore">Bester Lead-Score</option>
                    <option value="newest">Neueste zuerst</option>
                    <option value="oldest">Älteste zuerst</option>
                  </>
                ) : (
                  <>
                    <option value="newest">Neueste zuerst</option>
                    <option value="oldest">Älteste zuerst</option>
                    <option value="confidence">Konfidenz</option>
                  </>
                )}
              </select>
              <span className="daychips" aria-label="Zeitraum">
                {[null, 1, 7, 30].map((d) => (
                  <button
                    key={d === null ? "all" : d}
                    className={days === d ? "chip active" : "chip"}
                    onClick={() => setDays(d)}
                  >
                    {d === null ? "alle" : d === 1 ? "24 h" : `${d} Tage`}
                  </button>
                ))}
              </span>
              {checkMsg ? <span className="count">{checkMsg}</span> : null}
              <button
                className="ghost"
                onClick={triggerRun}
                disabled={runBusy}
                title="CT-Logs jetzt neu einlesen (collect → enrich → classify → changes)"
              >
                <RefreshCw size={15} className={runBusy ? "spin" : ""} aria-hidden="true" />
                {runBusy ? "läuft …" : "Jetzt abrufen"}
              </button>
              <span className="count">
                {loading && !rows.length
                  ? "lädt …"
                  : `${rows.length} von ${total} Treffer${loading ? " …" : ""}`}
              </span>
              {runMsg ? <span className="count">{runMsg}</span> : null}
            </section>

            {error ? (
              <p className="error" role="alert">
                <AlertTriangle size={16} aria-hidden="true" />
                <span>Fehler: {error}</span>
                <button className="linklike" onClick={() => load(false)}>
                  Erneut versuchen
                </button>
              </p>
            ) : null}

            <main>
              <DomainTable
                rows={rows}
                view={view}
                total={total}
                loading={loading}
                onOpen={openDomain}
              />
              {rows.length > 0 && rows.length < total ? (
                <div className="more-row">
                  <button className="ghost" onClick={loadMore} disabled={loading}>
                    {loading ? (
                      <>
                        <Loader2 size={15} className="spin" aria-hidden="true" />
                        Lädt …
                      </>
                    ) : (
                      `Mehr laden (${total - rows.length} weitere)`
                    )}
                  </button>
                </div>
              ) : null}
            </main>

            {detail ? <DomainDetail data={detail} onClose={() => setDetail(null)} /> : null}
          </>
        )}

        <footer className="foot">
          Quelle: öffentliche Certificate-Transparency-Logs. „Zuerst gesehen“ =
          erstes Zertifikat, nicht Registrierungsdatum. Geparkte Domains ohne
          HTTPS fehlen.
        </footer>
      </div>
    </ErrorBoundary>
  );
}

function Card({ label, value }) {
  return (
    <div className="card">
      <span className="card-value">{value}</span>
      <span className="card-label">{label}</span>
    </div>
  );
}

function fmtNum(n) {
  if (n == null) return "–";
  return n.toLocaleString("de-DE");
}
