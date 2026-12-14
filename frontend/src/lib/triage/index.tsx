/* Triage vertical bootstrap (TRIAGE-SPEC ADR-TR1). Importing this module registers the vertical's nav route;
   nothing else in the vertical has module-scope side effects. Deleting src/lib/triage/ breaks compilation at
   the single import in main.tsx and nowhere deeper (I-TR4). */
import { lazy, Suspense } from "react";
import { ListChecks } from "lucide-react";
import { registerNavRoute } from "../navRegistry";
import { registerOutputRenderer } from "../cko/outputRenderers";
import { TriageRowsOutput } from "./TriageRowsOutput";

const TriagePageLazy = lazy(() => import("./TriagePage"));

function TriagePageMount() {
  return (
    <Suspense fallback={null}>
      <TriagePageLazy />
    </Suspense>
  );
}

registerNavRoute({ path: "/triage", label: "Triage", icon: ListChecks, Component: TriagePageMount });

/* TR-4-6: renderer for the draft_triage_rows output shape. */
registerOutputRenderer({
  name: "triage_rows",
  match: (o) => Array.isArray(o.triage_rows),
  render: TriageRowsOutput,
});
