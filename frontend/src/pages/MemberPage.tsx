import { useParams } from "react-router";
import DocLink from "../DocLink";
import { memberLevel } from "../statusLevel";
import Status from "../Status";
import { useState } from "react";
import {
  evacuateMember,
  fetchHosts,
  fetchLiveMetrics,
  fetchInstances,
  fetchMemberResources,
  fetchMembers,
  fetchServer,
  operationProgress,
  restoreMember,
  type EvacuationMode,
  type Instance,
  type Labels,
  type Member,
  type Operation,
  type QueryResult,
  type Resources,
} from "../api";
import { useActions } from "../actions";
import { CephOnEvacuate, CephOnRestore, NooutBanner } from "./MemberCeph";
import { nooutStep, useMemberCeph } from "./cephNoout";
import Confirm from "../Confirm";
import MetricPanel from "../chart/MetricPanel";
import { cpuModeSeries, nonZero, usedPercentSeries, type PanelQuery } from "../chart/panel";
import { add, subtract } from "../chart/series";
import { formatBytes, formatDuration, formatNumber, formatPercent, formatRate } from "../format";
import { evacuationRisks, membersOut, mixedCpus, restoreRisks, votersLeft } from "./evacuation";
import { useRange } from "../range";
import RangePicker from "../RangePicker";
import { useApi } from "../useApi";
import { useAccess } from "../access";

const fixed = (label: string) => () => label;
const perSecond = (v: number) => `${formatNumber(v)}/s`;
const cores = (v: number) => `${formatNumber(v)} CPUs`;

export default function MemberPage() {
  const { name = "" } = useParams();
  const range = useRange();
  const res = useApi(`resources:${name}`, () => fetchMemberResources(name));
  const hosts = useApi("hosts", fetchHosts);
  const node = hosts.data?.hosts.find((h) => h.name === name)?.node ?? null;
  const m: Labels = { member: name };
  const q = (metric: string, extra: Omit<PanelQuery, "name"> = {}): PanelQuery => ({ name: metric, match: m, ...extra });
  const net = [
    q("mcui_host_network_receive_bytes_total", { fn: "rate", label: (l) => `${l.network} rx` }),
    q("mcui_host_network_transmit_bytes_total", { fn: "rate", label: (l) => `${l.network} tx` }),
  ];

  return (
    <>
      <h1>{name}</h1>
      <MemberActions name={name} />
      {res.error && <p role="alert">{res.error}</p>}
      <Daemon name={name} />
      {res.data && <Hardware r={res.data} />}
      <RangePicker />
      {node?.ok && <NodePanels name={name} range={range} />}
      {node && !node.ok && (
        <p className={node.absent ? "muted" : undefined} role={node.absent ? undefined : "alert"}>
          {node.absent
            ? (
                <>
                  No node_exporter on this host: host CPU %, disk and pressure graphs need it (see{" "}
                  <DocLink page="HOST-METRICS.md">Host metrics</DocLink> in the guide).
                </>
              )
            : `node_exporter: ${node.error}`}
        </p>
      )}
      {node?.ok && <h2>LXD</h2>}
      <div className="grid">
        <MetricPanel
          title="Load average"
          range={range}
          format={formatNumber}
          queries={[
            q("mcui_member_load1", { label: fixed("1 min") }),
            q("mcui_member_load5", { label: fixed("5 min") }),
            q("mcui_member_load15", { label: fixed("15 min") }),
          ]}
        />
        {!node?.ok && (
          <MetricPanel
            title="Host memory"
            range={range}
            format={formatBytes}
            queries={[
              q("mcui_member_memory_total_bytes"),
              q("mcui_member_memory_free_bytes"),
              q("mcui_member_memory_buffered_bytes"),
            ]}
            compute={([total, free, buffered]: QueryResult[]) => {
              const t = total.series[0]?.points ?? [];
              const used = subtract(subtract(t, free.series[0]?.points ?? []), buffered.series[0]?.points ?? []);
              return [
                { label: "used (excl. buffers)", points: used },
                { label: "total", points: t },
              ];
            }}
          />
        )}
        <MetricPanel
          title="Instances' CPU use"
          range={range}
          format={cores}
          queries={[
            q("mcui_instance_cpu_busy_seconds_total", { fn: "rate", by: ["member"], label: fixed("instances") }),
            q("mcui_member_cpus", { label: fixed("host CPUs") }),
          ]}
        />
        <MetricPanel
          title="Instances' memory use"
          range={range}
          format={formatBytes}
          queries={[q("mcui_instance_memory_used_bytes", { by: ["member"], label: fixed("instances") })]}
        />
        <MetricPanel title="Host network" range={range} format={formatRate} queries={net} compute={nonZero(net)} />
        <MetricPanel
          title="LXD API requests"
          range={range}
          format={perSecond}
          queries={[q("lxd_api_requests_completed_total", { fn: "rate", by: ["result"], label: (l) => l.result })]}
        />
        <MetricPanel
          title="LXD daemon"
          range={range}
          format={formatNumber}
          queries={[
            q("lxd_go_goroutines", { label: fixed("goroutines") }),
            q("lxd_api_requests_ongoing", { by: ["member"], label: fixed("ongoing requests") }),
            q("lxd_warnings_total", { label: fixed("warnings") }),
          ]}
        />
      </div>
    </>
  );
}

