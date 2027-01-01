// Schlanker fetch-Wrapper. Lesezugriffe sind offen (LAN-Default); ist
// serverseitig DOMAINRADAR_API_TOKEN gesetzt, muss jeder Request den
// Bearer-Token mitschicken. Der Token wird nur in der Browser-Session
// gehalten (sessionStorage), nie serverseitig gespeichert.
const BASE = "";

export function getApiToken() {
  try {
    return sessionStorage.getItem("dr_api_token") || "";
  } catch {
    return "";
  }
}

export function setApiToken(token) {
  try {
    if (token) sessionStorage.setItem("dr_api_token", token);
    else sessionStorage.removeItem("dr_api_token");
  } catch {
    /* sessionStorage nicht verfügbar – Token greift dann nicht */
  }
}

// Rückwärtskompatible Aliasnamen (Einstellungsseite)
export const getAdminToken = getApiToken;
export const setAdminToken = setApiToken;

function authHeaders() {
  const token = getApiToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function requestJSON(path, options = {}) {
  let resp;
  try {
    resp = await fetch(`${BASE}${path}`, {
      headers: { Accept: "application/json", ...authHeaders(), ...(options.headers || {}) },
      ...options,
    });
  } catch {
    // Kein Netz / Server down: verständliche Meldung statt "Failed to fetch"
    const err = new Error(
      "Server nicht erreichbar. Bitte Verbindung prüfen und erneut versuchen.",
    );
    err.network = true;
    throw err;
  }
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

function postJSON(path, body) {
  return requestJSON(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? "{}" : JSON.stringify(body),
  });
}

function putJSON(path, body) {
  return requestJSON(path, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export const api = {
  stats: () => getJSON("/api/stats"),
  runs: () => getJSON("/api/runs"),
  run: (stage) => postJSON(`/api/run/${encodeURIComponent(stage)}`),
  check: (domain) => postJSON("/api/check", { domain }),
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
  saveSettings: (values) => putJSON("/api/settings", { values }),
  testProvider: (provider, values) => postJSON("/api/settings/test", { provider, values }),
};