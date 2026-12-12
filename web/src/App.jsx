import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import DomainTable from "./DomainTable.jsx";
import DomainDetail from "./DomainDetail.jsx";
import Settings from "./Settings.jsx";

const PAGE_SIZE = 200;

export default function App() {
  // Direkter Einstieg auf /settings (z. B. Lesezeichen) respektieren
  const [page, setPage] = useState(() =>
    window.location.pathname.startsWith("/settings") ? "settings" : "radar"
  );
  const [view, setView] = useState("market");
  const [rows, setRows] = useState([]);
  const [stats, setStats] = useState(null);
  const [categories, setCategories] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [q, setQ] = useState("");
  const [category, setCategory] = useState("");
  const [sort, setSort] = useState("newest");
  const [detail, setDetail] = useState(null);
  const [total, setTotal] = useState(0);
  const requestSeq = useRef(0);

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
      // überschreiben.
      const seq = ++requestSeq.current;
      setLoading(true);
      setError("");
      try {
        const res = await api.startups({
          view,
          q: q || undefined,
          category: category || undefined,
          sort,
          limit: PAGE_SIZE,
          offset: append ? rows.length : 0,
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
    // rows bewusst nicht in den Deps: loadMore liest den Stand über die Closure
    // des aktuellen Renders; der Seq-Guard fängt veraltete Antworten ab.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [view, q, category, sort]
  );

  const loadMore = useCallback(() => load(true), [load]);

  // Debounce, damit Tippen keine Abfragekaskade auslöst.
  useEffect(() => {
    const t = setTimeout(load, 250);
    return () => clearTimeout(t);
  }, [load]);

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

  const totals = stats;

  const changeView = (next) => {
    setView(next);
    // Leads default auf Score, Markt auf Neueste – die Optionen unterscheiden sich
    setSort(next === "leads" ? "leadscore" : "newest");
  };
  return (
    <div className="app">
      <header className="head">
        <div>
          <h1>DomainRadar</h1>
          <p className="sub">
            Neu beobachtete .de-Domains aus Certificate-Transparency-Logs.
            Vollständig lokal.
          </p>
        </div>

        <nav className="views" aria-label="Bereich">
          <button
            className={page === "radar" ? "tab active" : "tab"}
            onClick={() => setPage("radar")}
            aria-current={page === "radar"}
          >
            Radar
          </button>
          <button
            className={page === "settings" ? "tab active" : "tab"}
            onClick={() => setPage("settings")}
            aria-current={page === "settings"}
          >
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
            </section>
          ) : null}

          <section className="filters">
            <input
              type="search"
              placeholder="Domain oder Titel suchen …"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              className="search"
            />
            <select value={category} onChange={(e) => setCategory(e.target.value)}>
              <option value="">Alle Kategorien</option>
              {categories.map((c) => (
                <option key={c.category} value={c.category}>
                  {c.category} ({c.count})
                </option>
              ))}
            </select>
            <select value={sort} onChange={(e) => setSort(e.target.value)}>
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
            <span className="count">
              {loading && !rows.length
                ? "lädt …"
                : `${rows.length} von ${total} Treffer${loading ? " …" : ""}`}
            </span>
          </section>

          {error ? (
            <p className="error">
              Fehler: {error}{" "}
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
                  {loading ? "Lädt …" : `Mehr laden (${total - rows.length} weitere)`}
                </button>
              </div>
            ) : null}
          </main>

          {detail ? (
            <DomainDetail data={detail} onClose={() => setDetail(null)} />
          ) : null}
        </>
      )}

      <footer className="foot">
        Quelle: öffentliche Certificate-Transparency-Logs. „Zuerst gesehen“ =
        erstes Zertifikat, nicht Registrierungsdatum. Geparkte Domains ohne
        HTTPS fehlen.
      </footer>
    </div>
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