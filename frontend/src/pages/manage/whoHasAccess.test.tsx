import { screen, within } from "@testing-library/react";
import { Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../../api";
import { renderAt, session } from "../../test/render";
import ProjectPage from "./ProjectPage";
import WhoHasAccess from "./WhoHasAccess";

afterEach(() => vi.restoreAllMocks());
beforeEach(() => {
  vi.spyOn(api, "fetchNotifyKinds").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchSignInSettings").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchChannels").mockReturnValue(new Promise(() => {}));
});

const users: api.User[] = [
  { username: "vic", role: "viewer", grants: {} },
  { username: "alice", role: "admin", grants: {} },
  { username: "pat", role: "project", grants: { web: "operator", lab: "viewer" } },
  { username: "ada", role: "project", grants: { web: "admin" }, host_devices: ["web"], provider: "Google" },
  { username: "lee", role: "project", grants: { lab: "admin" } },
];

describe("Who has access (D115 U3.15)", () => {
  it("lists the project users granted it, and the cluster roles", async () => {
    vi.spyOn(api, "fetchUsers").mockResolvedValue(users);
    renderAt(<WhoHasAccess project="web" />);
    const rows = (await screen.findAllByRole("row")).slice(1).map((r) => r.textContent);
    expect(rows).toEqual(["ada (via Google)project admin + host devices", "patproject operator"]);
    expect(screen.getByText(/Also every project, with a cluster role/)).toHaveTextContent(
      "alice (cluster admin), vic (cluster viewer).",
    );
    expect(screen.getByRole("link", { name: "Give someone access on Users" })).toHaveAttribute("href", "/users");
  });

  it("says when no project user has it, and shows an error", async () => {
    vi.spyOn(api, "fetchUsers").mockResolvedValueOnce([users[2]]);
    renderAt(<WhoHasAccess project="other" />);
    expect(await screen.findByText("No project users yet.")).toBeInTheDocument();
    expect(screen.queryByText(/with a cluster role/)).toBeNull();
  });

  it("a project named like an object's own property isn't everyone's (review)", async () => {
    vi.spyOn(api, "fetchUsers").mockResolvedValue(users);
    renderAt(<WhoHasAccess project="constructor" />);
    expect(await screen.findByText("No project users yet.")).toBeInTheDocument();
  });

  it("shows the users list's error", async () => {
    vi.spyOn(api, "fetchUsers").mockRejectedValue(new Error("boom"));
    renderAt(<WhoHasAccess project="web" />);
    expect(await screen.findByRole("alert")).toHaveTextContent("boom");
  });

  it("is on a project's page for cluster admins only", async () => {
    vi.spyOn(api, "fetchProject").mockResolvedValue({ name: "web", description: "", config: {}, used_by: [] });
    const fetch = vi.spyOn(api, "fetchUsers").mockResolvedValue(users);
    const page = (s = session()) =>
      renderAt(
        <Routes>
          <Route path="/projects/:name" element={<ProjectPage />} />
        </Routes>,
        { url: "/projects/web", s },
      );
    const { unmount } = page();
    const section = await screen.findByRole("region", { name: "Who has access" });
    expect(await within(section).findByText("pat")).toBeInTheDocument();
    unmount();
    fetch.mockClear();
    page(session({ user: { username: "v", role: "viewer" } }));
    await screen.findByRole("heading", { name: "Project web" });
    expect(screen.queryByRole("region", { name: "Who has access" })).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
  });
});
