import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../../api";
import { renderAt } from "../../test/render";
import Notifications from "./Notifications";

const KINDS: Record<api.NotifyKind, api.NotifyKindSpec> = {
  slack: { label: "Slack (or Mattermost)", config: [], secrets: ["url"], required: ["url"], defaults: {} },
  discord: { label: "Discord", config: [], secrets: ["url"], required: ["url"], defaults: {} },
  teams: { label: "Microsoft Teams (Workflows)", config: [], secrets: ["url"], required: ["url"], defaults: {} },
  webhook: { label: "Webhook (JSON)", config: [], secrets: ["url", "signing_secret"], required: ["url"], defaults: {} },
  telegram: { label: "Telegram", config: ["chat_id"], secrets: ["token"], required: ["chat_id", "token"], defaults: {} },
  ntfy: {
    label: "ntfy",
    config: ["server", "topic", "username"],
    secrets: ["token", "password"],
    required: ["server", "topic"],
    defaults: { server: "https://ntfy.sh" },
  },
  smtp: {
    label: "Email (SMTP)",
    config: ["host", "port", "security", "auth", "username", "tenant", "client_id", "token_url", "scope", "sender", "to"],
    secrets: ["password", "client_secret"],
    required: ["host", "port", "security", "sender", "to"],
    defaults: { port: "587", security: "starttls", auth: "password" },
    choices: { security: ["starttls", "tls", "none"], auth: ["password", "microsoft", "google", "oauth2"] },
    when: {
      tenant: { field: "auth", values: ["microsoft"] },
      client_id: { field: "auth", values: ["microsoft", "google", "oauth2"] },
      client_secret: { field: "auth", values: ["microsoft", "google", "oauth2"] },
      token_url: { field: "auth", values: ["oauth2"] },
      scope: { field: "auth", values: ["oauth2"] },
      password: { field: "auth", values: ["password"] },
    },
  },
};
const chan = (over: Partial<api.NotifyChannel> = {}): api.NotifyChannel => ({
  id: 1,
  name: "ops",
  kind: "slack",
  project: null,
  enabled: true,
  min_severity: "warning",
  config: {},
  secrets_set: ["url"],
  reminder_hours: 4,
  exclude_rules: [],
  projects: [],
  created_by: "admin",
  created_at: 1_800_000_000,
  last: null,
  ...over,
});
const dialog = () => within(screen.getByRole("dialog"));

beforeEach(() => {
  vi.spyOn(api, "fetchNotifyKinds").mockResolvedValue(KINDS);
  vi.spyOn(api, "fetchProjects").mockResolvedValue([
    { name: "web", description: "Production web", config: {}, used_by: [] },
    { name: "lab", description: "", config: {}, used_by: [] },
  ]);
  vi.spyOn(api, "fetchAlertRules").mockResolvedValue([
    { name: "ceph_health", description: "Ceph's health" },
    { name: "ceph_raw", description: "Ceph's raw space" },
  ]);
});
afterEach(() => vi.restoreAllMocks());