const pctFmt = (v: number) => formatPercent(v);

/** Host graphs from node_exporter (MO-12, D58). */
function NodePanels({ name, range }: { name: string; range: number }) {
  const m: Labels = { member: name };
  const q = (metric: string, extra: Omit<PanelQuery, "name"> = {}): PanelQuery => ({
    name: metric,
    match: m,
    ...extra,
  });
  const disk = [
    q("node_disk_read_bytes_total", {
      fn: "rate",
      label: (l) => `${l.device} read`,
    }),
    q("node_disk_written_bytes_total", {
      fn: "rate",
      label: (l) => `${l.device} write`,
    }),
  ];
  return (
    <>
      <h2>Host (node_exporter)</h2>
      <div className="grid">
        <MetricPanel
          title="Host CPU"
          range={range}
          format={pctFmt}
          queries={[q("node_cpu_seconds_total", { fn: "rate", by: ["mode"] })]}
          compute={cpuModeSeries}
        />
        <MetricPanel
          title="Host memory"
          range={range}
          format={formatBytes}
          queries={[
            q("node_memory_MemTotal_bytes"),
            q("node_memory_MemAvailable_bytes"),
            q("node_memory_Cached_bytes"),
            q("node_memory_Buffers_bytes"),
            q("node_memory_SwapTotal_bytes"),
            q("node_memory_SwapFree_bytes"),
            q("node_zfs_arc_size"),
          ]}
          compute={([total, avail, cached, buffers, swapTotal, swapFree, arc]: QueryResult[]) => {
            const p = (r: QueryResult) => r.series[0]?.points ?? [];
            const out = [
              { label: "used", points: subtract(p(total), p(avail)) },
              { label: "cache + buffers", points: add(p(cached), p(buffers)) },
              { label: "total", points: p(total) },
            ];
            if (p(swapTotal).some(([, v]) => v > 0))
              out.push({
                label: "swap used",
                points: subtract(p(swapTotal), p(swapFree)),
              });
            // the zfs module reports a few bytes of ARC when no pool is imported
            if (p(arc).some(([, v]) => v >= 1024 ** 2)) out.push({ label: "ZFS ARC", points: p(arc) });
            return out;
          }}
        />
        <MetricPanel
          title="Filesystems used"
          range={range}
          format={pctFmt}
          queries={[q("node_filesystem_size_bytes"), q("node_filesystem_avail_bytes")]}
          compute={usedPercentSeries("mountpoint")}
        />
        <MetricPanel title="Host disk I/O" range={range} format={formatRate} queries={disk} compute={nonZero(disk)} />
        <MetricPanel
          title="Disk busy"
          range={range}
          format={pctFmt}
          queries={[
            q("node_disk_io_time_seconds_total", {
              fn: "rate",
              label: (l) => l.device,
            }),
          ]}
          compute={([busy]: QueryResult[]) =>
            busy.series.map((s) => ({
              label: s.labels.device,
              points: s.points.map(([t, v]) => [t, v * 100] as [number, number]),
            }))
          }
        />
        <MetricPanel
          title="Pressure (time waiting)"
          range={range}
          format={pctFmt}
          queries={[
            q("node_pressure_cpu_waiting_seconds_total", { fn: "rate" }),
            q("node_pressure_memory_waiting_seconds_total", { fn: "rate" }),
            q("node_pressure_io_waiting_seconds_total", { fn: "rate" }),
          ]}
          compute={(rs: QueryResult[]) =>
            ["cpu", "memory", "io"].map((label, i) => ({
              label,
              points: (rs[i].series[0]?.points ?? []).map(([t, v]) => [t, v * 100] as [number, number]),
            }))
          }
        />
      </div>
    </>
  );
}

