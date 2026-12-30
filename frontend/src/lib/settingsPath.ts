/** Paths of the pages under Settings (the sidebar marks its Settings link on them). */
export const isSettingsPath = (path: string) =>
  path.startsWith("/settings") || (path.startsWith("/setup/") && !["/setup/notifications", "/setup/store"].includes(path));
