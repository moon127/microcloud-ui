import { useState } from "react";
import { changeMyPassword, fetchTwoFactor, newRecoveryCodes, removeTwoFactor } from "../api";
import { useActions } from "../actions";
import { useSession } from "../session";
import TwoFactorSetup, { RecoveryCodes } from "../TwoFactor";
import { useApi } from "../useApi";

/** Your own password and two-factor sign-in (D99). */
export default function AccountPage() {
  const { user, onExpired } = useSession();
  const [version, setVersion] = useState(0);
  const status = useApi(`2fa:${version}`, fetchTwoFactor);
  const [mode, setMode] = useState<"setup" | "codes" | "remove" | null>(null);
  const refresh = () => {
    setMode(null);
    setVersion((v) => v + 1);
  };
  return (
    <>
      <h1>Your account</h1>
      <p>
        {user.username}
        {user.break_glass && (
          <>
            {" "}
            <strong>(the break-glass account)</strong>: the local cluster admin for when other sign-ins don&apos;t work. It
            can&apos;t be removed or demoted in the app, and every sign-in with it raises an alert.
          </>
        )}
      </p>

      <h2>Two-factor sign-in</h2>
      {status.error && <p role="alert">{status.error}</p>}
      {status.data && (
        <>
          <p>
            {status.data.enabled
              ? `On: you sign in with your password and a code from your authenticator app. ${status.data.recovery_left} recovery codes left.`
              : "Off: you sign in with your password alone."}
            {status.data.required && " Your account must use it."}
          </p>
          {mode === "setup" && <TwoFactorSetup replacing={status.data.enabled} onDone={refresh} />}
          {mode === "codes" && <CodeAction label="Make new recovery codes" action={newRecoveryCodes} onDone={refresh} />}
          {mode === "remove" && <CodeAction label="Turn two-factor off" action={removeTwoFactor} onDone={refresh} />}
          {mode === null && (
            <p className="actions">
              <button type="button" className={status.data.enabled ? "" : "primary"} onClick={() => setMode("setup")}>
                {status.data.enabled ? "Use a new authenticator app" : "Turn on two-factor"}
              </button>
              {status.data.enabled && (
                <button type="button" onClick={() => setMode("codes")}>
                  New recovery codes
                </button>
              )}
              {status.data.enabled && !status.data.required && (
                <button type="button" className="danger" onClick={() => setMode("remove")}>
                  Turn off
                </button>
              )}
            </p>
          )}
          {mode !== null && (
            <button type="button" onClick={() => setMode(null)}>
              Cancel
            </button>
          )}
        </>
      )}

      <h2>Password</h2>
      <PasswordForm onChanged={onExpired} />
    </>
  );
}

/** A step that needs one of your current codes (authenticator or recovery). */
function CodeAction({
  label,
  action,
  onDone,
}: {
  label: string;
  action: (code: string) => Promise<{ recovery_codes: string[] } | void>;
  onDone: () => void;
}) {
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  if (codes) {
    return (
      <>
        <RecoveryCodes codes={codes} />
        <button type="button" className="primary" onClick={onDone}>
          I&apos;ve kept them
        </button>
      </>
    );
  }
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        setError(null);
        action(code).then(
          (r) => (r ? setCodes(r.recovery_codes) : onDone()),
          (err: Error) => setError(err.message),
        );
      }}
    >
      <label className="field">
        A current code from your authenticator app (or a recovery code)
        <input value={code} autoComplete="one-time-code" className="narrow" onChange={(e) => setCode(e.target.value)} />
      </label>
      <button type="submit" className="primary" disabled={!code.trim()}>
        {label}
      </button>
      {error && <p role="alert">{error}</p>}
    </form>
  );
}

function PasswordForm({ onChanged }: { onChanged: () => void }) {
  const { run } = useActions();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const mismatch = again !== "" && next !== again;
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        void run("Change your password", () => changeMyPassword(current, next)).then((ok) => ok && onChanged());
      }}
    >
      <p className="muted">Changing it signs you out everywhere: sign in again with the new one.</p>
      <label className="field">
        Current password
        <input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
      </label>
      <label className="field">
        New password
        <input type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />
      </label>
      <label className="field">
        New password again
        <input type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} />
      </label>
      {mismatch && <p role="alert">The new passwords don&apos;t match.</p>}
      <button type="submit" className="primary" disabled={!current || !next || next !== again}>
        Change password
      </button>
    </form>
  );
}
