import { useState } from "react";
import { deleteWarning, fetchWarnings, setWarningStatus, type LxdWarning } from "../api";
import { useActions } from "../actions";
import Confirm from "../Confirm";
import { useApi } from "../useApi";
import { useAccess } from "../access";

/** LXD's own warnings; the Alerts page's "LXD warnings" tab (D91). */
export default function WarningsPage({ embedded = false }: { embedded?: boolean }) {
  const access = useAccess();
  const { run, version } = useActions();
  const { data, error } = useApi(`warnings:${version}`, fetchWarnings, 60_000);
  const [deleting, setDeleting] = useState<LxdWarning | null>(null);
  const admin = access.clusterAdmin;

  return (
    <>
      {!embedded && <h1>Warnings</h1>}
      {error && <p role="alert">{error}</p>}
      {!data && !error && <p role="status">Loading…</p>}
      {data && data.length === 0 && <p>No warnings.</p>}
      {data && data.length > 0 && (
        <div className="scroll">
          {/* one block per warning on a phone (D115 U4.21 review); the roles kept for WebKit */}
          <table className="stack" role="table">
            <thead role="rowgroup">
              <tr role="row">
                <th role="columnheader">Severity</th>
                <th role="columnheader">Type</th>
                <th role="columnheader">Message</th>
                <th role="columnheader">Member</th>
                <th role="columnheader">Project</th>
                <th role="columnheader" className="num">Count</th>
                <th role="columnheader">Last seen</th>
                <th role="columnheader">Status</th>
                {admin && <th role="columnheader" />}
              </tr>
            </thead>
            <tbody role="rowgroup">
              {data.map((w) => (
                <tr key={w.uuid} role="row">
                  <td role="cell">{w.severity}</td>
                  <td role="cell">{w.type}</td>
                  <td role="cell" className="wrap">{w.last_message}</td>
                  <td role="cell">{w.location && <><span className="stack-label" aria-hidden="true">on </span>{w.location}</>}</td>
                  <td role="cell">{w.project && <><span className="stack-label" aria-hidden="true">in </span>{w.project}</>}</td>
                  <td role="cell" className="num">
                    <span className="stack-label" aria-hidden="true">seen </span>
                    {w.count}
                    <span className="stack-label" aria-hidden="true"> times, last </span>
                  </td>
                  <td role="cell">{new Date(w.last_seen_at).toLocaleString()}</td>
                  <td role="cell">{w.status}</td>
                  {admin && (
                    <td role="cell">
                      {w.status === "acknowledged" ? (
                        <button type="button" onClick={() => void run(`Reopen warning ${w.type}`, () => setWarningStatus(w.uuid, "new"))}>
                          Reopen
                        </button>
                      ) : (
                        <button
                          type="button"
                          onClick={() => void run(`Acknowledge ${w.type}`, () => setWarningStatus(w.uuid, "acknowledged"))}
                        >
                          Acknowledge
                        </button>
                      )}{" "}
                      <button type="button" className="danger" onClick={() => setDeleting(w)}>
                        Delete
                      </button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {deleting && (
        <Confirm
          title="Delete warning?"
          confirmLabel="Delete"
          danger
          onCancel={() => setDeleting(null)}
          onConfirm={() => {
            const w = deleting;
            setDeleting(null);
            void run(`Delete warning ${w.type}`, () => deleteWarning(w.uuid));
          }}
        >
          <p>
            {w(deleting)} LXD recreates it if the condition is still present.
          </p>
        </Confirm>
      )}
    </>
  );
}

const w = (x: LxdWarning) => `"${x.type}" on ${x.location || "the cluster"}.`;