function threads(r: Resources): number {
  return r.cpu.total;
}

function Hardware({ r }: { r: Resources }) {
  const sockets = r.cpu.sockets ?? [];
  const nics = r.network?.cards ?? [];
  const disks = r.storage?.disks ?? [];
  const gpus = r.gpu?.cards ?? [];
  return (
    <section aria-label="Hardware" className="hardware">
      <h2>Hardware</h2>
      <dl>
        {r.system?.product && (
          <>
            <dt>System</dt>
            <dd>
              {r.system.vendor} {r.system.product}
            </dd>
          </>
        )}
        <dt>CPU</dt>
        <dd>
          {sockets.map((s) => s.name).filter(Boolean).join(", ") || r.cpu.architecture || "–"} ({sockets.length || 1}{" "}
          socket{sockets.length > 1 ? "s" : ""}, {threads(r)} threads)
        </dd>
        <dt>Memory</dt>
        <dd>{formatBytes(r.memory.total)}</dd>
        <dt>GPUs</dt>
        <dd>{gpus.length ? gpus.map((g) => [g.vendor, g.product].filter(Boolean).join(" ")).join("; ") : "none"}</dd>
        <dt>NICs</dt>
        <dd>
          {nics.length
            ? nics
                .map((c) => {
                  const ports = (c.ports ?? [])
                    .map((p) => `${p.id}${p.link_detected ? ` ${p.link_speed ? `${p.link_speed / 1000}G` : "up"}` : " down"}`)
                    .join(", ");
                  return `${c.product ?? c.driver ?? "NIC"}${ports ? ` (${ports})` : ""}`;
                })
                .join("; ")
            : "none"}
        </dd>
        <dt>Disks</dt>
        <dd>
          {disks.length
            ? disks.map((d) => `${d.id}: ${d.model ?? "disk"}${d.type ? ` ${d.type}` : ""} ${formatBytes(d.size)}`).join("; ")
            : "none"}
        </dd>
      </dl>
    </section>
  );
}

const MODES: { value: EvacuationMode | ""; label: string }[] = [
  { value: "", label: "Default: each instance's cluster.evacuate (auto: migrate where possible, else stop)" },
  { value: "migrate", label: "migrate (cold)" },
  { value: "live-migrate", label: "live-migrate (VMs)" },
  { value: "stop", label: "stop instances, don't move them" },
];

/** Each member's CPU model, "" where it can't be read. */
async function memberCpus(names: string[]): Promise<Record<string, string>> {
  const rows = await Promise.all(
    names.map(async (n) => [n, await fetchMemberResources(n).then((r) => r.cpu.sockets?.[0]?.name ?? "", () => "")] as const),
  );
  return Object.fromEntries(rows);
}

const names = (xs: { name: string }[]) => xs.map((x) => x.name).join(", ");

