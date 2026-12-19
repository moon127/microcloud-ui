import { useState } from "react";
import { Link, useParams } from "react-router";
import { useActions } from "../../actions";
import { useAccess } from "../../access";
import Confirm from "../../Confirm";
import ClaimUse from "./ClaimUse";
import { useApi } from "../../useApi";
import StackPicker, { STACK_NAME } from "./StackPicker";
import {
  addClusterShare,
  addShare,
  addShareToStack,
  deleteClaim,
  deleteClusterShare,
  deleteSnapshot,
  fetchClusterShares,
  fetchStacks,
  fetchVolumes,
  growClaim,
  restoreSnapshot,
  setClusterShareCredentials,
  setShareCredentials,
  snapshotClaim,
  type ClaimRow,
  type ClusterShare,
  type NewShare,
  type SnapshotRow,
} from "./api";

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
        Volumes in {project} <span className="beta-badge" title="Beta: supported, but tested live less than the rest">beta</span>
      </h1>
      <p>
        <Link to={`/kubernetes/${encodeURIComponent(project)}?tab=storage`}>Kubernetes in {project}</Link>
      </p>
      {got.error && <p role="alert">{got.error}</p>}
      {got.data && (
        <>
          <Claims project={project} claims={got.data.claims} manage={manage} snapshots={got.data.snapshots_supported} drivers={got.data.share_drivers ?? {}} levels={got.data.claim_levels} />
          <Shares project={project} manage={manage} />
          <Snapshots project={project} snaps={got.data.snapshots} supported={got.data.snapshots_supported} manage={manage} />
        </>
      )}
    </>
  );
}

type Doing = { what: "grow" | "snapshot" | "delete" | "credentials"; c: ClaimRow } | null;

