import { useEffect, useState } from "react";
import {
  addKey,
  changeMyPassword,
  fetchTwoFactor,
  keyOptions,
  newRecoveryCodes,
  removeApp,
  removeKey,
  removeTwoFactor,
  type Proof,
  type SecurityKey,
  type TwoFactorStatus,
} from "../api";
import { useActions } from "../actions";
import { useSession } from "../session";
import TwoFactorSetup, { KeyProofButton, RecoveryCodes } from "../TwoFactor";
import { createKey, keyError, keysSupported, keysUnsupportedReason } from "../webauthn";
import { useApi } from "../useApi";

/** Your own password and two-factor sign-in (D99). */
export default function AccountPage() {
  const { user } = useSession();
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

      {user.provider ? (
        <p>
          You sign in through <strong>{user.provider}</strong>: your password and two-factor sign-in are looked after there.
        </p>
      ) : (
        <LocalAccount />
      )}
    </>
  );
}

/** A local account's two-factor and password. */
function LocalAccount() {
  const { onExpired } = useSession();
  const [version, setVersion] = useState(0);
  const status = useApi(`2fa:${version}`, fetchTwoFactor);
  const [mode, setMode] = useState<"setup" | "codes" | "remove" | "app" | null>(null);
  const refresh = () => {
    setMode(null);
    setVersion((v) => v + 1);
  };
  return (
    <>
      <h2>Two-factor sign-in</h2>
      {status.error && <p role="alert">{status.error}</p>}
      {status.data && (
        <Methods
          s={status.data}
          mode={mode}
          setMode={setMode}
          refresh={refresh}
        />
      )}

      <h2>Password</h2>
      <PasswordForm onChanged={onExpired} />
    </>
  );
}

/** Every way you can give the second factor, each with what you can do with it: an
 * authenticator app, any number of security keys and passkeys, recovery codes. */
