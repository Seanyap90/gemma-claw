import { useCallback, useMemo, useSyncExternalStore } from "react";

/* Breakpoint contract for the whole app (mirrors Tailwind's `lg`):
   - < 1024px  → touch/narrow layout: off-canvas nav, stacked panes, tab bar
   - >= 1024px → the desktop layout in docs/UI-SPEC.md, unchanged

   CSS handles most of it via `lg:` variants. This hook exists only where the
   *behaviour* differs, not just the styling — a panel that defaults open on
   desktop but closed on mobile can't be expressed in CSS without rendering
   both trees. */
export const DESKTOP_QUERY = "(min-width: 1024px)";

/* jsdom has no matchMedia, and neither does a non-browser render. Both fall
   back to "desktop" so tests and any pre-paint frame keep the reference
   layout rather than flashing the mobile one. */
function matchMedia(query: string): MediaQueryList | null {
  return typeof window !== "undefined" && typeof window.matchMedia === "function"
    ? window.matchMedia(query)
    : null;
}

export function useMediaQuery(query: string): boolean {
  const mql = useMemo(() => matchMedia(query), [query]);

  const subscribe = useCallback(
    (onChange: () => void) => {
      mql?.addEventListener("change", onChange);
      return () => mql?.removeEventListener("change", onChange);
    },
    [mql],
  );

  return useSyncExternalStore(
    subscribe,
    () => mql?.matches ?? true,
    () => true,
  );
}

export function useIsDesktop(): boolean {
  return useMediaQuery(DESKTOP_QUERY);
}
