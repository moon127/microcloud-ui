import { useState } from "react";
import RestrictedHelp from "../../RestrictedHelp";
import { useSort } from "../../sortable";
import { Link } from "react-router";
import {
  createUser,
  deleteUser,
  fetchProjects,
  fetchUsers,
  removeGrant,
  resetTwoFactor,
  setGrant,
  updateUser,
  type StepUp,
  type Project,
  type ProjectRole,
  type Role,
  type User,
} from "../../api";
import { useAccess } from "../../access";
import { useActions } from "../../actions";
import Confirm from "../../Confirm";
import { KeyProofButton } from "../../TwoFactor";
import { useApi } from "../../useApi";
import { projectRole, ROLE_LABELS } from "./roles";

const ROLE_HELP: Record<Role, string> = {
  admin: "everything, including users, projects and the cluster",
  viewer: "reads everything, changes nothing",
  project: "only the projects granted below, with a role in each",
};
// "project admin" and "cluster admin", never a bare "admin": the two don't read alike (D115 U3.15)
const PROJECT_ROLES: { value: ProjectRole; label: string }[] = [
  { value: "viewer", label: "project viewer: sees the project's instances and resources" },
  { value: "operator", label: "project operator: also starts and stops, consoles, files, snapshots" },
  { value: "admin", label: "project admin: also creates, changes and deletes in the project" },
];

// nothing returned that a toast needs: users and grants change at once, not via LXD
const done = () => undefined;

type Dialog =
  | { kind: "create" }
  | { kind: "edit"; username: string }
  | { kind: "grants"; username: string }
  | { kind: "delete"; username: string }
  | { kind: "reset"; username: string }
  | null;

