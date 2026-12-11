import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, auth, Me } from "../api";
import { Icon } from "../components/Icon";
import { useTheme } from "../theme";
import { appName, Art, LogoIcon, useApplyBranding, useBrandLogo } from "../components/Brand";
import { TWO_FACTOR_PROMPT } from "../components/TwoFactor";

export default function Login() {
  const branding = useApplyBranding();
  const logo = useBrandLogo(branding);
  const nav = useNavigate();
  const { theme, toggle } = useTheme();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [needCode, setNeedCode] = useState(false); // two-factor login: the password was right, now the code
  const [code, setCode] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      const r = await api<{ token?: string; totp_required?: boolean; suggest_2fa?: boolean; recovery_left?: number | null }>(
        "/auth/login", { body: { username, password, code: needCode ? code : undefined } });
      if (r.totp_required || !r.token) { setNeedCode(true); setCode(""); return; }
      auth.set(r.token);
      // shown once after this sign-in (components/TwoFactor.tsx): turn on 2FA, or few recovery codes left
      if (r.suggest_2fa) sessionStorage.setItem(TWO_FACTOR_PROMPT, "suggest");
      else if (r.recovery_left != null && r.recovery_left <= 2) sessionStorage.setItem(TWO_FACTOR_PROMPT, `recovery:${r.recovery_left}`);
      const me = await api<Me>("/auth/me").catch(() => null);
      nav(me?.preferences.landing_page ?? "/");
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="min-h-full flex items-center justify-center gap-10 xl:gap-24 px-4 py-10 bg-bg">
      <button onClick={toggle} className="fixed top-4 right-4 p-2 rounded-lg text-fg2 hover:bg-inset" aria-label="Toggle theme">
        <Icon name={theme === "dark" ? "sun" : "moon"} className="w-5 h-5" />
      </button>
      <form onSubmit={submit} className="card w-full max-w-sm p-7 space-y-5">
        <div className="flex items-center gap-3">
          {logo ? <img src={logo} alt={appName(branding)} className="h-10 max-w-[14rem] object-contain object-left" /> : <>
            <LogoIcon className="w-10 h-10" />
            <div>
              <div className="text-lg font-semibold text-strong tracking-tight">{appName(branding)}</div>
              <div className="text-xs text-muted">Network monitoring</div>
            </div>
          </>}
        </div>
        {needCode ? (
          <div>
            <label className="label">Code from your authenticator app</label>
            <input className="input w-full font-mono tracking-widest text-center text-lg" autoFocus inputMode="numeric"
              autoComplete="one-time-code" placeholder="123456" value={code} onChange={(e) => setCode(e.target.value)} />
            <p className="text-xs text-muted mt-1.5">Lost your phone? Type one of your recovery codes instead.</p>
          </div>
        ) : <>
          <div>
            <label className="label">Username</label>
            <input className="input w-full" autoFocus autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} />
          </div>
          <div>
            <label className="label">Password</label>
            <input className="input w-full" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
          </div>
        </>}
        {error && <div className="text-crit text-xs">{error}</div>}
        <button className="btn btn-primary w-full py-2.5 text-sm" disabled={busy || (needCode && !code.trim())}>
          {busy ? "Signing in…" : needCode ? "Verify" : "Sign in"}</button>
        {needCode && <button type="button" className="text-xs text-muted hover:text-fg w-full"
          onClick={() => { setNeedCode(false); setCode(""); setPassword(""); setError(""); }}>Back</button>}
      </form>
      <Art name="signin" className="hidden lg:block w-[min(36rem,42vw)] h-auto" />
    </div>
  );
}