/** Why evacuating ``name`` now could hurt (docs/dev/LIVE-TESTS.md C1, C2a). */
function EvacuationWarnings({ name, members, instances, cpus, mode }: {
  name: string;
  members: Member[];
  instances: Instance[];
  cpus: Record<string, string>;
  mode: EvacuationMode | "";
}) {
  const out = membersOut(members, name);
  const left = members.filter((m) => m.name !== name && m.status === "Online");
  const voters = votersLeft(members, name);
  const vms = mixedCpus(cpus) ? evacuationRisks(instances, name, mode) : [];
  if (!out.length && !vms.length) return null;
  return (
    <>
      {out.length > 0 && (
        <p role="alert">
          {names(out)} {out.length === 1 ? "is" : "are"} already out ({out.map((m) => m.status).join(", ")}). LXD doesn&apos;t
          always refuse a second evacuation: every instance would run on {names(left) || "no member"}, and the database would
          rest on {voters.length} online voter{voters.length === 1 ? "" : "s"}. Restore {out.length === 1 ? "it" : "them"} first.
        </p>
      )}
      {vms.length > 0 && (
        <p role="alert">
          These VMs would live-migrate: {names(vms)}. The members have different CPUs (
          {Object.entries(cpus)
            .map(([m, c]) => `${m}: ${c}`)
            .join("; ")}
          ). A running VM can only live-migrate to a CPU at least as new as the one it started on, so a move to an
          older CPU fails, now or when the member is restored. Choose &quot;migrate (cold)&quot;, or set{" "}
          <code>cluster.evacuate=migrate</code> on them.
        </p>
      )}
    </>
  );
}

/** While an evacuation or restore runs: LXD's step and what's on the member now. */
function Progress({ name, label, op }: { name: string; label: string; op: Operation | null }) {
  const here = useApi(`member-progress:${name}:${label}`, () => fetchInstances(true), 3000);
  const on = (here.data ?? []).filter((i) => i.location === name);
  const note = op && operationProgress(op);
  return (
    <span role="status" className="progress">
      {label}
      {note ? `: ${note}` : "…"}
      {here.data && (
        <>
          {" "}
          · {on.length} instance{on.length === 1 ? "" : "s"} on {name} now{on.length ? `: ${names(on)}` : ""}
        </>
      )}
    </span>
  );
}

