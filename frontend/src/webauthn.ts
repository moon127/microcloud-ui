/** The browser side of security keys and passkeys (WebAuthn, D99 step 2): the server's
 * JSON options to the binary the browser takes, and the key's answer back to JSON (as
 * ``PublicKeyCredential.toJSON()`` gives it, done by hand for browsers without it). */

type Json = Record<string, unknown>;

const toBytes = (b64url: string): ArrayBuffer => {
  const b64 = b64url.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (b64url.length % 4)) % 4);
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out.buffer;
};

const fromBytes = (buf: ArrayBuffer | null | undefined): string | undefined => {
  if (!buf) return undefined;
  let bin = "";
  for (const b of new Uint8Array(buf)) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
};

const descriptors = (list: unknown) =>
  ((list as Json[] | undefined) ?? []).map((d) => ({ ...d, id: toBytes(d.id as string) }) as PublicKeyCredentialDescriptor);

// an IPv4 or IPv6 address: WebAuthn takes names only (D99 review)
const atAddress = (host: string) => /^[\d.]+$/.test(host) || host.includes(":") || host.startsWith("[");

/** Security keys work here: a browser that has them, on https (or localhost), at a name. */
export const keysSupported = (): boolean =>
  typeof window !== "undefined" && window.isSecureContext && !!window.PublicKeyCredential && !atAddress(window.location.hostname);

/** Why keys don't work here, for the page. */
export const keysUnsupportedReason = (): string =>
  !window.isSecureContext
    ? "Security keys need the app on https (or localhost)."
    : atAddress(window.location.hostname)
      ? "Security keys need the app at a name, not an IP address (set public_url, and use that address)."
      : "This browser doesn't support security keys.";

function answer(cred: Credential | null): Json {
  if (!cred) throw new Error("no key answered");
  const pk = cred as PublicKeyCredential;
  const r = pk.response as AuthenticatorAttestationResponse & AuthenticatorAssertionResponse;
  const response: Json = { clientDataJSON: fromBytes(r.clientDataJSON) };
  if ("attestationObject" in r && r.attestationObject) {
    response.attestationObject = fromBytes(r.attestationObject);
    response.transports = typeof r.getTransports === "function" ? r.getTransports() : [];
  } else {
    response.authenticatorData = fromBytes(r.authenticatorData);
    response.signature = fromBytes(r.signature);
    const handle = fromBytes(r.userHandle);
    if (handle) response.userHandle = handle;
  }
  return {
    id: pk.id,
    rawId: fromBytes(pk.rawId),
    type: pk.type,
    response,
    clientExtensionResults: pk.getClientExtensionResults(),
    authenticatorAttachment: pk.authenticatorAttachment ?? undefined,
  };
}

/** Add a key: the browser asks the user to touch it (or use their passkey). */
export async function createKey(options: Json): Promise<Json> {
  const user = options.user as Json;
  const publicKey = {
    ...options,
    challenge: toBytes(options.challenge as string),
    user: { ...user, id: toBytes(user.id as string) },
    excludeCredentials: descriptors(options.excludeCredentials),
  } as unknown as PublicKeyCredentialCreationOptions;
  return answer(await navigator.credentials.create({ publicKey }));
}

/** Prove it's you with one of your keys. */
export async function getKey(options: Json): Promise<Json> {
  const publicKey = {
    ...options,
    challenge: toBytes(options.challenge as string),
    allowCredentials: descriptors(options.allowCredentials),
  } as unknown as PublicKeyCredentialRequestOptions;
  return answer(await navigator.credentials.get({ publicKey }));
}

/** A failed or cancelled key prompt, said plainly. */
export const keyError = (e: unknown): string =>
  e instanceof DOMException && e.name === "NotAllowedError"
    ? "The key wasn't used (cancelled, or it took too long)."
    : e instanceof DOMException && e.name === "InvalidStateError"
      ? "That key is set up already."
      : e instanceof DOMException && e.name === "SecurityError"
        ? "Security keys need the app at a name (not an IP address), with a certificate your browser trusts."
        : (e as Error).message;

export const _test = { toBytes, fromBytes };
