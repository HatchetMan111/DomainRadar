// Zwei Sichten auf denselben Bestand: Markt (breit) und Leads (Produkt + Betreiber).
// Der Umschalter ändert nur den Filter, nicht die Datenquelle.

export default function DomainTable({ rows, view, total = 0, loading = false, onOpen }) {
  if (!rows.length) {
    if (loading) return <p className="empty">Lädt …</p>;
    if (total === 0) {
      return (
        <p className="empty">
          Noch keine Domains beobachtet. Der erste Sammellauf braucht ein paar
          Minuten – danach erscheinen hier die Funde.
        </p>
      );
    }
    return <p className="empty">Keine Treffer für diese Filter.</p>;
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