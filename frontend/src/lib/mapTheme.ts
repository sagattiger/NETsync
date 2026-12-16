/** Colour themes of the world map. Device states stay green / yellow / red in every theme. */
import { ns, seriesPalette, withAlpha } from "./chartTheme";

export type MapStyle = "auto" | "charts" | "night" | "light" | "graphite" | "emerald" | "violet" | "amber";
export const MAP_STYLES: [MapStyle, string][] = [
  ["auto", "Follow theme"], ["charts", "Chart colours"], ["night", "Night blue"], ["light", "Light"],
  ["graphite", "Graphite"], ["emerald", "Emerald"], ["violet", "Violet"], ["amber", "Amber"],
];

export interface MapTheme { dark: boolean; sea: string; land: string; border: string; link: string; site: string }

const THEMES: Record<Exclude<MapStyle, "auto" | "charts">, MapTheme> = {
  night: { dark: true, sea: "#050d1f", land: "#0d2747", border: "#38bdf8", link: "#7dd3fc", site: "#3b82f6" },
  light: { dark: false, sea: "#eef4fb", land: "#d9e3ee", border: "#9fb2c8", link: "#3b82f6", site: "#3b82f6" },
  graphite: { dark: true, sea: "#131316", land: "#2b2b31", border: "#8b8b96", link: "#d4d4d8", site: "#a1a1aa" },
  emerald: { dark: true, sea: "#04140f", land: "#0c3327", border: "#34d399", link: "#6ee7b7", site: "#2dd4bf" },
  violet: { dark: true, sea: "#100a1f", land: "#2a1b4a", border: "#a78bfa", link: "#c4b5fd", site: "#a78bfa" },
  amber: { dark: true, sea: "#171006", land: "#3b2a10", border: "#fbbf24", link: "#fcd34d", site: "#fb923c" },
};

/** "charts" takes the palette from Settings → Charts, on the card colour of the current light/dark theme. */
export function mapTheme(style: MapStyle | null | undefined, theme: "light" | "dark"): MapTheme {
  if (style === "charts") {
    const [first, second] = seriesPalette();
    return { dark: theme === "dark", sea: ns("card"), land: withAlpha(first, theme === "dark" ? 0.22 : 0.16), border: first, link: second, site: first };
  }
  return (style && style !== "auto" ? THEMES[style] : undefined) ?? THEMES[theme === "dark" ? "night" : "light"];
}
