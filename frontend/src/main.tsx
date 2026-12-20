import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import App from "./App";

const container = document.getElementById("root");
if (!container) {
  throw new Error("index.html is missing the #root element");
}

createRoot(container).render(
  <StrictMode>
    <App localDemo={import.meta.env.DEV && ["localhost", "127.0.0.1", "[::1]"].includes(window.location.hostname)} />
  </StrictMode>,
);
