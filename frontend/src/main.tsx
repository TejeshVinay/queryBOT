import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import App from "./App";

const container = document.getElementById("root");
if (!container) {
  throw new Error("index.html is missing the #root element");
}

const root = createRoot(container);
async function start() {
  const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(window.location.hostname);
  const localDemo = loopback && (import.meta.env.DEV || await fetch("/api/prototype")
    .then(response => response.ok && response.json()).then(value => value?.local === true).catch(() => false));
  root.render(<StrictMode><App localDemo={localDemo} /></StrictMode>);
}
void start();
