/* Registry of top-level nav routes. AppShell's sidebar and App.tsx's router
   used to enumerate every page inline; a vertical page (the cross-note Review
   view today, any future vertical page tomorrow) registers itself here so the
   substrate mounts it without naming it -- the same substrate/vertical seam
   noteViewRegistry.ts uses for the per-note rail.
   FLASHCARDS-BACKEND-SEPARATION.md Phase 2 (ADR-28).

   Registration order is preserved; AppShell appends registered items to the
   primary learner nav group, and App.tsx renders one <Route> per entry inside
   the AppShell layout route. */

import type { ComponentType } from "react";
import type { LucideIcon } from "lucide-react";

export interface NavRouteRegistration {
  /* Absolute router path, e.g. "/review". */
  path: string;
  /* Sidebar label and icon. */
  label: string;
  icon: LucideIcon;
  /* The page body; the substrate's AppShell layout provides the chrome. */
  Component: ComponentType;
}

const ROUTES: NavRouteRegistration[] = [];

export function registerNavRoute(r: NavRouteRegistration): void {
  if (ROUTES.some((x) => x.path === r.path)) return; // idempotent
  ROUTES.push(r);
}

export function navRoutes(): readonly NavRouteRegistration[] {
  return ROUTES;
}
