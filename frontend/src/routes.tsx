import { lazy, Suspense } from "react";
import { Navigate, Route } from "react-router-dom";
import Overview from "./pages/Overview";
import Problems from "./pages/Problems";
import Devices from "./pages/Devices";
import DevicePage from "./pages/DevicePage";
import Syslog from "./pages/Syslog";
import Rules from "./pages/Rules";
import Notifications from "./pages/Notifications";
import Users from "./pages/Users";
import Plugins from "./pages/Plugins";
import Profile from "./pages/Profile";
import About from "./pages/About";
import AiTools from "./pages/AiTools";
import Store from "./pages/Store";
import TerminalPage from "./pages/TerminalPage";
import TerminalSetup from "./pages/TerminalSetup";
import { AppearanceSettings, ChartSettings, GeneralSettings, SettingsShell } from "./pages/Settings";
import Sites from "./pages/Sites";
import Maintenance from "./pages/Maintenance";
import Probes from "./pages/Probes";
import ProbePage from "./pages/ProbePage";
import CrowdSec from "./pages/CrowdSec";
import Backups from "./pages/Backups";
import Wan from "./pages/Wan";
import Configs from "./pages/Configs";
import Health from "./pages/Health";
import Security from "./pages/Security";
import Proxies from "./pages/Proxies";
import IpBook from "./pages/ipbook/IpBook";
import Dashboards from "./pages/dashboards/Dashboards";
import DashboardView from "./pages/dashboards/DashboardView";
import { Empty } from "./components/ui";

// Dev-only widget gallery (kept out of production bundles unless built with VITE_UI_KIT=1).
const SHOW_UI_KIT = import.meta.env.DEV || import.meta.env.VITE_UI_KIT === "1";
// React Flow is big: the topology page loads it on its own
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
    <Route path="/topology" element={<Suspense fallback={null}><Topology /></Suspense>} />
    <Route path="/topology/map" element={<Suspense fallback={null}><TopologyMap /></Suspense>} />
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
    {UiKit && <Route path="/ui-kit" element={<Suspense fallback={null}><UiKit /></Suspense>} />}
    <Route path="*" element={<div className="p-8"><Empty>Page not found</Empty></div>} />
  </>
);
