import { ReactNode, useCallback, useEffect, useState } from "react";
import { useInstallPrompt } from "../lib/pwa";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, auth, Me, prefs } from "../api";
import { useTheme } from "../theme";
import { useAI } from "./AskAI";
import { ChatPanel, ChatProvider, useChat } from "./AIChat";
import { Avatar } from "./Avatar";
import { CommandPaletteProvider, useCommandPalette } from "./CommandPalette";
import { Icon } from "./Icon";
import { BrandMark, LogoIcon, useApplyBranding } from "./Brand";
import { Footer } from "./Footer";
import { useUpdateCheck } from "./Updates";
import { TwoFactorPrompt } from "./TwoFactor";
import { MaintenanceBanner } from "./MaintenanceBanner";
import { BackLink, DocumentTitle, TabBar, TabsProvider, TabViews, useTabs } from "./Tabs";
import { pageRoutes } from "../routes";
import { preloadPages } from "../lib/pageLoader";
import { useTerminalStatus } from "../lib/terminalStatus";
import { setChartPrefs } from "../lib/chartTheme";
import { isSettingsPath } from "../lib/settingsPath";

interface Overview { devices: Record<string, number>; services: Record<string, number>; unhandled: number }

const SIDEBAR_KEY = "netsync_sidebar";
// Shown once as a pill in the header until dismissed (dismissal is saved per user).
const NOTICE = { id: "ai-problems-2026-10", text: "AI assistant now explains problems and syslog", cta: "See problems", to: "/problems" };

function useLiveEvents() {
  const qc = useQueryClient();
  useEffect(() => {
    if (!auth.token) return;
    let ws: WebSocket | null = null;
    let retry: number | undefined;
    const connect = () => {
      if (!auth.token) return;
      const proto = location.protocol === "https:" ? "wss" : "ws";
      let opened = false;
      ws = new WebSocket(`${proto}://${location.host}/api/ws?token=${auth.token}`);
      ws.onopen = () => { opened = true; };
      ws.onmessage = () => {
        // state changes and finished AI analyses: refresh lists, threads and stickers
        for (const key of ["overview", "problems", "services", "devices", "device", "history", "pinned", "syslog", "ai-insights"]) qc.invalidateQueries({ queryKey: [key] });
      };
      ws.onclose = () => {
        // Refused before it opened: most often the login expired. /auth/me answers 401 then, and api() goes to the login page.
        if (!opened) api("/auth/me").catch(() => { /* server unreachable: keep retrying */ });
        retry = window.setTimeout(connect, 5000);
      };
    };
    connect();
    return () => { window.clearTimeout(retry); if (ws) { ws.onclose = null; ws.close(); } };
  }, [qc]);
}

/** Sidebar expanded/collapsed: local copy for an instant first paint, profile copy to follow the user. */
function useSidebar(me?: Me) {
  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem(SIDEBAR_KEY) === "collapsed"; } catch { return false; }
  });
  const qc = useQueryClient();
  useEffect(() => {
    if (me?.preferences.sidebar) setCollapsed(me.preferences.sidebar === "collapsed");
  }, [me?.preferences.sidebar]);
  const toggle = useCallback(() => {
    setCollapsed((c) => {
      const next = !c;
      const value = next ? "collapsed" : "expanded";
      try { localStorage.setItem(SIDEBAR_KEY, value); } catch { /* storage unavailable */ }
      api<Me>("/auth/me", { method: "PATCH", body: { preferences: { sidebar: value } } })
        .then((m) => qc.setQueryData(["me"], m)).catch(() => {});
      return next;
    });
  }, [qc]);
  return { collapsed, toggle };
}

type NavItem = { to: string; label: string; icon: string; admin?: boolean; staff?: boolean; badge?: number; end?: boolean; match?: (path: string) => boolean };
type NavGroup = { id: string; label: string; items: NavItem[] };

