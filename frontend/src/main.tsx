import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import "@fontsource-variable/quicksand";
import "@fontsource/nunito/400.css";
import "@fontsource/nunito/600.css";
import "@fontsource/nunito/700.css";
import "katex/dist/katex.min.css";
import "./styles/theme.css";
import App from "./App";
import { AppProvider } from "./lib/app";
import { applyTheme, getTheme } from "./lib/theme";
// Wires the learning vertical's registrations into substrate registries
// (ADR-28, FLASHCARDS-BACKEND-SEPARATION.md Phase 2). Imported for side
// effects only; deleting src/lib/learning/ breaks compilation here and
// nowhere deeper (the extraction-readiness test in spec §5).
import "./lib/learning";
// Triage vertical (TRIAGE-SPEC ADR-TR1): same single-import posture; deleting src/lib/triage/ breaks compilation here only.
import "./lib/triage";

applyTheme(getTheme());

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <BrowserRouter>
      <AppProvider>
        <App />
      </AppProvider>
    </BrowserRouter>
  </React.StrictMode>,
);
