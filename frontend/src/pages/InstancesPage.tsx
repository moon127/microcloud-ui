import { useMemo, useState } from "react";
import SeeAlso from "../SeeAlso";
import Status from "../Status";
import { instanceLevel } from "../statusLevel";
import { Link } from "react-router";
import { changeState, deleteInstance, fetchInstances, fetchLiveMetrics, type Instance, type InstanceLive, type Started, type StateAction } from "../api";
import { formatMemory, formatPercent } from "../format";
import { useActions } from "../actions";
import Confirm from "../Confirm";
import { InstanceLink, MemberLink } from "../links";
import { useCurrentProject, useProject } from "../project";
import { useApi } from "../useApi";
import { manageable, useAccess } from "../access";
import { useParam, useSort } from "../sortable";
import ImportBackup from "./instance/ImportBackup";

const key = (i: Instance) => `${i.project}/${i.name}`;
const uniq = (xs: string[]) => Array.from(new Set(xs.filter(Boolean))).sort();

// stopping or restarting interrupts what runs: those ask first, naming them (D115, U1.3)
const BULK: { action: StateAction; label: string; ask?: boolean }[] = [
  { action: "start", label: "Start" },
  { action: "stop", label: "Stop", ask: true },
  { action: "restart", label: "Restart", ask: true },
];