function NavEntry({ item, collapsed, onNavigate }: { item: NavItem; collapsed: boolean; onNavigate?: () => void }) {
  const { pathname } = useLocation();
  return (
    <NavLink to={item.to} end={item.end} onClick={onNavigate} title={collapsed ? item.label : undefined}
      className={({ isActive: navActive }) => {
        const isActive = item.match ? item.match(pathname) : navActive;
        return `relative flex items-center gap-3 rounded-lg text-sm transition-colors ${collapsed ? "justify-center h-10 w-10 mx-auto" : "px-3 h-9"} ${
          isActive ? "bg-active text-strong font-medium" : "text-fg2 hover:bg-active/50 hover:text-strong"}`;
      }}>
      <Icon name={item.icon} className="w-[18px] h-[18px] shrink-0" />
      {!collapsed && <span className="truncate flex-1">{item.label}</span>}
      {!!item.badge && (
        collapsed
          ? <span className="absolute top-1.5 right-1.5 w-2 h-2 rounded-full bg-crit ring-2 ring-sidebar" />
          : <span className="text-xxs font-semibold tabular-nums px-1.5 rounded-pill bg-crit/15 text-crit">{item.badge}</span>
      )}
    </NavLink>
  );
}

const GROUPS_KEY = "netsync_sidebar_groups"; // {group: open}, only what this browser's user changed
const CLOSED_AT_FIRST = ["tools", "setup"];

function readGroups(): Record<string, boolean> {
  try {
    const v = JSON.parse(localStorage.getItem(GROUPS_KEY) ?? "{}");
    return v && typeof v === "object" ? v : {};
  } catch { return {}; }
}

/** A titled group that folds. Folded, it still shows the page you are on. The icon rail shows every icon, with a line between groups. */
function NavSection({ group, collapsed, onNavigate }: { group: NavGroup; collapsed: boolean; onNavigate?: () => void }) {
  const { pathname } = useLocation();
  const [open, setOpen] = useState(() => readGroups()[group.id] ?? !CLOSED_AT_FIRST.includes(group.id));
  const toggle = () => {
    setOpen(!open);
    try { localStorage.setItem(GROUPS_KEY, JSON.stringify({ ...readGroups(), [group.id]: !open })); } catch { /* storage unavailable */ }
  };
  const isHere = (i: NavItem) => (i.match ? i.match(pathname) : pathname === i.to || pathname.startsWith(`${i.to}/`));
  const shown = collapsed || open ? group.items : group.items.filter(isHere);
  return (
    <div className={collapsed ? "space-y-1" : "pt-3 space-y-1"}>
      {collapsed ? <div className="my-3 mx-2 border-t border-line" /> : (
        <button type="button" onClick={toggle} aria-expanded={open}
          className="w-full flex items-center gap-2 px-3 h-7 rounded-lg text-xs font-medium text-muted hover:text-strong transition-colors">
          <span className="flex-1 text-left">{group.label}</span>
          <Icon name="chevron" className={`w-3.5 h-3.5 shrink-0 transition-transform ${open ? "rotate-90" : ""}`} />
        </button>
      )}
      {shown.map((i) => <NavEntry key={i.to} item={i} collapsed={collapsed} onNavigate={onNavigate} />)}
    </div>
  );
}

