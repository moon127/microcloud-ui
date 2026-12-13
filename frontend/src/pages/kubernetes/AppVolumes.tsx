import { useState } from "react";
import { Link } from "react-router";
import { useActions } from "../../actions";
import type { QueryResult } from "../../api";
import MetricPanel from "../../chart/MetricPanel";
import Confirm from "../../Confirm";
import { formatBytes } from "../../format";
import { useRange } from "../../range";
import RangePicker from "../../RangePicker";
import { growClaim, type AppVolume } from "./api";
import ClaimUse from "./ClaimUse";
import { fullIn } from "./fillTime";

const gib = (bytes: number) => bytes / 2 ** 30;

/** An app's claims (D112): where it mounts each, how full it is and when it may fill,
 *  with Grow for those who manage the stack. */
export default function AppVolumes({
  project,
  stack,
  vols,
  manage,
  history = true,
  levels,
}: {
  project: string;
  stack: string;
  vols: AppVolume[];
  manage: boolean;
  /** use kept over time (metric collection on) */
  history?: boolean;
  /** the claim alert's levels (%), for the words */
  levels?: number[];
}) {
  const { run } = useActions();
  const [growing, setGrowing] = useState<AppVolume | null>(null);
  const [size, setSize] = useState(0);
  const [graphs, setGraphs] = useState(false);
  if (vols.length === 0) return null;
  const now = (v: AppVolume) => Math.max(v.capacity_gib || 0, v.size_gib || 0);
  return (
    <section aria-label="Storage">
      <h2>Storage</h2>
      <div className="scroll">
        <table aria-label="Its claims">
          <thead>
            <tr>
              <th>Claim</th>
              <th>Mounted at</th>
              <th>Used</th>
              <th>Class</th>
              <th>LXD volume</th>
              {manage && <th />}
            </tr>
          </thead>
          <tbody>
            {vols.map((v) => {
              const when = fullIn(v.full_in_days);
              return (
                <tr key={v.name}>
                  <td>
                    {v.name}
                    {v.phase !== "Bound" && <span className="muted"> ({v.phase || "pending"})</span>}
                  </td>
                  <td>
                    {v.mounts.length ? (
                      v.mounts.map((m) => (
                        <div key={`${m.container}:${m.path}`}>
                          <code>{m.path}</code>
                          {m.device && <span className="muted"> (a raw device)</span>}
                          {m.read_only && <span className="muted"> (read-only)</span>}
                          {v.mounts.some((x) => x.container !== m.container) && <span className="muted"> in {m.container}</span>}
                        </div>
                      ))
                    ) : (
                      <span className="muted">not mounted now</span>
                    )}
                  </td>
                  <td>
                    <ClaimUse c={v} levels={levels} />
                    {when && <div className={v.full_in_days != null && v.full_in_days < 14 ? "" : "muted"}>{when}</div>}
                    {v.error ? (
                      <div role="alert">Growing failed: {v.error}</div>
                    ) : (
                      v.growing && (
                        <div className="muted" role="status">
                          growing
                        </div>
                      )
                    )}
                  </td>
                  <td>{v.share ? `${v.share === "nfs" ? "NFS" : "SMB"} share ${v.source ?? ""}` : v.class}</td>
                  <td>{v.volume ? <code>{v.volume}</code> : <span className="muted">none</span>}</td>
                  {manage && (
                    <td className="actions">
                      {v.managed && v.phase === "Bound" && !v.share && (
                        <button
                          type="button"
                          aria-label={`Grow ${v.name}`}
                          onClick={() => {
                            setSize(Math.floor(now(v)) + 1);
                            setGrowing(v);
                          }}
                        >
                          Grow
                        </button>
                      )}
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="muted">
        Checked every few minutes, against the claim&apos;s own size.
        {vols.some((v) => v.class === "cephfs") && (
          <>
            {" "}
            A <code>cephfs</code> claim looks nearly empty from inside the app (<code>df</code> shows the whole filesystem), but it
            stops at its own size: go by this figure.
          </>
        )}{" "}
        All the cluster&apos;s claims, snapshots included, are on its{" "}
        <Link to={`/kubernetes/${encodeURIComponent(project)}/storage`}>Volumes</Link> page.
      </p>
      {vols.some((v) => v.used_bytes != null) && (
        <details onToggle={(e) => setGraphs(e.currentTarget.open)}>
          <summary>Use over time</summary>
          {!history && <p className="muted">Not kept: metric collection is off in the app&apos;s config.</p>}
          {graphs && history && <ClaimGraphs project={project} stack={stack} claims={vols.map((v) => v.name)} />}
        </details>
      )}
      {growing && (
        <Confirm
          title={`Grow ${growing.name}`}
          confirmLabel="Grow"
          confirmDisabled={!Number.isInteger(size) || size <= now(growing) || size > 4096}
          onCancel={() => setGrowing(null)}
          onConfirm={() => {
            const v = growing;
            setGrowing(null);
            void run(`Grow ${v.name} to ${size} GiB`, () => growClaim(project, stack, v.name, size).then(() => undefined));
          }}
        >
          <label className="field">
            New size (GiB)
            <input type="number" min={Math.floor(now(growing)) + 1} max={4096} value={size} onChange={(e) => setSize(Number(e.target.value))} />
          </label>
          {growing.used_bytes != null && (
            <p className="muted">
              It uses {formatBytes(growing.used_bytes)} of {gib(growing.size_bytes ?? 0).toFixed(1)} GiB now.
            </p>
          )}
          <p className="muted">
            Its LXD volume grows, then the filesystem, while in use; it counts against the project&apos;s disk limit. A claim can&apos;t
            shrink. A StatefulSet&apos;s new replicas still get its original size.
          </p>
        </Confirm>
      )}
    </section>
  );
}

/** Its claims' use over a range, from the app's own metric store: a line per claim. */
function ClaimGraphs({ project, stack, claims }: { project: string; stack: string; claims: string[] }) {
  const range = useRange();
  const mine = new Set(claims);
  const per = ([r]: QueryResult[]) =>
    r.series.filter((s) => mine.has(s.labels.claim)).map((s) => ({ label: s.labels.claim, points: s.points }));
  return (
    <>
      <RangePicker />
      <div className="grid">
        <MetricPanel
          title="Used"
          range={range}
          format={formatBytes}
          queries={[{ name: "mcui_claim_used_bytes", match: { project, namespace: stack }, by: ["claim"] }]}
          compute={per}
        />
      </div>
    </>
  );
}
