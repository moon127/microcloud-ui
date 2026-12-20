import { useEffect, useMemo, useState } from "react";
import { memberLevel } from "../statusLevel";
import Status from "../Status";
import { Link } from "react-router";
import {
  fetchInstances,
  ApiError,
  fetchLiveMetrics,
  fetchServer,
  fetchTop,
  type InstanceLive,
  type LiveMetrics,
  type MemberLive,
  type ServerInfo,
  type TopMetric,
  type TopResult,
} from "../api";
import { formatBytes, formatDuration, formatMemory, formatPercent, formatRate } from "../format";
import { useRange } from "../range";
import RangePicker from "../RangePicker";
import { useSession } from "../session";
import { useApi } from "../useApi";
import { InstanceLink } from "../links";
import HostsSection from "./Hosts";
import HealthStrip from "./HealthStrip";
import { useParam, useSort } from "../sortable";
import { useAccess } from "../access";

const DEFAULT_INTERVAL_S = 15;

function message(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export default function Overview() {
  const { onExpired } = useSession();
  const access = useAccess();
  const [server, setServer] = useState<ServerInfo | null>(null);
  const [live, setLive] = useState<LiveMetrics | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useParam("q"); // in the address (D115 U3.12)

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;

    function failed(e: unknown): boolean {
      if (e instanceof ApiError && e.status === 401) {
        onExpired();
        return true;
      }
      setError(message(e));
      return false;
    }

    fetchServer()
      .then((s) => active && setServer(s))
      .catch((e: unknown) => active && failed(e));

    async function tick() {
      let delay = DEFAULT_INTERVAL_S * 1000;
      try {
        const m = await fetchLiveMetrics();
        if (!active) return;
        setLive(m);
        setError(null);
        delay = m.interval_seconds * 1000;
      } catch (e) {
        if (!active || failed(e)) return;
      }
      timer = setTimeout(tick, delay);
    }
    void tick();

    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [onExpired]);

  const instances = useMemo(() => {
    const q = filter.trim().toLowerCase();
    const rows = (live?.instances ?? []).filter(
      (i) => !q || `${i.name} ${i.project} ${i.member}`.toLowerCase().includes(q),
    );
    return rows.sort((a, b) => (b.cpu_percent ?? -1) - (a.cpu_percent ?? -1) || a.name.localeCompare(b.name));
  }, [live, filter]);

  return (
    <>
      <HealthStrip />
      {error && <p role="alert">{error}</p>}

      <section aria-label="Server">
        {server ? (
          <p>
            LXD {server.version} · {server.clustered ? "cluster" : "standalone"}
            {access.cluster && <> · via {server.endpoint}</>}
            {Object.entries(server.features).some(([, on]) => !on) && (
              <>
                {" "}
                · unavailable:{" "}
                {Object.entries(server.features)
                  .filter(([, on]) => !on)
                  .map(([k]) => k)
                  .join(", ")}
              </>
            )}
          </p>
        ) : (
          <p role="status">Connecting to LXD…</p>
        )}
      </section>

      {/* hosts and members are cluster-wide: not for project users (D81) */}
      {access.cluster && (
        <>
          <HostsSection />

          <section aria-label="Members">
            <h2>Members</h2>
            {live ? <MembersTable members={live.members} /> : <p role="status">Loading metrics…</p>}
          </section>
        </>
      )}

      <TopSection />

      <section aria-label="Instances">
        <h2>Instances (live)</h2>
        <input
          type="search"
          placeholder="Filter by name, project or member"
          aria-label="Filter instances"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        {live && <InstancesTable rows={instances} any={(live.instances ?? []).length > 0} />}
        {live?.scraped_at != null && (
          <p className="muted">
            Updated {new Date(live.scraped_at * 1000).toLocaleTimeString()} · every {live.interval_seconds}s. Rates
            appear after the second sample.
          </p>
        )}
      </section>
    </>
  );
}

const TOP: { metric: TopMetric; title: string; format: (v: number) => string }[] = [
  { metric: "cpu", title: "CPU", format: formatPercent },
  { metric: "memory", title: "Memory", format: formatBytes },
  { metric: "net", title: "Network", format: formatRate },
  { metric: "disk", title: "Disk I/O", format: formatRate },
];

function TopSection() {
  const range = useRange();
  return (
    <section aria-label="Top instances">
      <h2>Top instances</h2>
      <RangePicker />
      <div className="grid">
        {TOP.map((t) => (
          <TopTable key={t.metric} {...t} range={range} />
        ))}
      </div>
    </section>
  );
}

