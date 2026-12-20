import { useState } from "react";
import More from "../../More";
import { Link } from "react-router";
import type { QueryResult } from "../../api";
import MetricPanel from "../../chart/MetricPanel";
import { formatBytes } from "../../format";
import Gauge from "../../Gauge";
import { useRange } from "../../range";
import RangePicker from "../../RangePicker";
import { useApi } from "../../useApi";
import { fetchPodUsage, type PodUsage } from "./api";

const cores = (n: number) => (n >= 10 ? n.toFixed(0) : n >= 1 ? String(parseFloat(n.toFixed(2))) : `${Math.round(n * 1000)}m`);
const pct = (part: number, whole: number) => (whole ? (part / whole) * 100 : 0);

/** CPU now: against its limit if it has one, else its request (K5m). */
export function CpuCell({ r }: { r: PodUsage }) {
  const of = r.cpu_limit || r.cpu_request;
  return (
    <td>
      {of > 0 && <Gauge value={pct(r.cpu, of)} label={`${r.pod || r.namespace} CPU`} />} {cores(r.cpu)}
      {of > 0 && <span className="muted"> of {cores(of)} {r.cpu_limit ? "limit" : "requested"}</span>}
      {r.over_cpu_request && <strong> · over its request</strong>}
    </td>
  );
}

/** Memory now: against its limit if it has one, else its request. */
export function MemoryCell({ r }: { r: PodUsage }) {
  const of = r.memory_limit || r.memory_request;
  return (
    <td>
      {of > 0 && <Gauge value={pct(r.memory, of)} label={`${r.pod || r.namespace} memory`} />} {formatBytes(r.memory)}
      {of > 0 && <span className="muted"> of {formatBytes(of)} {r.memory_limit ? "limit" : "requested"}</span>}
      {r.near_memory_limit && <strong> · near its limit</strong>}
    </td>
  );
}

/** The cluster's pods by what they use now, hottest first (K5m): to find the ones
 *  running hot. Pods are named in the app's stacks; elsewhere, a namespace's total. */
export default function HotPods({ project }: { project: string }) {
  const got = useApi(`k3s:pod-usage:${project}`, () => fetchPodUsage(project), 30_000);
  const [by, setBy] = useState<"cpu" | "memory">("cpu");
  const [all, setAll] = useState(false);
  const d = got.data;
  const rows = [...(d?.rows ?? [])].sort((a, b) => b[by] - a[by]);
  const shown = all ? rows : rows.slice(0, 10);
  return (
    <section aria-labelledby="what-pods-use">
      <h2 id="what-pods-use">What pods use</h2>
      {got.error && <p role="alert">{got.error}</p>}
      {d && !d.available && <p className="muted">{d.why}</p>}
      {d?.available && (
        <>
          <p className="actions" role="group" aria-label="Sort by">
            <button type="button" aria-pressed={by === "cpu"} onClick={() => setBy("cpu")}>
              Most CPU
            </button>
            <button type="button" aria-pressed={by === "memory"} onClick={() => setBy("memory")}>
              Most memory
            </button>
          </p>
          <div className="scroll">
            <table aria-label="Pods by use">
              <thead>
                <tr>
                  <th>Pod</th>
                  <th>Namespace</th>
                  <th>Node</th>
                  <th>CPU</th>
                  <th>Memory</th>
                  <th>Restarts</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((r) => (
                  <tr key={`${r.namespace}/${r.pod}`}>
                    <td>
                      {r.pod ? (
                        r.app ? (
                          <Link to={`/kubernetes/${encodeURIComponent(project)}/apps/${encodeURIComponent(r.namespace)}/${encodeURIComponent(r.app)}`}>{r.pod}</Link>
                        ) : (
                          r.pod
                        )
                      ) : (
                        <span className="muted">
                          {r.pods} pod{r.pods === 1 ? "" : "s"}, outside microcloud-ui&apos;s stacks (named only there)
                        </span>
                      )}
                    </td>
                    <td>{r.namespace}</td>
                    <td>{r.node}</td>
                    <CpuCell r={r} />
                    <MemoryCell r={r} />
                    <td>{r.restarts || ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {rows.length > 10 && (
            <p>
              <button type="button" onClick={() => setAll(!all)}>
                {all ? "Show the top 10" : `Show all ${rows.length}`}
              </button>
            </p>
          )}
          {d.more > 0 && <p className="muted">And {d.more} more, using less of both.</p>}
          <More label="What these mean" lead="Now, from the cluster's metrics-server, against each pod's limit or request.">
            <p>
              Against a pod&apos;s limit when every container has one, otherwise its request. A pod near its memory limit is
              killed if it goes over (its restarts count up). One over its CPU request uses more than it reserved: fine while
              the node has spare CPU, squeezed back to its share when the node is busy, and capped at its limit. Memory is the
              working set, what counts towards the limit.
            </p>
          </More>
        </>
      )}
    </section>
  );
}

/** An app's pods over a range (K5m), from the app's own metric store: a line per pod. */
export function PodGraphs({ project, stack, app }: { project: string; stack: string; app: string }) {
  const range = useRange();
  const match = { project, namespace: stack, app };
  const per = ([r]: QueryResult[]) => r.series.map((s) => ({ label: s.labels.pod, points: s.points }));
  return (
    <>
      <RangePicker />
      <div className="grid">
        <MetricPanel title="CPU (cores)" range={range} format={(v) => cores(v)} queries={[{ name: "mcui_pod_cpu_cores", match, by: ["pod"] }]} compute={per} />
        <MetricPanel title="Memory (working set)" range={range} format={formatBytes} queries={[{ name: "mcui_pod_memory_bytes", match, by: ["pod"] }]} compute={per} />
      </div>
    </>
  );
}
