import { useEffect, useState, type FormEvent } from "react";
import { fetchSetup, fetchSignInProviders, login, loginKeyOptions, loginSecond, type Me, type SecondStep } from "./api";
import { heading, useInstanceName } from "./serverInfo";
import { getKey, keyError, keysSupported, keysUnsupportedReason } from "./webauthn";

// why an OIDC sign-in came back without a session (D98): plain words, not the provider's
const OIDC_REASONS: Record<string, string> = {
  busy: "Too many sign-ins are under way: wait a few minutes.",
  expired: "The sign-in took too long, or was started in another browser: try again.",
  refused: "The provider said no, or this account isn't allowed here.",
  failed: "That sign-in didn't work: try again, or ask a cluster admin.",
};

/** Sign-in buttons for the providers a cluster admin set up (D98). */
function Providers() {
  const [providers, setProviders] = useState<{ id: number; name: string }[]>([]);
  useEffect(() => {
    let live = true;
    fetchSignInProviders().then(
      (p) => live && setProviders(p),
      () => undefined, // none, or the server is away: the password form still works
    );
    return () => {
      live = false;
    };
  }, []);
  if (!providers.length) return null;
  return (
    <div className="providers">
      {providers.map((p) => (
        <button key={p.id} type="button" className="primary" onClick={() => window.location.assign(`/api/auth/oidc/${p.id}/start`)}>
          Sign in with {p.name}
        </button>
      ))}
      <p className="muted">or with a username and password:</p>
    </div>
  );
}

/** The reason an OIDC sign-in came back, read once and taken out of the address (so it
 * isn't shown again after a later sign-out, D98 review). */
function takeReason(): string | null {
  const params = new URLSearchParams(window.location.search);
  const why = params.get("sign_in");
  if (why) {
    params.delete("sign_in");
    const rest = params.toString();
    window.history.replaceState(null, "", window.location.pathname + (rest ? `?${rest}` : "") + window.location.hash);
  }
  return why;
}

export default function Login({ onLogin }: { onLogin: (me: Me) => void }) {
  const [why] = useState(takeReason);
  const name = useInstanceName();
  // a fresh install with no account yet: say how the first admin is made (D115 review)
  const [firstRun, setFirstRun] = useState(false);
  useEffect(() => {
    let live = true;
    fetchSetup().then(
      (s) => live && setFirstRun(s.first_run),
      () => undefined, // an older server, or away: no hint
    );
    return () => {
      live = false;
    };
  }, []);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [ticket, setTicket] = useState<string | null>(null);
  const [methods, setMethods] = useState<SecondStep["methods"]>([]);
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
      setMethods(r.methods ?? ["totp", "recovery"]);
      // keys only: no code to type, so ask for the key straight away
      setRecovery(!(r.methods ?? ["totp"]).includes("totp") && !(r.methods ?? []).includes("key"));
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

  const signInWithKey = async () => {
    if (!ticket) return;
    setBusy(true);
    setError(null);
    try {
      const options = await loginKeyOptions(ticket);
      onLogin(await loginSecond(ticket, { key: await getKey(options) }));
    } catch (err) {
      const message = keyError(err);
      setError(message);
      if (/expired/.test(message)) setTicket(null);
      setBusy(false);
    }
  };
  const hasKey = !!methods?.includes("key");
  const hasApp = !!methods?.includes("totp");

  if (ticket) {
    return (
      <form className="login" onSubmit={submit} aria-label="Sign in: second step">
        <h1>{heading(name)}</h1>
        {hasKey && (
          <button type="button" className="primary" disabled={busy || !keysSupported()} onClick={() => void signInWithKey()}>
            Use your security key
          </button>
        )}
        {hasKey && !keysSupported() && <p className="muted">{keysUnsupportedReason()}</p>}
        {(hasApp || recovery) && (
        <label>
          {recovery ? "A recovery code" : "The code from your authenticator app"}
          <input
            value={code}
            onChange={(e) => setCode(e.target.value)}
            autoComplete="one-time-code"
            inputMode={recovery ? "text" : "numeric"}
            autoFocus={!hasKey}
            required
          />
        </label>
        )}
        {error && <p role="alert">{error}</p>}
        {(hasApp || recovery) && (
          <button type="submit" disabled={busy}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
        )}
        <button
          type="button"
          onClick={() => {
            setRecovery(!recovery);
            setCode("");
          }}
        >
          {recovery ? (hasApp ? "Use the authenticator app" : "Back") : "Use a recovery code"}
        </button>
      </form>
    );
  }

  return (
    <form className="login" onSubmit={submit} aria-label="Sign in">
      <h1>{heading(name)}</h1>
      {why && OIDC_REASONS[why] && <p role="alert">{OIDC_REASONS[why]}</p>}
      <Providers />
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
      {/* first run: the account comes from the machine, not this page (D115 U4.24) */}
      {/* only until the first account exists: then it's for nobody signing in here (review) */}
      {firstRun && (
      <p className="muted">
        Setting up microcloud-ui? The first admin account is made on its machine:{" "}
        <code>sudo mcui user add admin --role admin</code>, or in the container{" "}
        <code>sudo podman exec -it mcui mcui user add admin --role admin</code> (
        <a href="https://github.com/moon127/microcloud-ui/blob/main/docs/GETTING-STARTED.md" target="_blank" rel="noreferrer">
          Getting started
        </a>
        ). Everyone else gets an account from an admin.
      </p>
      )}
    </form>
  );
}
