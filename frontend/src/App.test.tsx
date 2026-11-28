import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App, { AppRoutes } from "./App";
import * as api from "./api";
import { renderAt } from "./test/render";

const me = { user: { username: "alice", role: "viewer" as const }, csrf: "c" };
const live: api.LiveMetrics = { scraped_at: null, interval_seconds: 15, members: [], instances: [] };

beforeEach(() => {
  vi.spyOn(api, "fetchServer").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchLiveMetrics").mockResolvedValue(live);
  vi.spyOn(api, "fetchTop").mockResolvedValue({ metric: "cpu", unit: "percent", rows: [] });
  vi.spyOn(api, "fetchInstances").mockResolvedValue([]);
});
afterEach(() => vi.restoreAllMocks());

describe("App", () => {
  it("shows the dashboard for a logged-in user", async () => {
    vi.spyOn(api, "fetchMe").mockResolvedValue(me);
    render(<App />);
    expect(screen.getByRole("status")).toHaveTextContent("Checking session");
    expect(await screen.findByRole("link", { name: "alice" })).toBeInTheDocument();
  });

  it("shows the login form when not logged in, then the dashboard", async () => {
    vi.spyOn(api, "fetchMe").mockRejectedValue(new api.ApiError(401, "not logged in"));
    vi.spyOn(api, "login").mockResolvedValue(me);
    render(<App />);
    fireEvent.change(await screen.findByLabelText("Username"), { target: { value: "alice" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("link", { name: "alice" })).toBeInTheDocument();
  });

  it("signs out back to the login form even if logout fails", async () => {
    vi.spyOn(api, "fetchMe").mockResolvedValue(me);
    const out = vi.spyOn(api, "logout").mockRejectedValue(new Error("gone"));
    const csrf = vi.spyOn(api, "setCsrf");
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByLabelText("Username")).toBeInTheDocument();
    expect(out).toHaveBeenCalled();
    expect(csrf).toHaveBeenCalledWith(null);
  });

  it("shows an error when the backend is unreachable", async () => {
    vi.spyOn(api, "fetchMe").mockRejectedValue(new Error("boom"));
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Backend unreachable: boom");
  });

  it("stringifies non-Error rejections", async () => {
    vi.spyOn(api, "fetchMe").mockRejectedValue("nope");
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Backend unreachable: nope");
  });

  it("ignores results after unmount", async () => {
    let reject!: (e: unknown) => void;
    vi.spyOn(api, "fetchMe").mockReturnValue(new Promise((_, r) => (reject = r)));
    const { unmount } = render(<App />);
    unmount();
    reject(new Error("late"));
    await Promise.resolve();
  });
});

describe("routes", () => {
  it("renders pages inside the layout and a not-found page", async () => {
    renderAt(<AppRoutes />, { url: "/instances" });
    expect(await screen.findByRole("heading", { name: "Instances" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Instances" })).toHaveClass("active");
  });

  it("shows not found for unknown paths", () => {
    renderAt(<AppRoutes />, { url: "/nope" });
    expect(screen.getByText("Page not found.")).toBeInTheDocument();
  });

  it("sends someone who must have two-factor to set it up first (D99)", async () => {
    vi.spyOn(api, "fetchMe").mockResolvedValue({ ...me, needs_2fa: true });
    vi.spyOn(api, "setupTwoFactor").mockResolvedValue({ secret: "JBSWY3DPEHPK3PXP", uri: "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP" });
    vi.spyOn(api, "confirmTwoFactor").mockResolvedValue({ recovery_codes: ["aaaa-bbbb-cccc"] });
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Set up two-factor sign-in" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Set up an authenticator app" }));
    fireEvent.change(await screen.findByLabelText("Enter the six-digit code it shows"), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Turn on" }));
    fireEvent.click(await screen.findByRole("button", { name: "I've kept them" }));
    expect(await screen.findByRole("link", { name: "alice" })).toBeInTheDocument();
  });
});