function Sidebar({ me, collapsed, onToggle, onNavigate, mobile }: {
  me?: Me; collapsed: boolean; onToggle?: () => void; onNavigate?: () => void; mobile?: boolean;
}) {
  const nav = useNavigate();
  const palette = useCommandPalette();
  const { theme, toggle: toggleTheme } = useTheme();
  const ai = useAI();
  const chat = useChat();
  const terminal = useTerminalStatus();
  const qc = useQueryClient();
  const { data: ov } = useQuery({ queryKey: ["overview"], queryFn: () => api<Overview>("/overview"), refetchInterval: 30_000 });
  const problems = ov?.unhandled ?? 0; // open, not acknowledged (same as the Home list)
  const isAdmin = me?.role === "admin";
  const staff = !me?.customer; // customer accounts don't get the internal tools
  const { data: updates } = useUpdateCheck(isAdmin);

  const top: NavItem[] = [
    { to: "/", label: "Home", icon: "grid", end: true },
    { to: "/dashboards", label: "Dashboards", icon: "palette" },
    { to: "/problems", label: "Problems", icon: "alert", badge: problems },
  ];
  // A new page goes into the group it belongs to. Items without the right role are left out, and so are empty groups.
  const groups: NavGroup[] = [
    { id: "network", label: "Network", items: [
      { to: "/devices", label: "Devices", icon: "server" },
      { to: "/topology", label: "Topology", icon: "network", staff: true },
      { to: "/wan", label: "WAN links", icon: "router", staff: true },
      { to: "/ipbook", label: "IP Book", icon: "network", staff: true },
      { to: "/configs", label: "Router configs", icon: "note", admin: true },
    ] },
    { id: "monitoring", label: "Monitoring", items: [
      { to: "/probes", label: "Probes", icon: "pulse" },
      { to: "/health", label: "Server health", icon: "shield", staff: true },
      { to: "/proxies", label: "Proxies", icon: "globe", staff: true },
      { to: "/backups", label: "Backups", icon: "archive", staff: true },
      { to: "/syslog", label: "Syslog", icon: "list" },
    ] },
    { id: "protection", label: "Protection", items: [
      { to: "/security", label: "Security", icon: "lock", admin: true },
      { to: "/crowdsec", label: "CrowdSec", icon: "shield", staff: true },
    ] },
    { id: "tools", label: "Tools", items: [
      { to: "/maintenance", label: "Maintenance", icon: "pause", staff: true },
      ...(terminal?.available ? [{ to: "/terminal", label: "Terminal", icon: "terminal", staff: true }] : []),
    ] },
    { id: "setup", label: "Setup", items: [
      { to: "/setup/notifications", label: "Notifications", icon: "bell", admin: true },
      { to: "/setup/store", label: "Plugin store", icon: "puzzle", admin: true },
      { to: "/settings", label: "Settings", icon: "gear", match: isSettingsPath },
    ] },
  ].map((g) => ({ ...g, items: (g.items as NavItem[]).filter((i) => (!i.admin || isAdmin) && (!i.staff || staff)) })).filter((g) => g.items.length);

  const themeToggle = () => {
    const next = theme === "dark" ? "light" : "dark";
    toggleTheme();
    api<Me>("/auth/me", { method: "PATCH", body: { preferences: { theme: next } } }).then((m) => qc.setQueryData(["me"], m)).catch(() => {});
  };
  const install = useInstallPrompt();
  const tool = "w-9 h-9 rounded-lg flex items-center justify-center text-fg2 hover:bg-active/60 hover:text-strong transition-colors";

  return (
    <div className={`h-full flex flex-col bg-sidebar ${mobile ? "" : "border border-line rounded-2xl"} overflow-hidden`}>
      {/* logo + collapse toggle */}
      <div className={`flex items-center h-16 shrink-0 ${collapsed ? "justify-center" : "px-4 justify-between"}`}>
        {collapsed ? (
          <button onClick={onToggle} title="Expand sidebar" className="group relative w-9 h-9">
            <span className="absolute inset-0 flex items-center justify-center group-hover:opacity-0 transition-opacity"><LogoIcon className="w-9 h-9" /></span>
            <span className="absolute inset-0 rounded-xl bg-active text-strong flex items-center justify-center opacity-0 group-hover:opacity-100 transition-opacity">
              <Icon name="sidebar" className="w-[18px] h-[18px]" />
            </span>
          </button>
        ) : (
          <>
            <Link to="/" onClick={onNavigate} className="flex items-center gap-2.5 min-w-0">
              <BrandMark />
            </Link>
            {onToggle && (
              <button onClick={onToggle} title="Collapse sidebar" className="p-1.5 rounded-lg text-muted hover:text-strong hover:bg-active/60">
                <Icon name={mobile ? "x" : "sidebar"} className="w-[18px] h-[18px]" />
              </button>
            )}
          </>
        )}
      </div>

      {/* primary action */}
      <div className={collapsed ? "px-0 flex justify-center pb-3" : "px-3 pb-3"}>
        {me?.role !== "viewer" ? (
          <button onClick={() => { nav("/devices?add=1"); onNavigate?.(); }} title={collapsed ? "Add device" : undefined}
            className={`flex items-center gap-3 rounded-lg text-sm font-medium text-strong hover:bg-active/50 transition-colors ${collapsed ? "w-10 h-10 justify-center" : "w-full px-1.5 h-10"}`}>
            <span className="w-7 h-7 rounded-lg bg-accent-solid text-white flex items-center justify-center shrink-0"><Icon name="plus" className="w-4 h-4" strokeWidth={2.25} /></span>
            {!collapsed && "Add device"}
          </button>
        ) : null}
      </div>

      <nav className="flex-1 overflow-y-auto overflow-x-hidden px-3 space-y-1">
        <button onClick={() => { palette.open(); onNavigate?.(); }} title={collapsed ? "Search  (Ctrl K)" : undefined}
          className={`w-full flex items-center gap-3 rounded-lg text-sm text-fg2 hover:bg-active/50 hover:text-strong transition-colors ${collapsed ? "justify-center h-10 w-10 mx-auto" : "px-3 h-9"}`}>
          <Icon name="search" className="w-[18px] h-[18px] shrink-0" />
          {!collapsed && <><span className="flex-1 text-left">Search</span><kbd className="text-xxs text-muted border border-line rounded px-1">Ctrl K</kbd></>}
        </button>
        {chat?.enabled && (
          <button onClick={() => { chat.toggle(); onNavigate?.(); }} title={collapsed ? ai?.name || "AI coworker" : undefined}
            className={`w-full flex items-center gap-3 rounded-lg text-sm transition-colors ${collapsed ? "justify-center h-10 w-10 mx-auto" : "px-3 h-9"} ${
              chat.open ? "bg-accent/15 text-accent font-medium" : "text-fg2 hover:bg-active/50 hover:text-strong"}`}>
            <Icon name="sparkles" className="w-[18px] h-[18px] shrink-0" />
            {!collapsed && <span className="flex-1 text-left truncate">{ai?.name || "AI coworker"}</span>}
          </button>
        )}
        {top.map((i) => <NavEntry key={i.to} item={i} collapsed={collapsed} onNavigate={onNavigate} />)}
        {staff
          ? groups.map((g) => <NavSection key={g.id} group={g} collapsed={collapsed} onNavigate={onNavigate} />)
          : groups.flatMap((g) => g.items).map((i) => <NavEntry key={i.to} item={i} collapsed={collapsed} onNavigate={onNavigate} />)}
      </nav>

      {/* bottom tools */}
      <div className={`shrink-0 p-3 flex ${collapsed ? "flex-col items-center gap-1" : "items-center justify-between"}`}>
        {isAdmin && (
          <Link to="/setup/plugins?configure=ai" onClick={onNavigate} className={`${tool} ${ai?.enabled ? "text-accent" : ""}`}
            title={ai?.enabled ? `${ai.name || "AI assistant"} · ${ai.model}` : "AI assistant (off)"}>
            <Icon name="sparkles" className="w-[18px] h-[18px]" />
          </Link>
        )}
        <Link to="/about" onClick={onNavigate} className={`${tool} relative`}
          title={updates?.available ? `A NETsync update is available (${updates.behind} new changes)` : `About NETsync v${__APP_VERSION__}`}>
          <Icon name="info" className="w-[18px] h-[18px]" />
          {updates?.available && <span className="absolute top-1.5 right-1.5 w-2 h-2 rounded-full bg-accent" />}
        </Link>
        <Link to="/problems" onClick={onNavigate} className={`${tool} relative`} title="Problems">
          <Icon name="bell" className="w-[18px] h-[18px]" />
          {problems > 0 && <span className="absolute top-1.5 right-1.5 w-2 h-2 rounded-full bg-crit" />}
        </Link>
        {install && (
          <button onClick={install} className={tool} title="Install NETsync as an app">
            <Icon name="download" className="w-[18px] h-[18px]" />
          </button>
        )}
        <button onClick={themeToggle} className={tool} title={theme === "dark" ? "Light mode" : "Dark mode"}>
          <Icon name={theme === "dark" ? "sun" : "moon"} className="w-[18px] h-[18px]" />
        </button>
        <Link to="/profile" onClick={onNavigate} className={tool} title="Profile & settings"><Icon name="user" className="w-[18px] h-[18px]" /></Link>
      </div>
    </div>
  );
}