function Claims({
  project,
  claims,
  manage,
  snapshots,
  drivers,
  levels,
}: {
  project: string;
  claims: ClaimRow[];
  manage: boolean;
  snapshots: boolean;
  drivers: Partial<Record<"nfs" | "smb", boolean>>;
  levels?: number[];
}) {
  const { run } = useActions();
  const clusterAdmin = useAccess().clusterAdmin;
  const [doing, setDoing] = useState<Doing>(null);
  const [creds, setCreds] = useState({ username: "", password: "", domain: "" });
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
                <th>Used</th>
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
                    {c.share ? (
                      <>
                        {c.share === "nfs" ? "NFS" : "SMB"} share {c.source}
                        {c.cluster_share && <span className="muted"> (the cluster&apos;s share {c.cluster_share})</span>}
                        {drivers[c.share] === false && (
                          <span className="muted" role="status">
                            {" "}
                            (its driver is being installed: apps can mount it once it&apos;s there)
                          </span>
                        )}
                      </>
                    ) : (
                      gib(c.size_gib)
                    )}
                    {c.error ? (
                      <span role="alert"> (growing failed: {c.error})</span>
                    ) : c.growing && (
                      <span className="muted" role="status">
                        {" "}
                        (growing{c.capacity_gib ? ` from ${gib(c.capacity_gib)}` : ""})
                      </span>
                    )}
                  </td>
                  <td>
                    <ClaimUse c={c} levels={levels} />
                  </td>
                  <td>{c.class}</td>
                  <td>{c.used_by.length ? c.used_by.join(", ") : <span className="muted">none</span>}</td>
                  <td>{c.volume || <span className="muted">{c.share ? "none: on its server" : "none yet"}</span>}</td>
                  {manage && (
                    <td className="actions">
                      {c.managed ? (
                        <>
                          {/* Kubernetes grows only a bound claim (review) */}
                          {c.phase === "Bound" && !c.share && (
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
                          {snapshots && c.phase === "Bound" && !c.share && (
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
                          {c.share === "smb" && !c.cluster_share && clusterAdmin && (
                            <button
                              type="button"
                              aria-label={`Credentials of ${c.namespace}/${c.name}`}
                              onClick={() => {
                                setCreds({ username: "", password: "", domain: "" });
                                setDoing({ what: "credentials", c });
                              }}
                            >
                              Credentials
                            </button>
                          )}
                          {/* a copy of the cluster's share: whoever manages the stack */}
                          {c.used_by.length === 0 && (!c.share || !!c.cluster_share || clusterAdmin) && (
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
          {doing.c.share ? (
            <p>
              The share is no longer mounted in {doing.c.namespace}; its files on {doing.c.source} are left alone
              {doing.c.cluster_share ? ", and the cluster keeps the share for other stacks" : ""}.
            </p>
          ) : (
            <p>The claim and its data go{doing.c.volume ? `, with LXD volume ${doing.c.volume}` : ""}. A claim with snapshots can&apos;t: delete them first.</p>
          )}
        </Confirm>
      )}
      {doing?.what === "credentials" && (
        <Confirm
          title={`Credentials of ${doing.c.name}`}
          confirmLabel="Set"
          confirmDisabled={!creds.username || !creds.password}
          onCancel={close}
          onConfirm={() => {
            const { c } = doing;
            close();
            void run(`Set ${c.name}'s credentials`, () => setShareCredentials(project, c.namespace, c.name, creds).then(() => undefined));
          }}
        >
          <Credentials value={creds} onChange={setCreds} />
          <p className="muted">
            All three are replaced: type the domain again if it has one. Used the next time a node mounts it: scale the apps that use it to
            none and back (a restart keeps the node&apos;s existing mount).
          </p>
        </Confirm>
      )}
    </section>
  );
}

type Creds = { username: string; password: string; domain: string };

function Credentials({ value, onChange }: { value: Creds; onChange: (c: Creds) => void }) {
  return (
    <>
      <label className="field">
        Username
        <input value={value.username} autoComplete="off" onChange={(e) => onChange({ ...value, username: e.target.value })} />
      </label>
      <label className="field">
        Password
        <input type="password" value={value.password} autoComplete="new-password" onChange={(e) => onChange({ ...value, password: e.target.value })} />
      </label>
      <label className="field">
        Domain (optional)
        <input value={value.domain} onChange={(e) => onChange({ ...value, domain: e.target.value })} />
      </label>
    </>
  );
}

const BLANK: NewShare = { name: "", kind: "nfs", server: "", path: "", read_only: true, nfs_version: "4.1", uid: 1000, gid: 1000, username: "", password: "", domain: "" };

type ShareDoing = { what: "use" | "account" | "delete"; s: ClusterShare } | null;

/** The cluster's network shares (K5c part 3): defined once by a cluster admin; any stack
 * can use one (it gets its own claim of the same name), from here or a template. */
function Shares({ project, manage }: { project: string; manage: boolean }) {
  const { run, version } = useActions();
  const clusterAdmin = useAccess().clusterAdmin;
  const list = useApi(`k3s:shares:${project}:${version}`, () => fetchClusterShares(project), 15_000);
  const stacks = useApi(`k3s:stacks:${project}:${version}`, () => fetchStacks(project));
  const ours = (stacks.data ?? []).filter((s) => s.managed && !s.terminating).map((s) => s.name);
  const [doing, setDoing] = useState<ShareDoing>(null);
  const [stack, setStack] = useState("");
  const [creds, setCreds] = useState({ username: "", password: "", domain: "" });
  const close = () => setDoing(null);
  const rows = list.data ?? [];
  return (
    <section aria-label="Network shares">
      <h2>Network shares</h2>
      <p className="muted">
        NFS exports and SMB shares on your network, defined once for the cluster. A stack that uses one (from here, or by choosing it in a
        template) gets its own claim of it, which any number of its apps can mount. The node running an app mounts it, so the server must let
        the cluster&apos;s nodes in. Nothing here ever deletes files on the server.
      </p>
      {list.error && <p role="alert">{list.error}</p>}
      {rows.length === 0 ? (
        <p className="muted">None yet{clusterAdmin ? "" : ": a cluster admin adds them"}.</p>
      ) : (
        <div className="scroll">
          <table aria-label="The cluster's shares">
            <thead>
              <tr>
                <th>Share</th>
                <th>Source</th>
                <th>Access</th>
                <th>In stacks</th>
                {manage && <th />}
              </tr>
            </thead>
            <tbody>
              {rows.map((s) => (
                <tr key={s.name}>
                  <td>{s.name}</td>
                  <td>
                    {s.kind === "nfs" ? `NFS ${s.nfs_version}` : "SMB"} {s.source}
                    {s.kind === "smb" && <span className="muted"> as {s.username}{s.domain ? `@${s.domain}` : ""}</span>}
                  </td>
                  <td>{s.read_only ? "read-only" : "read-write"}</td>
                  <td>{s.stacks === null ? <span className="muted">unknown (the cluster can&apos;t be asked)</span> : s.stacks.length ? s.stacks.join(", ") : <span className="muted">none</span>}</td>
                  {manage && (
                    <td className="actions">
                      <button
                        type="button"
                        aria-label={`Use ${s.name} in a stack`}
                        onClick={() => {
                          setStack(ours.find((x) => !s.stacks?.includes(x)) ?? "");
                          setDoing({ what: "use", s });
                        }}
                      >
                        Use in a stack
                      </button>
                      {clusterAdmin && s.kind === "smb" && (
                        <button
                          type="button"
                          aria-label={`Account of ${s.name}`}
                          onClick={() => {
                            setCreds({ username: s.username, password: "", domain: s.domain });
                            setDoing({ what: "account", s });
                          }}
                        >
                          Account
                        </button>
                      )}
                      {clusterAdmin && (
                        <button
                          type="button"
                          className="danger"
                          aria-label={`Delete ${s.name}`}
                          disabled={!!s.stacks?.length}
                          title={s.stacks?.length ? "Remove it from its stacks first (its claims above)" : undefined}
                          onClick={() => setDoing({ what: "delete", s })}
                        >
                          Delete
                        </button>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {clusterAdmin && <AddShare project={project} stacks={ours} />}
      {doing?.what === "use" && (
        <Confirm
          title={`Use ${doing.s.name} in a stack`}
          confirmLabel="Add"
          confirmDisabled={!new RegExp(`^${STACK_NAME}$`).test(stack)}
          onCancel={close}
          onConfirm={() => {
            const { s } = doing;
            close();
            void run(`Add ${s.name} to ${stack}`, () => addShareToStack(project, s.name, stack).then(() => undefined));
          }}
        >
          <StackPicker stacks={ours} value={stack} onChange={setStack} />
          <p className="muted">
            The stack gets a claim {doing.s.name} of {doing.s.source} ({doing.s.read_only ? "read-only" : "read-write"}): mount it in an app with
            Also mount, or choose it as an app&apos;s volume. Templates add it themselves when you choose it there.
          </p>
        </Confirm>
      )}
      {doing?.what === "account" && (
        <Confirm
          title={`Account of ${doing.s.name}`}
          confirmLabel="Set"
          confirmDisabled={!creds.username || !creds.password}
          onCancel={close}
          onConfirm={() => {
            const { s } = doing;
            close();
            void run(`Set ${s.name}'s account`, () =>
              setClusterShareCredentials(project, s.name, creds).then((r) => {
                if (r.not_updated.length) throw new Error(`saved, but not given to ${r.not_updated.join(", ")} (the cluster didn't answer): set it again to retry`);
              }),
            );
          }}
        >
          <Credentials value={creds} onChange={setCreds} />
          <p className="muted">
            Saved for the cluster and given to every stack that has the share. Used the next time a node mounts it: scale the apps that use it to
            none and back (a restart keeps the node&apos;s existing mount).
          </p>
        </Confirm>
      )}
      {doing?.what === "delete" && (
        <Confirm
          title={`Delete ${doing.s.name}`}
          confirmLabel="Delete"
          danger
          onCancel={close}
          onConfirm={() => {
            const { s } = doing;
            close();
            void run(`Delete share ${s.name}`, () => deleteClusterShare(project, s.name).then(() => undefined));
          }}
        >
          <p>The cluster forgets the share; its files on {doing.s.source} are left alone.</p>
        </Confirm>
      )}
    </section>
  );
}

/** A network share (cluster admins): for the cluster (the usual), or straight into one
 * stack (K5c part 1's way, for a one-off). */
function AddShare({ project, stacks: ours }: { project: string; stacks: string[] }) {
  const { run } = useActions();
  const [open, setOpen] = useState(false);
  const [where, setWhere] = useState<"cluster" | "stack">("cluster");
  const [stack, setStack] = useState("");
  const [f, setF] = useState<NewShare>(BLANK);
  const set = (patch: Partial<NewShare>) => setF({ ...f, ...patch });
  const smb = f.kind === "smb";
  // the one chosen, while it's still there (it may have gone meanwhile; review)
  const into = ours.includes(stack) ? stack : ours[0];
  const ids = Number.isInteger(f.uid) && f.uid >= 0 && Number.isInteger(f.gid) && f.gid >= 0;
  const ok =
    (where === "cluster" || !!into) &&
    (!smb || ids) &&
    new RegExp(`^${NAME}$`).test(f.name) &&
    !!f.server.trim() &&
    !!f.path.trim() &&
    (!smb || (!!f.username && !!f.password));
  return !open ? (
    <p className="actions">
      <button
        type="button"
        onClick={() => {
          setF(BLANK);
          setWhere("cluster");
          setOpen(true);
        }}
      >
        Add a network share
      </button>
    </p>
  ) : (
    <form
      aria-label="Add a network share"
      onSubmit={(e) => {
        e.preventDefault();
        // credentials only for SMB (review)
        const body = { ...f, server: f.server.trim(), path: f.path.trim(), ...(smb ? {} : { username: "", password: "", domain: "" }) };
        void run(`Add share ${f.name}`, () =>
          (where === "cluster" ? addClusterShare(project, body) : addShare(project, into, body)).then(() => {
            setOpen(false);
          }),
        );
      }}
    >
      <fieldset>
        <legend>For</legend>
        <label>
          <input type="radio" name="share-where" checked={where === "cluster"} onChange={() => setWhere("cluster")} /> The cluster: any stack can use it
        </label>
        <label>
          <input type="radio" name="share-where" checked={where === "stack"} disabled={ours.length === 0} onChange={() => setWhere("stack")} /> One stack only
        </label>
      </fieldset>
      {where === "stack" && (
        <label className="field">
          Stack
          <select value={into} onChange={(e) => setStack(e.target.value)}>
            {ours.map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
        </label>
      )}
      <label className="field">
        Name
        <input value={f.name} pattern={NAME} maxLength={63} placeholder="e.g. films" onChange={(e) => set({ name: e.target.value })} />
      </label>
      <label className="field">
        Kind
        <select value={f.kind} onChange={(e) => set({ kind: e.target.value as NewShare["kind"] })}>
          <option value="nfs">NFS</option>
          <option value="smb">SMB (Windows file sharing, Samba)</option>
        </select>
      </label>
      <label className="field">
        Server (host name or IPv4 address)
        <input value={f.server} placeholder="e.g. nas.home.example.com" onChange={(e) => set({ server: e.target.value })} />
      </label>
      <label className="field">
        {smb ? "Share (and folder, optionally)" : "Export path"}
        <input value={f.path} placeholder={smb ? "e.g. media or media/films" : "e.g. /volume1/media"} onChange={(e) => set({ path: e.target.value })} />
      </label>
      {smb ? (
        <>
          <Credentials value={f} onChange={(c) => set(c)} />
          <p className="actions">
            <label>
              Files appear as user <input type="number" className="narrow" min={0} required value={Number.isNaN(f.uid) ? "" : f.uid} onChange={(e) => set({ uid: e.target.value === "" ? NaN : Number(e.target.value) })} />
            </label>
            <label>
              group <input type="number" className="narrow" min={0} required value={Number.isNaN(f.gid) ? "" : f.gid} onChange={(e) => set({ gid: e.target.value === "" ? NaN : Number(e.target.value) })} />
            </label>
          </p>
          <p className="muted">
            SMB has no Unix owners: give the user and group the app runs as. The password is kept by the app and in each stack that uses the share
            (anyone with the cluster&apos;s kubeconfig can read it): an account just for this, read-only on the NAS, is best.
          </p>
        </>
      ) : (
        <label className="field">
          NFS version
          <select value={f.nfs_version} onChange={(e) => set({ nfs_version: e.target.value as NewShare["nfs_version"] })}>
            {["4.2", "4.1", "4.0", "3"].map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
        </label>
      )}
      <label>
        <input type="checkbox" checked={f.read_only} onChange={(e) => set({ read_only: e.target.checked })} /> Read-only
      </label>
      <p className="actions">
        <button type="submit" className="primary" disabled={!ok}>
          Add
        </button>
        <button type="button" onClick={() => setOpen(false)}>
          Cancel
        </button>
      </p>
    </form>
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
