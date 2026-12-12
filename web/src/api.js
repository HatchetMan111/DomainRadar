// Schlanker fetch-Wrapper. Lesezugriffe sind offen (LAN); Schreibzugriffe
// (Einstellungen) laufen über einen optionalen Admin-Token, den der Server
// per Umgebungsvariable DOMAINRADAR_ADMIN_TOKEN verlangen kann. Der Token
// wird nur in der Session des Browsers gehalten, nie serverseitig gespeichert.
const BASE = "";

export function getAdminToken() {
  try {
    return sessionStorage.getItem("dr_admin_token") || "";
  } catch {
    return "";
  }
}

export function setAdminToken(token) {
  try {
    if (token) sessionStorage.setItem("dr_admin_token", token);
    else sessionStorage.removeItem("dr_admin_token");
  } catch {
    /* sessionStorage nicht verfügbar – Token greift dann nicht */
  }
}

function adminHeaders() {
  const token = getAdminToken();
  return token ? { "X-Admin-Token": token } : {};
}

async function requestJSON(path, options = {}) {
  const resp = await fetch(`${BASE}${path}`, {
    headers: { Accept: "application/json", ...adminHeaders(), ...(options.headers || {}) },
    ...options,
  });
  let body = null;
  try {
    body = await resp.json();
  } catch {
    body = null;
  }
  if (!resp.ok) {
    const detail = (body && body.detail) || `HTTP ${resp.status} für ${path}`;
    const err = new Error(detail);
    err.status = resp.status;
    throw err;
  }
  return body;
}

function getJSON(path) {
  return requestJSON(path, { method: "GET" });
}

export const api = {
  stats: () => getJSON("/api/stats"),
  startups: (params = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") qs.set(k, v);
    });
    const suffix = qs.toString() ? `?${qs}` : "";
    return getJSON(`/api/startups${suffix}`);
  },
  domain: (domain) => getJSON(`/api/domain/${encodeURIComponent(domain)}`),
  changes: (limit = 100) => getJSON(`/api/changes?limit=${limit}`),
  categories: () => getJSON("/api/categories"),

  settings: () => getJSON("/api/settings"),
  saveSettings: (values) =>
    requestJSON("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ values }),
    }),
  testProvider: (provider, values) =>
    requestJSON("/api/settings/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider, values }),
    }),
};