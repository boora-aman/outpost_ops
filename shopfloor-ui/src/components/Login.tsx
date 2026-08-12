import { useState } from "react";

import { ApiError, login } from "../lib/api";

interface Props {
  onSuccess: () => void;
}

export function Login({ onSuccess }: Props) {
  const [usr, setUsr] = useState("");
  const [pwd, setPwd] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(usr.trim(), pwd);
      onSuccess();
    } catch (caught) {
      setError(
        caught instanceof ApiError && caught.isAuthError
          ? "Wrong email or password."
          : caught instanceof Error
            ? caught.message
            : "Could not sign in.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-screen">
      <form className="card login-card" onSubmit={submit}>
        <div className="login-brand">
          <span className="login-logo">OP</span>
          <div>
            <h1>Shop Floor</h1>
            <p className="muted">Outpost Ops · ERPNext production</p>
          </div>
        </div>

        <label className="field">
          <span>Email</span>
          <input
            type="email"
            value={usr}
            onChange={(e) => setUsr(e.target.value)}
            autoComplete="username"
            required
            autoFocus
          />
        </label>

        <label className="field">
          <span>Password</span>
          <input
            type="password"
            value={pwd}
            onChange={(e) => setPwd(e.target.value)}
            autoComplete="current-password"
            required
          />
        </label>

        {error ? <p className="alert alert-error">{error}</p> : null}

        <button className="btn btn-primary btn-block" type="submit" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>

        <p className="muted small">
          This app is a separate client. It reaches ERPNext only through REST endpoints and the
          realtime socket.
        </p>
      </form>
    </div>
  );
}
