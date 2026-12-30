/** The part of the chart look that needs the ECharts library itself (see chartTheme.ts). */
import * as echarts from "echarts";
import { ns, seriesPalette } from "./chartTheme";

/** Register (or refresh) the two ECharts themes from the current CSS tokens; returns the active name. */
export function chartThemeName(theme: "light" | "dark"): string {
  const name = `netsync-${theme}`;
  echarts.registerTheme(name, {
    color: seriesPalette(),
    backgroundColor: "transparent",
    textStyle: { fontFamily: "Inter, Segoe UI, Roboto, system-ui, sans-serif", color: ns("muted") },
  });
  return name;
}
