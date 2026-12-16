/** The chat's Memory view: facts the AI keeps between chats, and its personality. */
import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api";
import { useAI } from "./AskAI";
import { Icon } from "./Icon";

interface Fact { id: number; text: string; always: boolean; device_id: number | null; hostname: string | null; created_by: string; created_at: string }
interface Memory { facts: Fact[]; always_words: number; always_limit: number; max_chars: number; personality: string; can_edit: boolean }

export function AIMemoryView() {
  const qc = useQueryClient();
  const name = useAI()?.name || "The AI";
  const { data, isLoading } = useQuery({ queryKey: ["ai-memory"], queryFn: () => api<Memory>("/plugins/ai/memory"), staleTime: 0 });
  const isAdmin = useQuery({ queryKey: ["me"], queryFn: () => api<{ role: string }>("/auth/me"), staleTime: 60_000 }).data?.role === "admin";
  const [text, setText] = useState("");
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null);
  const [error, setError] = useState("");

  const run = async (path: string, method: string, body?: unknown): Promise<boolean> => {
    setError("");
    try {
      await api(`/plugins/ai/memory${path}`, { method, body });
      return true;
    } catch (e: any) {
      setError(e?.message || "Could not save");
      return false;
    } finally {
      qc.invalidateQueries({ queryKey: ["ai-memory"] });
    }
  };
  const add = async () => { if (text.trim() && await run("", "POST", { text })) setText(""); };
  const saveEdit = async () => { if (editing && await run(`/${editing.id}`, "PATCH", { text: editing.text })) setEditing(null); };

  if (isLoading || !data) return <div className="flex-1 p-4 text-sm text-muted">Loading…</div>;
  const iconBtn = "p-1 rounded text-muted hover:text-strong shrink-0";
  return (
    <div className="flex-1 overflow-y-auto px-3 py-4 space-y-4">
      <div>
        <div className="text-sm font-semibold text-strong">Memory</div>
        <p className="text-xs text-muted mt-1">
          {name} looks here for facts related to your question. Pinned facts go with every question. Everyone who can use this chat sees
          these (facts about a device only if they can see it), so don't save passwords.
        </p>
      </div>

      {data.can_edit && (
        <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); add(); }}>
          <textarea className="input w-full" rows={2} maxLength={data.max_chars} value={text} aria-label="New fact" onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); add(); } }} placeholder="Example: Our fiber provider is Vivo, support 24/7" />
          <div className="flex items-center justify-between gap-2">
            <span className="text-xxs text-muted">Or write in the chat: remember that …</span>
            <button type="submit" className="btn btn-primary" disabled={!text.trim()}>Add</button>
          </div>
        </form>
      )}
      {error && <div className="text-xs text-crit bg-crit/10 rounded-lg px-3 py-2">{error}</div>}

      <div className="space-y-1.5">
        {!data.facts.length && <div className="text-sm text-muted">Nothing saved yet.</div>}
        {data.facts.map((f) => (
          <div key={f.id} className="rounded-lg border border-line px-3 py-2">
            {editing?.id === f.id ? (
              <div className="space-y-2">
                <textarea autoFocus className="input w-full" rows={3} maxLength={data.max_chars} value={editing.text} aria-label="Edit fact"
                  onChange={(e) => setEditing({ id: f.id, text: e.target.value })} />
                <div className="flex justify-end gap-2">
                  <button className="btn" onClick={() => setEditing(null)}>Cancel</button>
                  <button className="btn btn-primary" disabled={!editing.text.trim()} onClick={saveEdit}>Save</button>
                </div>
              </div>
            ) : (
              <div className="flex items-start gap-1">
                <div className="min-w-0 flex-1">
                  <div className="text-sm text-fg break-words">{f.text}</div>
                  <div className="text-xxs text-muted mt-0.5 truncate">
                    {f.device_id && f.hostname && <><Link className="link" to={`/devices/${f.device_id}`}>{f.hostname}</Link> · </>}{f.created_by}
                  </div>
                </div>
                {data.can_edit ? (
                  <>
                    <button className={`${iconBtn} ${f.always ? "!text-accent" : ""}`} aria-pressed={f.always}
                      title={f.always ? "Sent with every question. Click to send only when related" : "Send with every question"}
                      onClick={() => run(`/${f.id}`, "PATCH", { always: !f.always })}><Icon name="pin" className="w-3.5 h-3.5" /></button>
                    <button className={iconBtn} title="Edit" onClick={() => setEditing({ id: f.id, text: f.text })}><Icon name="edit" className="w-3.5 h-3.5" /></button>
                    <button className={`${iconBtn} hover:!text-crit`} title="Delete" onClick={() => run(`/${f.id}`, "DELETE")}><Icon name="trash" className="w-3.5 h-3.5" /></button>
                  </>
                ) : f.always && <span title="Sent with every question" className="text-accent p-1"><Icon name="pin" className="w-3.5 h-3.5" /></span>}
              </div>
            )}
          </div>
        ))}
        {data.always_words > 0 && <div className="text-xxs text-muted">Pinned facts use {data.always_words} of {data.always_limit} words.</div>}
      </div>

      <div className="border-t border-line pt-3">
        <div className="flex items-center justify-between gap-2">
          <span className="text-sm font-semibold text-strong">Personality</span>
          {isAdmin && <Link className="link text-xs" to="/setup/plugins?configure=ai">Edit in settings</Link>}
        </div>
        <p className="text-xs text-muted mt-1 whitespace-pre-wrap break-words">{data.personality.trim() || "Not set: short and factual."}</p>
      </div>
    </div>
  );
}