function TopTable({ metric, title, format, range }: (typeof TOP)[number] & { range: number }) {
  const { data, error } = useApi<TopResult>(`top:${metric}:${range}`, () => fetchTop(metric, range, 5), 60_000);
  return (
    <figure className="chart" aria-label={`Top ${title}`}>
      <figcaption>{title} (average)</figcaption>
      {error && <p role="alert">{error}</p>}
      {data && data.rows.length === 0 && <p className="muted">No data yet.</p>}
      {data && data.rows.length > 0 && (
        <table>
          <tbody>
            {data.rows.map((r) => (
              <tr key={`${r.project}/${r.name}`}>
                <td>
                  <InstanceLink project={r.project} name={r.name} />
                </td>
                <td className="num">{format(r.value)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </figure>
  );
}

function MembersTable({ members }: { members: MemberLive[] }) {
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            <th>Name</th>
            <th>Status</th>
            <th>Roles</th>
            <th>Instances</th>
            <th>LXD uptime</th>
            <th>Warnings</th>
          </tr>
        </thead>
        <tbody>
          {members.map((m) => (
            <tr key={m.name}>
              <td>
                <Link to={`/members/${encodeURIComponent(m.name)}`}>{m.name}</Link>
              </td>
              <td>
                <Status level={memberLevel(m.status)}>{m.status}</Status>
                {/* the metrics' port and LXD's goroutines are on the member's page (D115 U4.22); a
                    failing scrape stays here, as it empties the figures */}
                {!m.scrape.ok && <strong> · no metrics: {m.scrape.error}</strong>}
                {m.scrape.ok && m.scrape.fell_back && <span className="muted"> · metrics on the API port (fallback)</span>}
              </td>
              <td>{m.roles.join(", ")}</td>
              <td>{m.instances}</td>
              <td>{formatDuration(m.daemon.uptime_seconds)}</td>
              <td>{m.daemon.warnings ? <Link to="/alerts?tab=lxd">{m.daemon.warnings}</Link> : (m.daemon.warnings ?? "–")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** ``any``: whether there are instances at all, so a filter that matches none isn't taken for
 *  an empty cluster. */
function InstancesTable({ rows, any }: { rows: InstanceLive[]; any: boolean }) {
  // busiest CPU first until a header is clicked (D115 U3.12)
  const { sorted, th } = useSort(rows, {
    name: (i) => i.name,
    project: (i) => i.project,
    member: (i) => i.member,
    type: (i) => i.type,
    cpu: (i) => i.cpu_percent,
    memory: (i) => i.memory_used,
    rootfs: (i) => i.rootfs_used,
    read: (i) => i.disk_read_bps,
    write: (i) => i.disk_write_bps,
    rx: (i) => i.net_rx_bps,
    tx: (i) => i.net_tx_bps,
    procs: (i) => i.procs,
  });
  // read out as the filter changes (review)
  if (rows.length === 0) return any ? <p role="status">No instances match the filter.</p> : <NoInstances />;
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            {th("name", "Name")}
            {th("project", "Project")}
            {th("member", "Member")}
            {th("type", "Type")}
            {th("cpu", "CPU", "num")}
            {th("memory", "Memory", "num")}
            {th("rootfs", "Root FS", "num")}
            {th("read", "Disk read", "num")}
            {th("write", "Disk write", "num")}
            {th("rx", "Net rx", "num")}
            {th("tx", "Net tx", "num")}
            {th("procs", "Procs", "num")}
          </tr>
        </thead>
        <tbody>
          {sorted.map((i) => (
            <tr key={`${i.member}/${i.project}/${i.name}`}>
              <td>
                <InstanceLink project={i.project} name={i.name} bare />
              </td>
              <td>{i.project}</td>
              <td>{i.member}</td>
              <td>{i.type === "virtual-machine" ? "VM" : "container"}</td>
              <td className="num">{formatPercent(i.cpu_percent)}</td>
              <td className="num">{formatMemory(i.memory_used, i.memory_total)}</td>
              <td className="num">
                {i.rootfs_used == null ? "–" : `${formatBytes(i.rootfs_used)} / ${formatBytes(i.rootfs_size)}`}
                {i.rootfs_mountpoint && i.rootfs_mountpoint !== "/" && (
                  <abbr
                    title={`LXD didn't report "/"; this is ${i.rootfs_mountpoint}, the largest filesystem (usually the root disk, mounted there too)`}
                  >
                    *
                  </abbr>
                )}
              </td>
              <td className="num">{formatRate(i.disk_read_bps)}</td>
              <td className="num">{formatRate(i.disk_write_bps)}</td>
              <td className="num">{formatRate(i.net_rx_bps)}</td>
              <td className="num">{formatRate(i.net_tx_bps)}</td>
              <td className="num">{i.procs ?? "–"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** An empty cluster's Overview points at the first step (D115 U4.24). Live metrics hold
 *  running instances only, and none from a member they couldn't read, so emptiness is
 *  judged from the instance list itself (review: a cluster all stopped, or with metrics
 *  not readable, was offered its "first" instance). */
function NoInstances() {
  const access = useAccess();
  const list = useApi("overview:instances", fetchInstances);
  if (!list.data) return null;
  if (list.data.length > 0) return <p>No running instances.</p>;
  return (
    <p>
      No instances yet.{" "}
      {access.canManageSomewhere() && (
        <Link className="button primary" to="/instances/new">
          Create your first instance
        </Link>
      )}
    </p>
  );
}
