import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import {
  ChevronsLeft,
  ChevronsRight,
  Home,
  Layers,
  Library,
  Menu,
  Palette,
  PenLine,
  RefreshCw,
  Sparkles,
  Settings as SettingsIcon,
  Wrench,
  X,
} from "lucide-react";
import { toggleTheme } from "../lib/theme";
import { useIsDesktop } from "../lib/useMediaQuery";
import { useApp } from "../lib/app";
import { sweepStaleness } from "../lib/cko/staleness";
import { isDismissed } from "../lib/db/staleDismissals";
import { ckoListCapabilities, ckoListCapabilityGaps } from "../lib/cko/client";
import { capabilityLabel } from "../lib/cko/capabilityLabels";
import { findGapClosures, type GapClosure } from "../lib/cko/gapClosure";
import { isDismissed as isGapClosureDismissed, dismiss as dismissGapClosure } from "../lib/db/gapClosureDismissals";
import { navRoutes } from "../lib/navRegistry";

/* Nav regrouped under ADR-30 (OPERATOR-CHAT-SPEC.md Phase 2): the learner
   items come first; the operator group (Operator Chat + Capabilities) is
   labelled separately so the registry is off the learner's path without
   introducing an auth boundary. Settings sits by itself as the account/
   preferences area. */
interface NavItem { to: string; label: string; icon: typeof Home }
interface NavGroup { label?: string; items: NavItem[] }
const navGroups: NavGroup[] = [
  {
    items: [
      { to: "/", label: "Dashboard", icon: Home },
      { to: "/chat", label: "Library Chat", icon: Library },
      { to: "/stale", label: "Stale Notes", icon: RefreshCw },
    ],
  },
  {
    label: "Operator",
    items: [
      { to: "/operator/chat", label: "Operator Chat", icon: Wrench },
      { to: "/operator/capabilities", label: "Capabilities", icon: Layers },
    ],
  },
  {
    items: [
      { to: "/settings", label: "Settings", icon: SettingsIcon },
    ],
  },
];

/* Desktop (>= lg): the UI-SPEC sidebar — 256px, collapsible to 64px, always
   in flow beside the content.
   Mobile: the same sidebar becomes an off-canvas drawer over the content,
   opened from a top bar. A 256px rail on a 360px phone leaves nothing for the
   notes list, which is what the reported screenshots show. */