function Methods({
  s,
  mode,
  setMode,
  refresh,
}: {
  s: TwoFactorStatus;
  mode: "setup" | "codes" | "remove" | "app" | null;
  setMode: (m: "setup" | "codes" | "remove" | "app" | null) => void;
  refresh: () => void;
}) {
  const keys = s.keys ?? [];
  const withKey = keys.length > 0;
  // the app is the last factor while two-factor is required: it can be replaced, not removed
  const appRemovable = !!s.totp && (withKey || !s.required);
  const methods = (s.totp ? 1 : 0) + keys.length;
  // new recovery codes on screen: only "I've kept them" closes them (D99 review)
  const [showingCodes, setShowingCodes] = useState(false);
  // a key being added or removed below: one step at a time
  const [keyBusy, setKeyBusy] = useState(false);
  const busy = mode !== null || keyBusy;
  const done = () => {
    setShowingCodes(false);
    refresh();
  };
  const codes = () => setShowingCodes(true);
  return (
    <>
      <p>
        {s.enabled
          ? `On: after your password, ${methods === 1 ? "your sign-in method below" : `any one of your ${methods} sign-in methods below`}${s.recovery_left ? " (or a recovery code)" : ""}.`
          : "Off: you sign in with your password alone. Add an authenticator app, a security key or a passkey (or several) to turn it on."}
        {s.required && " Your account must use it."}
      </p>
      <h3>Your sign-in methods</h3>
      <div className="scroll">
        <table aria-label="Your sign-in methods">
          <thead>
            <tr>
              <th>Method</th>
              <th>Status</th>
              <th>
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>Authenticator app</td>
              <td>{s.totp ? "set up" : <span className="muted">not set up</span>}</td>
              <td>
                <span className="actions">
                  <button type="button" className={s.enabled ? "" : "primary"} onClick={() => setMode("setup")} disabled={busy}>
                    {s.totp ? "Use a new app instead" : "Add an authenticator app"}
                  </button>
                  {appRemovable && (
                    <button type="button" aria-label="Remove the authenticator app" onClick={() => setMode("app")} disabled={busy}>
                      Remove
                    </button>
                  )}
                </span>
              </td>
            </tr>
            <tr>
              <td>Security keys and passkeys</td>
              <td>{withKey ? `${keys.length} set up (below)` : <span className="muted">none</span>}</td>
              <td className="muted">Add or remove them below</td>
            </tr>
            <tr>
              <td>Recovery codes</td>
              <td>{s.enabled ? `${s.recovery_left} left` : <span className="muted">come with your first method</span>}</td>
              <td>
                {s.enabled && (
                  <button type="button" onClick={() => setMode("codes")} disabled={busy}>
                    New recovery codes
                  </button>
                )}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      {mode === "setup" && (
        <TwoFactorSetup replacing={!!s.totp} needsProof={s.enabled} withKey={withKey} onDone={done} onCodes={codes} />
      )}
      {mode === "app" && (
        <>
          {!withKey && <p className="muted">It's your only method: this turns two-factor off, and the recovery codes go too.</p>}
          <CodeAction label="Remove the app" action={removeApp} withKey={withKey} onDone={done} />
        </>
      )}
      {mode === "codes" && (
        <CodeAction label="Make new recovery codes" action={newRecoveryCodes} withKey={withKey} onDone={done} onCodes={codes} />
      )}
      {mode === "remove" && (
        <>
          <p className="muted">This removes the app, every key and the recovery codes: you sign in with your password alone.</p>
          <CodeAction label="Turn two-factor off" action={removeTwoFactor} withKey={withKey} onDone={done} />
        </>
      )}
      {mode !== null && !showingCodes && (
        <p>
          <button type="button" onClick={() => setMode(null)}>
            Cancel
          </button>
        </p>
      )}
      <h3>Security keys and passkeys</h3>
      <Keys
        keys={keys}
        enabled={s.enabled}
        required={s.required}
        hasApp={!!s.totp}
        locked={mode !== null}
        onBusy={setKeyBusy}
        onChanged={refresh}
      />
      {s.enabled && !s.required && !busy && (
        <p>
          <button type="button" className="danger" onClick={() => setMode("remove")}>
            Turn two-factor off (all methods)
          </button>
        </p>
      )}
    </>
  );
}

/** A step that needs one of your current codes (authenticator or recovery). */
function CodeAction({
  label,
  action,
  onDone,
  onCodes,
  withKey = false,
}: {
  label: string;
  action: (proof: string | Proof) => Promise<{ recovery_codes: string[] } | void>;
  onDone: () => void;
  onCodes?: () => void;
  withKey?: boolean;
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
  const go = (proof: string | Proof) => {
    setError(null);
    action(proof).then(
      (r) => {
        if (!r) return onDone();
        setCodes(r.recovery_codes);
        onCodes?.();
      },
      (err: Error) => setError(err.message),
    );
  };
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        go(code);
      }}
    >
      <label className="field">
        A current code from your authenticator app (or a recovery code)
        <input value={code} autoComplete="one-time-code" className="narrow" onChange={(e) => setCode(e.target.value)} />
      </label>
      <button type="submit" className="primary" disabled={!code.trim()}>
        {label}
      </button>{" "}
      {withKey && <KeyProofButton label={`${label} with my security key`} onProof={(key) => go({ key })} />}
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

const day = (t: number) => new Date(t * 1000).toLocaleDateString();

/** Security keys and passkeys (WebAuthn, D99 step 2): list, add, remove. */
function Keys({
  keys,
  enabled,
  required,
  hasApp,
  locked = false,
  onBusy,
  onChanged,
}: {
  keys: SecurityKey[];
  enabled: boolean;
  required: boolean;
  hasApp: boolean;
  /** another step is open above */
  locked?: boolean;
  /** a key is being added or removed (or its codes shown) */
  onBusy?: (busy: boolean) => void;
  onChanged: () => void;
}) {
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<SecurityKey | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const busy = adding || !!removing || !!codes;
  useEffect(() => onBusy?.(busy), [busy, onBusy]);
  // with two-factor on: the password and a current second factor (D99 review)
  const add = async (proof?: Proof) => {
    setError(null);
    try {
      const options = await keyOptions(enabled ? password : undefined, enabled ? (proof ?? { code }) : undefined);
      const r = await addKey(await createKey(options), name.trim());
      setAdding(false);
      setName("");
      setPassword("");
      setCode("");
      if (r.recovery_codes) setCodes(r.recovery_codes);
      else onChanged();
    } catch (e) {
      setError(keyError(e));
    }
  };
  const remove = async (proof?: Proof) => {
    if (!removing) return;
    setError(null);
    try {
      await removeKey(removing.id, password, proof ?? { code });
      setRemoving(null);
      setPassword("");
      setCode("");
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  };
  if (codes) {
    return (
      <>
        <p role="status">Two-factor sign-in is on, with your key.</p>
        <RecoveryCodes codes={codes} />
        <button
          type="button"
          className="primary"
          onClick={() => {
            setCodes(null);
            onChanged();
          }}
        >
          I&apos;ve kept them
        </button>
      </>
    );
  }
  return (
    <section aria-label="Security keys">
      <p className="muted">
        A YubiKey or other FIDO2 key, Windows Hello, Touch ID or a passkey on your phone: touch it (or unlock) after your
        password instead of typing a code.
      </p>
      {keys.length > 0 && (
        <ul aria-label="Your keys">
          {keys.map((k) => (
            <li key={k.id}>
              <strong>{k.name}</strong>{" "}
              <span className="muted">
                added {day(k.created_at)}
                {k.last_used_at ? `, last used ${day(k.last_used_at)}` : ", not used yet"}
              </span>{" "}
              <button
                type="button"
                className="danger"
                aria-label={`Remove ${k.name}`}
                disabled={locked || busy}
                onClick={() => setRemoving(k)}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}
      {!keysSupported() ? (
        <p className="muted">{keysUnsupportedReason()}</p>
      ) : adding ? (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void add();
          }}
        >
          <label className="field">
            A name for it
            <input value={name} placeholder="e.g. YubiKey 5, work laptop" onChange={(e) => setName(e.target.value)} />
          </label>
          {enabled && (
            <>
              <label className="field">
                Your password, to confirm it&apos;s you
                <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
              </label>
              <label className="field">
                And a current code (app or recovery), or use a key you have below
                <input className="narrow" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} />
              </label>
            </>
          )}
          <button type="submit" className="primary" disabled={!name.trim() || (enabled && (!password || !code.trim()))}>
            Add it: touch the key when asked
          </button>{" "}
          {enabled && keys.length > 0 && name.trim() && password && (
            <KeyProofButton label="Confirm with a key I have, then add" onProof={(key) => void add({ key })} />
          )}{" "}
          <button type="button" onClick={() => setAdding(false)}>
            Cancel
          </button>
        </form>
      ) : (
        <button type="button" disabled={locked || !!removing} onClick={() => setAdding(true)}>
          Add a security key or passkey
        </button>
      )}
      {removing && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void remove();
          }}
        >
          <p>
            Remove {removing.name}?
            {keys.length === 1 &&
              !hasApp &&
              (required
                ? " It's your only key: you need an app or another key first."
                : " It's your only second factor: this turns two-factor off, and the recovery codes go too.")}
          </p>
          <label className="field">
            Your password
            <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
          </label>
          <label className="field">
            And a current code (app or recovery), or touch a key below
            <input className="narrow" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} />
          </label>
          <button type="submit" className="danger" disabled={!password || !code.trim()}>
            Remove
          </button>{" "}
          {password && <KeyProofButton label="Confirm with a key, then remove" onProof={(key) => void remove({ key })} />}{" "}
          <button type="button" onClick={() => setRemoving(null)}>
            Cancel
          </button>
        </form>
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
