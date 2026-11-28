import { useState, type FormEvent } from "react";
import { login, loginSecond, type Me } from "./api";

export default function Login({ onLogin }: { onLogin: (me: Me) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [ticket, setTicket] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [recovery, setRecovery] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (ticket) {
        onLogin(await loginSecond(ticket, code));
        return;
      }
      const r = await login(username, password);
      if ("csrf" in r) {
        onLogin(r);
        return;
      }
      // the password was right; now a code (D99)
      setTicket(r.ticket);
      setPassword("");
      setBusy(false);
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setError(message);
      if (/expired/.test(message)) {
        setTicket(null);
        setCode("");
        setRecovery(false);
      }
      setBusy(false);
    }
  }

  if (ticket) {
    return (
      <form className="login" onSubmit={submit} aria-label="Sign in: second step">
        <h1>microcloud-ui</h1>
        <label>
          {recovery ? "A recovery code" : "The code from your authenticator app"}
          <input
            value={code}
            onChange={(e) => setCode(e.target.value)}
            autoComplete="one-time-code"
            inputMode={recovery ? "text" : "numeric"}
            autoFocus
            required
          />
        </label>
        {error && <p role="alert">{error}</p>}
        <button type="submit" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <button
          type="button"
          onClick={() => {
            setRecovery(!recovery);
            setCode("");
          }}
        >
          {recovery ? "Use the authenticator app" : "Use a recovery code"}
        </button>
      </form>
    );
  }

  return (
    <form className="login" onSubmit={submit} aria-label="Sign in">
      <h1>microcloud-ui</h1>
      <label>
        Username
        <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required />
      </label>
      <label>
        Password
        <input
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="current-password"
          required
        />
      </label>
      {error && <p role="alert">{error}</p>}
      <button type="submit" disabled={busy}>
        {busy ? "Signing in…" : "Sign in"}
      </button>
    </form>
  );
}
