import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import Login from "./Login";
import AccountPage from "./pages/AccountPage";
import UsersPage from "./pages/manage/UsersPage";
import { renderAt } from "./test/render";
import { _test, createKey, getKey, keyError, keysSupported, keysUnsupportedReason } from "./webauthn";

const bytes = (s: string) => new TextEncoder().encode(s).buffer;
const b64 = (s: string) => _test.fromBytes(bytes(s))!;

/** A browser with WebAuthn, answering as a key would. */
function fakeBrowser() {
  vi.stubGlobal("isSecureContext", true);
  vi.stubGlobal("PublicKeyCredential", function PublicKeyCredential() {});
  const cred = (response: object) => ({
    id: b64("cred"),
    rawId: bytes("cred"),
    type: "public-key",
    response,
    authenticatorAttachment: "cross-platform",
    getClientExtensionResults: () => ({}),
  });
  const create = vi.fn().mockResolvedValue(
    cred({ clientDataJSON: bytes("{}"), attestationObject: bytes("att"), getTransports: () => ["usb"] }),
  );
  const get = vi.fn().mockResolvedValue(
    cred({ clientDataJSON: bytes("{}"), authenticatorData: bytes("ad"), signature: bytes("sig"), userHandle: bytes("u") }),
  );
  Object.defineProperty(navigator, "credentials", { value: { create, get }, configurable: true });
  return { create, get };
}

