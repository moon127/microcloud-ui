import { useState } from "react";
import { useActions } from "../../actions";
import Confirm from "../../Confirm";
import { formatBytes } from "../../format";
import { useApi } from "../../useApi";
import { fetchEtcdSnapshots, restoreEtcd, takeEtcdSnapshot, type Cluster, type EtcdSnapshot } from "./api";

const KIND: Record<EtcdSnapshot["kind"], string> = {
  upgrade: "before an upgrade",
  manual: "taken here",
  scheduled: "k3s's own (every 12 hours)",
  other: "",
};

/** etcd snapshots on the first server, taking one, and restoring one (K5l). Listed only
 *  when opened: it's asked of the node's disk through LXD. */
export default function Snapshots({ c, onRestore }: { c: Cluster; onRestore: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <section aria-label="etcd snapshots">
      <details onToggle={(e) => setOpen(e.currentTarget.open)}>
        <summary>etcd snapshots and restoring one</summary>
        {open && <List c={c} onRestore={onRestore} />}
      </details>
    </section>
  );
}

function List({ c, onRestore }: { c: Cluster; onRestore: () => void }) {
  const { run, version } = useActions();
  const got = useApi(`k3s:snapshots:${c.project}:${version}`, () => fetchEtcdSnapshots(c.project));
  const [restoring, setRestoring] = useState<EtcdSnapshot | null>(null);
  const many = c.nodes > 1;
  const when = (t: number) => new Date(t * 1000).toLocaleString();
  return (
    <>
      <p>
        Kubernetes keeps everything it knows (apps, Services, claims, secrets) in etcd. Restoring a snapshot puts all of that back as it was
        then. Your volumes&apos; data isn&apos;t in it: that&apos;s on Ceph or local pools (snapshot those on the Volumes page).
      </p>
      {got.error && <p role="alert">{got.error}</p>}
      {got.data && (
        <>
          <p className="muted">On {got.data.node}, newest first:</p>
          {got.data.snapshots.length === 0 ? (
            <p>No snapshots yet.</p>
          ) : (
            <div className="scroll">
              <table aria-label="etcd snapshots">
                <thead>
                  <tr>
                    <th>Snapshot</th>
                    <th>Taken</th>
                    <th>Size</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {got.data.snapshots.map((s) => (
                    <tr key={s.name}>
                      <td>
                        <code>{s.name}</code> {KIND[s.kind] && <span className="muted">({KIND[s.kind]})</span>}
                      </td>
                      <td>{when(s.time)}</td>
                      <td>{formatBytes(s.size)}</td>
                      <td>
                        <button type="button" className="danger" disabled={c.state !== "ready"} onClick={() => setRestoring(s)}>
                          Restore
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
      <p className="actions">
        <button
          type="button"
          disabled={c.state !== "ready"}
          onClick={() => void run(`Take an etcd snapshot of ${c.name}`, () => takeEtcdSnapshot(c.project).then(() => undefined))}
        >
          Take a snapshot now
        </button>
      </p>
      {restoring && (
        <Confirm
          title={`Restore ${c.name} from this snapshot?`}
          confirmLabel="Restore"
          danger
          onCancel={() => setRestoring(null)}
          onConfirm={() => {
            const s = restoring;
            setRestoring(null);
            void run(`Restore ${c.name} from ${s.name}`, () => restoreEtcd(c.project, s.name).then(onRestore));
          }}
        >
          <p>
            <code>{restoring.name}</code>, taken {when(restoring.time)}. Kubernetes goes back to how it was then:
          </p>
          <ul>
            <li>apps, Services, claims and secrets made since are gone, and ones deleted since come back; kubeconfigs made since stop working;</li>
            <li>volumes made since stay in LXD (on the Volumes page) but Kubernetes no longer knows them; a claim deleted since comes back without its volume, which went with it;</li>
            <li>
              the API is down while it runs (a few minutes){many ? `: k3s stops on every server, ${got.data?.node ?? "the first"} restores, then the others join it again` : ""};
              running pods carry on; workers restart their k3s;
            </li>
            <li>
              kubeconfigs revoked since stay revoked; network shares are as Kubernetes had them then (change one again if its account
              changed since).
            </li>
          </ul>
          <p>Take a snapshot now first if you might want to come back to today.</p>
        </Confirm>
      )}
    </>
  );
}
