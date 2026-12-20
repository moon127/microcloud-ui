import { screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as rootApi from "../../api";
import { AppRoutes } from "../../App";
import { resetInstanceName } from "../../serverInfo";
import { renderAt } from "../../test/render";
import * as api from "./api";

beforeEach(() => {
  resetInstanceName();
  vi.spyOn(rootApi, "fetchProjects").mockReturnValue(new Promise(() => {}));
  vi.spyOn(rootApi, "fetchAlerts").mockReturnValue(new Promise(() => {}));
});
afterEach(() => vi.restoreAllMocks());

describe("Kubernetes, part of the app as a beta (D105)", () => {
  it("is in the menu, marked beta, and its pages open, when it's on", async () => {
    vi.spyOn(rootApi, "fetchHealth").mockResolvedValue({ status: "ok", version: "1", kubernetes: true });
    vi.spyOn(api, "fetchClusters").mockResolvedValue([]);
    vi.spyOn(api, "fetchUplinks").mockResolvedValue([]);
    vi.spyOn(api, "fetchNetworks").mockResolvedValue([]);
    vi.spyOn(api, "fetchDns").mockResolvedValue({ dns: null });
    renderAt(<AppRoutes />, { url: "/kubernetes" });
    expect(await screen.findByRole("heading", { name: /Kubernetes/ })).toHaveTextContent("beta");
    const link = screen.getByRole("link", { name: /^Kubernetes\s*beta/ });
    expect(link).toHaveTextContent("beta");
    expect(link).toHaveAttribute("title", expect.stringMatching(/^Beta/));
    expect(link).not.toHaveTextContent("experimental");
  });

  it("has no menu entry or page when it's off", async () => {
    const health = vi.spyOn(rootApi, "fetchHealth").mockResolvedValue({ status: "ok", version: "1" });
    renderAt(<AppRoutes />, { url: "/kubernetes" });
    expect(await screen.findByText("Page not found.")).toBeInTheDocument();
    await vi.waitFor(() => expect(health).toHaveBeenCalled());
    expect(screen.queryByRole("link", { name: /^Kubernetes/ })).toBeNull();
  });
});
