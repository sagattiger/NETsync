/** Whether this user may open SSH terminals. Apart from the page, so the sidebar does not load the terminal itself. */
import { useQuery } from "@tanstack/react-query";
import { api } from "../api";

export interface TerminalStatus { available: boolean; plugin: string | null; plugin_status: string | null; account: string }
export const useTerminalStatus = () =>
  useQuery({ queryKey: ["terminal-status"], queryFn: () => api<TerminalStatus>("/terminal/status"), staleTime: 60_000, retry: false }).data;
