import { useState } from "react";
import { Link, useParams } from "react-router";
import { useActions } from "../../actions";
import { useAccess } from "../../access";
import Confirm from "../../Confirm";
import { useApi } from "../../useApi";
import { deleteClaim, deleteSnapshot, fetchVolumes, growClaim, restoreSnapshot, snapshotClaim, type ClaimRow, type SnapshotRow } from "./api";

const NAME = "[a-z0-9]([a-z0-9.\\-]{0,61}[a-z0-9])?";
const gib = (n: number) => `${Number.isInteger(n) ? n : n.toFixed(1)} GiB`;
// a snapshot's default name: its claim and the time, as Kubernetes names go
// what a grow must exceed: what it asks for, or after a failed grow, what it has (review)
const floor = (c: ClaimRow) => (c.error && c.capacity_gib ? c.capacity_gib : c.size_gib);
const stamp = () => new Date().toISOString().slice(0, 16).replace(/[-:]/g, "").replace("T", "-");

/** A cluster's claims and snapshots (D102, K5b): grow, snapshot, restore to a new claim,
 * delete what no app uses. Changes only in the app's own stacks. */
export default function StoragePage() {
  const { project = "" } = useParams();
  const access = useAccess();
  const { version } = useActions();
  const got = useApi(`k3s:volumes:${project}:${version}`, () => fetchVolumes(project), 15_000);
  const manage = access.can(project, "manage");
  return (
    <>
      <h1>
        Volumes in {project} <span className="experimental-badge">experimental</span>
      </h1>
      <p>
        <Link to={`/kubernetes/${encodeURIComponent(project)}`}>Kubernetes in {project}</Link>
      </p>
      {got.error && <p role="alert">{got.error}</p>}
      {got.data && (
        <>
          <Claims project={project} claims={got.data.claims} manage={manage} snapshots={got.data.snapshots_supported} />
          <Snapshots project={project} snaps={got.data.snapshots} supported={got.data.snapshots_supported} manage={manage} />
        </>
      )}
    </>
  );
}

type Doing = { what: "grow" | "snapshot" | "delete"; c: ClaimRow } | null;

