/* Client side of the "just works" local engine.
 *
 * When the user picks the local engine, the app asks the local server (the
 * desktop shell, or `npm run serve`) to provision Ollama: install it if needed,
 * start it, and pull the default models — streaming progress back. This is the
 * only place that provisioning is triggered, so cloud/BYO-key users never
 * download anything.
 *
 * If no provisioning server is present (a plain static deploy, or `npm run dev`
 * without the server), setup is simply unavailable and the caller proceeds —
 * the local engine then expects a manually-running Ollama, matching how a
 * developer would use it.
 */

import { consumeEventStream } from "./jobStream";

export interface LocalSetupEvent {
  phase: "installing" | "starting" | "pulling" | "log" | "ready" | "done" | "error";
  message?: string;
  model?: string;
  percent?: number;
}

/* Does a provisioning server answer here? Returns its reported status, or null
   when there's no server (so the UI can skip the setup step). */
export async function localSetupStatus(): Promise<{
  installed: boolean;
  serving: boolean;
  hasChatModel: boolean;
  hasEmbedModel: boolean;
} | null> {
  try {
    const res = await fetch("/api/local/status", { signal: AbortSignal.timeout(2500) });
    if (!res.ok) return null;
    const ct = res.headers.get("content-type") ?? "";
    if (!ct.includes("application/json")) return null; // a static host's SPA fallback
    return await res.json();
  } catch {
    return null;
  }
}

/* Run provisioning, forwarding each progress event to `onEvent`. Resolves when
   the local engine is ready; rejects on a reported error. Uses a streamed fetch
   (not EventSource) so it works under the app's strict same-origin setup. */
export async function runLocalSetup(
  onEvent: (e: LocalSetupEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  let reportedError: string | undefined;
  const sawTerminal = await consumeEventStream<LocalSetupEvent>(
    "/api/local/setup",
    (e) => e.phase === "done" || e.phase === "error",
    (e) => {
      onEvent(e);
      if (e.phase === "error") reportedError = e.message || "Local setup failed.";
    },
    signal,
  );
  if (reportedError) throw new Error(reportedError);
  if (!sawTerminal) throw new Error("Local setup ended unexpectedly.");
}