beforeEach(() => fakeBrowser());
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("WebAuthn in the browser (D99 step 2)", () => {
  it("converts options and answers", async () => {
    expect(_test.fromBytes(_test.toBytes("aGk"))).toBe("aGk");
    expect(_test.fromBytes(null)).toBeUndefined();
    const { create, get } = fakeBrowser();
    const made = await createKey({ challenge: b64("ch"), user: { id: b64("u1"), name: "a" }, excludeCredentials: [{ id: b64("x"), type: "public-key" }] });
    const pk = create.mock.calls[0][0].publicKey;
    expect(new TextDecoder().decode(pk.challenge)).toBe("ch");
    expect(new TextDecoder().decode(pk.user.id)).toBe("u1");
    expect(made).toMatchObject({ id: b64("cred"), rawId: b64("cred"), response: { attestationObject: b64("att"), transports: ["usb"] } });
    const got = await getKey({ challenge: b64("ch"), allowCredentials: [{ id: b64("cred"), type: "public-key" }] });
    expect(get.mock.calls[0][0].publicKey.allowCredentials[0].id.byteLength).toBe(4);
    expect(got).toMatchObject({ response: { authenticatorData: b64("ad"), signature: b64("sig"), userHandle: b64("u") } });
    get.mockResolvedValueOnce(null);
    await expect(getKey({ challenge: b64("ch") })).rejects.toThrow("no key answered");
    expect(keyError(new DOMException("x", "NotAllowedError"))).toMatch(/cancelled/);
    expect(keyError(new DOMException("x", "InvalidStateError"))).toMatch(/set up already/);
    expect(keyError(new Error("other"))).toBe("other");
    expect(keysSupported()).toBe(true);
    vi.stubGlobal("isSecureContext", false);
    expect(keysSupported()).toBe(false);
    expect(keysUnsupportedReason()).toMatch(/https/);
    vi.stubGlobal("isSecureContext", true);
    vi.stubGlobal("PublicKeyCredential", undefined);
    expect(keysUnsupportedReason()).toMatch(/browser/);
  });

  it("signs in with a key, and only offers what the account has", async () => {
    const me = { user: { username: "alice", role: "admin" as const }, csrf: "c" };
    vi.spyOn(api, "login").mockResolvedValue({ second_factor: true, ticket: "t1", methods: ["key", "recovery"] });
    vi.spyOn(api, "loginKeyOptions").mockResolvedValue({ challenge: b64("ch") });
    const second = vi.spyOn(api, "loginSecond").mockRejectedValueOnce(new api.ApiError(401, "wrong code")).mockResolvedValue(me);
    const onLogin = vi.fn();
    render(<Login onLogin={onLogin} />);
    fireEvent.change(screen.getByLabelText("Username"), { target: { value: "alice" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    const key = await screen.findByRole("button", { name: "Use your security key" });
    expect(screen.queryByLabelText("The code from your authenticator app")).toBeNull(); // no app
    fireEvent.click(key);
    expect(await screen.findByRole("alert")).toHaveTextContent("wrong code");
    fireEvent.click(screen.getByRole("button", { name: "Use your security key" }));
    await waitFor(() => expect(onLogin).toHaveBeenCalledWith(me));
    expect(second.mock.calls[1][1]).toMatchObject({ key: { id: b64("cred") } });
    // the recovery code way, and back
    fireEvent.click(screen.getByRole("button", { name: "Use a recovery code" }));
    expect(screen.getByLabelText("A recovery code")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
  });

  it("adds, lists and removes keys on Your account", async () => {
    vi.spyOn(api, "fetchTwoFactor")
      .mockResolvedValueOnce({ enabled: false, recovery_left: 0, required: false, totp: false, keys: [] })
      .mockResolvedValue({
        enabled: true,
        recovery_left: 10,
        required: true,
        totp: false,
        keys: [{ id: 3, name: "YubiKey 5", created_at: 1_800_000_000, last_used_at: null }],
      });
    const opts = vi.spyOn(api, "keyOptions").mockResolvedValue({ challenge: b64("c"), user: { id: b64("u") } });
    const added = vi.spyOn(api, "addKey").mockResolvedValue({ recovery_codes: ["aaaa-bbbb-cccc"] });
    vi.spyOn(api, "keyAssertOptions").mockResolvedValue({ challenge: b64("c") });
    const removed = vi.spyOn(api, "removeKey").mockRejectedValueOnce(new api.ApiError(409, "two-factor is required")).mockResolvedValue();
    renderAt(<AccountPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Add a security key or passkey" }));
    expect(screen.queryByLabelText(/Your password, to confirm/)).toBeNull(); // first factor: no password
    fireEvent.change(screen.getByLabelText("A name for it"), { target: { value: "YubiKey 5" } });
    fireEvent.click(screen.getByRole("button", { name: /Add it/ }));
    expect(await screen.findByText("aaaa-bbbb-cccc")).toBeInTheDocument();
    expect(opts).toHaveBeenCalledWith(undefined, undefined);
    expect(added.mock.calls[0][1]).toBe("YubiKey 5");
    fireEvent.click(screen.getByRole("button", { name: "I've kept them" }));
    const list = await screen.findByRole("list", { name: "Your keys" });
    expect(list).toHaveTextContent("YubiKey 5");
    expect(list).toHaveTextContent("not used yet");
    fireEvent.click(screen.getByRole("button", { name: "Remove YubiKey 5" }));
    expect(screen.getByRole("button", { name: "Add a security key or passkey" })).toBeDisabled(); // one step at a time
    expect(screen.getByText(/It's your only key/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Your password"), { target: { value: "pw" } });
    const submit = screen.getAllByRole("button", { name: "Remove" }).at(-1)!;
    expect(submit).toBeDisabled(); // a second factor too (D99 review)
    fireEvent.change(screen.getByLabelText(/And a current code/), { target: { value: "123456" } });
    fireEvent.click(submit);
    expect(await screen.findByRole("alert")).toHaveTextContent("required");
    fireEvent.click(screen.getByRole("button", { name: "Confirm with a key, then remove" }));
    await waitFor(() => expect(removed).toHaveBeenLastCalledWith(3, "pw", { key: expect.objectContaining({ id: b64("cred") }) }));
    expect(removed.mock.calls[0][2]).toEqual({ code: "123456" });
    // a second key needs the password; a cancelled prompt says so
    fireEvent.click(await screen.findByRole("button", { name: "Add a security key or passkey" }));
    fireEvent.change(screen.getByLabelText("A name for it"), { target: { value: "phone" } });
    const add = screen.getByRole("button", { name: /Add it/ });
    expect(add).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/Your password, to confirm/), { target: { value: "pw" } });
    expect(add).toBeDisabled(); // and a current factor
    fireEvent.change(screen.getByLabelText(/And a current code/), { target: { value: "654321" } });
    (navigator.credentials.create as ReturnType<typeof vi.fn>).mockRejectedValueOnce(new DOMException("x", "NotAllowedError"));
    fireEvent.click(add);
    expect(await screen.findByRole("alert")).toHaveTextContent(/cancelled/);
    added.mockResolvedValueOnce({ recovery_codes: null });
    fireEvent.click(screen.getByRole("button", { name: "Confirm with a key I have, then add" }));
    await waitFor(() => expect(opts).toHaveBeenLastCalledWith("pw", { key: expect.objectContaining({ id: b64("cred") }) }));
    expect(opts.mock.calls[1]).toEqual(["pw", { code: "654321" }]);
    fireEvent.click(await screen.findByRole("button", { name: "Add a security key or passkey" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  });

  it("confirms with a key instead of a code; says when keys can't work here", async () => {
    vi.spyOn(api, "fetchTwoFactor").mockResolvedValue({
      enabled: true,
      recovery_left: 9,
      required: false,
      totp: true,
      keys: [{ id: 3, name: "k", created_at: 1, last_used_at: 2 }],
    });
    vi.spyOn(api, "keyAssertOptions").mockResolvedValue({ challenge: b64("c") });
    const fresh = vi.spyOn(api, "newRecoveryCodes").mockResolvedValue({ recovery_codes: ["x"] });
    renderAt(<AccountPage />);
    fireEvent.click(await screen.findByRole("button", { name: "New recovery codes" }));
    fireEvent.click(screen.getByRole("button", { name: "Make new recovery codes with my security key" }));
    await waitFor(() => expect(fresh).toHaveBeenCalledWith({ key: expect.objectContaining({ id: b64("cred") }) }));
    vi.stubGlobal("isSecureContext", false);
    fireEvent.click(screen.getByRole("button", { name: "I've kept them" }));
    expect(await screen.findByText(/need the app on https/)).toBeInTheDocument();
  });

  it("an admin confirms a reset with their key", async () => {
    vi.spyOn(api, "fetchUsers").mockResolvedValue([{ username: "vic", role: "viewer", grants: {}, two_factor: true }]);
    vi.spyOn(api, "keyAssertOptions").mockResolvedValue({ challenge: b64("c") });
    const reset = vi.spyOn(api, "resetTwoFactor").mockResolvedValue();
    renderAt(<UsersPage />);
    fireEvent.click(await screen.findByRole("button", { name: /^Reset two-factor for/ }));
    fireEvent.change(screen.getByLabelText(/Your own password/), { target: { value: "mine" } });
    fireEvent.click(screen.getByRole("button", { name: "Or your security key instead of a code" }));
    expect(await screen.findByRole("button", { name: "Your key answered ✓" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Reset" }));
    await waitFor(() =>
      expect(reset).toHaveBeenCalledWith("vic", { confirm_password: "mine", confirm_key: expect.objectContaining({ id: b64("cred") }) }),
    );
  });

  it("names IP addresses and certificate trouble; key-only users add an app with their key", async () => {
    vi.stubGlobal("location", { ...window.location, hostname: "192.0.2.10" });
    expect(keysSupported()).toBe(false);
    expect(keysUnsupportedReason()).toMatch(/not an IP address/);
    vi.stubGlobal("location", { ...window.location, hostname: "localhost" });
    expect(keyError(new DOMException("x", "SecurityError"))).toMatch(/certificate your browser trusts/);
    vi.spyOn(api, "fetchTwoFactor").mockResolvedValue({
      enabled: true,
      recovery_left: 10,
      required: false,
      totp: false,
      keys: [{ id: 1, name: "k", created_at: 1, last_used_at: null }],
    });
    vi.spyOn(api, "setupTwoFactor").mockResolvedValue({ secret: "JBSWY3DPEHPK3PXP", uri: "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP" });
    vi.spyOn(api, "keyAssertOptions").mockResolvedValue({ challenge: b64("c") });
    const confirm = vi.spyOn(api, "confirmTwoFactor").mockResolvedValue({ recovery_codes: ["a"] });
    renderAt(<AccountPage />);
    const table = await screen.findByRole("table", { name: "Your sign-in methods" });
    expect(table).toHaveTextContent("Authenticator appnot set up");
    expect(table).toHaveTextContent("1 set up (below)");
    fireEvent.click(screen.getByRole("button", { name: "Add an authenticator app" }));
    fireEvent.click(screen.getByRole("button", { name: "Set up an authenticator app" }));
    expect(screen.queryByText(/replaces the old one/)).toBeNull();
    fireEvent.change(await screen.findByLabelText("Enter the six-digit code it shows"), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Use my security key to confirm" }));
    await waitFor(() => expect(confirm).toHaveBeenCalledWith("123456", { key: expect.objectContaining({ id: b64("cred") }) }));
  });

  it("removes just the app when there are keys; the login page says why keys can't work", async () => {
    vi.spyOn(api, "fetchTwoFactor").mockResolvedValue({
      enabled: true,
      recovery_left: 10,
      required: false,
      totp: true,
      keys: [{ id: 1, name: "k", created_at: 1, last_used_at: null }],
    });
    const gone = vi.spyOn(api, "removeApp").mockResolvedValue();
    const view = renderAt(<AccountPage />);
    const appRow = (await screen.findByText("Authenticator app", { selector: "td" })).closest("tr")!;
    fireEvent.click(within(appRow).getByRole("button", { name: "Remove the authenticator app" }));
    fireEvent.change(screen.getByLabelText(/A current code/), { target: { value: "111111" } });
    fireEvent.click(screen.getByRole("button", { name: "Remove the app" }));
    await waitFor(() => expect(gone).toHaveBeenCalledWith("111111"));
    fireEvent.click(await screen.findByRole("button", { name: "Turn two-factor off (all methods)" }));
    expect(screen.getByText(/removes the app, every key/)).toBeInTheDocument();
    view.unmount();
    vi.stubGlobal("isSecureContext", false);
    vi.spyOn(api, "login").mockResolvedValue({ second_factor: true, ticket: "t1", methods: ["key", "recovery"] });
    render(<Login onLogin={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Username"), { target: { value: "a" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "p" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText(/need the app on https/)).toBeInTheDocument();
  });
});