function StatusPills() {
  const { data } = useQuery({ queryKey: ["overview"], queryFn: () => api<Overview>("/overview"), refetchInterval: 30_000 });
  const down = data?.devices.CRIT ?? 0;
  const crit = data?.services.CRIT ?? 0;
  const warn = data?.services.WARN ?? 0;
  const pill = (n: number, label: string, tone: string) => (
    <Link to="/problems" title={label}
      className={`flex items-center gap-1.5 px-2 h-8 rounded-lg text-xs font-semibold tabular-nums transition-colors ${n ? tone : "text-muted hover:bg-inset"}`}>
      <span className={`w-1.5 h-1.5 rounded-full ${n ? "bg-current" : "bg-faint"}`} />{n}
      <span className="hidden 2xl:inline font-normal">{label}</span>
    </Link>
  );
  return (
    <div className="flex items-center gap-0.5">
      {pill(down, "down", "text-crit bg-crit/10")}
      {pill(crit, "critical", "text-crit bg-crit/10")}
      {pill(warn, "warning", "text-warn bg-warn/15")}
    </div>
  );
}

function Notice({ me }: { me?: Me }) {
  const qc = useQueryClient();
  if (!me || me.preferences.dismissed_notice === NOTICE.id) return null;
  const dismiss = () => {
    qc.setQueryData(["me"], { ...me, preferences: { ...me.preferences, dismissed_notice: NOTICE.id } });
    api<Me>("/auth/me", { method: "PATCH", body: { preferences: { dismissed_notice: NOTICE.id } } }).catch(() => {});
  };
  return (
    <div className="hidden md:flex items-center gap-2.5 h-9 pl-1.5 pr-2 rounded-xl bg-surface border border-line text-sm max-w-full min-w-0">
      <span className="text-xxs font-bold px-1.5 py-0.5 rounded-md bg-accent/15 text-accent">NEW</span>
      <span className="text-strong truncate">{NOTICE.text}</span>
      <Link to={NOTICE.to} className="text-xxs font-semibold px-2 py-1 rounded-md bg-accent-solid text-white whitespace-nowrap hover:opacity-90">{NOTICE.cta}</Link>
      <button onClick={dismiss} className="text-muted hover:text-strong p-0.5" aria-label="Dismiss"><Icon name="x" className="w-3.5 h-3.5" /></button>
    </div>
  );
}

