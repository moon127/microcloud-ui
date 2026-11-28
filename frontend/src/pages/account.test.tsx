import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as api from "../api";
import { renderAt, session } from "../test/render";
import TwoFactorSetup, { QrCode } from "../TwoFactor";
import AccountPage from "./AccountPage";

afterEach(() => vi.restoreAllMocks());

describe("AccountPage (D99)", () => {
  it("turns two-factor on, with a QR code and recovery codes", async () => {
    vi.spyOn(api, "fetchTwoFactor")
      .mockResolvedValueOnce({ enabled: false, recovery_left: 0, required: false })
      .mockResolvedValue({ enabled: true, recovery_left: 10, required: false, totp: true });
    vi.spyOn(api, "setupTwoFactor")
      .mockRejectedValueOnce(new api.ApiError(500, "boom"))
      .mockResolvedValue({ secret: "JBSWY3DPEHPK3PXP", uri: "otpauth://totp/microcloud-ui%3Aalice?secret=JBSWY3DPEHPK3PXP" });
    const confirm = vi
      .spyOn(api, "confirmTwoFactor")
      .mockRejectedValueOnce(new api.ApiError(400, "wrong code: check the app's clock and try again"))
      .mockResolvedValue({ recovery_codes: ["aaaa-bbbb-cccc", "dddd-eeee-ffff"] });
    renderAt(<AccountPage />, { s: session({ user: { username: "alice", role: "admin", break_glass: true } }) });
    expect(await screen.findByText(/Off: you sign in with your password alone/)).toBeInTheDocument();
    expect(screen.getByText(/the break-glass account/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Turn on two-factor" }));
    fireEvent.click(screen.getByRole("button", { name: "Set up an authenticator app" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("boom");
    fireEvent.click(screen.getByRole("button", { name: "Set up an authenticator app" }));
    expect(await screen.findByRole("img", { name: "QR code for an authenticator app" })).toBeInTheDocument();
    expect(screen.getByText("JBSW Y3DP EHPK 3PXP")).toBeInTheDocument();
    const turnOn = screen.getByRole("button", { name: "Turn on" });
    expect(turnOn).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Enter the six-digit code it shows"), { target: { value: "123 456" } });
    fireEvent.click(turnOn);
    expect(await screen.findByRole("alert")).toHaveTextContent("wrong code");
    fireEvent.click(turnOn);
    expect(await screen.findByRole("list", { name: "Recovery codes" })).toHaveTextContent("aaaa-bbbb-cccc");
    expect(confirm).toHaveBeenLastCalledWith("123 456", undefined);
    fireEvent.click(screen.getByRole("button", { name: "I've kept them" }));
    expect(await screen.findByText(/On: .*10 recovery codes left/)).toBeInTheDocument();
  });

  it("makes new recovery codes and turns it off with a current code", async () => {
    vi.spyOn(api, "fetchTwoFactor").mockResolvedValue({ enabled: true, recovery_left: 3, required: false });
    const fresh = vi.spyOn(api, "newRecoveryCodes").mockResolvedValue({ recovery_codes: ["xxxx-yyyy-zzzz"] });
    const off = vi.spyOn(api, "removeTwoFactor").mockRejectedValueOnce(new api.ApiError(400, "wrong code")).mockResolvedValue();
    renderAt(<AccountPage />);
    fireEvent.click(await screen.findByRole("button", { name: "New recovery codes" }));
    fireEvent.change(screen.getByLabelText(/A current code/), { target: { value: "111111" } });
    fireEvent.click(screen.getByRole("button", { name: "Make new recovery codes" }));
    expect(await screen.findByText("xxxx-yyyy-zzzz")).toBeInTheDocument();
    expect(fresh).toHaveBeenCalledWith("111111");
    fireEvent.click(screen.getByRole("button", { name: "I've kept them" }));
    fireEvent.click(await screen.findByRole("button", { name: "Turn off" }));
    fireEvent.change(screen.getByLabelText(/A current code/), { target: { value: "222222" } });
    fireEvent.click(screen.getByRole("button", { name: "Turn two-factor off" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("wrong code");
    fireEvent.click(screen.getByRole("button", { name: "Turn two-factor off" }));
    await waitFor(() => expect(off).toHaveBeenCalledTimes(2));
    fireEvent.click(await screen.findByRole("button", { name: "New recovery codes" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByLabelText(/A current code/)).toBeNull();
  });

  it("can't turn off two-factor when it's required; changes the password", async () => {
    vi.spyOn(api, "fetchTwoFactor").mockResolvedValue({ enabled: true, recovery_left: 10, required: true, totp: true });
    const change = vi.spyOn(api, "changeMyPassword").mockResolvedValue();
    const s = session();
    renderAt(<AccountPage />, { s });
    expect(await screen.findByText(/Your account must use it/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Turn off" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Use a new authenticator app" }));
    expect(screen.getByText(/replaces the old one/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Current password"), { target: { value: "old" } });
    fireEvent.change(screen.getByLabelText("New password"), { target: { value: "new" } });
    fireEvent.change(screen.getByLabelText("New password again"), { target: { value: "nex" } });
    expect(screen.getByRole("alert")).toHaveTextContent("don't match");
    expect(screen.getByRole("button", { name: "Change password" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("New password again"), { target: { value: "new" } });
    fireEvent.click(screen.getByRole("button", { name: "Change password" }));
    await waitFor(() => expect(change).toHaveBeenCalledWith("old", "new"));
    await waitFor(() => expect(s.onExpired).toHaveBeenCalled()); // signed out: sign in again
  });

  it("draws a QR code from the URI alone", () => {
    renderAt(<QrCode text="otpauth://totp/a?secret=B" size={100} />);
    const svg = screen.getByRole("img");
    expect(svg).toHaveAttribute("width", "100");
    expect(svg.querySelector("path")?.getAttribute("d")).toMatch(/^M\d+ \d+h1v1h-1z/);
  });

  it("replacing an app asks for a code from the current one; copying says whether it worked", async () => {
    vi.spyOn(api, "fetchTwoFactor").mockResolvedValue({ enabled: true, recovery_left: 10, required: false, totp: true });
    vi.spyOn(api, "setupTwoFactor").mockResolvedValue({ secret: "JBSWY3DPEHPK3PXP", uri: "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP" });
    const confirm = vi.spyOn(api, "confirmTwoFactor").mockResolvedValue({ recovery_codes: ["aaaa-bbbb-cccc"] });
    renderAt(<AccountPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Use a new authenticator app" }));
    fireEvent.click(screen.getByRole("button", { name: "Set up a new app" }));
    fireEvent.change(await screen.findByLabelText("Enter the six-digit code it shows"), { target: { value: "123456" } });
    const turnOn = screen.getByRole("button", { name: "Turn on" });
    expect(turnOn).toBeDisabled(); // the current app's code is needed too
    fireEvent.change(screen.getByLabelText(/a code from your current app/), { target: { value: "654321" } });
    fireEvent.click(turnOn);
    await waitFor(() => expect(confirm).toHaveBeenCalledWith("123456", "654321"));
    const clipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");
    Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
    fireEvent.click(await screen.findByRole("button", { name: "Copy them" }));
    expect(screen.getByText(/isn.t on https/)).toBeInTheDocument();
    const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error("no"));
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    fireEvent.click(screen.getByRole("button", { name: "Copy them" }));
    expect(await screen.findByText("Copied.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Copy them" }));
    expect(await screen.findByText(/Couldn't copy/)).toBeInTheDocument();
    if (clipboard) Object.defineProperty(navigator, "clipboard", clipboard);
    else Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
  });

  it("goes back to signing in when the session ended meanwhile", async () => {
    vi.spyOn(api, "setupTwoFactor").mockRejectedValue(new api.ApiError(401, "not logged in"));
    const expired = vi.fn();
    renderAt(<TwoFactorSetup onDone={vi.fn()} onExpired={expired} />);
    fireEvent.click(screen.getByRole("button", { name: "Set up an authenticator app" }));
    await waitFor(() => expect(expired).toHaveBeenCalled());
  });
});
