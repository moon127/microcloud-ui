import { lazy } from "react";
import { screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import { AppRoutes } from "./App";
import { featuresOn, type ExperimentalFeature } from "./experimental";
import { resetInstanceName } from "./serverInfo";
import { renderAt } from "./test/render";

const TRIAL: ExperimentalFeature = {
  name: "trial",
  title: "A trial",
  nav: { to: "/trial", label: "Trial" },
  routes: [
    { path: "trial", page: lazy(async () => ({ default: () => <h1>Trial page</h1> })) },
    // its file gone after an upgrade
    { path: "trial/broken", page: lazy(() => Promise.reject(new Error("Failed to fetch module"))) },
  ],
};

vi.mock("./experimental", async (real) => {
  const mod = await real<typeof import("./experimental")>();
  return { ...mod, featuresOn: (names: string[]) => mod.featuresOn(names, [TRIAL]) };
});

beforeEach(() => {
  resetInstanceName();
  vi.spyOn(api, "fetchProjects").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchAlerts").mockReturnValue(new Promise(() => {}));
});
afterEach(() => vi.restoreAllMocks());

describe("experimental features (D101)", () => {
  it("picks the listed features the server has on", () => {
    expect(featuresOn(["trial", "gone"], [TRIAL])).toEqual([TRIAL]);
    expect(featuresOn([], [TRIAL])).toEqual([]);
  });

  it("shows a feature's link, marked, and its page only when it's on", async () => {
    vi.spyOn(api, "fetchHealth").mockResolvedValue({ status: "ok", version: "1", experimental: ["trial"] });
    renderAt(<AppRoutes />, { url: "/trial" });
    expect(await screen.findByRole("heading", { name: "Trial page" })).toBeInTheDocument();
    const link = screen.getByRole("link", { name: /Trial/ });
    expect(link).toHaveTextContent("experimental");
    expect(link).toHaveAttribute("title", expect.stringMatching(/^Experimental/));
  });

  it("has no link or page when it's off", async () => {
    const health = vi.spyOn(api, "fetchHealth").mockResolvedValue({ status: "ok", version: "1", experimental: [] });
    renderAt(<AppRoutes />, { url: "/trial" });
    expect(await screen.findByText("Page not found.")).toBeInTheDocument();
    await vi.waitFor(() => expect(health).toHaveBeenCalled());
    expect(screen.queryByRole("link", { name: /Trial/ })).toBeNull();
  });

  it("a page that won't load says so, and the rest of the app stays", async () => {
    vi.spyOn(api, "fetchHealth").mockResolvedValue({ status: "ok", version: "1", experimental: ["trial"] });
    vi.spyOn(console, "error").mockImplementation(() => {}); // React reports the caught error
    renderAt(<AppRoutes />, { url: "/trial/broken" });
    expect(await screen.findByText(/couldn.t be loaded/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Overview" })).toBeInTheDocument();
  });
});
