import { Loader2, Radar } from "lucide-react";

// Zwei Sichten auf denselben Bestand: Markt (breit) und Leads (Produkt + Betreiber).
// Der Umschalter ändert nur den Filter, nicht die Datenquelle.

export default function DomainTable({ rows, view, total = 0, loading = false, onOpen }) {
  if (!rows.length) {
    if (loading) {
      return (
        <div className="empty state-empty" role="status">
          <Loader2 size={28} className="spin state-icon" aria-hidden="true" />
          <p className="state-title">Domains werden geladen …</p>
        </div>
      );
    }
    if (total === 0) {
      return (
        <div className="empty state-empty">
          <Radar size={32} className="state-icon" aria-hidden="true" />
          <p className="state-title">Noch keine Domains beobachtet</p>
          <p className="state-hint">
            Der erste Sammellauf braucht ein paar Minuten – danach erscheinen hier
            die Funde. Du kannst auch oben eine Adresse direkt prüfen.
          </p>
        </div>
      );
    }
    return (
      <div className="empty state-empty">
        <Radar size={32} className="state-icon" aria-hidden="true" />
        <p className="state-title">Keine Treffer für diese Filter</p>
        <p className="state-hint">Suchbegriff, Kategorie oder Zeitraum anpassen.</p>
      </div>
    );
  }

  const leads = view === "leads";

  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th>Domain</th>
            <th>Beobachtet</th>
            {leads ? (
              <>
                <th>Betreiber</th>
                <th>Rechtsform</th>
              </>
            ) : null}
            <th>Kategorie</th>
            <th>Segment</th>
            <th>Produkt</th>
            <th>Konfidenz</th>
            {leads ? <th>Score</th> : null}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.domain} onClick={() => onOpen(r.domain)}>
              <td className="domain" title={r.domain}>
                <button
                  className="domain-btn"
                  onClick={(e) => {
                    e.stopPropagation();
                    onOpen(r.domain);
                  }}
                >
                  {r.display_name || r.domain}
                </button>
              </td>
              <td>{fmtDate(r.first_seen)}</td>
              {leads ? (
                <>
                  <td>{r.company_name || "–"}</td>
                  <td>{r.legal_form || "–"}</td>
                </>
              ) : null}
              <td>{r.category || "–"}</td>
              <td>{r.segment || "–"}</td>
              <td>{r.sells_own_product ? "ja" : "nein"}</td>
              <td>{fmtScore(r.confidence)}</td>
              {leads ? <td>{fmtScore(r.lead_score)}</td> : null}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function fmtDate(iso) {
  if (!iso) return "–";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("de-DE", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });
}

function fmtScore(value) {
  if (typeof value !== "number" || Number.isNaN(value)) return "–";
  return value.toFixed(2);
}