/** Users and their project grants (cluster admins; D81). */
export default function UsersPage() {
  const access = useAccess();
  const { version } = useActions();
  const users = useApi(`users:${version}`, fetchUsers);
  const { sorted, th } = useSort(users.data ?? [], { user: (u) => u.username, role: (u) => ROLE_LABELS[u.role] }); // D115 U3.12
  const [dialog, setDialog] = useState<Dialog>(null);
  if (!access.clusterAdmin) return <p role="alert">Managing users needs the cluster admin role.</p>;
  const find = (name: string) => users.data?.find((u) => u.username === name);
  const close = () => setDialog(null);

  return (
    <>
      <h1>Users</h1>
      <p className="muted">A project user sees and changes only the LXD projects granted to them.</p>
      <RestrictedHelp />
      <p>
        <button type="button" className="primary" onClick={() => setDialog({ kind: "create" })}>
          Create user
        </button>
      </p>
      {users.error && <p role="alert">{users.error}</p>}
      {!users.data && !users.error && <p role="status">Loading…</p>}
      {users.data && (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                {th("user", "User")}
                {th("role", "Role")}
                <th>Projects</th>
                <th>Two-factor</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {sorted.map((u) => (
                <tr key={u.username}>
                  <td>
                    {u.username}
                    {u.provider && <span className="muted"> (via {u.provider})</span>}
                    {u.break_glass && (
                      <span className="muted" title="The local cluster admin for when other sign-ins don't work: can't be removed or demoted here">
                        {" "}
                        (break-glass)
                      </span>
                    )}
                  </td>
                  <td>{ROLE_LABELS[u.role]}</td>
                  {/* each button in the column it's about, so the row's actions line up (D115 U4.23) */}
                  <td>
                    {u.role !== "project"
                      ? "all"
                      : Object.entries(u.grants ?? {})
                          .map(([p, r]) => `${p}: ${projectRole(r, u.host_devices?.includes(p))}`)
                          .join(", ") || "none yet"}
                    {u.role === "project" && (
                      <>
                        {" "}
                        <button type="button" aria-label={`Change projects of ${u.username}`} onClick={() => setDialog({ kind: "grants", username: u.username })}>
                          Change
                        </button>
                      </>
                    )}
                  </td>
                  <td>
                    {u.two_factor ? "on" : <span className="muted">off</span>}
                    {u.two_factor && (
                      <>
                        {" "}
                        <button type="button" aria-label={`Reset two-factor for ${u.username}`} onClick={() => setDialog({ kind: "reset", username: u.username })}>
                          Reset
                        </button>
                      </>
                    )}
                  </td>
                  <td className="actions">
                    <button type="button" aria-label={`Edit ${u.username}`} onClick={() => setDialog({ kind: "edit", username: u.username })}>
                      Edit
                    </button>
                    {u.username !== access.user.username && !u.break_glass && (
                      <button type="button" className="danger" aria-label={`Delete ${u.username}`} onClick={() => setDialog({ kind: "delete", username: u.username })}>
                        Delete
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {dialog?.kind === "create" && <CreateUser onClose={close} />}
      {dialog?.kind === "edit" && find(dialog.username) && <EditUser user={find(dialog.username)!} onClose={close} />}
      {dialog?.kind === "grants" && find(dialog.username) && <Grants user={find(dialog.username)!} onClose={close} />}
      {dialog?.kind === "delete" && <DeleteUser username={dialog.username} onClose={close} />}
      {dialog?.kind === "reset" && <ResetTwoFactor username={dialog.username} onClose={close} />}
    </>
  );
}

function RoleSelect({ value, onChange }: { value: Role; onChange: (r: Role) => void }) {
  return (
    <label className="field">
      Role
      <select value={value} onChange={(e) => onChange(e.target.value as Role)}>
        {(Object.keys(ROLE_LABELS) as Role[]).map((r) => (
          <option key={r} value={r}>
            {ROLE_LABELS[r]}: {ROLE_HELP[r]}
          </option>
        ))}
      </select>
    </label>
  );
}

function CreateUser({ onClose }: { onClose: () => void }) {
  const { run } = useActions();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<Role>("project");
  const [grant, setGrant_] = useState<GrantChoice>(NO_GRANT);
  const projects = useApi("projects", fetchProjects);
  const [problem, setProblem] = useState("");
  const refused = role === "project" && grantRefused(grant, projects);
  return (
    <Confirm
      title="Create user"
      confirmLabel="Create"
      confirmDisabled={refused}
      onCancel={onClose}
      onConfirm={() => {
        const name = username.trim();
        if (!name || !password) return setProblem("Enter a username and a password.");
        // the user and their first project in one request: a refused grant creates nothing (D115 U3.15)
        const grants =
          role === "project" && grant.project
            ? { [grant.project]: { role: grant.role, ...(grant.role === "admin" && grant.host ? { host_devices: true } : {}) } }
            : undefined;
        // open until the server answers, so a refused grant keeps what was typed (review)
        void run(`Create user ${name}`, () => createUser(name, password, role, grants).then(done)).then(
          (ok) => ok && onClose(),
        );
      }}
    >
      <label className="field">
        Username
        <input value={username} autoComplete="off" onChange={(e) => setUsername(e.target.value)} />
      </label>
      <label className="field">
        Password
        <input type="password" value={password} autoComplete="new-password" onChange={(e) => setPassword(e.target.value)} />
      </label>
      <RoleSelect value={role} onChange={setRole} />
      {role === "project" && (
        <fieldset className="grant">
          <legend>Their first project (optional; add more with Projects later)</legend>
          <GrantFields value={grant} onChange={setGrant_} projects={projects} />
        </fieldset>
      )}
      {problem && <p role="alert">{problem}</p>}
    </Confirm>
  );
}

/** Your own password, and code if you have two-factor, asked again (D99). */
function StepUpFields({ step, onChange }: { step: StepUp; onChange: (s: StepUp) => void }) {
  const { user } = useAccess();
  if (user.provider)
    return (
      <p role="alert">
        This needs a cluster admin with a local account (or the host: <code>mcui user passwd</code> /{" "}
        <code>reset-2fa</code>): you sign in through {user.provider}, so there&apos;s no password here to confirm with.
      </p>
    );
  return (
    <>
      <label className="field">
        Your own password, to confirm it&apos;s you
        <input
          type="password"
          autoComplete="current-password"
          value={step.confirm_password ?? ""}
          onChange={(e) => onChange({ ...step, confirm_password: e.target.value })}
        />
      </label>

      {/* always offered: two-factor may have been turned on since this page loaded */}
      <label className="field">
        Your two-factor code (if you have it on)
        <input
          className="narrow"
          autoComplete="one-time-code"
          value={step.confirm_code ?? ""}
          onChange={(e) => onChange({ ...step, confirm_code: e.target.value || undefined })}
        />
      </label>
      <KeyProofButton
        label={step.confirm_key ? "Your key answered ✓" : "Or your security key instead of a code"}
        onProof={(key) => onChange({ ...step, confirm_key: key, confirm_code: undefined })}
      />
    </>
  );
}

function ResetTwoFactor({ username, onClose }: { username: string; onClose: () => void }) {
  const { run } = useActions();
  const [step, setStep] = useState<StepUp>({});
  return (
    <Confirm
      title={`Reset ${username}'s two-factor?`}
      confirmLabel="Reset"
      danger
      onCancel={onClose}
      onConfirm={() => {
        void run(`Reset two-factor for ${username}`, () => resetTwoFactor(username, step)).then((ok) => ok && onClose());
      }}
    >
      <p>
        For a lost phone or key. They&apos;re signed out, and sign in with their password alone until they set it up again
        (at once, if two-factor is required for them).
      </p>
      <StepUpFields step={step} onChange={setStep} />
    </Confirm>
  );
}

function EditUser({ user, onClose }: { user: User; onClose: () => void }) {
  const { run } = useActions();
  const [role, setRole] = useState<Role>(user.role);
  const [password, setPassword] = useState("");
  const [step, setStep] = useState<StepUp>({});
  return (
    <Confirm
      title={`Edit ${user.username}`}
      confirmLabel="Save"
      onCancel={onClose}
      onConfirm={() => {
        const change = { ...(role !== user.role ? { role } : {}), ...(password ? { password, ...step } : {}) };
        if (!Object.keys(change).length) return onClose();
        // the dialog stays open until it's saved, so a wrong confirmation can be fixed
        void run(`Update user ${user.username}`, () => updateUser(user.username, change).then(done)).then(
          (ok) => ok && onClose(),
        );
      }}
    >
      {user.break_glass && (
        <p className="muted">The break-glass account: it stays a cluster admin.</p>
      )}
      <RoleSelect value={role} onChange={setRole} />
      {user.role === "project" && role !== "project" && (
        <p className="muted">With a global role their project grants no longer apply.</p>
      )}
      {!user.provider && (
      <label className="field">
        New password (leave empty to keep it; changing it signs them out)
        <input type="password" value={password} autoComplete="new-password" onChange={(e) => setPassword(e.target.value)} />
      </label>
      )}
      {user.provider && <p className="muted">Signs in through {user.provider}: no password here.</p>}
      {password && <StepUpFields step={step} onChange={setStep} />}
    </Confirm>
  );
}

function Grants({ user, onClose }: { user: User; onClose: () => void }) {
  const { run } = useActions();
  const projects = useApi("projects", fetchProjects);
  const [add, setAdd] = useState<GrantChoice>(NO_GRANT);
  const [removing, setRemoving] = useState(""); // asked once, in the row (D115, U1.5)
  const [back, setBack] = useState(""); // focus returns to Remove after Keep (review)
  const grants = Object.entries(user.grants ?? {});
  const hasHost = (p: string) => (user.host_devices ?? []).includes(p);
  return (
    <Confirm title={`Projects for ${user.username}`} closeOnly onCancel={onClose}>
      {grants.length === 0 ? (
        <p>No projects yet.</p>
      ) : (
        <table>
          <tbody>
            {grants.map(([p, r]) => (
              <tr key={p}>
                <td>{p}</td>
                <td>{projectRole(r, hasHost(p))}</td>
                <td>
                  {r === "admin" && (
                    <button
                      type="button"
                      onClick={() =>
                        void run(
                          `${hasHost(p) ? "Withdraw" : "Give"} ${user.username} host devices in ${p}`,
                          () => setGrant(user.username, p, "admin", !hasHost(p)).then(done),
                        )
                      }
                    >
                      {hasHost(p) ? "Withdraw host devices" : "Allow host devices"}
                    </button>
                  )}{" "}
                  {removing === p ? (
                    <span role="group" aria-label={`Remove ${user.username}'s access to ${p}?`}>
                      Remove {user.username}&apos;s access to {p}?{" "}
                      <button
                        type="button"
                        className="danger"
                        onClick={() => {
                          setRemoving("");
                          void run(`Remove ${user.username} from ${p}`, () => removeGrant(user.username, p).then(done));
                        }}
                      >
                        Yes, remove
                      </button>{" "}
                      <button type="button" autoFocus onClick={() => (setRemoving(""), setBack(p))}>
                        Keep
                      </button>
                    </span>
                  ) : (
                    <button type="button" autoFocus={back === p} onClick={() => setRemoving(p)}>
                      Remove
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h3>Add a project</h3>
      <GrantFields value={add} onChange={setAdd} projects={projects} />
      <p>
        <button
          type="button"
          // microcloud-ui refuses it (auth.py): not offered while we can tell (D115, U1.5)
          disabled={!add.project || grantRefused(add, projects)}
          onClick={() =>
            void run(`Make ${user.username} ${projectRole(add.role)} of ${add.project}`, () =>
              setGrant(user.username, add.project, add.role, add.role === "admin" && add.host).then(done),
            )
          }
        >
          Grant
        </button>
        {/* Close keeps what's granted; a choice not yet granted is said, not lost unseen (review) */}
        {add.project && <span className="muted"> Not added until you press Grant.</span>}
      </p>
    </Confirm>
  );
}

interface GrantChoice {
  project: string;
  role: ProjectRole;
  host: boolean;
}
const NO_GRANT: GrantChoice = { project: "", role: "viewer", host: false };
type Projects = { data: Project[] | null; error: string | null };
const isRestricted = (projects: Projects, name: string) =>
  projects.data?.find((p) => p.name === name)?.config.restricted === "true";
/** microcloud-ui refuses it (auth.py): not offered while we can tell (D115, U1.5) */
const grantRefused = (g: GrantChoice, projects: Projects) =>
  !!g.project && g.role !== "viewer" && !projects.error && !isRestricted(projects, g.project);

/** A project, a project role and the host-devices right, with why a grant would be refused. */
function GrantFields({ value, onChange, projects }: { value: GrantChoice; onChange: (g: GrantChoice) => void; projects: Projects }) {
  const { project, role, host } = value;
  return (
    <>
      <label className="field">
        Project
        <select value={project} onChange={(e) => onChange({ ...value, project: e.target.value })}>
          <option value="">Choose…</option>
          {(projects.data ?? []).map((p) => (
            <option key={p.name} value={p.name}>
              {p.name}
              {p.config.restricted === "true" ? " (restricted)" : ""}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        Role in the project
        <select value={role} onChange={(e) => onChange({ ...value, role: e.target.value as ProjectRole })}>
          {PROJECT_ROLES.map((r) => (
            <option key={r.value} value={r.value}>
              {r.label}
            </option>
          ))}
        </select>
      </label>
      {role === "admin" && (
        <label>
          <input type="checkbox" checked={host} onChange={(e) => onChange({ ...value, host: e.target.checked })} /> Also
          host paths and USB devices on its instances
        </label>
      )}
      {role === "admin" && host && (
        <p className="muted">
          These reach the members&apos; files and hardware. LXD also has to allow them in the project: on its page, under
          Restrictions, set Disks to allow (with allowed paths) and USB devices to allow.
        </p>
      )}
      {projects.error && (
        <p className="muted">Couldn&apos;t list the projects ({projects.error}).</p>
      )}
      {project && role !== "viewer" && projects.error && (
        <p className="muted">Couldn&apos;t check whether {project} is restricted ({projects.error}): the server checks when you grant.</p>
      )}
      {grantRefused(value, projects) && (
        <p role="alert">
          {project} isn&apos;t restricted, so only a project viewer grant is allowed there.{" "}
          <Link to={`/projects/${encodeURIComponent(project)}`}>Restrict it on its page</Link> first, or grant project
          viewer.
        </p>
      )}
    </>
  );
}

function DeleteUser({ username, onClose }: { username: string; onClose: () => void }) {
  const { run } = useActions();
  return (
    <Confirm
      title={`Delete ${username}?`}
      confirmLabel="Delete"
      danger
      onCancel={onClose}
      onConfirm={() => {
        onClose();
        void run(`Delete user ${username}`, () => deleteUser(username).then(done));
      }}
    >
      <p>They're signed out and can't sign in again.</p>
    </Confirm>
  );
}
