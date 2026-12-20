import type { ProjectReplication, ReplicationState } from "../../api";
import Status from "../../Status";
import MetricPanel from "../../chart/MetricPanel";
import { formatDuration } from "../../format";

/** Disaster recovery (beta, D114): one protected project's state, as the Disaster recovery
 *  page and the project's own page show it. */

const STATE_LABEL: Record<ReplicationState, string> = {
  ok: "Protected",
  failing: "Copies failing",
  never: "Not copied yet",
  manual: "Copied only when asked",
  unprotected: "Not protected",
  standby: "Standby",
  unread: "Couldn't be read",
  none: "Not protected",
};

const BADGE: Partial<Record<ReplicationState, string>> = {
  ok: "ok",
  none: "warning",
  failing: "critical",
  never: "warning",
  unprotected: "warning",
  manual: "info",
  standby: "info",
  unread: "warning",
};

const when = (t: number | null) => (t == null ? "never" : new Date(t * 1000).toLocaleString());

/** The badge of a project's state; late copies as the alert judges them. */
export function StateBadge({ p }: { p: ProjectReplication }) {
  const late = p.state === "ok" && !!p.late;
  const cls = late ? (p.late === "critical" ? "critical" : "warning") : BADGE[p.state];
  const label = late ? "Copies late" : STATE_LABEL[p.state];
  // every state a badge, the good ones too (D115 U4.23: it mixed badges with bold text)
  // never green by default: a state without its own is plain (info) (review)
  return <span className={`badge ${cls ?? "info"}`}>{label}</span>;
}

function summary(p: ProjectReplication): string {
  switch (p.state) {
    case "unread":
      return "LXD couldn't be asked about its copies just now.";
    case "standby":
      if (p.copies == null) return `A standby for ${p.link}: what has been copied here couldn't be read.`;
      return p.copies
        ? `A standby copy from ${p.link}: ${p.copies} instance${p.copies === 1 ? "" : "s"} copied here, stopped until a failover.`
        : `A standby for ${p.link}: nothing has been copied here yet.`;
    case "unprotected":
      return `Live here, with nothing copying it to ${p.link || "another MicroCloud"} (as after a failover).`;
    case "never":
      return `Copies go to ${p.link}, but none has finished yet.`;
    case "manual":
      return `Copied to ${p.link} only when someone runs a copy: there's no schedule.`;
    case "failing":
      return `Copies to ${p.link} are failing: a failover now would lose what was written since the last good copy.`;
    default:
      return `Copied to ${p.link}.`;
  }
}

export default function ProjectStatus({ p, graph = true }: { p: ProjectReplication; graph?: boolean }) {
  const blocking = p.checks.filter((c) => c.blocking && c.kind !== "snapshots");
  const snapshots = p.checks.find((c) => c.kind === "snapshots");
  const notes = p.checks.filter((c) => !c.blocking && c.kind !== "unread");
  const unread = p.checks.find((c) => c.kind === "unread");
  return (
    <>
      <p>
        <StateBadge p={p} /> {summary(p)}
      </p>
      {p.role !== "standby" && p.replicators.length > 0 && (
        <dl>
          <dt>Last good copy</dt>
          <dd>
            {p.last_good == null ? "none yet" : `${formatDuration(p.age)} ago (${when(p.last_good)})`}
            {p.age != null && " — what a failover now would lose"}
          </dd>
          <dt>Schedule</dt>
          <dd>{p.interval ? `every ${formatDuration(p.interval)} at most` : "none: copied only when asked"}</dd>
        </dl>
      )}
      {p.replicators.length > 0 && (
        <div className="scroll">
          <table>
            <caption className="sr-only">Replicators of {p.project}</caption>
            <thead>
              <tr>
                <th scope="col">Replicator</th>
                <th scope="col">To</th>
                <th scope="col">Schedule</th>
                <th scope="col">Last run</th>
                <th scope="col">Result</th>
                <th scope="col">Last success</th>
              </tr>
            </thead>
            <tbody>
              {p.replicators.map((r) => (
                <tr key={r.name}>
                  <td>{r.name}</td>
                  <td>{r.link}</td>
                  <td>{r.schedule ? <code>{r.schedule}</code> : "none"}</td>
                  <td>{when(r.last_run_at)}</td>
                  <td>
                    {r.last_run_status ? <Status level={r.failed ? "critical" : "ok"}>{r.last_run_status}</Status> : "–"}
                    {r.failed && r.warning && <div className="muted">{r.warning}</div>}
                  </td>
                  <td>{when(r.last_success_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {blocking.length > 0 ? (
        <>
          <p>
            <span className="badge warning">Not ready</span>{" "}
            {p.role === "standby"
              ? "These would stop it taking over here:"
              : "These would stop it coming back here after a failover:"}
          </p>
          <ul>
            {blocking.map((c) => (
              <li key={`${c.kind}:${c.name}`}>
                {c.text}
                {c.instances.length > 0 && <span className="muted"> ({c.instances.join(", ")})</span>}
              </li>
            ))}
          </ul>
        </>
      ) : (
        p.role === "standby" &&
        !!p.copies && <p>Ready: the networks, storage pools, profiles and volumes its copies need are all here.</p>
      )}
      {snapshots && <p role="alert">Can&apos;t be copied: it {snapshots.text}.</p>}
      {notes.map((c) => (
        <p key={c.kind} className="muted">
          Note: it {c.text}.
        </p>
      ))}
      {!!p.missing?.length && (
        <>
          <p>
            <span className="badge warning">Not copied</span> {p.missing.length} of its instances{" "}
            {p.missing.length === 1 ? "isn't" : "aren't"} on {p.link}:
          </p>
          <ul aria-label={`Instances of ${p.project} not copied`}>
            {p.missing.map((m) => (
              <li key={m.instance}>
                <strong>{m.instance}</strong>
                {": "}
                {m.reasons.length
                  ? m.reasons.join("; ")
                  : "nothing it needs is missing there: not copied yet, or LXD refused it for another reason"}
              </li>
            ))}
          </ul>
        </>
      )}
      {p.state === "failing" && !p.missing?.length && (
        <p className="muted">
          An instance isn&apos;t copied when the other side lacks a network, storage pool or profile it uses (by the same
          name), or one of its fixed addresses doesn&apos;t fit the other side&apos;s network. Check those there.
        </p>
      )}
      {unread && <p role="alert">Its readiness couldn&apos;t be checked: {unread.text}</p>}
      {p.role === "standby" && (
        <p className="muted">
          Forwards, load balancers and DNS aren&apos;t copied or checked: the standby needs its own, on its own addresses.
        </p>
      )}
      {graph && p.role !== "standby" && p.replicators.length > 0 && (
        <MetricPanel
          title={`Age of ${p.project}'s last good copy`}
          range={86400}
          format={formatDuration}
          queries={[{ name: "mcui_replication_age_seconds", match: { project: p.project }, label: () => "age" }]}
        />
      )}
    </>
  );
}
