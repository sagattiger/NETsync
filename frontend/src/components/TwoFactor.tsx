/** Two-factor login: the reminder after sign-in, and turning it on and off (Profile). */
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api";
import { Icon } from "./Icon";
import { Modal } from "./ui";

/** sessionStorage key the sign-in page sets: "suggest", or "recovery:<n>" when few recovery codes are left. */
export const TWO_FACTOR_PROMPT = "netsync-2fa-prompt";

/** Shown once after each sign-in while two-factor login is off; the user decides every time. */
export function TwoFactorPrompt() {
  const nav = useNavigate();
  const [prompt, setPrompt] = useState(() => sessionStorage.getItem(TWO_FACTOR_PROMPT));
  if (!prompt) return null;
  const close = () => { sessionStorage.removeItem(TWO_FACTOR_PROMPT); setPrompt(null); };
  const recovery = prompt.startsWith("recovery:") ? Number(prompt.split(":")[1]) : null;
  return (
    <Modal title={recovery != null ? "Recovery codes running out" : "Protect your account"} onClose={close}>
      <div className="space-y-4 text-sm">
        <div className="flex gap-3">
          <span className="w-10 h-10 rounded-lg bg-accent/10 text-accent flex items-center justify-center shrink-0"><Icon name="lock" className="w-5 h-5" /></span>
          {recovery != null
            ? <p>You signed in with a recovery code. {recovery === 0 ? "You have none left" : `Only ${recovery} left`}: make new ones in your profile so you can still get in if you lose your phone.</p>
            : <p>Two-factor login is <b>off</b> for your account. Turn it on and NETsync also asks for a code from an
                authenticator app on your phone (Google Authenticator, Microsoft Authenticator, Authy…), so a stolen
                password alone can't get in. It takes about a minute.</p>}
        </div>
        <div className="flex justify-end gap-2">
          <button className="btn" onClick={close}>Not now</button>
          <button className="btn btn-primary" onClick={() => { close(); nav("/profile#two-factor"); }}>
            {recovery != null ? "Make new codes" : "Set it up"}</button>
        </div>
      </div>
    </Modal>
  );
}

function RecoveryCodes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const [copied, setCopied] = useState(false);
  const text = codes.join("\n");
  return (
    <div className="space-y-3 text-sm">
      <p>Keep these <b>recovery codes</b> somewhere safe (a password manager, or printed). Each one signs you in once
        if you lose your phone. They are shown only now.</p>
      <div className="grid grid-cols-2 gap-2 font-mono text-center bg-inset border border-line rounded-lg p-3">
        {codes.map((c) => <span key={c}>{c}</span>)}
      </div>
      <div className="flex justify-end gap-2">
        <button className="btn" onClick={() => navigator.clipboard.writeText(text).then(() => setCopied(true))}>
          {copied ? "Copied" : "Copy"}</button>
        <button className="btn btn-primary" onClick={onDone}>I saved them</button>
      </div>
    </div>
  );
}

/** Turn on: confirm the password, scan the QR code, type a code, save the recovery codes. */
function SetupWizard({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const [password, setPassword] = useState("");
  const [setup, setSetup] = useState<{ secret: string; qr: string } | null>(null);
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<void>) => {
    setErr(""); setBusy(true);
    try { await fn(); } catch (e) { setErr((e as Error).message); }
    setBusy(false);
  };
  const done = () => { qc.invalidateQueries({ queryKey: ["2fa"] }); qc.invalidateQueries({ queryKey: ["me"] }); onClose(); };
  return (
    <Modal title="Turn on two-factor login" onClose={codes ? done : onClose}>
      {codes ? <RecoveryCodes codes={codes} onDone={done} />
        : !setup ? (
          <form className="space-y-3 text-sm" onSubmit={(e) => { e.preventDefault(); run(async () => setSetup(await api("/auth/2fa/setup", { body: { password } }))); }}>
            <p>Confirm your password to start.</p>
            <input className="input w-full" type="password" autoFocus autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
            {err && <div className="text-crit text-xs">{err}</div>}
            <div className="flex justify-end gap-2"><button type="button" className="btn" onClick={onClose}>Cancel</button>
              <button className="btn btn-primary" disabled={busy || !password}>Continue</button></div>
          </form>
        ) : (
          <form className="space-y-3 text-sm" onSubmit={(e) => { e.preventDefault(); run(async () => setCodes((await api<{ recovery_codes: string[] }>("/auth/2fa/enable", { body: { code } })).recovery_codes)); }}>
            <p><b>1.</b> Scan this with your authenticator app.</p>
            <div className="flex justify-center"><img src={setup.qr} alt="QR code for the authenticator app" className="w-48 h-48 rounded-lg border border-line bg-white" /></div>
            <p className="text-xs text-muted">Can't scan? Enter this key in the app: <span className="font-mono text-fg select-all break-all">{setup.secret}</span></p>
            <p><b>2.</b> Type the 6-digit code the app shows.</p>
            <input className="input w-full font-mono tracking-widest text-center text-lg" autoFocus inputMode="numeric" autoComplete="one-time-code"
              placeholder="123456" value={code} onChange={(e) => setCode(e.target.value)} />
            {err && <div className="text-crit text-xs">{err}</div>}
            <div className="flex justify-end gap-2"><button type="button" className="btn" onClick={onClose}>Cancel</button>
              <button className="btn btn-primary" disabled={busy || code.replace(/\D/g, "").length !== 6}>Turn on</button></div>
          </form>
        )}
    </Modal>
  );
}