export default function AppShell() {
  const [collapsed, setCollapsed] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const isDesktop = useIsDesktop();
  const { pathname } = useLocation();
  const { repo } = useApp();
  /* P3-4: a decorative count only -- "artifacts know when the CKO moved
     underneath them" (the objective) needs some passive signal, not just an
     on-demand page nobody thinks to open. Best-effort: silently 0/hidden on
     failure is not misleading (absence of a badge just means "nothing to
     report yet", never "your notes are gone"), so this needs none of §7.4's
     outage handling the way a real data view would. Swept once per app
     load, not on every navigation -- AC-20 caps a single sweep at one
     request, but switching tabs within a note is also a route change, and
     re-sweeping on every one of those would turn "one request" into
     dozens per session for a purely decorative count. */
  const [staleCount, setStaleCount] = useState(0);

  useEffect(() => {
    if (!repo) return;
    let alive = true;
    sweepStaleness(repo)
      .then((items) => {
        if (!alive) return;
        setStaleCount(items.filter((i) => !isDismissed(i.note.id, i.currentEtag)).length);
      })
      .catch(() => {
        if (alive) setStaleCount(0);
      });
    return () => {
      alive = false;
    };
  }, [repo]);

  /* Ship 1 item 3 (CAPABILITY-GAP-LOOP-SHIPS.md): "a user who filed a
     matching request sees a notification within one page load." Swept once
     per app load (same posture as the staleness sweep above), not per
     navigation -- this is a one-time notification, not a live view. */
  const [gapClosures, setGapClosures] = useState<GapClosure[]>([]);

  useEffect(() => {
    let alive = true;
    Promise.all([ckoListCapabilityGaps(200), ckoListCapabilities()])
      .then(([gaps, caps]) => {
        if (!alive) return;
        const active = caps.filter((c) => c.runnable);
        const closures = findGapClosures(gaps, active).filter(
          (c) => !isGapClosureDismissed(c.gap.id),
        );
        setGapClosures(closures);
      })
      .catch(() => {
        if (alive) setGapClosures([]);
      });
    return () => {
      alive = false;
    };
  }, []);

  function dismissClosure(gapId: string) {
    dismissGapClosure(gapId);
    setGapClosures((prev) => prev.filter((c) => c.gap.id !== gapId));
  }

  // Navigating is the drawer's natural dismiss.
  useEffect(() => setDrawerOpen(false), [pathname]);

  // Widening past `lg` re-docks the sidebar; drop any stale open state so the
  // backdrop can't linger over the desktop layout.
  useEffect(() => {
    if (isDesktop) setDrawerOpen(false);
  }, [isDesktop]);

  const railCollapsed = isDesktop && collapsed;

  return (
    <div className="flex h-full flex-col bg-bg lg:flex-row">
      <header className="flex shrink-0 items-center gap-2 border-b border-edge bg-panel px-3 py-2.5 lg:hidden">
        <button
          onClick={() => setDrawerOpen(true)}
          className="rounded-lg p-2 text-ink-dim hover:bg-card-hover hover:text-ink"
          aria-label="Open navigation"
          aria-expanded={drawerOpen}
        >
          <Menu className="size-5" />
        </button>
        <div className="flex min-w-0 items-center gap-2">
          <PenLine className="size-5 shrink-0 text-accent" />
          <span className="truncate font-display text-base font-semibold tracking-tight">
            knowledge os
          </span>
        </div>
        <button
          onClick={() => toggleTheme()}
          className="ml-auto rounded-lg p-2 text-ink-dim hover:bg-card-hover hover:text-ink"
          aria-label="Toggle theme"
        >
          <Palette className="size-5" />
        </button>
      </header>

      {drawerOpen && (
        <div
          className="fixed inset-0 z-30 bg-black/40 lg:hidden"
          onClick={() => setDrawerOpen(false)}
          aria-hidden="true"
        />
      )}

      <aside
        className={`fixed inset-y-0 left-0 z-40 flex w-64 shrink-0 flex-col border-r border-edge bg-panel transition-transform lg:static lg:z-auto lg:translate-x-0 lg:transition-all ${
          drawerOpen ? "translate-x-0" : "-translate-x-full"
        } ${railCollapsed ? "lg:w-16" : "lg:w-64"}`}
      >
        <div className="flex items-center justify-between px-4 py-5">
          {!railCollapsed && (
            <div className="flex items-center gap-2">
              <PenLine className="size-5 text-accent" />
              <span className="font-display text-lg font-semibold tracking-tight">
                knowledge os
              </span>
            </div>
          )}
          <button
            onClick={() => setCollapsed((c) => !c)}
            className="hidden rounded-lg p-1.5 text-ink-dim hover:bg-card-hover hover:text-ink lg:block"
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {collapsed ? <ChevronsRight className="size-4" /> : <ChevronsLeft className="size-4" />}
          </button>
          <button
            onClick={() => setDrawerOpen(false)}
            className="rounded-lg p-1.5 text-ink-dim hover:bg-card-hover hover:text-ink lg:hidden"
            aria-label="Close navigation"
          >
            <X className="size-4" />
          </button>
        </div>

        <nav className="flex flex-col gap-1 px-3">
          {/* Vertical-registered top-level pages (ADR-28) append to the primary
              learner group -- the substrate lists them without naming any
              vertical (e.g. learning's cross-note Review view). */}
          {navGroups
            .map((group, i) =>
              i === 0
                ? {
                    ...group,
                    items: [
                      ...group.items,
                      ...navRoutes().map((r) => ({ to: r.path, label: r.label, icon: r.icon })),
                    ],
                  }
                : group,
            )
            .map((group, groupIdx) => (
            <div key={groupIdx} className={groupIdx > 0 ? "mt-3" : ""}>
              {group.label && !railCollapsed && (
                <p className="px-3 pb-1 text-[10px] font-bold uppercase tracking-wider text-ink-faint">
                  {group.label}
                </p>
              )}
              {group.label && railCollapsed && groupIdx > 0 && (
                <div className="mx-2 mb-1 border-t border-edge" aria-hidden="true" />
              )}
              {group.items.map(({ to, label, icon: Icon }) => (
                <NavLink
                  key={to}
                  to={to}
                  end={to === "/"}
                  className={({ isActive }) =>
                    `relative flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-semibold ${
                      isActive
                        ? "bg-card-hover text-ink"
                        : "text-ink-dim hover:bg-card-hover hover:text-ink"
                    }`
                  }
                >
                  <Icon className="size-4.5 shrink-0" />
                  {!railCollapsed && (
                    <span className="flex min-w-0 flex-1 items-center justify-between gap-2">
                      <span className="truncate">{label}</span>
                      {to === "/stale" && staleCount > 0 && (
                        <span className="shrink-0 rounded-full bg-danger-soft px-2 py-0.5 text-xs font-bold text-danger-ink">
                          {staleCount}
                        </span>
                      )}
                    </span>
                  )}
                  {railCollapsed && to === "/stale" && staleCount > 0 && (
                    <span className="absolute right-1.5 top-1.5 size-2 rounded-full bg-danger-ink" />
                  )}
                </NavLink>
              ))}
            </div>
          ))}
        </nav>

        <div className="mt-auto flex flex-col gap-1 px-3 pb-4">
          <button
            onClick={() => toggleTheme()}
            className="flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-semibold text-ink-dim hover:bg-card-hover hover:text-ink"
          >
            <Palette className="size-4.5 shrink-0" />
            {!railCollapsed && "Theme"}
          </button>
          <div className="flex items-center gap-3 rounded-xl px-3 py-2.5">
            <div className="flex size-7 shrink-0 items-center justify-center rounded-full bg-accent-soft font-display text-xs font-bold text-accent">
              N
            </div>
            {!railCollapsed && <span className="truncate text-sm font-semibold">You</span>}
          </div>
        </div>
      </aside>

      <main className="flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto">
        {gapClosures.length > 0 && (
          <div className="flex flex-col gap-2 p-3 pb-0">
            {gapClosures.map(({ gap, capability }) => (
              <div
                key={gap.id}
                className="flex items-start gap-3 rounded-xl border border-accent/30 bg-accent-soft px-4 py-3"
              >
                <Sparkles className="mt-0.5 size-4 shrink-0 text-accent" />
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-semibold text-ink">
                    A capability you requested is now available: {capabilityLabel(capability.name).title}
                  </p>
                  <p className="mt-0.5 truncate text-xs text-ink-faint">{gap.description || gap.requested_name}</p>
                </div>
                <button
                  onClick={() => dismissClosure(gap.id)}
                  className="shrink-0 rounded-lg p-1 text-ink-faint hover:bg-card-hover hover:text-ink"
                  aria-label="Dismiss"
                >
                  <X className="size-4" />
                </button>
              </div>
            ))}
          </div>
        )}
        <div className="min-h-0 flex-1">
          <Outlet />
        </div>
      </main>
    </div>
  );
}
