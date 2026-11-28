import { useState } from "react";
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
        <>
          <p>
            {status.data.enabled
              ? `On: you sign in with your password and then ${[status.data.totp && "a code from your authenticator app", status.data.keys?.length && "a security key"].filter(Boolean).join(" or ")}. ${status.data.recovery_left} recovery codes left.`
              : "Off: you sign in with your password alone."}
            {status.data.required && " Your account must use it."}
          </p>
          {mode === "setup" && (
            <TwoFactorSetup
              replacing={!!status.data.totp}
              needsProof={status.data.enabled}
              withKey={!!status.data.keys?.length}
              onDone={refresh}
            />
          )}
          {mode === "app" && (
            <CodeAction label="Remove the app" action={removeApp} withKey={!!status.data.keys?.length} onDone={refresh} />
          )}
          <h3>Security keys and passkeys</h3>
          <Keys
            keys={status.data.keys ?? []}
            enabled={status.data.enabled}
            required={status.data.required}
            hasApp={!!status.data.totp}
            onChanged={refresh}
          />
          {mode === "codes" && (
            <CodeAction label="Make new recovery codes" action={newRecoveryCodes} withKey={!!status.data.keys?.length} onDone={refresh} />
          )}
          {mode === "remove" && (
            <>
              <p className="muted">This removes the app, every key and the recovery codes: you sign in with your password alone.</p>
              <CodeAction label="Turn two-factor off" action={removeTwoFactor} withKey={!!status.data.keys?.length} onDone={refresh} />
            </>
          )}
          {mode === null && (
            <p className="actions">
              <button type="button" className={status.data.enabled ? "" : "primary"} onClick={() => setMode("setup")}>
                {status.data.totp ? "Use a new authenticator app" : status.data.enabled ? "Add an authenticator app" : "Turn on two-factor"}
              </button>
              {status.data.enabled && (
                <button type="button" onClick={() => setMode("codes")}>
                  New recovery codes
                </button>
              )}
              {status.data.totp && !!status.data.keys?.length && (
                <button type="button" onClick={() => setMode("app")}>
                  Remove the app (keep the keys)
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
  withKey = false,
}: {
  label: string;
  action: (proof: string | Proof) => Promise<{ recovery_codes: string[] } | void>;
  onDone: () => void;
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
      (r) => (r ? setCodes(r.recovery_codes) : onDone()),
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
  onChanged,
}: {
  keys: SecurityKey[];
  enabled: boolean;
  required: boolean;
  hasApp: boolean;
  onChanged: () => void;
}) {
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<SecurityKey | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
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
              <button type="button" className="danger" onClick={() => setRemoving(k)}>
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
        <button type="button" onClick={() => setAdding(true)}>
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