function Shell() {
  useEffect(preloadPages, []);
  const branding = useApplyBranding();
  useLiveEvents();
  const nav = useNavigate();
  const location = useLocation();
  const { setChoice } = useTheme();
  const [drawer, setDrawer] = useState(false);
  const { data: me } = useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/auth/me") });
  const { collapsed, toggle } = useSidebar(me);
  const isAdmin = me?.role === "admin";
  const chat = useChat();

  useEffect(() => setDrawer(false), [location.pathname]);

  // Apply the user's saved UI settings (theme follows them across browsers).
  useEffect(() => {
    if (!me) return;
    prefs.set({ ...me.preferences, time_format: me.preferences.time_format ?? (branding?.time_format as "24h" | "12h" | undefined) });
    setChartPrefs(me.preferences.chart);
    if (me.preferences.theme) setChoice(me.preferences.theme);
  }, [me, setChoice, branding?.time_format]);

  const tabs = useTabs();
  const logout = () => { tabs?.reset(); auth.set(null); nav("/login"); };
  const headerBtn = "h-8 w-8 rounded-lg flex items-center justify-center text-fg2 hover:bg-inset hover:text-strong border border-line";

  return (
    <div className="h-screen bg-bg flex lg:p-2 lg:gap-2">
      {/* desktop sidebar: floating panel, expanded or icon rail */}
      <aside className={`hidden lg:block shrink-0 transition-[width] duration-200 ease-out ${collapsed ? "w-[68px]" : "w-60"}`}>
        <Sidebar me={me} collapsed={collapsed} onToggle={toggle} />
      </aside>

      {/* mobile drawer */}
      {drawer && (
        <div className="lg:hidden fixed inset-0 z-50">
          <div className="absolute inset-0 bg-black/50" onClick={() => setDrawer(false)} />
          <div className="absolute left-0 top-0 bottom-0 w-72 max-w-[85vw] border-r border-line">
            <Sidebar me={me} collapsed={false} mobile onToggle={() => setDrawer(false)} onNavigate={() => setDrawer(false)} />
          </div>
        </div>
      )}

      {/* main panel: its own scroll container, header sticks to its top */}
      <main id="main-scroll" className="flex-1 min-w-0 h-full overflow-y-auto bg-gap lg:border lg:border-line lg:rounded-2xl">
        <header className="sticky top-0 z-30 h-14 px-3 sm:px-5 flex items-center gap-3 bg-gap/90 backdrop-blur">
          <button className="lg:hidden p-2 -ml-1 rounded-lg text-fg2 hover:bg-inset" onClick={() => setDrawer(true)} aria-label="Open menu">
            <Icon name="menu" className="w-5 h-5" />
          </button>
          <Link to="/" className="lg:hidden flex items-center gap-2">
            <LogoIcon className="w-7 h-7" />
          </Link>
          <TabBar />
          <div className="md:hidden flex-1 min-w-0 flex justify-center"><Notice me={me} /></div>
          <div className="hidden 2xl:flex shrink min-w-0 max-w-md"><Notice me={me} /></div>
          <div className="flex items-center gap-1.5 sm:gap-2">
            <StatusPills />
            {isAdmin && (
              <Link to="/setup/plugins?configure=ai" className="hidden md:inline text-sm font-semibold text-accent hover:opacity-80 px-1">AI assistant</Link>
            )}
            {me?.role !== "viewer" && (
              <Link to="/devices?add=1" className="hidden sm:inline-flex btn h-8"><Icon name="plus" className="w-3.5 h-3.5" /> Add device</Link>
            )}
            <Link to="/settings" className={headerBtn} title="Settings"><Icon name="gear" className="w-4 h-4" /></Link>
            <button onClick={logout} className={`${headerBtn} hidden sm:flex`} title="Log out"><Icon name="logout" className="w-4 h-4" /></button>
            <Link to="/profile" title={me?.full_name || me?.username} className="ml-0.5">
              <Avatar name={me?.full_name || me?.username} url={me?.avatar_url} size={30} />
            </Link>
          </div>
        </header>
        <DocumentTitle />
        {me?.customer && <MaintenanceBanner />}
        <TwoFactorPrompt />
        {/* page then footer: the footer sits at the bottom even on short pages */}
        <div className="flex flex-col min-h-[calc(100%-3.5rem)]">
          <TabViews>{pageRoutes}</TabViews>
          <Footer />
        </div>
      </main>

      {/* AI coworker: docked on wide screens, full screen on phones */}
      {chat?.open && (
        <aside className="fixed inset-0 z-50 lg:static lg:z-auto lg:w-[400px] lg:shrink-0 lg:border lg:border-line lg:rounded-2xl overflow-hidden">
          <ChatPanel onClose={() => chat.setOpen(false)} />
        </aside>
      )}
    </div>
  );
}

export default function Layout() {
  return (
    <TabsProvider>
      <CommandPaletteProvider>
        <ChatProvider>
          <Shell />
        </ChatProvider>
      </CommandPaletteProvider>
    </TabsProvider>
  );
}

export function PageHeader({ title, sub, actions, back }: {
  title: ReactNode; sub?: ReactNode; actions?: ReactNode; back?: { to: string; label: string };
}) {
  return (
    <div className="px-4 sm:px-8 pt-3 pb-5 flex flex-col sm:flex-row sm:items-end justify-between gap-3">
      <div className="min-w-0">
        {back && <BackLink to={back.to} label={back.label} />}
        <h1 className="text-2xl font-semibold text-strong tracking-tight">{title}</h1>
        {sub && <div className="text-sm text-muted mt-1">{sub}</div>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Page({ children }: { children: ReactNode }) {
  return <div className="px-4 sm:px-8 pb-10 space-y-4">{children}</div>;
}