/** A password confirmation, then an action (turn off, or new recovery codes). */
function PasswordAction({ title, text, action, path, danger, onClose }: {
  title: string; text: string; action: string; path: string; danger?: boolean; onClose: () => void;
}) {
  const qc = useQueryClient();
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const done = () => { qc.invalidateQueries({ queryKey: ["2fa"] }); qc.invalidateQueries({ queryKey: ["me"] }); onClose(); };
  return (
    <Modal title={title} onClose={codes ? done : onClose}>
      {codes ? <RecoveryCodes codes={codes} onDone={done} /> : (
        <form className="space-y-3 text-sm" onSubmit={async (e) => {
          e.preventDefault(); setErr("");
          try { const r = await api<{ recovery_codes?: string[] }>(path, { body: { password } }); if (r.recovery_codes) setCodes(r.recovery_codes); else done(); }
          catch (x) { setErr((x as Error).message); }
        }}>
          <p>{text}</p>
          <input className="input w-full" type="password" autoFocus autoComplete="current-password" placeholder="Your password" value={password} onChange={(e) => setPassword(e.target.value)} />
          {err && <div className="text-crit text-xs">{err}</div>}
          <div className="flex justify-end gap-2"><button type="button" className="btn" onClick={onClose}>Cancel</button>
            <button className={`btn ${danger ? "text-crit" : "btn-primary"}`} disabled={!password}>{action}</button></div>
        </form>
      )}
    </Modal>
  );
}

/** The Profile section. */
export function TwoFactorSettings() {
  const { data } = useQuery({ queryKey: ["2fa"], queryFn: () => api<{ enabled: boolean; recovery_left: number }>("/auth/2fa") });
  const [open, setOpen] = useState<"setup" | "off" | "codes" | null>(null);
  useEffect(() => {  // from the reminder after sign-in: /profile#two-factor
    if (data && window.location.hash === "#two-factor") document.getElementById("two-factor")?.scrollIntoView({ behavior: "smooth" });
  }, [data]);
  if (!data) return null;
  return (
    <div className="space-y-3 text-sm">
      {data.enabled ? (
        <>
          <p className="flex items-center gap-2"><span className="pill pill-ok">On</span> Signing in asks for a code from your authenticator app.</p>
          <p className="text-xs text-muted">{data.recovery_left} recovery code{data.recovery_left === 1 ? "" : "s"} left.</p>
          <div className="flex flex-wrap gap-2">
            <button className="btn" onClick={() => setOpen("codes")}>New recovery codes</button>
            <button className="btn" onClick={() => setOpen("off")}>Turn off</button>
          </div>
        </>
      ) : (
        <>
          <p className="flex items-center gap-2"><span className="pill pill-warn">Off</span> Only your password protects this account.</p>
          <p className="text-xs text-muted">With two-factor login NETsync also asks for a 6-digit code from an app on your phone
            (Google Authenticator, Microsoft Authenticator, Authy, 1Password…).</p>
          <button className="btn btn-primary" onClick={() => setOpen("setup")}>Turn on two-factor login</button>
        </>
      )}
      {open === "setup" && <SetupWizard onClose={() => setOpen(null)} />}
      {open === "off" && <PasswordAction title="Turn off two-factor login" danger action="Turn off" path="/auth/2fa/disable"
        text="Signing in will ask only for your password again." onClose={() => setOpen(null)} />}
      {open === "codes" && <PasswordAction title="New recovery codes" action="Make new codes" path="/auth/2fa/recovery"
        text="Your old recovery codes stop working." onClose={() => setOpen(null)} />}
    </div>
  );
}
