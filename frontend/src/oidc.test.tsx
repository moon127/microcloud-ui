import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import Login from "./Login";
import AccountPage from "./pages/AccountPage";
import SettingsPage from "./pages/manage/SettingsPage";
import UsersPage from "./pages/manage/UsersPage";
import { renderAt, session } from "./test/render";

const SIGN_IN: api.SignInSettings = {
  require_2fa: "off",
  break_glass: "admin",
  without_2fa: [],
  password_signin: "on",
  password_users: ["ops"],
};
const GOOGLE: api.OidcProvider = {
  id: 1,
  name: "Example Ltd",
  kind: "google",
  enabled: true,
  client_id: "123.apps.googleusercontent.com",
  issuer: "",
  tenant: "",
  domains: ["example.org"],
  emails: [],
  anyone: false,
  secret_set: true,
  users: 4,
  slug: "abcdefgh1",
};

beforeEach(() => {
  vi.spyOn(api, "fetchNotifyKinds").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchKubernetesSetting").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchCephMaintenanceSetting").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchHostDeviceSettings").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchAlertSettings").mockReturnValue(new Promise(() => {}));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("OIDC sign-in (D98)", () => {
  it("offers the providers' buttons and says why a sign-in came back", async () => {
    vi.spyOn(api, "fetchSignInProviders").mockResolvedValue([{ id: 2, name: "Example Ltd", kind: "google" }]);
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, search: "?sign_in=refused", assign });
    render(<Login onLogin={vi.fn()} />);
    expect(screen.getByRole("alert")).toHaveTextContent("isn't allowed here");
    fireEvent.click(await screen.findByRole("button", { name: "Sign in with Example Ltd" }));
    expect(assign).toHaveBeenCalledWith("/api/auth/oidc/2/start");
  });

  it("lists, adds, edits and removes providers; switches password sign-in", async () => {
    vi.spyOn(api, "fetchSignInSettings").mockResolvedValue(SIGN_IN);
    vi.spyOn(api, "fetchOidcProviders").mockResolvedValue({
      redirect_uri: "https://mcui.example.org/api/auth/oidc/callback/",
      warning: "Google takes only names under a public domain",
      providers: [GOOGLE],
    });
    const save = vi.spyOn(api, "saveOidcProvider").mockResolvedValue(GOOGLE);
    const del = vi.spyOn(api, "deleteOidcProvider").mockResolvedValue();
    const upd = vi.spyOn(api, "updateSignInSettings").mockResolvedValue(SIGN_IN);
    renderAt(<SettingsPage />, { url: "/settings#sign-in" });
    expect(await screen.findByText("https://mcui.example.org/api/auth/oidc/callback/abcdefgh1")).toBeInTheDocument();
    const list = screen.getByRole("list", { name: "Sign-in providers" });
    expect(list).toHaveTextContent("Example Ltd (Google Workspace; 4 people)");
    fireEvent.click(screen.getByRole("button", { name: "Add a sign-in provider" }));
    expect(screen.getByText(/Google takes only names under a public domain/)).toBeInTheDocument();
    let d = within(screen.getByRole("dialog"));
    const shown = d.getByText(/^https:\/\/mcui\.example\.org\/api\/auth\/oidc\/callback\/[a-z0-9]{9}$/);
    fireEvent.change(d.getByLabelText("Kind"), { target: { value: "entra" } });
    expect(d.queryByLabelText(/Workspace domains/)).toBeNull();
    fireEvent.change(d.getByLabelText(/Tenant/), { target: { value: "contoso.example" } });
    fireEvent.change(d.getByLabelText(/Name/), { target: { value: "Contoso" } });
    fireEvent.change(d.getByLabelText("Client ID"), { target: { value: "app" } });
    fireEvent.change(d.getByLabelText("Client secret"), { target: { value: "s" } });
    fireEvent.click(d.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith(null, expect.objectContaining({ kind: "entra", tenant: "contoso.example", client_secret: "s", domains: [] })),
    );
    expect(shown.textContent).toBe(`https://mcui.example.org/api/auth/oidc/callback/${save.mock.calls[0][1].slug}`);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(within(list).getByRole("button", { name: "Edit" }));
    d = within(screen.getByRole("dialog"));
    expect(d.getByLabelText("Client secret")).toHaveAttribute("placeholder", "saved: leave empty to keep");
    fireEvent.change(d.getByLabelText(/Or these addresses/), { target: { value: "a@gmail.com, b@gmail.com" } });
    fireEvent.click(d.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(save).toHaveBeenLastCalledWith(1, expect.not.objectContaining({ client_secret: expect.anything() })),
    );
    expect(save.mock.calls[1][1].emails).toEqual(["a@gmail.com", "b@gmail.com"]);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Add a sign-in provider" }));
    d = within(screen.getByRole("dialog"));
    fireEvent.change(d.getByLabelText("Kind"), { target: { value: "generic" } });
    fireEvent.change(d.getByLabelText(/Issuer URL/), { target: { value: "https://id.example.org" } });
    fireEvent.click(d.getByLabelText(/Anyone the provider signs in/));
    fireEvent.click(d.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(save).toHaveBeenLastCalledWith(null, expect.objectContaining({ issuer: "https://id.example.org", anyone: true })));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(within(list).getByRole("button", { name: "Remove" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith(1));
    fireEvent.change(screen.getByLabelText(/still sign in with a password/), { target: { value: "ops, svc" } });
    fireEvent.click(screen.getByRole("button", { name: "Save the names" }));
    await waitFor(() => expect(upd).toHaveBeenCalledWith({ password_users: ["ops", "svc"] }));
    fireEvent.change(screen.getByLabelText(/still sign in with a password/), { target: { value: "ops, svc, typed" } });
    fireEvent.click(screen.getByRole("button", { name: "Switch password sign-in off" }));
    const c = within(screen.getByRole("dialog"));
    expect(c.getByText(/Only the break-glass account \(admin\) and ops, svc, typed/)).toBeInTheDocument();
    expect(c.getByRole("alert")).toHaveTextContent("That includes you (alice)");
    fireEvent.click(c.getByRole("button", { name: "Switch off" }));
    // the names typed go with it, saved or not (D98 review)
    await waitFor(() => expect(upd).toHaveBeenLastCalledWith({ password_signin: "off", password_users: ["ops", "svc", "typed"] }));
  });

  it("shows who signs in through a provider", async () => {
    vi.spyOn(api, "fetchUsers").mockResolvedValue([{ username: "ann@example.org", role: "project", grants: {}, provider: "Example Ltd" }]);
    renderAt(<UsersPage />);
    expect(await screen.findByText("(via Example Ltd)")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Edit/ }));
    expect(screen.getByText(/no password here/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/New password/)).toBeNull();
  });

  it("tells a provider's user where their sign-in is looked after", () => {
    const fetch2fa = vi.spyOn(api, "fetchTwoFactor");
    renderAt(<AccountPage />, { s: session({ user: { username: "ann@example.org", role: "project", provider: "Example Ltd" } }) });
    expect(screen.getByText(/looked after there/)).toHaveTextContent("Example Ltd");
    expect(fetch2fa).not.toHaveBeenCalled();
  });

  it("takes the reason out of the address once shown", () => {
    vi.spyOn(api, "fetchSignInProviders").mockResolvedValue([]);
    window.history.replaceState(null, "", "/?sign_in=busy&x=1#top");
    render(<Login onLogin={vi.fn()} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Too many sign-ins");
    expect(window.location.search).toBe("?x=1");
    expect(window.location.hash).toBe("#top");
    window.history.replaceState(null, "", "/");
  });

  it("tells an admin from a provider why they can't confirm a reset", async () => {
    vi.spyOn(api, "fetchUsers").mockResolvedValue([{ username: "vic", role: "viewer", grants: {}, two_factor: true }]);
    renderAt(<UsersPage />, { s: session({ user: { username: "ann@example.org", role: "admin", provider: "Example Ltd" } }) });
    fireEvent.click(await screen.findByRole("button", { name: /^Reset two-factor for/ }));
    expect(within(screen.getByRole("dialog")).getByRole("alert")).toHaveTextContent("local account");
  });
});
