import { Navigate, Route, Routes } from "react-router-dom";
import { Loader2 } from "lucide-react";
import AppShell from "./components/AppShell";
import Dashboard from "./pages/Dashboard";
import Settings from "./pages/Settings";
import StaleQueue from "./pages/StaleQueue";
import LibraryChat from "./pages/LibraryChat";
import NoteView from "./pages/NoteView";
import Capabilities from "./pages/Capabilities";
import OperatorChat from "./pages/OperatorChat";
import { navRoutes } from "./lib/navRegistry";
import { useApp } from "./lib/app";

/* No onboarding gate: prefs default to local mode (llama-server, ADR-12)
   already onboarded, so a fresh install goes straight to the Dashboard.
   The engine-choice screen (Onboarding.tsx) was removed until cloud
   provider integrations are something users actually pick day-to-day --
   Settings still lets you switch to a cloud key at any time. */
export default function App() {
  const { ready } = useApp();

  if (!ready) {
    return (
      <div className="flex h-full items-center justify-center gap-2.5 bg-bg text-ink-faint">
        <Loader2 className="size-5 animate-spin text-accent" />
        <span className="font-display">Loading KnowledgeOS…</span>
      </div>
    );
  }

  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route path="/" element={<Dashboard />} />
        <Route path="/chat" element={<LibraryChat />} />
        <Route path="/stale" element={<StaleQueue />} />
        {/* Vertical-registered top-level pages (ADR-28): the substrate mounts
            them by path without importing the vertical — e.g. learning's
            cross-note Review view. */}
        {navRoutes().map((r) => (
          <Route key={r.path} path={r.path} element={<r.Component />} />
        ))}
        {/* Operator section (ADR-30 / OPERATOR-CHAT-SPEC.md Phase 2):
            URL prefix that groups the registry + operator chat off the
            learner path. IA only — no auth boundary. The legacy
            /capabilities URL redirects into the section. */}
        <Route path="/operator/chat" element={<OperatorChat />} />
        <Route path="/operator/capabilities" element={<Capabilities />} />
        <Route path="/capabilities" element={<Navigate to="/operator/capabilities" replace />} />
        <Route path="/settings" element={<Settings />} />
      </Route>
      <Route path="/notes/:id" element={<Navigate to="editor" replace />} />
      <Route path="/notes/:id/:view" element={<NoteView />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
