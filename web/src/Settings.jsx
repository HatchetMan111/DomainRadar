import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Loader2, Save } from "lucide-react";
import { api, getApiToken, setApiToken } from "./api.js";

// Einstellungsseite. Der API-Key wird maskiert angezeigt und muss zum Ändern
// neu eingegeben werden. So landet er nicht im Klartext im DOM oder im Screenshot.
export default function Settings({ onSaved }) {
  const [data, setData] = useState(null);
  const [draft, setDraft] = useState({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState(null);
  const [testing, setTesting] = useState("");
  const [testResult, setTestResult] = useState({});
  const [adminToken, setAdminTokenState] = useState(() => getApiToken());

  const load = async () => {
    setLoading(true);
    setMsg(null);
    try {
      const body = await api.settings();
      setData(body);
      // Nur nicht-geheime Felder vorbelegen; Geheimnisse bleiben leer.
      const next = {};
      for (const [k, v] of Object.entries(body.values)) {
        if (v && typeof v === "object" && "is_set" in v) next[k] = "";
        else next[k] = v;
      }
      setDraft(next);
    } catch (e) {
      setMsg({ kind: "error", text: e.message });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const save = async () => {
    setSaving(true);
    setMsg(null);
    try {
      const body = await api.saveSettings(draft);
      setMsg({
        kind: "ok",
        text:
          body.changed && body.changed.length
            ? `Gespeichert: ${body.changed.length} Werte geändert.`
            : "Gespeichert – keine Änderung.",
      });
      // Geheimnisse nach dem Speichern leeren, damit sie nicht stehen bleiben
      const cleared = { ...draft };
      for (const [k, v] of Object.entries(body.values)) {
        if (v && typeof v === "object" && "is_set" in v) cleared[k] = "";
      }
      setDraft(cleared);
      if (onSaved) onSaved();
    } catch (e) {
      setMsg({ kind: "error", text: e.message });
    } finally {
      setSaving(false);
    }
  };

  const test = async (provider) => {
    setTesting(provider);
    setTestResult((r) => ({ ...r, [provider]: null }));
    try {
      // Nur die relevanten Felder mitschicken, plus die Zwischenspeicherung
      // für noch ungespeicherte Werte.
      const relevant =
        provider === "ollama"
          ? { ollama_base_url: draft.ollama_base_url, ollama_model: draft.ollama_model }
          : {
              openrouter_base_url: draft.openrouter_base_url,
              openrouter_model: draft.openrouter_model,
              // Leeres Feld = gespeicherten Key verwenden, nicht löschen
              ...(draft.openrouter_api_key
                ? { openrouter_api_key: draft.openrouter_api_key }
                : {}),
            };
      const body = await api.testProvider(provider, relevant);
      setTestResult((r) => ({ ...r, [provider]: body }));
    } catch (e) {
      setTestResult((r) => ({
        ...r,
        [provider]: { ok: false, message: e.message },
      }));
    } finally {
      setTesting("");
    }
  };

  if (loading) {
    return (
      <p className="settings-hint" role="status">
        <Loader2 size={16} className="spin" aria-hidden="true" /> Lädt Einstellungen …
      </p>
    );
  }
  if (!data) {
    return (
      <div className="error" role="alert">
        <AlertTriangle size={16} aria-hidden="true" />
        <span>
          Einstellungen konnten nicht geladen werden
          {msg ? `: ${msg.text}` : "."}
        </span>
        <button className="linklike" onClick={load}>
          Erneut versuchen
        </button>
      </div>
    );
  }

  const groups = data.groups || [];
  const meta = data.meta || {};

  return (
    <div className="settings">
      <div className="settings-head">
        <div>
          <h2>Einstellungen</h2>
          <p className="sub">
            Werden in der Datenbank gespeichert und überschreiben die Datei
            <code> /opt/domainradar/.env</code>. Änderungen greifen beim nächsten
            Lauf der Zeitpläne.
          </p>
        </div>
        <div className="settings-actions">
          <label className="token-field">
            API-Token (Bearer)
            <input
              type="password"
              autoComplete="off"
              placeholder="nur nötig, wenn DOMAINRADAR_API_TOKEN gesetzt ist"
              value={adminToken}
              onChange={(e) => {
                setAdminTokenState(e.target.value);
                setApiToken(e.target.value);
              }}
            />
            <span className="token-hint">
              Gilt nur für diesen Browser-Tab; der Server prüft ihn bei jedem
              Abruf.
            </span>
          </label>
          <button className="primary" onClick={save} disabled={saving}>
            {saving ? (
              <Loader2 size={15} className="spin" aria-hidden="true" />
            ) : (
              <Save size={15} aria-hidden="true" />
            )}
            {saving ? "Speichert …" : "Speichern"}
          </button>
        </div>
      </div>

      {msg ? (
        <p className={msg.kind === "ok" ? "msg-ok" : "msg-error"} role="status">
          {msg.kind === "ok" ? (
            <CheckCircle2 size={16} aria-hidden="true" />
          ) : (
            <AlertTriangle size={16} aria-hidden="true" />
          )}
          {msg.text}
        </p>
      ) : null}

      {groups.map((group) => (
        <section key={group} className="settings-group">
          <h3>{group}</h3>
          {Object.entries(meta)
            .filter(([, m]) => m.group === group)
            .map(([key, m]) => {
              const current = data.values[key];
              const isSecret = current && typeof current === "object" && "is_set" in current;
              const value = draft[key] ?? "";
              const provider = key === "ollama_base_url" ? "ollama" : "openrouter";
              const testState = testResult[provider];
              return (
                <div key={key} className="setting-row">
                  <label htmlFor={`set-${key}`}>{m.label}</label>
                  {isSecret ? (
                    <div className="secret-wrap">
                      <input
                        id={`set-${key}`}
                        type="password"
                        autoComplete="off"
                        placeholder={
                          current.is_set
                            ? `gespeichert (${current.preview})`
                            : "nicht gesetzt"
                        }
                        value={value}
                        onChange={(e) =>
                          setDraft((d) => ({ ...d, [key]: e.target.value }))
                        }
                      />
                      {current.is_set ? (
                        <span className="badge">gesetzt</span>
                      ) : (
                        <span className="badge off">fehlt</span>
                      )}
                    </div>
                  ) : typeof current === "boolean" || key === "respect_robots" ? (
                    <select
                      id={`set-${key}`}
                      value={value}
                      onChange={(e) =>
                        setDraft((d) => ({
                          ...d,
                          [key]: e.target.value === "1" ? 1 : 0,
                        }))
                      }
                    >
                      <option value="1">ja</option>
                      <option value="0">nein</option>
                    </select>
                  ) : (
                    <input
                      id={`set-${key}`}
                      type="text"
                      value={value}
                      onChange={(e) =>
                        setDraft((d) => ({ ...d, [key]: e.target.value }))
                      }
                    />
                  )}
                  <p className="hint">{m.hint}</p>

                  {key === "ollama_base_url" || key === "openrouter_base_url" ? (
                    <div className="test-row">
                      <button
                        className="ghost"
                        onClick={() => test(provider)}
                        disabled={!!testing}
                      >
                        {testing === provider ? (
                          <Loader2 size={15} className="spin" aria-hidden="true" />
                        ) : null}
                        {testing === provider ? "Prüfe …" : "Verbindung testen"}
                      </button>
                      {testState ? (
                        <span className={testState.ok ? "msg-ok" : "msg-error"} role="status">
                          {testState.ok ? (
                            <CheckCircle2 size={16} aria-hidden="true" />
                          ) : (
                            <AlertTriangle size={16} aria-hidden="true" />
                          )}
                          {testState.message}
                        </span>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              );
            })}
        </section>
      ))}

      <p className="settings-note">
        API-Keys werden maskiert gespeichert und nie im Klartext an die Oberfläche
        zurückgegeben. Ein leer gelassenes Feld beim Speichern lässt den
        bestehenden Wert unverändert.
      </p>
    </div>
  );
}
