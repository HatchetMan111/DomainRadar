import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import "./styles.css";

createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);

// Service Worker nur im Production-Build und nur im Secure Context registrieren.
// http://<CT-IP>:8477 ist keiner – dort gibt es Manifest/Icons/iOS-Web-Clip,
// aber keinen Worker; die App funktioniert vollständig ohne ihn.
if (import.meta.env.PROD && "serviceWorker" in navigator && window.isSecureContext) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch((err) => {
      console.warn("Service Worker nicht registriert:", err);
    });
  });
}