function Claims({ project, claims, manage, snapshots }: { project: string; claims: ClaimRow[]; manage: boolean; snapshots: boolean }) {
  const { run } = useActions();
  const [doing, setDoing] = useState<Doing>(null);
  const [size, setSize] = useState(0);
  const [snap, setSnap] = useState("");
  const close = () => setDoing(null);
  return (
    <section aria-label="Claims">
      <h2>Claims</h2>
      {claims.length === 0 ? (
        <p className="muted">No claims yet: apps with a volume make them.</p>
      ) : (
        <div className="scroll">
          <table aria-label="Claims">
            <thead>
              <tr>
                <th>Stack</th>
                <th>Claim</th>
                <th>Size</th>
                <th>Class</th>
                <th>Used by</th>
                <th>LXD volume</th>
                {manage && <th />}
              </tr>
            </thead>
            <tbody>
              {claims.map((c) => (
                <tr key={`${c.namespace}/${c.name}`}>
                  <td>{c.namespace}</td>
                  <td>
                    {c.name}
                    {c.phase !== "Bound" && <span className="muted"> ({c.phase || "pending"})</span>}
                  </td>
                  <td>
                    {gib(c.size_gib)}
                    {c.error ? (
                      <span role="alert"> (growing failed: {c.error})</span>
                    ) : c.growing && (
                      <span className="muted" role="status">
                        {" "}
                        (growing{c.capacity_gib ? ` from ${gib(c.capacity_gib)}` : ""})
                      </span>
                    )}
                  </td>
                  <td>{c.class}</td>
                  <td>{c.used_by.length ? c.used_by.join(", ") : <span className="muted">none</span>}</td>
                  <td>{c.volume || <span className="muted">none yet</span>}</td>
                  {manage && (
                    <td className="actions">
                      {c.managed ? (
                        <>
                          {/* Kubernetes grows only a bound claim (review) */}
                          {c.phase === "Bound" && (
                          <button
                            type="button"
                            aria-label={`Grow ${c.namespace}/${c.name}`}
                            onClick={() => {
                              setSize(Math.floor(floor(c)) + 1);
                              setDoing({ what: "grow", c });
                            }}
                          >
                            Grow
                          </button>
                          )}
                          {snapshots && c.phase === "Bound" && (
                            <button
                              type="button"
                              aria-label={`Snapshot ${c.namespace}/${c.name}`}
                              onClick={() => {
                                setSnap(`${c.name}-${stamp()}`.slice(0, 63).replace(/-+$/, ""));
                                setDoing({ what: "snapshot", c });
                              }}
                            >
                              Snapshot
                            </button>
                          )}
                          {c.used_by.length === 0 && (
                            <button type="button" className="danger" aria-label={`Delete ${c.namespace}/${c.name}`} onClick={() => setDoing({ what: "delete", c })}>
                              Delete
                            </button>
                          )}
                        </>
                      ) : (
                        <span className="muted">not ours: shown only</span>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {doing?.what === "grow" && (
        <Confirm
          title={`Grow ${doing.c.name}`}
          confirmLabel="Grow"
          confirmDisabled={!Number.isInteger(size) || size <= floor(doing.c) || size > 4096}
          onCancel={close}
          onConfirm={() => {
            const { c } = doing;
            close();
            void run(`Grow ${c.name} to ${size} GiB`, () => growClaim(project, c.namespace, c.name, size).then(() => undefined));
          }}
        >
          <label className="field">
            New size (GiB)
            <input type="number" min={Math.floor(floor(doing.c)) + 1} max={4096} value={size} onChange={(e) => setSize(Number(e.target.value))} />
          </label>
          <p className="muted">
            Its LXD volume grows, then the filesystem, while in use; it counts against the project&apos;s disk limit. A claim can&apos;t shrink.
            A StatefulSet&apos;s new replicas still get its original size.
          </p>
        </Confirm>
      )}
      {doing?.what === "snapshot" && (
        <Confirm
          title={`Snapshot ${doing.c.name}`}
          confirmLabel="Snapshot"
          confirmDisabled={!new RegExp(`^${NAME}$`).test(snap)}
          onCancel={close}
          onConfirm={() => {
            const { c } = doing;
            close();
            void run(`Snapshot ${c.name}`, () => snapshotClaim(project, c.namespace, c.name, snap).then(() => undefined));
          }}
        >
          <label className="field">
            Snapshot name
            <input value={snap} pattern={NAME} maxLength={63} onChange={(e) => setSnap(e.target.value)} />
          </label>
          <p className="muted">
            A snapshot of its LXD volume, as it is on disk now: a database is best stopped or flushed first, else it restores as after a power
            cut.
          </p>
        </Confirm>
      )}
      {doing?.what === "delete" && (
        <Confirm
          title={`Delete ${doing.c.name}`}
          confirmLabel="Delete"
          danger
          onCancel={close}
          onConfirm={() => {
            const { c } = doing;
            close();
            void run(`Delete ${c.name}`, () => deleteClaim(project, c.namespace, c.name).then(() => undefined));
          }}
        >
          <p>The claim and its data go{doing.c.volume ? `, with LXD volume ${doing.c.volume}` : ""}. A claim with snapshots can&apos;t: delete them first.</p>
        </Confirm>
      )}
    </section>
  );
}

function Snapshots({ project, snaps, supported, manage }: { project: string; snaps: SnapshotRow[]; supported: boolean; manage: boolean }) {
  const { run } = useActions();
  const [restoring, setRestoring] = useState<SnapshotRow | null>(null);
  const [claim, setClaim] = useState("");
  const [deleting, setDeleting] = useState<SnapshotRow | null>(null);
  return (
    <section aria-label="Snapshots">
      <h2>Snapshots</h2>
      {!supported ? (
        <p className="muted">The cluster has no snapshot support (the CSI driver&apos;s snapshotter isn&apos;t installed).</p>
      ) : snaps.length === 0 ? (
        <p className="muted">None yet: Snapshot a claim above.</p>
      ) : (
        <div className="scroll">
          <table aria-label="Snapshots">
            <thead>
              <tr>
                <th>Stack</th>
                <th>Snapshot</th>
                <th>Of claim</th>
                <th>Size</th>
                <th>Taken</th>
                {manage && <th />}
              </tr>
            </thead>
            <tbody>
              {snaps.map((s) => (
                <tr key={`${s.namespace}/${s.name}`}>
                  <td>{s.namespace}</td>
                  <td>
                    {s.name}
                    {s.deleting ? (
                      <span className="muted"> (being deleted)</span>
                    ) : (
                      !s.ready && (s.error ? <span role="alert"> ({s.error})</span> : <span className="muted"> (being taken)</span>)
                    )}
                  </td>
                  <td>{s.claim}</td>
                  <td>{s.size_gib ? gib(s.size_gib) : ""}</td>
                  <td>{s.created ? new Date(s.created).toLocaleString() : ""}</td>
                  {manage && (
                    <td className="actions">
                      {!s.managed ? (
                        <span className="muted">not ours: shown only</span>
                      ) : (
                      <>
                      <button
                        type="button"
                        disabled={!s.ready}
                        aria-label={`Restore ${s.namespace}/${s.name}`}
                        onClick={() => {
                          setClaim(`${s.claim}-restored`.slice(0, 63).replace(/[-.]+$/, ""));
                          setRestoring(s);
                        }}
                      >
                        Restore to a new claim
                      </button>
                      <button type="button" className="danger" disabled={s.deleting} aria-label={`Delete ${s.namespace}/${s.name}`} onClick={() => setDeleting(s)}>
                        Delete
                      </button>
                      </>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {restoring && (
        <Confirm
          title={`Restore ${restoring.name}`}
          confirmLabel="Restore"
          confirmDisabled={!new RegExp(`^${NAME}$`).test(claim)}
          onCancel={() => setRestoring(null)}
          onConfirm={() => {
            const s = restoring;
            setRestoring(null);
            void run(`Restore ${s.name} to ${claim}`, () => restoreSnapshot(project, s.namespace, s.name, claim).then(() => undefined));
          }}
        >
          <label className="field">
            New claim in {restoring.namespace}
            <input value={claim} pattern={NAME} maxLength={63} onChange={(e) => setClaim(e.target.value)} />
          </label>
          <p className="muted">
            A new claim with the snapshot&apos;s data, its source&apos;s size and class, beside the old one; it&apos;s made when an app first
            uses it. To use it, edit an app in the stack (not a StatefulSet: its replicas make their own) and choose it as an existing claim.
          </p>
        </Confirm>
      )}
      {deleting && (
        <Confirm
          title={`Delete ${deleting.name}`}
          confirmLabel="Delete"
          danger
          onCancel={() => setDeleting(null)}
          onConfirm={() => {
            const s = deleting;
            setDeleting(null);
            void run(`Delete snapshot ${s.name}`, () => deleteSnapshot(project, s.namespace, s.name).then(() => undefined));
          }}
        >
          <p>The snapshot and its LXD volume snapshot go. Claims restored from it stay.</p>
        </Confirm>
      )}
    </section>
  );
}