export default function InstancesPage() {
  const access = useAccess();
  const { runAll, version } = useActions();
  const { project } = useProject();
  const { data, error } = useApi(`instances:${version}`, fetchInstances, 30_000);
  // CPU and memory from the collector's last reading, scoped like the list (D115 U3.18)
  const live = useApi("metrics:live", fetchLiveMetrics, 30_000);
  const usage = useMemo(() => new Map((live.data?.instances ?? []).map((m) => [`${m.project}/${m.name}`, m])), [live.data]);
  const usageOf = (i: Instance): InstanceLive | undefined => (instanceLevel(i.status) === "ok" ? usage.get(key(i)) : undefined);
  // in the address, so a filtered list can be linked to and survives Back (D115 U3.12)
  const [text, setText] = useParam("q");
  const [statusParam, setStatus] = useParam("status");
  const [typeParam, setType] = useParam("type");
  const [memberParam, setMember] = useParam("member");
  const [profileParam, setProfile] = useParam("profile");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [confirmState, setConfirmState] = useState<(typeof BULK)[number] | null>(null);
  const [importing, setImporting] = useState(false);
  const current = useCurrentProject();
  const admin = access.canManageSomewhere(project || undefined);

  const all = useMemo(() => (data ?? []).filter((i) => !project || i.project === project), [data, project]);
  const options = {
    status: uniq(all.map((i) => i.status)),
    type: uniq(all.map((i) => i.type)),
    member: uniq(all.map((i) => i.location)),
    profile: uniq(all.flatMap((i) => i.profiles ?? [])),
  };
  // a value from an old link that no instance has filters nothing, as its select shows (review)
  const known = (v: string, opts: string[]) => (opts.includes(v) ? v : "");
  const status = known(statusParam, options.status);
  const type = known(typeParam, options.type);
  const member = known(memberParam, options.member);
  const profile = known(profileParam, options.profile);
  const rows = useMemo(() => {
    const q = text.trim().toLowerCase();
    return all.filter(
      (i) =>
        (!q || `${i.name} ${i.description}`.toLowerCase().includes(q)) &&
        (!status || i.status === status) &&
        (!type || i.type === type) &&
        (!member || i.location === member) &&
        (!profile || (i.profiles ?? []).includes(profile)),
    );
    // usage too: a new reading re-sorts by CPU or memory (useSort sorts when the rows change)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [all, text, status, type, member, profile, usage]);
  const { sorted, th } = useSort(rows, {
    name: (i) => i.name,
    project: (i) => i.project,
    type: (i) => i.type,
    status: (i) => i.status,
    member: (i) => i.location,
    cpu: (i) => usageOf(i)?.cpu_percent,
    memory: (i) => usageOf(i)?.memory_used,
  });
  const chosen = rows.filter((i) => selected.has(key(i)));

  const toggle = (k: string) =>
    setSelected((s) => {
      const n = new Set(s);
      if (n.has(k)) n.delete(k);
      else n.add(k);
      return n;
    });
  // one call per instance (LXD's bulk call can't pick instances: it acts on a whole project),
  // under one toast that counts them off
  const bulk = (label: string, fn: (i: Instance) => Promise<Started>) => {
    const items = chosen.map((i) => ({ name: i.name, start: () => fn(i) }));
    void runAll(items.length === 1 ? `${label} ${chosen[0].name}` : `${label} ${items.length} instances`, items);
    setSelected(new Set());
  };

  const select = (label: string, value: string, set: (v: string) => void, options: string[]) => (
    <label className="field">
      {label}
      <select value={value} onChange={(e) => set(e.target.value)}>
        <option value="">Any</option>
        {options.map((o) => (
          <option key={o}>{o}</option>
        ))}
      </select>
    </label>
  );

  return (
    <>
      <h1>Instances{project ? ` in ${project}` : ""}</h1>
      {/* only when there's something to do: an empty row read as missing buttons (review) */}
      {admin && (
      <p>
          <>
            <Link className="button primary" to="/instances/new">
              Create instance
            </Link>{" "}
            {/* a backup names its own devices, unchecked: cluster admins only (0.3.4, D88) */}
            {access.clusterAdmin && (
              <>
                <button type="button" onClick={() => setImporting(true)}>
                  Import backup
                </button>{" "}
              </>
            )}
          </>
      </p>
      )}
      <SeeAlso links={[{ to: "/placement-groups", label: "Placement groups" }]} />
      {error && <p role="alert">{error}</p>}
      <div className="filters">
        <label className="field">
          Search
          <input
            type="search"
            placeholder="Name or description"
            aria-label="Filter instances"
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        </label>
        {select("Status", status, setStatus, options.status)}
        {select("Type", type, setType, options.type)}
        {select("Member", member, setMember, options.member)}
        {select("Profile", profile, setProfile, options.profile)}
      </div>
      {admin && (
        <div className="actions" role="toolbar" aria-label="Bulk actions">
          <span className="muted">{chosen.length} selected</span>
          {BULK.map((b) => (
            <button
              key={b.action}
              type="button"
              disabled={chosen.length === 0}
              onClick={() => (b.ask ? setConfirmState(b) : bulk(b.label, (i) => changeState(i.project, i.name, b.action)))}
            >
              {b.label}
            </button>
          ))}
          <button type="button" className="danger" disabled={chosen.length === 0} onClick={() => setConfirmDelete(true)}>
            Delete
          </button>
        </div>
      )}
      {!data && !error && <p role="status">Loading…</p>}
      {data && (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                {admin && (
                  <th>
                    <input
                      type="checkbox"
                      aria-label="Select all"
                      checked={rows.length > 0 && chosen.length === rows.length}
                      onChange={(e) => setSelected(new Set(e.target.checked ? rows.map(key) : []))}
                    />
                  </th>
                )}
                {th("name", "Name")}
                {th("project", "Project")}
                {th("type", "Type")}
                {th("status", "Status")}
                {th("member", "Member")}
                {th("cpu", "CPU", "num")}
                {th("memory", "Memory", "num")}
                <th>Profiles</th>
                <th>Networks</th>
                <th>Description</th>
              </tr>
            </thead>
            <tbody>
              {sorted.map((i) => (
                <tr key={key(i)}>
                  {admin && (
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`Select ${i.name}`}
                        checked={selected.has(key(i))}
                        onChange={() => toggle(key(i))}
                      />
                    </td>
                  )}
                  <td>
                    <InstanceLink project={i.project} name={i.name} bare />
                  </td>
                  <td>{i.project}</td>
                  <td>{i.type === "virtual-machine" ? "VM" : "container"}</td>
                  <td>
                    <Status level={instanceLevel(i.status)}>{i.status}</Status>
                  </td>
                  <td>{i.location ? <MemberLink name={i.location} /> : "–"}</td>
                  <td className="num">{formatPercent(usageOf(i)?.cpu_percent)}</td>
                  <td className="num">{formatMemory(usageOf(i)?.memory_used, usageOf(i)?.memory_total)}</td>
                  <td>{(i.profiles ?? []).join(", ")}</td>
                  <td>{Array.from(new Set(Object.values(i.nics))).join(", ") || "–"}</td>
                  <td>{i.description}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {rows.length === 0 && <p>No instances.</p>}
        </div>
      )}
      {confirmDelete && (
        <Confirm
          title={`Delete ${chosen.length} instance${chosen.length === 1 ? "" : "s"}?`}
          confirmLabel="Delete"
          danger
          onCancel={() => setConfirmDelete(false)}
          onConfirm={() => {
            setConfirmDelete(false);
            bulk("Delete", (i) => deleteInstance(i.project, i.name, i.status !== "Stopped"));
          }}
        >
          <Chosen list={chosen} />
          <p>Running instances are stopped first. Snapshots are deleted too. This can&apos;t be undone.</p>
        </Confirm>
      )}
      {confirmState && (
        <Confirm
          title={`${confirmState.label} ${chosen.length} instance${chosen.length === 1 ? "" : "s"}?`}
          confirmLabel={confirmState.label}
          onCancel={() => setConfirmState(null)}
          onConfirm={() => {
            const b = confirmState;
            setConfirmState(null);
            bulk(b.label, (i) => changeState(i.project, i.name, b.action));
          }}
        >
          <Chosen list={chosen} />
          <p>
            What runs in them is interrupted. Each is asked to shut down cleanly (up to 30 seconds); any that don&apos;t stay
            running and are named in the result.
          </p>
        </Confirm>
      )}
      {importing && (
        <ImportBackup
          project={access.can(current, "manage") ? current : (manageable(access.user)[0] ?? current)}
          onClose={() => setImporting(false)}
        />
      )}
    </>
  );
}

/** The instances a bulk action is about, by project, so none is a surprise (D115, U1.3). */
function Chosen({ list }: { list: Instance[] }) {
  return (
    <ul className="chosen">
      {list.map((i) => (
        <li key={`${i.project}/${i.name}`}>
          {i.name} <span className="muted">({i.project})</span>
        </li>
      ))}
    </ul>
  );
}
