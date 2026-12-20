import { useState } from "react";
import qrcode from "qrcode-generator";
import { ApiError, confirmTwoFactor, keyAssertOptions, setupTwoFactor } from "./api";
import { getKey, keyError, keysSupported } from "./webauthn";

/** The otpauth:// URI as a QR code, drawn as SVG squares (no HTML from the library). */
export function QrCode({ text, size = 200, label = "QR code for an authenticator app" }: { text: string; size?: number; label?: string }) {
  const qr = qrcode(0, "M");
  qr.addData(text);
  qr.make();
  const n = qr.getModuleCount();
  const cells: string[] = [];
  for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (qr.isDark(r, c)) cells.push(`M${c + 4} ${r + 4}h1v1h-1z`);
  return (
    <svg role="img" aria-label={label} width={size} height={size} viewBox={`0 0 ${n + 8} ${n + 8}`} className="qr">
      <rect width={n + 8} height={n + 8} fill="#fff" />
      <path d={cells.join("")} fill="#000" />
    </svg>
  );
}

/** Recovery codes, shown once: to print, copy or write down. */
export function RecoveryCodes({ codes }: { codes: string[] }) {
  const [copied, setCopied] = useState<string | null>(null);
  // the clipboard is only there on https (or localhost): say so, rather than seem to work
  const copy = () => {
    if (!navigator.clipboard) return setCopied("Can't copy here (the page isn't on https): write them down.");
    navigator.clipboard.writeText(codes.join("\n")).then(
      () => setCopied("Copied."),
      () => setCopied("Couldn't copy: write them down."),
    );
  };
  return (
    <div>
      <p>
        <strong>Recovery codes:</strong> each signs you in once if you lose your authenticator. Keep them somewhere safe
        (a password manager, or on paper); they won&apos;t be shown again.
      </p>
      <ul aria-label="Recovery codes" className="codes">
        {codes.map((c) => (
          <li key={c}>
            <code>{c}</code>
          </li>
        ))}
      </ul>
      <button type="button" onClick={copy}>
        Copy them
      </button>
      {copied && <span role="status"> {copied}</span>}
    </div>
  );
}

/** Setting up an authenticator app (D99): scan, confirm with a first code, keep the
 * recovery codes. ``onDone`` once the codes have been seen. */
export default function TwoFactorSetup({
  onDone,
  replacing = false,
  needsProof = replacing,
  withKey = false,
  onExpired,
  onCodes,
}: {
  onDone: () => void;
  /** the recovery codes are on screen (so nothing else should close them) */
  onCodes?: () => void;
  /** an app is set up already: the new one takes its place */
  replacing?: boolean;
  /** two-factor is on already: a current code (or key) is asked for too */
  needsProof?: boolean;
  /** the user has keys: one may stand in for that code */
  withKey?: boolean;
  /** the session ended meanwhile: back to signing in */
  onExpired?: () => void;
}) {
  const [key, setKey] = useState<{ secret: string; uri: string } | null>(null);
  const [code, setCode] = useState("");
  const [current, setCurrent] = useState("");
  const failed = (e: unknown) => {
    if (e instanceof ApiError && e.status === 401 && onExpired) return onExpired();
    setError((e as Error).message);
  };
  const [error, setError] = useState<string | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const start = async () => {
    setError(null);
    try {
      setKey(await setupTwoFactor());
    } catch (e) {
      failed(e);
    }
  };
  const confirm = async () => {
    setBusy(true);
    setError(null);
    try {
      setCodes((await confirmTwoFactor(code, needsProof ? current : undefined)).recovery_codes);
      onCodes?.();
    } catch (e) {
      failed(e);
    } finally {
      setBusy(false);
    }
  };
  if (codes) {
    return (
      <section aria-label="Two-factor is on">
        <p role="status">Two-factor sign-in is on{replacing ? " with the new app" : ""}.</p>
        <RecoveryCodes codes={codes} />
        <p>
          <button type="button" className="primary" onClick={onDone}>
            I&apos;ve kept them
          </button>
        </p>
      </section>
    );
  }
  if (!key) {
    return (
      <section aria-label="Set up two-factor">
        <p>
          Use an authenticator app: Google Authenticator, Microsoft Authenticator, 1Password, Bitwarden, Aegis, or Yubico
          Authenticator with a YubiKey. {replacing && "The new app replaces the old one once it's confirmed."}
        </p>
        <button type="button" className="primary" onClick={() => void start()}>
          {replacing ? "Set up a new app" : "Set up an authenticator app"}
        </button>
        {error && <p role="alert">{error}</p>}
      </section>
    );
  }
  return (
    <section aria-label="Set up two-factor">
      <ol>
        <li>
          Scan this with the app:
          <div>
            <QrCode text={key.uri} />
          </div>
          <span className="muted">
            Or type the key in: <code>{key.secret.match(/.{1,4}/g)?.join(" ")}</code>
          </span>
        </li>
        <li>
          <label className="field">
            Enter the six-digit code it shows
            <input
              inputMode="numeric"
              autoComplete="one-time-code"
              className="narrow"
              value={code}
              onChange={(e) => setCode(e.target.value)}
            />
          </label>
          {needsProof && (
            <label className="field">
              And {replacing ? "a code from your current app" : "your security key"} (or a recovery code), to show it&apos;s you
              <input autoComplete="off" className="narrow" value={current} onChange={(e) => setCurrent(e.target.value)} />
            </label>
          )}
          {needsProof && withKey && (
            <KeyProofButton
              label="Use my security key to confirm"
              onProof={(key) => {
                setBusy(true);
                setError(null);
                confirmTwoFactor(code, { key })
                  .then((r) => setCodes(r.recovery_codes), failed)
                  .finally(() => setBusy(false));
              }}
            />
          )}
          <button
            type="button"
            className="primary"
            disabled={busy || code.replace(/\s/g, "").length !== 6 || (needsProof && !current.trim())}
            onClick={() => void confirm()}
          >
            Turn on
          </button>
        </li>
      </ol>
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

/** "Use my security key" in place of typing a code: asks the server for a challenge,
 * the browser for the key, and hands over its answer. */
export function KeyProofButton({ onProof, label = "Use my security key" }: { onProof: (key: Record<string, unknown>) => void; label?: string }) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  if (!keysSupported()) return null;
  return (
    <>
      <button
        type="button"
        disabled={busy}
        onClick={() => {
          // once at a time: a second challenge would replace the first (D99 review)
          setError(null);
          setBusy(true);
          keyAssertOptions()
            .then(getKey)
            .then(onProof, (e: unknown) => setError(keyError(e)))
            .finally(() => setBusy(false));
        }}
      >
        {label}
      </button>
      {error && <span role="alert"> {error}</span>}
    </>
  );
}