function MemberActions({ name }: { name: string }) {
  const access = useAccess();
  const { run, version } = useActions();
  const members = useApi(`members:${version}`, fetchMembers);
  const server = useApi("server", fetchServer);
  const instances = useApi(`instances:${version}`, () => fetchInstances());
  const memberNames = (members.data ?? []).map((m) => m.name);
  const cpus = useApi(`member-cpus:${memberNames.join(",")}`, () => memberCpus(memberNames));
  const [confirm, setConfirm] = useState<"evacuate" | "restore" | "force" | null>(null);
  const [refusal, setRefusal] = useState("");
  const [mode, setMode] = useState<EvacuationMode | "">("");
  const [progress, setProgress] = useState<{ label: string; op: Operation | null } | null>(null);
  const ceph = useMemberCeph(name);
  const [noout, setNooutTick] = useState(true); // with evacuating, or unset with restoring
  const member = members.data?.find((m) => m.name === name);
  // LXD 6.9+ refuses an evacuation that would cost the database its quorum, unless forced
  const canForce = !!server.data?.features.evacuation_force;
  if (!member) return null;
  const admin = access.clusterAdmin;
  const follow = (label: string, start: Parameters<typeof run>[1], onError?: (message: string) => void, after?: () => void) => {
    setProgress({ label, op: null });
    void run(label, start, { onProgress: (op) => setProgress({ label, op }), onError })
      .then((ok) => ok && after?.())
      .finally(() => setProgress(null));
  };
  // Ceph's noout goes with it when the app can and it's ticked (D115, U1.1)
  const withNoout = (on: boolean) => {
    const can = !!ceph && !ceph.error && ceph.can_run && admin && ceph.known && ceph.osds.length > 0 && noout && ceph.noout !== on;
    return can ? () => void nooutStep(run, name, on) : undefined;
  };
  const backFromElsewhere = restoreRisks(instances.data ?? [], name, cpus.data ?? {});
  return (
    <>
    <p>
      Status:{" "}
      <strong>
        <Status level={memberLevel(member.status)}>{member.status}</Status>
      </strong>
      {member.message ? ` (${member.message})` : ""} · roles: {member.roles.join(", ") || "none"}
      {admin && !progress && (
        <>
          {" "}
          {member.status === "Evacuated" ? (
            <button type="button" onClick={() => (setNooutTick(true), setConfirm("restore"))}>
              Restore
            </button>
          ) : (
            <button type="button" className="danger" onClick={() => (setNooutTick(true), setConfirm("evacuate"))}>
              Evacuate
            </button>
          )}
        </>
      )}
      {progress && (
        <>
          <br />
          <Progress name={name} label={progress.label} op={progress.op} />
        </>
      )}
      {confirm === "evacuate" && (
        <Confirm
          title={`Evacuate ${name}?`}
          confirmLabel="Evacuate"
          danger
          onCancel={() => setConfirm(null)}
          onConfirm={() => {
            setConfirm(null);
            follow(
              `Evacuate ${name}`,
              () => evacuateMember(name, mode || undefined),
              (message) => {
                if (canForce && /quorum/i.test(message)) {
                  setRefusal(message);
                  setConfirm("force");
                }
              },
              withNoout(true),
            );
          }}
        >
          <p>All instances on this member are moved or stopped, and no new ones are placed here until it is restored.</p>
          <EvacuationWarnings name={name} members={members.data ?? []} instances={instances.data ?? []} cpus={cpus.data ?? {}} mode={mode} />
          <label>
            Mode{" "}
            <select value={mode} onChange={(e) => setMode(e.target.value as EvacuationMode | "")}>
              {MODES.map((m) => (
                <option key={m.value} value={m.value}>
                  {m.label}
                </option>
              ))}
            </select>
          </label>
          <CephOnEvacuate name={name} info={ceph} admin={admin} set={noout} onSet={setNooutTick} />
        </Confirm>
      )}
      {confirm === "force" && (
        <Confirm
          title={`Force the evacuation of ${name}?`}
          confirmLabel="Force evacuation"
          typeToConfirm={name}
          danger
          onCancel={() => setConfirm(null)}
          onConfirm={() => {
            setConfirm(null);
            follow(`Evacuate ${name} (forced)`, () => evacuateMember(name, mode || undefined, true), undefined, withNoout(true));
          }}
        >
          <p>LXD refused: {refusal}.</p>
          <p>
            Forcing it takes this member out although too few database members would stay online. Until enough of them are
            back, the cluster can&apos;t make changes and may not answer. Only do this if the other members will return.
          </p>
          {withNoout(true) && <p>Ceph&apos;s noout is then set on its disks, as you chose.</p>}
        </Confirm>
      )}
      {confirm === "restore" && (
        <Confirm
          title={`Restore ${name}?`}
          confirmLabel="Restore"
          onCancel={() => setConfirm(null)}
          onConfirm={() => {
            setConfirm(null);
            follow(`Restore ${name}`, () => restoreMember(name), undefined, withNoout(false));
          }}
        >
          <p>Instances evacuated from this member are moved back and started.</p>
          {backFromElsewhere.length > 0 && (
            <p role="alert">
              Stop these VMs first: {names(backFromElsewhere)}. They would live-migrate back from a member with a different CPU,
              which fails, and the restore stops with this member still evacuated. Stopped, they move back cold; start them
              afterwards.
            </p>
          )}
          <CephOnRestore name={name} info={ceph} admin={admin} unset={noout} onUnset={setNooutTick} />
        </Confirm>
      )}
    </p>
    <NooutBanner name={name} info={ceph} admin={admin} evacuated={member.status === "Evacuated"} />
    </>
  );
}

/** LXD on this member, from the collector's last reading: what the Overview's members table
 *  used to show (D115 U4.22). */
function Daemon({ name }: { name: string }) {
  const live = useApi("metrics:live", fetchLiveMetrics, 30_000);
  const m = live.data?.members.find((x) => x.name === name);
  if (!m) return null;
  return (
    <dl className="summary" role="group" aria-label="LXD on this member">
      <div>
        <dt>LXD uptime</dt>
        <dd>{formatDuration(m.daemon.uptime_seconds)}</dd>
      </div>
      <div>
        <dt>Goroutines</dt>
        <dd>
          {m.daemon.goroutines ?? "–"} <span className="muted">(LXD&apos;s internal tasks; a steady climb on the LXD daemon chart below can mean a leak)</span>
        </dd>
      </div>
      <div>
        <dt>Metrics</dt>
        <dd>
          {m.scrape.ok ? m.scrape.fell_back ? `read on port ${m.scrape.port}, the API port: the metrics port refused` : `read on port ${m.scrape.port}` : `not read: ${m.scrape.error}`}
        </dd>
      </div>
    </dl>
  );
}
