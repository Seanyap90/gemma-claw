/* Triage vertical bootstrap (TRIAGE-SPEC ADR-TR1). Importing this module registers the vertical's nav route;
   nothing else in the vertical has module-scope side effects. Deleting src/lib/triage/ breaks compilation at
   the single import in main.tsx and nowhere deeper (I-TR4). */
import { lazy, Suspense } from "react";
import { ListChecks } from "lucide-react";
import { registerNavRoute } from "../navRegistry";

const TriagePageLazy = lazy(() => import("./TriagePage"));

function TriagePageMount() {
  return (
    <Suspense fallback={null}>
      <TriagePageLazy />
    </Suspense>
  );
}

registerNavRoute({ path: "/triage", label: "Triage", icon: ListChecks, Component: TriagePageMount });
