import { ComponentType, lazy, ReactNode } from "react";
import { Navigate, Route } from "react-router-dom";
import { Empty } from "./components/ui";
import { preloadable } from "./lib/pageLoader";

// Dev-only widget gallery (kept out of production bundles unless built with VITE_UI_KIT=1).
const SHOW_UI_KIT = import.meta.env.DEV || import.meta.env.VITE_UI_KIT === "1";
// Every page is its own file, loaded when it is first opened (Tabs.tsx shows the wait); the others follow while idle.
const Overview = lazy(preloadable(() => import("./pages/Overview")));
const Problems = lazy(preloadable(() => import("./pages/Problems")));
const Devices = lazy(preloadable(() => import("./pages/Devices")));
const DevicePage = lazy(preloadable(() => import("./pages/DevicePage")));
const Syslog = lazy(preloadable(() => import("./pages/Syslog")));
const Rules = lazy(preloadable(() => import("./pages/Rules")));
const Notifications = lazy(preloadable(() => import("./pages/Notifications")));
const Users = lazy(preloadable(() => import("./pages/Users")));
const Plugins = lazy(preloadable(() => import("./pages/Plugins")));
const Profile = lazy(preloadable(() => import("./pages/Profile")));
const About = lazy(preloadable(() => import("./pages/About")));
const AiTools = lazy(preloadable(() => import("./pages/AiTools")));
const Store = lazy(preloadable(() => import("./pages/Store")));
const TerminalPage = lazy(preloadable(() => import("./pages/TerminalPage")));
const TerminalSetup = lazy(preloadable(() => import("./pages/TerminalSetup")));
const Sites = lazy(preloadable(() => import("./pages/Sites")));
const Maintenance = lazy(preloadable(() => import("./pages/Maintenance")));
const Probes = lazy(preloadable(() => import("./pages/Probes")));
const ProbePage = lazy(preloadable(() => import("./pages/ProbePage")));
const CrowdSec = lazy(preloadable(() => import("./pages/CrowdSec")));
const Backups = lazy(preloadable(() => import("./pages/Backups")));
const Wan = lazy(preloadable(() => import("./pages/Wan")));
const Configs = lazy(preloadable(() => import("./pages/Configs")));
const Health = lazy(preloadable(() => import("./pages/Health")));
const Security = lazy(preloadable(() => import("./pages/Security")));
const Proxies = lazy(preloadable(() => import("./pages/Proxies")));
const IpBook = lazy(preloadable(() => import("./pages/ipbook/IpBook")));
const Dashboards = lazy(preloadable(() => import("./pages/dashboards/Dashboards")));
const DashboardView = lazy(preloadable(() => import("./pages/dashboards/DashboardView")));
const settings = <P,>(pick: (m: typeof import("./pages/Settings")) => ComponentType<P>) =>
  lazy(preloadable(() => import("./pages/Settings").then((m) => ({ default: pick(m) }))));
const SettingsShell = settings<{ children: ReactNode }>((m) => m.SettingsShell);
const ChartSettings = settings((m) => m.ChartSettings);
const GeneralSettings = settings((m) => m.GeneralSettings);
const AppearanceSettings = settings((m) => m.AppearanceSettings);
// React Flow and the map are big: only loaded when opened
const Topology = lazy(() => import("./pages/Topology"));
const TopologyMap = lazy(() => import("./pages/TopologyMap"));
const UiKit = SHOW_UI_KIT ? lazy(() => import("./pages/UiKit")) : null;

/** Pages inside the app shell. Each tab renders these against its own location (components/Tabs.tsx). */
export const pageRoutes = (
  <>
    <Route path="/" element={<Overview />} />
    <Route path="/problems" element={<Problems />} />
    <Route path="/devices" element={<Devices />} />
    <Route path="/devices/:id/*" element={<DevicePage />} />
    <Route path="/probes" element={<Probes />} />
    <Route path="/probes/:id" element={<ProbePage />} />
    <Route path="/crowdsec" element={<CrowdSec />} />
    <Route path="/backups" element={<Backups />} />
    <Route path="/wan" element={<Wan />} />
    <Route path="/configs" element={<Configs />} />
    <Route path="/health" element={<Health />} />
    <Route path="/security" element={<Security />} />
    <Route path="/proxies" element={<Proxies />} />
    <Route path="/topology" element={<Topology />} />
    <Route path="/topology/map" element={<TopologyMap />} />
    <Route path="/ipbook" element={<IpBook />} />
    <Route path="/ipbook/:networkId" element={<IpBook />} />
    <Route path="/syslog" element={<Syslog />} />
    <Route path="/maintenance" element={<Maintenance />} />
    <Route path="/setup/rules" element={<SettingsShell><Rules /></SettingsShell>} />
    <Route path="/setup/notifications" element={<Notifications />} />
    <Route path="/setup/users" element={<SettingsShell><Users /></SettingsShell>} />
    <Route path="/setup/plugins" element={<SettingsShell><Plugins /></SettingsShell>} />
    <Route path="/setup/tokens" element={<Navigate to="/settings/general/api-tokens" replace />} />
    <Route path="/setup/housekeeping" element={<Navigate to="/settings/general/housekeeping" replace />} />
    <Route path="/setup/ai-tools" element={<SettingsShell><AiTools /></SettingsShell>} />
    <Route path="/setup/store" element={<Store />} />
    <Route path="/setup/terminal" element={<SettingsShell><TerminalSetup /></SettingsShell>} />
    <Route path="/terminal" element={<TerminalPage />} />
    <Route path="/settings" element={<SettingsShell><ChartSettings /></SettingsShell>} />
    <Route path="/settings/charts" element={<SettingsShell><ChartSettings /></SettingsShell>} />
    <Route path="/settings/general" element={<SettingsShell><GeneralSettings /></SettingsShell>} />
    <Route path="/settings/general/:tab" element={<SettingsShell><GeneralSettings /></SettingsShell>} />
    <Route path="/settings/appearance" element={<SettingsShell><AppearanceSettings /></SettingsShell>} />
    <Route path="/settings/sites" element={<SettingsShell><Sites /></SettingsShell>} />
    <Route path="/profile" element={<Profile />} />
    <Route path="/dashboards" element={<Dashboards />} />
    <Route path="/dashboards/:id" element={<DashboardView />} />
    <Route path="/about" element={<About />} />
    {UiKit && <Route path="/ui-kit" element={<UiKit />} />}
    <Route path="*" element={<div className="p-8"><Empty>Page not found</Empty></div>} />
  </>
);