describe("Notifications (D94)", () => {
  it("lists the cluster's channels, sends a test and shows the log", async () => {
    vi.spyOn(api, "fetchChannels").mockResolvedValue([
      chan(),
      chan({
        id: 2,
        name: "web-team",
        kind: "webhook",
        project: "web",
        min_severity: "critical",
        reminder_hours: 0,
        enabled: false,
        last: { status: "failed", error: "HTTP 404", created_at: 1_800_000_000, sent_at: null },
      }),
      chan({ id: 3, name: "lab", projects: ["lab"], last: { status: "sent", error: null, created_at: 1, sent_at: 1 } }),
      chan({ id: 4, name: "everything", min_severity: "info" }),
    ]);
    const test = vi.spyOn(api, "testChannel").mockResolvedValueOnce({ ok: true }).mockResolvedValueOnce({ ok: false, error: "HTTP 500" });
    vi.spyOn(api, "fetchDeliveries").mockResolvedValue([
      { id: 9, status: "failed", attempts: 7, created_at: 1, sent_at: null, error: "timed out", events: [{ event: "fired", severity: "critical", title: "osd.2 full" }] },
    ]);
    renderAt(<Notifications />);
    const row = (name: string) => screen.getByText(name).closest("tr")!;
    expect(await screen.findByRole("heading", { name: "Notifications" })).toHaveAttribute("id", "notifications");
    expect(row("ops")).toHaveTextContent("Slack (or Mattermost)allwarnings and critical, reminders every 4 hnone yet");
    expect(row("web-team")).toHaveTextContent("(off)");
    expect(row("web-team")).toHaveTextContent("webcritical onlyfailed: HTTP 404");
    expect(row("lab")).toHaveTextContent("only lab");
    expect(row("everything")).toHaveTextContent("everything, info too"); // D103
    fireEvent.click(within(row("ops")).getByRole("button", { name: "Send test" }));
    expect(await within(row("ops")).findByText("Sent: check it arrived")).toBeInTheDocument();
    fireEvent.click(within(row("ops")).getByRole("button", { name: "Send test" }));
    expect(await within(row("ops")).findByText("Failed: HTTP 500")).toBeInTheDocument();
    expect(test).toHaveBeenCalledWith(undefined, 1);
    fireEvent.click(within(row("web-team")).getByRole("button", { name: "Log" }));
    expect(await dialog().findByText(/after 7 tries/)).toHaveTextContent("failed after 7 tries: timed out");
    expect(dialog().getByText("fired critical: osd.2 full")).toBeInTheDocument();
    fireEvent.click(dialog().getByRole("button", { name: "Close" }));
    const del = vi.spyOn(api, "deleteChannel").mockResolvedValue(undefined);
    fireEvent.click(within(row("lab")).getByRole("button", { name: "Delete" }));
    fireEvent.click(dialog().getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith(undefined, 3));
  });

  it("adds a Slack channel, and keeps or replaces a saved secret when editing", async () => {
    vi.spyOn(api, "fetchChannels").mockResolvedValue([chan()]);
    const add = vi.spyOn(api, "addChannel").mockResolvedValue(chan());
    const upd = vi.spyOn(api, "updateChannel").mockResolvedValue(chan());
    renderAt(<Notifications />);
    fireEvent.click(await screen.findByRole("button", { name: "Add channel" }));
    expect(dialog().getByText(/Incoming Webhooks/)).toBeInTheDocument();
    expect(dialog().getByText(/^Needed: a name .*, Webhook URL$/)).toBeInTheDocument();
    fireEvent.change(dialog().getByLabelText("Name"), { target: { value: "<!here>" } });
    expect(dialog().getByText(/^Needed: a name/)).toBeInTheDocument(); // it shows in other channels
    fireEvent.change(dialog().getByLabelText("Name"), { target: { value: " ops " } });
    fireEvent.change(dialog().getByLabelText("Webhook URL"), { target: { value: "https://hooks.slack.com/x" } });
    // picked from lists (D115 U3.16)
    const projects = dialog().getByRole("group", { name: /Only alerts about these projects/ });
    fireEvent.click(await within(projects).findByRole("checkbox", { name: /^web/ }));
    fireEvent.click(within(projects).getByRole("checkbox", { name: /^lab/ }));
    expect(within(projects).getByText("— Production web")).toBeInTheDocument();
    const rules = dialog().getByRole("group", { name: "Leave out these rules" });
    fireEvent.click(await within(rules).findByRole("checkbox", { name: /^ceph_raw/ }));
    fireEvent.change(dialog().getByLabelText("Send"), { target: { value: "critical" } });
    expect(dialog().queryByText(/^Needed/)).toBeNull();
    expect(dialog().getByLabelText("Webhook URL")).toHaveAttribute("autocomplete", "new-password");
    // refused: the dialog stays, with what was typed
    add.mockRejectedValueOnce(new api.ApiError(400, "url must use https"));
    fireEvent.click(dialog().getByRole("button", { name: "Save" }));
    await waitFor(() => expect(add).toHaveBeenCalledTimes(1));
    expect(dialog().getByLabelText("Webhook URL")).toHaveValue("https://hooks.slack.com/x");
    fireEvent.click(dialog().getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() =>
      expect(add).toHaveBeenLastCalledWith(undefined, {
        name: "ops",
        kind: "slack",
        enabled: true,
        min_severity: "critical",
        config: {},
        secrets: { url: "https://hooks.slack.com/x" },
        reminder_hours: 4,
        exclude_rules: ["ceph_raw"],
        projects: ["web", "lab"],
      }),
    );
    // editing: the URL is saved, so it may stay empty; the kind can't change
    fireEvent.click(within(screen.getByText("ops").closest("tr")!).getByRole("button", { name: "Edit" }));
    expect(dialog().getByLabelText("Kind")).toBeDisabled();
    expect(dialog().getByLabelText("Webhook URL")).toHaveAttribute("placeholder", "saved: leave empty to keep");
    fireEvent.change(dialog().getByLabelText(/Remind/), { target: { value: "0" } });
    fireEvent.click(dialog().getByRole("button", { name: "Save" }));
    await waitFor(() => expect(upd).toHaveBeenCalledWith(undefined, 1, expect.objectContaining({ secrets: {}, reminder_hours: 0 })));
  });

  it("sets up ntfy with a random topic and removes a saved optional secret", async () => {
    vi.spyOn(api, "fetchChannels").mockResolvedValue([
      chan({ kind: "ntfy", config: { server: "https://ntfy.sh", topic: "ops" }, secrets_set: ["token"] }),
    ]);
    const add = vi.spyOn(api, "addChannel").mockResolvedValue(chan());
    const upd = vi.spyOn(api, "updateChannel").mockResolvedValue(chan());
    renderAt(<Notifications />);
    fireEvent.click(await screen.findByRole("button", { name: "Add channel" }));
    fireEvent.change(dialog().getByLabelText("Kind"), { target: { value: "ntfy" } });
    expect(dialog().getByLabelText("Server")).toHaveValue("https://ntfy.sh");
    const topic = dialog().getByLabelText("Topic") as HTMLInputElement;
    expect(topic.value).toMatch(/^mcui-[0-9a-f]{18}$/);
    const first = topic.value;
    fireEvent.click(dialog().getByRole("button", { name: "Random" }));
    expect(topic.value).not.toBe(first);
    fireEvent.change(dialog().getByLabelText("Name"), { target: { value: "phone" } });
    fireEvent.change(dialog().getByLabelText(/Remind/), { target: { value: "500" } });
    fireEvent.click(dialog().getByRole("button", { name: "Save" }));
    expect(add).not.toHaveBeenCalled(); // over a week: refused before sending
    fireEvent.change(dialog().getByLabelText(/Remind/), { target: { value: "4" } });
    fireEvent.click(dialog().getByRole("button", { name: "Save" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith(undefined, expect.objectContaining({ kind: "ntfy", config: { server: "https://ntfy.sh", topic: topic.value } })));
    fireEvent.click(within(screen.getByText("ops").closest("tr")!).getByRole("button", { name: "Edit" }));
    fireEvent.click(dialog().getByRole("button", { name: "Remove" }));
    expect(dialog().getByRole("button", { name: "Will be removed" })).toBeDisabled();
    fireEvent.click(dialog().getByRole("button", { name: "Save" }));
    await waitFor(() => expect(upd).toHaveBeenCalledWith(undefined, 1, expect.objectContaining({ secrets: { token: "" } })));
  });

  it("sets up email: the port follows the security unless one was typed", async () => {
    vi.spyOn(api, "fetchChannels").mockResolvedValue([]);
    const add = vi.spyOn(api, "addChannel").mockResolvedValue(chan());
    renderAt(<Notifications />);
    fireEvent.click(await screen.findByRole("button", { name: "Add channel" }));
    fireEvent.change(dialog().getByLabelText("Kind"), { target: { value: "smtp" } });
    const port = dialog().getByLabelText("Port");
    expect(port).toHaveValue("587");
    fireEvent.change(dialog().getByLabelText("Security"), { target: { value: "tls" } });
    expect(port).toHaveValue("465");
    fireEvent.change(port, { target: { value: "2525" } });
    fireEvent.change(dialog().getByLabelText("Security"), { target: { value: "starttls" } });
    expect(port).toHaveValue("2525");
    expect(within(dialog().getByLabelText("Security")).getAllByRole("option")).toHaveLength(3);
    expect(dialog().getByText(/Needed: .*SMTP server, From address, To/)).toBeInTheDocument();
    fireEvent.change(dialog().getByLabelText("Name"), { target: { value: "mail" } });
    fireEvent.change(dialog().getByLabelText("SMTP server"), { target: { value: "mail.example.org" } });
    fireEvent.change(dialog().getByLabelText("From address"), { target: { value: "a@example.org" } });
    fireEvent.change(dialog().getByLabelText(/^To/), { target: { value: "ops@example.org" } });
    fireEvent.change(dialog().getByLabelText("Password (with a username)"), { target: { value: "pw" } });
    fireEvent.click(dialog().getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(add).toHaveBeenCalledWith(
        undefined,
        expect.objectContaining({
          kind: "smtp",
          config: { host: "mail.example.org", port: "2525", security: "starttls", auth: "password", sender: "a@example.org", to: "ops@example.org" },
          secrets: { password: "pw" },
        }),
      ),
    );
  });

  it("signs in to Microsoft 365 and Google with OAuth2", async () => {
    vi.spyOn(api, "fetchChannels").mockResolvedValue([
      chan({ id: 7, name: "gmail", kind: "smtp", config: { auth: "google" }, secrets_set: ["client_secret"] }),
      chan({ id: 8, name: "gmail2", kind: "smtp", config: { auth: "google" }, secrets_set: ["client_secret", "refresh_token"] }),
      // a project's: signed in to from its own page, not from Settings
      chan({ id: 9, name: "webmail", kind: "smtp", project: "web", config: { auth: "google" }, secrets_set: ["client_secret"] }),
    ]);
    vi.spyOn(api, "fetchOAuthInfo").mockResolvedValue({
      redirect_uri: "https://mcui.example.org/oauth/callback",
      warning: "Google takes only https redirect URIs: set [server] public_url",
    });
    const add = vi.spyOn(api, "addChannel").mockResolvedValue(chan());
    const start = vi.spyOn(api, "startSignIn").mockResolvedValueOnce({ url: "https://accounts.google.com/x" }).mockRejectedValueOnce(new Error("nope"));
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    renderAt(<Notifications />);
    const row = (await screen.findByText("gmail")).closest("tr")!;
    expect(row).toHaveTextContent("(not signed in)");
    fireEvent.click(within(row).getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://accounts.google.com/x"));
    expect(start).toHaveBeenCalledWith(undefined, 7);
    expect(within(screen.getByText("webmail").closest("tr")!).queryByRole("button", { name: "Sign in" })).toBeNull();
    const row2 = screen.getByText("gmail2").closest("tr")!;
    expect(row2).not.toHaveTextContent("(not signed in)");
    fireEvent.click(within(row2).getByRole("button", { name: "Sign in again" }));
    expect(await within(row2).findByText("Sign-in failed: nope")).toBeInTheDocument();
    vi.unstubAllGlobals();

    fireEvent.click(screen.getByRole("button", { name: "Add channel" }));
    fireEvent.change(dialog().getByLabelText("Kind"), { target: { value: "smtp" } });
    expect(dialog().getByLabelText("Password (with a username)")).toBeInTheDocument();
    expect(dialog().queryByLabelText("Client secret")).toBeNull();
    fireEvent.change(dialog().getByLabelText("Sign-in"), { target: { value: "microsoft" } });
    expect(dialog().getByLabelText("SMTP server")).toHaveValue("smtp.office365.com");
    expect(dialog().queryByLabelText("Password (with a username)")).toBeNull();
    expect(dialog().getByText(/SMTP.SendAsApp/)).toBeInTheDocument();
    fireEvent.change(dialog().getByLabelText("Sign-in"), { target: { value: "google" } });
    expect(dialog().getByLabelText("SMTP server")).toHaveValue("smtp.office365.com"); // typed (filled) already
    expect(await dialog().findByText("https://mcui.example.org/oauth/callback")).toBeInTheDocument();
    expect(dialog().getByText(/Google takes only https/)).toBeInTheDocument();
    expect(dialog().queryByLabelText(/Tenant/)).toBeNull();
    fireEvent.change(dialog().getByLabelText("Sign-in"), { target: { value: "microsoft" } });
    fireEvent.change(dialog().getByLabelText("Name"), { target: { value: "m365" } });
    fireEvent.change(dialog().getByLabelText(/Tenant/), { target: { value: "contoso.example" } });
    fireEvent.change(dialog().getByLabelText(/Client \(application\) ID/), { target: { value: "app-1" } });
    fireEvent.change(dialog().getByLabelText("Client secret"), { target: { value: "cs" } });
    fireEvent.change(dialog().getByLabelText(/Mailbox/), { target: { value: "alerts@example.org" } });
    fireEvent.change(dialog().getByLabelText("From address"), { target: { value: "alerts@example.org" } });
    fireEvent.change(dialog().getByLabelText(/^To/), { target: { value: "ops@example.org" } });
    fireEvent.click(dialog().getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(add).toHaveBeenCalledWith(
        undefined,
        expect.objectContaining({
          config: {
            host: "smtp.office365.com",
            port: "587",
            security: "starttls",
            auth: "microsoft",
            username: "alerts@example.org",
            tenant: "contoso.example",
            client_id: "app-1",
            sender: "alerts@example.org",
            to: "ops@example.org",
          },
          secrets: { client_secret: "cs" },
        }),
      ),
    );
  });

  it("keeps the password field of an email channel saved before sign-ins existed", async () => {
    vi.spyOn(api, "fetchChannels").mockResolvedValue([
      chan({ kind: "smtp", config: { host: "mail.example.org", port: "587", security: "starttls", username: "u" }, secrets_set: ["password"] }),
    ]);
    renderAt(<Notifications />);
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    expect(dialog().getByLabelText("Password (with a username)")).toHaveAttribute("placeholder", "saved: leave empty to keep");
    expect(dialog().getByLabelText("Sign-in")).toHaveValue("password");
  });

  it("doesn't offer unencrypted email to a project", async () => {
    vi.spyOn(api, "fetchChannels").mockResolvedValue([]);
    renderAt(<Notifications project="web" />);
    fireEvent.click(await screen.findByRole("button", { name: "Add channel" }));
    fireEvent.change(dialog().getByLabelText("Kind"), { target: { value: "smtp" } });
    const options = within(dialog().getByLabelText("Security")).getAllByRole("option");
    expect(options.map((o) => o.getAttribute("value"))).toEqual(["starttls", "tls"]);
  });

  it("finds a Telegram chat for a project's channel", async () => {
    vi.spyOn(api, "fetchChannels").mockResolvedValue([]);
    const find = vi
      .spyOn(api, "findTelegramChats")
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([{ id: "-100", type: "group", name: "Ops" }])
      .mockRejectedValueOnce(new Error("Telegram: HTTP 401"));
    const add = vi.spyOn(api, "addChannel").mockResolvedValue(chan());
    renderAt(<Notifications project="web" />);
    expect(await screen.findByText("No channels yet.")).toBeInTheDocument();
    expect(screen.getByText(/Alerts about project web/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Add channel" }));
    fireEvent.change(dialog().getByLabelText("Kind"), { target: { value: "telegram" } });
    expect(dialog().queryByRole("group", { name: /Only alerts about these projects/ })).toBeNull();
    expect(dialog().getByRole("group", { name: /it gets only alerts about this project/ })).toBeInTheDocument(); // a project's: its own alerts
    const findBtn = dialog().getByRole("button", { name: "Find chat" });
    expect(findBtn).toBeDisabled();
    fireEvent.change(dialog().getByLabelText("Bot token (from @BotFather)"), { target: { value: "1:abc" } });
    fireEvent.click(findBtn);
    expect(await dialog().findByText(/None seen/)).toBeInTheDocument();
    fireEvent.click(findBtn);
    fireEvent.click(await dialog().findByRole("button", { name: "Use Ops" }));
    expect(dialog().getByLabelText("Chat ID")).toHaveValue("-100");
    expect(find).toHaveBeenCalledWith("web", { token: "1:abc" });
    fireEvent.click(findBtn);
    expect(await dialog().findByText("Telegram: HTTP 401")).toBeInTheDocument();
    fireEvent.change(dialog().getByLabelText("Name"), { target: { value: "tg" } });
    fireEvent.click(dialog().getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(add).toHaveBeenCalledWith("web", expect.objectContaining({ kind: "telegram", config: { chat_id: "-100" }, secrets: { token: "1:abc" }, projects: [] })),
    );
  });

  it("finds chats with a saved bot's token, and reports a failed test", async () => {
    vi.spyOn(api, "fetchChannels").mockResolvedValue([chan({ kind: "telegram", config: { chat_id: "5" }, secrets_set: ["token"] })]);
    const find = vi.spyOn(api, "findTelegramChats").mockResolvedValue([{ id: "5", type: "private", name: "" }]);
    vi.spyOn(api, "testChannel").mockRejectedValue(new Error("needs the manage right"));
    renderAt(<Notifications />);
    const row = (await screen.findByText("ops")).closest("tr")!;
    fireEvent.click(within(row).getByRole("button", { name: "Send test" }));
    expect(await within(row).findByText("Failed: needs the manage right")).toBeInTheDocument();
    fireEvent.click(within(row).getByRole("button", { name: "Edit" }));
    fireEvent.click(dialog().getByRole("button", { name: "Find chat" }));
    expect(await dialog().findByRole("button", { name: "Use 5" })).toBeInTheDocument();
    expect(find).toHaveBeenCalledWith(undefined, { channel_id: 1 });
  });

  it("keeps saved names no list has, says when a list fails, and offers a phone link for ntfy (D115 U3.16)", async () => {
    vi.spyOn(api, "fetchChannels").mockResolvedValue([chan({ projects: ["gone"], exclude_rules: ["old_rule"] })]);
    vi.spyOn(api, "fetchAlertRules").mockRejectedValue(new Error("offline"));
    const upd = vi.spyOn(api, "updateChannel").mockResolvedValue(chan());
    renderAt(<Notifications />);
    fireEvent.click(within((await screen.findByText("ops")).closest("tr")!).getByRole("button", { name: "Edit" }));
    const projects = dialog().getByRole("group", { name: /Only alerts about these projects/ });
    expect(await within(projects).findByRole("checkbox", { name: /^web/ })).not.toBeChecked();
    expect(within(projects).getByRole("checkbox", { name: "gone" })).toBeChecked();
    const rules = dialog().getByRole("group", { name: "Leave out these rules" });
    expect(await within(rules).findByText(/Couldn't load the list \(offline\)/)).toBeInTheDocument();
    expect(within(rules).getByRole("checkbox", { name: "old_rule" })).toBeChecked();
    fireEvent.click(within(projects).getByRole("checkbox", { name: "gone" }));
    fireEvent.click(dialog().getByRole("button", { name: "Save" }));
    await waitFor(() => expect(upd).toHaveBeenCalledWith(undefined, 1, expect.objectContaining({ projects: [], exclude_rules: ["old_rule"] })));
  });

  it("drops a saved rule the server no longer has, saying so (review)", async () => {
    vi.spyOn(api, "fetchChannels").mockResolvedValue([chan({ exclude_rules: ["old_rule", "ceph_raw"] })]);
    const upd = vi.spyOn(api, "updateChannel").mockResolvedValue(chan());
    renderAt(<Notifications />);
    fireEvent.click(within((await screen.findByText("ops")).closest("tr")!).getByRole("button", { name: "Edit" }));
    const rules = dialog().getByRole("group", { name: "Leave out these rules" });
    expect(await within(rules).findByText("— no longer a rule: dropped when you save")).toBeInTheDocument();
    fireEvent.click(dialog().getByRole("button", { name: "Save" }));
    await waitFor(() => expect(upd).toHaveBeenCalledWith(undefined, 1, expect.objectContaining({ exclude_rules: ["ceph_raw"] })));
  });

  it("says what reaches a phone, and shows an ntfy topic's link and QR code", async () => {
    vi.spyOn(api, "fetchChannels").mockResolvedValue([]);
    renderAt(<Notifications />);
    fireEvent.click(await screen.findByRole("button", { name: "Add channel" }));
    expect(dialog().getByText(/On a phone: a push from the Slack/)).toBeInTheDocument();
    fireEvent.change(dialog().getByLabelText("Kind"), { target: { value: "ntfy" } });
    expect(dialog().getByText(/critical alerts are sent at urgent priority/)).toBeInTheDocument();
    // a password is optional, as the username is: ntfy.sh's random topic needs neither
    expect(dialog().getByLabelText("Password (optional, with a username)")).toBeInTheDocument();
    expect(dialog().getByLabelText("Username (optional, with a password)")).toBeInTheDocument();
    fireEvent.change(dialog().getByLabelText("Topic"), { target: { value: "mcui-alerts" } });
    const link = dialog().getByRole("link", { name: "https://ntfy.sh/mcui-alerts" });
    expect(link).toHaveAttribute("href", "https://ntfy.sh/mcui-alerts");
    expect(dialog().getByRole("img", { name: "QR code for https://ntfy.sh/mcui-alerts" })).toBeInTheDocument();
    expect(dialog().getByText(/tap/)).toHaveTextContent("tap + and type the topic mcui-alerts. The link");
    expect(dialog().queryByText(/Use another server/)).toBeNull();
    // a server of your own: said so; one that isn't http(s), or no topic: nothing to scan
    fireEvent.change(dialog().getByLabelText("Server"), { target: { value: "https://ntfy.example.org/" } });
    expect(dialog().getByRole("link", { name: "https://ntfy.example.org/mcui-alerts" })).toBeInTheDocument();
    expect(dialog().getByText(/tap/)).toHaveTextContent(/mcui-alerts, ticking Use another server and giving https:\/\/ntfy\.example\.org \(iPhones get pushes/);
    fireEvent.change(dialog().getByLabelText("Server"), { target: { value: "https://me:secret@ntfy.example.org/base" } });
    expect(dialog().getByRole("link", { name: "https://ntfy.example.org/base/mcui-alerts" })).toBeInTheDocument();
    expect(dialog().queryByText(/secret/)).toBeNull();
    expect(dialog().getByText(/tap/)).toHaveTextContent("giving https://ntfy.example.org/base (iPhones");
    // ntfy.sh however it's written is the public server, not one of your own (review)
    fireEvent.change(dialog().getByLabelText("Server"), { target: { value: "https://NTFY.sh:443/" } });
    expect(dialog().getByRole("link", { name: "https://ntfy.sh/mcui-alerts" })).toBeInTheDocument();
    expect(dialog().queryByText(/Use another server/)).toBeNull();
    fireEvent.change(dialog().getByLabelText("Server"), { target: { value: "javascript:alert(1)//" } });
    expect(dialog().queryByRole("link", { name: /alert/ })).toBeNull();
    fireEvent.change(dialog().getByLabelText("Server"), { target: { value: "ftp://x" } });
    expect(dialog().queryByRole("img")).toBeNull();
    fireEvent.change(dialog().getByLabelText("Server"), { target: { value: "not a url" } });
    expect(dialog().queryByRole("img")).toBeNull();
    fireEvent.change(dialog().getByLabelText("Topic"), { target: { value: "" } });
    expect(dialog().queryByRole("img")).toBeNull();
    // a topic the server refuses, or an address too long for a QR code: none, and no crash (review)
    fireEvent.change(dialog().getByLabelText("Server"), { target: { value: "https://ntfy.sh" } });
    fireEvent.change(dialog().getByLabelText("Topic"), { target: { value: "é".repeat(400) } });
    expect(dialog().queryByRole("img")).toBeNull();
    expect(dialog().queryByText(/type the topic/)).toBeNull();
    fireEvent.change(dialog().getByLabelText("Topic"), { target: { value: "ok" } });
    fireEvent.change(dialog().getByLabelText("Server"), { target: { value: "https://" + "a".repeat(2500) } });
    expect(dialog().queryByRole("img")).toBeNull();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});
