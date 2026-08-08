import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import {
  ChevronsLeft,
  ChevronsRight,
  Home,
  Menu,
  Palette,
  PenLine,
  Settings as SettingsIcon,
  X,
} from "lucide-react";
import { toggleTheme } from "../lib/theme";
import { useIsDesktop } from "../lib/useMediaQuery";

const navItems = [
  { to: "/", label: "Dashboard", icon: Home },
  { to: "/settings", label: "Settings", icon: SettingsIcon },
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
          {navItems.map(({ to, label, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              end={to === "/"}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-semibold ${
                  isActive
                    ? "bg-card-hover text-ink"
                    : "text-ink-dim hover:bg-card-hover hover:text-ink"
                }`
              }
            >
              <Icon className="size-4.5 shrink-0" />
              {!railCollapsed && label}
            </NavLink>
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

      <main className="min-h-0 min-w-0 flex-1 overflow-y-auto">
        <Outlet />
      </main>
    </div>
  );
}
