import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import Login from "./Login";

afterEach(() => vi.restoreAllMocks());

function fill() {
  fireEvent.change(screen.getByLabelText("Username"), { target: { value: "alice" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pw" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("Login", () => {
  it("says where the first admin comes from on a fresh install only, for the bundle and the container (D115 U4.24)", async () => {
    vi.spyOn(api, "fetchSignInProviders").mockResolvedValue([]);
    const setup = vi.spyOn(api, "fetchSetup").mockResolvedValue({ first_run: true });
    const a = render(<Login onLogin={() => {}} />);
    const hint = await screen.findByText(/Setting up microcloud-ui\?/);
    expect(hint).toHaveTextContent("sudo mcui user add admin --role admin");
    expect(hint).toHaveTextContent("sudo podman exec -it mcui mcui user add admin --role admin");
    expect(hint).toHaveTextContent("Everyone else gets an account from an admin.");
    expect(screen.getByRole("link", { name: "Getting started (opens in a new tab)" })).toHaveAttribute("href", expect.stringMatching(/docs\/GETTING-STARTED\.md$/));
    a.unmount();
    // once there's an account, it's for nobody signing in here; an older server: no hint
    setup.mockResolvedValue({ first_run: false });
    const b = render(<Login onLogin={() => {}} />);
    await waitFor(() => expect(setup).toHaveBeenCalledTimes(2));
    await act(async () => {}); // its answer settled before checking (review)
    expect(screen.queryByText(/Setting up microcloud-ui\?/)).toBeNull();
    b.unmount();
    setup.mockRejectedValue(new Error("404"));
    render(<Login onLogin={() => {}} />);
    await waitFor(() => expect(setup).toHaveBeenCalledTimes(3));
    await act(async () => {});
    expect(screen.queryByText(/Setting up microcloud-ui\?/)).toBeNull();
  });

  it("logs in and reports the user", async () => {
    const me = { user: { username: "alice", role: "admin" as const }, csrf: "c" };
    const spy = vi.spyOn(api, "login").mockResolvedValue(me);
    const onLogin = vi.fn();
    render(<Login onLogin={onLogin} />);
    fill();
    expect(screen.getByRole("button")).toHaveTextContent("Signing in…");
    await vi.waitFor(() => expect(onLogin).toHaveBeenCalledWith(me));
    expect(spy).toHaveBeenCalledWith("alice", "pw");
  });

  it("shows the error and re-enables the button", async () => {
    vi.spyOn(api, "login").mockRejectedValue(new api.ApiError(401, "invalid username or password"));
    render(<Login onLogin={vi.fn()} />);
    fill();
    expect(await screen.findByRole("alert")).toHaveTextContent("invalid username or password");
    expect(screen.getByRole("button")).toBeEnabled();
  });

  it("stringifies non-Error failures", async () => {
    vi.spyOn(api, "login").mockRejectedValue("boom");
    render(<Login onLogin={vi.fn()} />);
    fill();
    expect(await screen.findByRole("alert")).toHaveTextContent("boom");
  });

  it("asks for a code after the right password, or a recovery code (D99)", async () => {
    const me = { user: { username: "alice", role: "admin" as const }, csrf: "c" };
    vi.spyOn(api, "login").mockResolvedValue({ second_factor: true, ticket: "t1" });
    const second = vi
      .spyOn(api, "loginSecond")
      .mockRejectedValueOnce(new api.ApiError(401, "wrong code"))
      .mockRejectedValueOnce(new api.ApiError(401, "sign-in expired: enter your password again"))
      .mockResolvedValue(me);
    const onLogin = vi.fn();
    render(<Login onLogin={onLogin} />);
    fill();
    const code = await screen.findByLabelText("The code from your authenticator app");
    fireEvent.change(code, { target: { value: "000000" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("wrong code");
    fireEvent.click(screen.getByRole("button", { name: "Use a recovery code" }));
    fireEvent.change(screen.getByLabelText("A recovery code"), { target: { value: "abcd-efgh-jkmn" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    // expired: back to the password
    expect(await screen.findByLabelText("Password")).toBeInTheDocument();
    expect(second).toHaveBeenLastCalledWith("t1", "abcd-efgh-jkmn");
    fill();
    fireEvent.click(await screen.findByRole("button", { name: "Use a recovery code" }));
    fireEvent.click(screen.getByRole("button", { name: "Use the authenticator app" }));
    fireEvent.change(screen.getByLabelText("The code from your authenticator app"), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await vi.waitFor(() => expect(onLogin).toHaveBeenCalledWith(me));
  });
});
