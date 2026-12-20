import { sortEach } from "../../test/sort";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as api from "../../api";
import { renderAt, session } from "../../test/render";
import UsersPage from "./UsersPage";

afterEach(() => vi.restoreAllMocks());

const users: api.User[] = [
  { username: "alice", role: "admin", grants: {} },
  { username: "vic", role: "viewer", grants: {} },
  { username: "pat", role: "project", grants: { web: "operator" } },
  { username: "new", role: "project", grants: {} },
];
const projects: api.Project[] = [
  { name: "web", description: "", config: { restricted: "true" }, used_by: [] },
  { name: "open", description: "", config: {}, used_by: [] },
];
const dialog = () => within(screen.getByRole("dialog"));
const row = (name: string) => screen.getByText(name, { selector: "td" }).closest("tr")!;

describe("UsersPage (D81)", () => {
  it("lists users with their role and projects; only cluster admins see it", async () => {
    vi.spyOn(api, "fetchUsers").mockResolvedValue(users);
    renderAt(<UsersPage />);
    expect(await screen.findByText("pat")).toBeInTheDocument();
    expect(row("pat")).toHaveTextContent("project userweb: operator");
    expect(row("new")).toHaveTextContent("none yet");
    expect(row("vic")).toHaveTextContent("cluster viewerall");
    // no Projects button for a global role; no deleting yourself
    expect(within(row("vic")).queryByRole("button", { name: "Projects" })).toBeNull();
    expect(within(row("alice")).queryByRole("button", { name: "Delete" })).toBeNull();
    sortEach(screen.getByRole("table"));
  });

  it("refuses anyone but a cluster admin", () => {
    renderAt(<UsersPage />, { s: session({ user: { username: "v", role: "viewer" } }) });
    expect(screen.getByRole("alert")).toHaveTextContent("needs the cluster admin role");
  });

  it("creates, edits and deletes users", async () => {
    vi.spyOn(api, "fetchUsers").mockResolvedValue(users);
    const create = vi.spyOn(api, "createUser").mockResolvedValue(users[2]);
    const update = vi.spyOn(api, "updateUser").mockResolvedValue(users[2]);
    const del = vi.spyOn(api, "deleteUser").mockResolvedValue();
    renderAt(<UsersPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Create user" }));
    fireEvent.click(dialog().getByRole("button", { name: "Create" }));
    expect(dialog().getByRole("alert")).toHaveTextContent("Enter a username and a password");
    fireEvent.change(dialog().getByLabelText("Username"), { target: { value: " bob " } });
    fireEvent.change(dialog().getByLabelText("Password"), { target: { value: "pw" } });
    expect(dialog().getByText("Grant projects once the user exists.")).toBeInTheDocument();
    fireEvent.click(dialog().getByRole("button", { name: "Create" }));
    expect(create).toHaveBeenCalledWith("bob", "pw", "project");
    expect(await screen.findByText(/✓ Create user bob/)).toBeInTheDocument();

    fireEvent.click(within(row("pat")).getByRole("button", { name: "Edit" }));
    fireEvent.change(dialog().getByLabelText("Role"), { target: { value: "viewer" } });
    expect(dialog().getByText(/grants no longer apply/)).toBeInTheDocument();
    fireEvent.change(dialog().getByLabelText(/New password/), { target: { value: "s3cret" } });
    // setting someone's password asks for your own (D99)
    fireEvent.change(dialog().getByLabelText(/Your own password/), { target: { value: "mine" } });
    fireEvent.click(dialog().getByRole("button", { name: "Save" }));
    expect(update).toHaveBeenCalledWith("pat", { role: "viewer", password: "s3cret", confirm_password: "mine" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    // nothing changed: nothing sent
    fireEvent.click(within(row("vic")).getByRole("button", { name: "Edit" }));
    fireEvent.click(dialog().getByRole("button", { name: "Save" }));
    expect(update).toHaveBeenCalledTimes(1);

    fireEvent.click(within(row("vic")).getByRole("button", { name: "Delete" }));
    fireEvent.click(dialog().getByRole("button", { name: "Delete" }));
    expect(del).toHaveBeenCalledWith("vic");
  });

  it("shows the break-glass account and two-factor, and resets it with your own password and code", async () => {
    const marked: api.User[] = [
      { username: "alice", role: "admin", grants: {}, break_glass: true, two_factor: true },
      { username: "vic", role: "viewer", grants: {}, two_factor: true },
      { username: "bob", role: "admin", grants: {} },
    ];
    vi.spyOn(api, "fetchUsers").mockResolvedValue(marked);
    const reset = vi.spyOn(api, "resetTwoFactor").mockRejectedValueOnce(new api.ApiError(400, "wrong code")).mockResolvedValue();
    renderAt(<UsersPage />, { s: session({ user: { username: "bob", role: "admin", two_factor: true } }) });
    const alice = (await screen.findByText(/^alice/, { selector: "td" })).closest("tr")!;
    expect(alice).toHaveTextContent("alice (break-glass)");
    expect(within(alice).queryByRole("button", { name: "Delete" })).toBeNull(); // can't be removed
    expect(row("bob")).toHaveTextContent("off");
    expect(within(row("bob")).queryByRole("button", { name: "Reset two-factor" })).toBeNull();
    fireEvent.click(within(row("vic")).getByRole("button", { name: "Reset two-factor" }));
    fireEvent.change(dialog().getByLabelText(/Your own password/), { target: { value: "mine" } });
    fireEvent.change(dialog().getByLabelText(/Your two-factor code/), { target: { value: "123456" } });
    fireEvent.click(dialog().getByRole("button", { name: "Reset" }));
    await waitFor(() => expect(reset).toHaveBeenCalledWith("vic", { confirm_password: "mine", confirm_code: "123456" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument(); // refused: stays open to fix
    fireEvent.click(dialog().getByRole("button", { name: "Reset" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(within(alice).getByRole("button", { name: "Edit" }));
    expect(dialog().getByText(/it stays a cluster admin/)).toBeInTheDocument();
  });

  it("grants projects, warning that operator and admin need a restricted one", async () => {
    vi.spyOn(api, "fetchUsers").mockResolvedValue(users);
    vi.spyOn(api, "fetchProjects").mockResolvedValue(projects);
    const grant = vi.spyOn(api, "setGrant").mockResolvedValue(users[2]);
    const remove = vi.spyOn(api, "removeGrant").mockResolvedValue(users[2]);
    renderAt(<UsersPage />);
    fireEvent.click(within(await waitFor(() => row("pat"))).getByRole("button", { name: "Projects" }));
    await dialog().findByRole("option", { name: "web (restricted)" });
    fireEvent.click(dialog().getByRole("button", { name: "Remove" }));
    fireEvent.click(dialog().getByRole("button", { name: "Keep" })); // asked in the row (U1.5)
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(dialog().getByRole("button", { name: "Remove" }));
    expect(dialog().getByText(/Remove pat's access to web\?/)).toBeInTheDocument();
    fireEvent.click(dialog().getByRole("button", { name: "Yes, remove" }));
    expect(remove).toHaveBeenCalledWith("pat", "web");
    expect(dialog().getByRole("button", { name: "Grant" })).toBeDisabled();
    fireEvent.change(dialog().getByLabelText("Project"), { target: { value: "open" } });
    fireEvent.change(dialog().getByLabelText("Role"), { target: { value: "admin" } });
    expect(dialog().getByRole("alert")).toHaveTextContent("open isn't restricted, so only a viewer grant is allowed");
    expect(dialog().getByRole("link", { name: "Restrict it on its page" })).toHaveAttribute("href", "/projects/open");
    expect(dialog().getByRole("button", { name: "Grant" })).toBeDisabled(); // LXD would refuse it (U1.5)
    fireEvent.change(dialog().getByLabelText("Project"), { target: { value: "web" } });
    expect(dialog().queryByRole("alert")).toBeNull();
    fireEvent.click(dialog().getByRole("button", { name: "Grant" }));
    expect(grant).toHaveBeenCalledWith("pat", "web", "admin", false);
    fireEvent.click(dialog().getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    // a project user with nothing yet
    fireEvent.click(within(row("new")).getByRole("button", { name: "Projects" }));
    expect(dialog().getByText("No projects yet.")).toBeInTheDocument();
  });
});
