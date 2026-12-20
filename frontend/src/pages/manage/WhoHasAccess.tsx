import { Link } from "react-router";
import { fetchUsers } from "../../api";
import { useActions } from "../../actions";
import { useApi } from "../../useApi";
import { projectRole, ROLE_LABELS } from "./roles";

/** Who can reach a project: the project users granted it, and everyone with a cluster
 *  role (D115 U3.15). Cluster admins only, as the users list is theirs. */
export default function WhoHasAccess({ project }: { project: string }) {
  const { version } = useActions();
  const users = useApi(`users:${version}`, fetchUsers);
  const granted = (users.data ?? [])
    // own keys only: a project named "constructor" isn't every user's (review)
    .filter((u) => u.role === "project" && Object.hasOwn(u.grants ?? {}, project))
    .sort((a, b) => a.username.localeCompare(b.username));
  const global = (users.data ?? []).filter((u) => u.role !== "project").sort((a, b) => a.username.localeCompare(b.username));
  return (
    <section aria-labelledby="who-has-access">
      <h2 id="who-has-access">Who has access</h2>
      {users.error && <p role="alert">{users.error}</p>}
      {!users.data && !users.error && <p role="status">Loading…</p>}
      {users.data && (
        <>
          {granted.length === 0 ? (
            <p>No project users yet.</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>User</th>
                  <th>Role here</th>
                </tr>
              </thead>
              <tbody>
                {granted.map((u) => (
                  <tr key={u.username}>
                    <td>
                      {u.username}
                      {u.provider && <span className="muted"> (via {u.provider})</span>}
                    </td>
                    <td>{projectRole(u.grants![project], u.host_devices?.includes(project))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {global.length > 0 && (
            <p className="muted">
              Also every project, with a cluster role:{" "}
              {global.map((u) => `${u.username} (${ROLE_LABELS[u.role]})`).join(", ")}.
            </p>
          )}
          <p>
            <Link to="/users">Give someone access on Users</Link>
          </p>
        </>
      )}
    </section>
  );
}
