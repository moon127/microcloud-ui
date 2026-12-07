import { formatBytes } from "../../format";
import Gauge from "../../Gauge";
import { useApi } from "../../useApi";
import { fetchCapacity, type NodeRoom } from "./api";

const cores = (n: number) => (n >= 10 || Number.isInteger(n) ? `${n.toFixed(0)}` : n.toFixed(2).replace(/0$/, ""));
const pct = (part: number, whole: number) => (whole ? (part / whole) * 100 : 0);

/** One resource: requested of allocatable, with a meter; limits beside it. */
function Room({ node, what, asked, limits, of, format }: { node: string; what: string; asked: number; limits: number; of: number; format: (n: number) => string }) {
  return (
    <td>
      <Gauge value={pct(asked, of)} label={`${node} ${what} requested`} /> {format(asked)} / {format(of)}
      {limits > 0 && <span className="muted"> (limits {format(limits)}{limits > of ? `, ${Math.round(pct(limits, of))}%` : ""})</span>}
    </td>
  );
}

function Row({ n, label }: { n: Omit<NodeRoom, "name" | "ready" | "schedulable">; label: React.ReactNode }) {
  const name = typeof label === "string" ? label : "all";
  return (
    <>
      <td>{label}</td>
      <Room node={name} what="CPU" asked={n.cpu_requests} limits={n.cpu_limits} of={n.cpu} format={cores} />
      <Room node={name} what="memory" asked={n.memory_requests} limits={n.memory_limits} of={n.memory} format={formatBytes} />
      <td>
        {n.pods} / {n.pods_max}
        {n.unlimited > 0 && <span className="muted"> ({n.unlimited} without a memory limit)</span>}
      </td>
    </>
  );
}

/** Kubernetes' own view of the nodes' room (K5k): what pods ask for (requests, which the
 *  scheduler counts) and may take (limits) against what each node can give them. */
export default function Capacity({ project }: { project: string }) {
  const got = useApi(`k3s:capacity:${project}`, () => fetchCapacity(project), 30_000);
  const c = got.data;
  return (
    <section aria-label="Capacity">
      <h2>Room for pods</h2>
      {got.error && <p role="alert">{got.error}</p>}
      {!c && !got.error && <p className="muted">Loading…</p>}
      {c && (
        <>
          <div className="scroll">
            <table aria-label="Room for pods">
              <thead>
                <tr>
                  <th>Node</th>
                  <th>CPU requested</th>
                  <th>Memory requested</th>
                  <th>Pods</th>
                </tr>
              </thead>
              <tbody>
                {c.nodes.map((n) => (
                  <tr key={n.name}>
                    <Row
                      n={n}
                      label={
                        !n.ready ? (
                          <>
                            {n.name} <span className="muted">(not Ready)</span>
                          </>
                        ) : !n.schedulable ? (
                          <>
                            {n.name} <span className="muted">(cordoned)</span>
                          </>
                        ) : (
                          n.name
                        )
                      }
                    />
                  </tr>
                ))}
                {c.nodes.length > 1 && (
                  <tr>
                    <Row n={c.total} label={<strong>All</strong>} />
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          <p className="muted">
            Kubernetes places a pod only on a node with room for its <strong>requests</strong>, whatever the node is using now (above). Pods may
            use up to their <strong>limits</strong>, which can add up to more than a node has; a pod with no memory limit may take all of it. All
            counts only Ready nodes that take new pods. The cluster&apos;s own pods are counted too.
          </p>
          {(c.pending.length > 0 || c.pending_elsewhere > 0) && (
            <div role="alert">
              <p>
                <strong>Pods that can&apos;t be placed</strong> (no node has room, or none fits their rules):
              </p>
              <ul>
                {c.pending.map((p) => (
                  <li key={`${p.namespace}/${p.name}`}>
                    {p.namespace}/{p.name}: {p.why}
                  </li>
                ))}
                {c.pending_more > 0 && <li>and {c.pending_more} more</li>}
                {c.pending_elsewhere > 0 && <li>{c.pending_elsewhere} outside the app&apos;s stacks (the cluster&apos;s own, or made with kubectl or Helm)</li>}
              </ul>
            </div>
          )}
        </>
      )}
    </section>
  );
}
