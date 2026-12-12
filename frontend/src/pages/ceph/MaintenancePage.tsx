import { useState, type ReactNode } from "react";
import { useAccess } from "../../access";
import Confirm from "../../Confirm";
import { formatBytes } from "../../format";
import { useHashScroll } from "../../hashScroll";
import { useApi } from "../../useApi";
import CephTabs from "./CephTabs";
import {
  fetchCephCareActions,
  fetchCephCareCapacity,
  fetchCephCareHealth,
  fetchCephCareStatus,
  runCephCareAction,
  undoCephCareAction,
  type CephAction,
  type CephCareActions,
  type CephCareCapacity,
  type CephCareHealth,
  type CephCareStatus,
  type CephCheck,
  type CephDisk,
  type CephSuggestion,
} from "./api";

/** Ceph maintenance (beta, D110, D111): Ceph's health checks explained and what Ceph is doing
 *  now (C1), where the space goes and why one disk fills first (C2), then its connection: the ceph command, the key and the monitors, and what to
 *  do about whichever is missing. */
export default function MaintenancePage() {
  const { data, error } = useApi("cephcare-status", fetchCephCareStatus, 30_000);
  useHashScroll(data); // an alert's link to #cc-connection
  // bumped after an action: every part asks again
  const [tick, setTick] = useState(0);
  const admin = useAccess().clusterAdmin;
  // an action's result: here, so a failed refresh below can't hide it (review)
  const [said, setSaid] = useState<Said | null>(null);
  return (
    <>
      <h1>Ceph</h1>
      <CephTabs at="maintenance" />
      <p className="muted">
        Ceph&apos;s own view of the cluster, read with a key of the app&apos;s own: what its warnings mean, where the space goes,
        and what to do about it.
      </p>
      {error && <p role="alert">{error}</p>}
      {data?.connected && <Health />}
      {said && (
        <p role={said.ok ? "status" : "alert"} className={said.ok ? "" : "alert-banner"}>
          {said.text}
        </p>
      )}
      {data?.connected && <Capacity tick={tick} bump={() => setTick((t) => t + 1)} admin={admin} tell={setSaid} />}
      {data && <Connection s={data} />}
    </>
  );
}

function Check({ ok, label, children }: { ok: boolean; label: string; children: ReactNode }) {
  return (
    <li>
      <span role="img" aria-label={ok ? "ok" : "missing"}>
        {ok ? "✓" : "✗"}
      </span>{" "}
      <strong>{label}:</strong> {children}
    </li>
  );
}

function Connection({ s }: { s: CephCareStatus }) {
  const command = !!s.client_version;
  return (
    <section aria-labelledby="cc-connection">
      <h2 id="cc-connection">Connection</h2>
      <ul style={{ listStyle: "none", paddingLeft: 0, lineHeight: 1.8 }}>
        <Check ok={command} label="The ceph command">
          {command ? (
            <>
              <code>{s.command}</code>, version {s.client_version}
            </>
          ) : (
            s.error || "not found"
          )}
        </Check>
        <Check ok={s.keyring.ok} label="The key">
          {s.keyring.ok ? (
            <>
              <code>{s.keyring.client}</code> in <code>{s.keyring.path}</code>
            </>
          ) : (
            s.keyring.problem
          )}
        </Check>
        <Check ok={s.mons > 0} label="The monitors">
          {s.mons > 0 ? `${s.mons}, from the Ceph mgr's metrics` : "not known yet: they come from the Ceph mgr's metrics"}
        </Check>
        <Check ok={s.connected} label="The cluster">
          {s.connected && s.cluster ? (
            <>
              {s.cluster.health}, running {s.cluster.versions.map((v) => v.replace(/^ceph version (\S+) \(\w+\) (\w+).*/, "$1 $2")).join(", ")} (
              <code>{s.cluster.fsid}</code>)
            </>
          ) : command && s.keyring.ok ? (
            s.error || "not reached"
          ) : (
            "not tried yet"
          )}
        </Check>
      </ul>
      {!s.connected && <SetUp s={s} />}
    </section>
  );
}

function SetUp({ s }: { s: CephCareStatus }) {
  const dir = s.keyring.path ? s.keyring.path.replace(/\/[^/]+$/, "") : "/etc/mcui/ceph";
  return (
    <>
      <h3>Set it up</h3>
      <ol>
        <li>
          On the server running this app, install Ceph&apos;s command line: <code>sudo apt install ceph-common</code>
        </li>
        <li>
          On any MicroCloud member, make the app a read-only key:
          <pre>{`(umask 077; sudo microceph.ceph auth get-or-create client.mcui ${s.caps} > mcui.keyring)`}</pre>
        </li>
        <li>
          Copy <code>mcui.keyring</code> to <code>{dir}/</code> on the server running this app, readable by the app alone:
          <pre>{`sudo install -d -o mcui -g mcui -m 700 ${dir}\nsudo install -o mcui -g mcui -m 600 mcui.keyring ${dir}/mcui.keyring`}</pre>
          Then delete the copy on the member. This page never shows the key.
        </li>
      </ol>
    </>
  );
}

/** Text with `commands` in backticks, as code. */
export function Words({ text }: { text: string }) {
  return (
    <>
      {text.split(/(`[^`]+`)/).map((part, i) =>
        part.startsWith("`") && part.endsWith("`") && part.length > 1 ? <code key={i}>{part.slice(1, -1)}</code> : part,
      )}
    </>
  );
}

const HEALTH: Record<string, string> = { HEALTH_OK: "OK", HEALTH_WARN: "warnings", HEALTH_ERR: "errors" };
const pct = (r: number) => `${(r * 100).toFixed(r < 0.01 ? 2 : 1)}%`;

function Health() {
  const { data, error } = useApi("cephcare-health", fetchCephCareHealth, 30_000);
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p className="muted">Asking Ceph…</p>;
  if (data.error && !data.status) return <p role="alert">Couldn&apos;t read Ceph&apos;s health: {data.error}</p>;
  const shown = data.checks.filter((c) => !c.muted);
  const muted = data.checks.filter((c) => c.muted);
  return (
    <>
      <section aria-labelledby="cc-health">
        <h2 id="cc-health">Health: {HEALTH[data.status] ?? data.status}</h2>
        {data.error && <p role="alert">Couldn&apos;t read what Ceph is doing now: {data.error}</p>}
        {data.checks.length === 0 && <p>Ceph reports nothing wrong.</p>}
        {shown.map((c) => (
          <HealthCheck key={c.code} c={c} />
        ))}
        {muted.length > 0 && (
          <details>
            <summary>
              {muted.length} muted (someone told Ceph to stop reporting {muted.length === 1 ? "it" : "them"} for now)
            </summary>
            {muted.map((c) => (
              <HealthCheck key={c.code} c={c} />
            ))}
          </details>
        )}
      </section>
      <Now n={data.now} />
    </>
  );
}

function HealthCheck({ c }: { c: CephCheck }) {
  // Ceph's HEALTH_ERR shows as "critical", the word the space cards use (owner)
  const level = c.severity === "error" ? "critical" : "warning";
  return (
    <article className="card" aria-labelledby={`cc-check-${c.code}`}>
      <h3 id={`cc-check-${c.code}`}>
        <span className={`badge ${level}`}>{level}</span>{" "}
        {c.title || c.summary}{" "}
        <code className="muted">{c.code}</code>
      </h3>
      {c.title && <p>Ceph says: {c.summary}</p>}
      {c.known ? (
        <>
          <p>
            <strong>What it means:</strong> <Words text={c.meaning} />
          </p>
          <p>
            <strong>Why it matters:</strong> <Words text={c.matters} />
          </p>
          <p>
            <strong>What to do:</strong> <Words text={c.todo} />
          </p>
        </>
      ) : (
        <p className="muted">There&apos;s no explanation here for this one yet: see Ceph&apos;s page for it below.</p>
      )}
      {c.detail.length > 0 && (
        <details>
          <summary>
            Ceph&apos;s detail ({c.detail.length + c.more} {c.detail.length + c.more === 1 ? "line" : "lines"})
          </summary>
          <pre className="log">{c.detail.join("\n") + (c.more ? `\n… and ${c.more} more` : "")}</pre>
        </details>
      )}
      <p>
        <a href={c.docs} target="_blank" rel="noreferrer">
          Ceph&apos;s page on {c.code}
        </a>
      </p>
    </article>
  );
}

function Now({ n }: { n: CephCareHealth["now"] }) {
  const r = n.recovery;
  const moving = r.degraded_ratio > 0 || r.misplaced_ratio > 0 || r.recovering_bytes_per_sec > 0;
  return (
    <section aria-labelledby="cc-now">
      <h2 id="cc-now">Right now</h2>
      <ul>
        <li>
          Disks (OSDs): {n.osds.up} of {n.osds.total} up (answering), {n.osds.in} in (holding data)
        </li>
        <li>
          Monitors: {n.mons.quorum} of {n.mons.total} in quorum
        </li>
        {moving && (
          <li>
            Recovery: {r.degraded_ratio > 0 && <>{pct(r.degraded_ratio)} of copies missing; </>}
            {r.misplaced_ratio > 0 && <>{pct(r.misplaced_ratio)} in the wrong place; </>}
            {r.recovering_bytes_per_sec > 0 ? <>copying {formatBytes(r.recovering_bytes_per_sec)}/s</> : "not copying at the moment"}
          </li>
        )}
        {n.progress.map((p) => (
          <li key={p.id}>
            {p.message}: {Math.round(p.progress * 100)}%
          </li>
        ))}
      </ul>
      <h3>Placement groups ({n.pgs.total})</h3>
      <p className="muted">Ceph keeps each pool&apos;s data in placement groups (PGs). Healthy ones are active+clean.</p>
      <table aria-label="Placement groups by state">
        <thead>
          <tr>
            <th className="num">PGs</th>
            <th>State</th>
            <th>In plain words</th>
          </tr>
        </thead>
        <tbody>
          {n.pgs.states.map((s) => (
            <tr key={s.state}>
              <td className="num">{s.count}</td>
              <td>
                <span role="img" aria-label={s.ok ? "fine" : "needs attention"}>
                  {s.ok ? "✓" : "⚠"}
                </span>{" "}
                <code>{s.state}</code>
              </td>
              <td>{s.words.map((w) => w.means || w.word).join("; ")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

const LEVEL: Record<string, string> = { critical: "critical", warning: "warning", info: "info" };

interface Said {
  ok: boolean;
  text: string;
}

function Capacity({ tick, bump, admin, tell }: { tick: number; bump: () => void; admin: boolean; tell: (s: Said | null) => void }) {
  const { data, error } = useApi(`cephcare-capacity-${tick}`, fetchCephCareCapacity, 60_000);
  useHashScroll(data); // an alert's link to #cc-space
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p className="muted">Reading Ceph&apos;s space…</p>;
  if (data.error) return <p role="alert">Couldn&apos;t read Ceph&apos;s space: {data.error}</p>;
  const h = data.headroom;
  return (
    <section aria-labelledby="cc-space">
      <h2 id="cc-space">Space and balance</h2>
      <p>
        {formatBytes(data.raw.used)} of {formatBytes(data.raw.total)} used on the disks (every copy counted)
        {data.layout.pool && (
          <>
            , most of it by <code>{data.layout.pool}</code> ({data.layout.copies} {data.layout.erasure ? "shards" : "copies"}, one per{" "}
            {data.layout.domain === "host" ? "member" : data.layout.domain})
          </>
        )}
        .
        {h.first && (
          <>
            {" "}
            About <strong>{formatBytes(h.to_nearfull)}</strong> more data before the first warning ({h.first} reaching nearfull); Ceph&apos;s
            own figure for what fits before a disk is full is {formatBytes(h.to_full)}.
          </>
        )}
      </p>
      {data.findings.map((f, i) => (
        // by position: two findings can share a kind (the autoscaler's, one per pool; review)
        <article key={i} className="card" aria-labelledby={`cc-f-${i}`}>
          <h3 id={`cc-f-${i}`}>
            {f.level === "ok" ? (
              <span role="img" aria-label="fine">
                ✓
              </span>
            ) : (
              // a level this page doesn't know is never shown as fine (review)
              <span className={`badge ${LEVEL[f.level] ?? "warning"}`}>{f.level}</span>
            )}{" "}
            {f.title}
          </h3>
          {/* plain text: Ceph's names (pools, members) are in it (review) */}
          <p>{f.text}</p>
        </article>
      ))}
      {admin ? (
        <WithActions tick={tick} bump={bump} list={data.suggestions} tell={tell} />
      ) : (
        data.suggestions.length > 0 && <Suggestions list={data.suggestions} />
      )}
      <Disks c={data} />
      <Pools c={data} />
    </section>
  );
}

function Disks({ c }: { c: CephCareCapacity }) {
  const near = c.ratios.nearfull * 100;
  const fails = (d: CephDisk) =>
    !d.up || !d.in
      ? "–"
      : d.if_fails == null
        ? "stays a copy short"
        : d.if_fails >= 1
          ? `doesn't fit (${d.fails_to})`
          : `${d.fails_to} at ${pct(d.if_fails)}`;
  return (
    <>
      <h3>Disks</h3>
      <p className="muted">
        Nearfull at {pct(c.ratios.nearfull)}, backfillfull at {pct(c.ratios.backfillfull)}, full (writes stop) at {pct(c.ratios.full)}.
        &quot;Even spread&quot; is how full each disk would be with the data shared by size
        {c.layout.one_each && c.layout.domain === "host" ? " within its member" : ""}.
      </p>
      <div className="scroll">
        <table aria-label="Disks">
          <thead>
            <tr>
              <th>Member</th>
              <th>Disk</th>
              <th className="num">Size</th>
              <th>Used</th>
              <th className="num">Even spread</th>
              {c.layout.pool && <th className="num">PGs of {c.layout.pool}</th>}
              <th>If it fails</th>
            </tr>
          </thead>
          <tbody>
            {c.hosts.flatMap((h) =>
              h.osds.map((d, i) => (
                <tr key={d.id}>
                  <td>{i === 0 ? h.name || "(no member)" : <span className="sr-only">{h.name || "(no member)"}</span>}</td>
                  <td>
                    {d.name}
                    {!d.up && " (down)"}
                    {d.up && !d.in && " (out)"}
                    {d.in && d.reweight < 1 && <span className="muted"> reweight {d.reweight.toFixed(2)}</span>}
                  </td>
                  <td className="num">{formatBytes(d.total)}</td>
                  <td>
                    <meter min={0} max={100} low={near - 10} high={near} optimum={0} value={Math.min(d.ratio * 100, 100)} aria-label={`${d.name} used`} />{" "}
                    {pct(d.ratio)}
                  </td>
                  <td className="num">{pct(d.fair_ratio)}</td>
                  {c.layout.pool && (
                    <td className="num">
                      {d.pool_pgs} <span className="muted">of {d.fair_pgs.toFixed(1)}</span>
                    </td>
                  )}
                  <td>{fails(d)}</td>
                </tr>
              )),
            )}
          </tbody>
        </table>
      </div>
    </>
  );
}

function Pools({ c }: { c: CephCareCapacity }) {
  return (
    <>
      <h3>Pools</h3>
      <div className="scroll">
        <table aria-label="Pools">
          <thead>
            <tr>
              <th>Pool</th>
              <th>Used by</th>
              <th className="num">Copies</th>
              <th className="num">Data</th>
              <th className="num">On the disks</th>
              <th className="num">Fits before full</th>
              <th className="num">PGs</th>
              <th className="num">Each PG</th>
            </tr>
          </thead>
          <tbody>
            {c.pools.map((p) => (
              <tr key={p.name}>
                <td>
                  <code>{p.name}</code>
                </td>
                <td>{p.app || "–"}</td>
                <td className="num">{p.copies}</td>
                <td className="num">{formatBytes(p.stored)}</td>
                <td className="num">{formatBytes(p.used)}</td>
                <td className="num">{formatBytes(p.max_avail)}</td>
                <td className="num">
                  {p.pgs}
                  {p.pg_ideal > 0 && p.pg_ideal !== p.pgs && <span className="muted"> (ideal {p.pg_ideal})</span>}
                </td>
                <td className="num">{p.pg_bytes ? formatBytes(p.pg_bytes) : "–"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

/** Cluster admins: suggestions with a Run button when the actions' key is there (C4), and
 *  the actions panel. */
/** What follows an action, in words: only moves (and undoing them or a pause) move data. */
const AFTER: Record<string, string> = {
  "move-pgs": "Ceph is copying the data in the background; this page catches up in a minute.",
  "balancer-on": "The balancer starts evening out the disks, a few placement groups at a time.",
  "balancer-pause": "The balancer stops moving data until it's turned on again.",
  deviation: "The balancer moves a few more placement groups in the background.",
};
const AFTER_UNDO: Record<string, string> = {
  "move-pgs": "Undoing a move copies the data back, which takes as long as the move did.",
  "balancer-pause": "The balancer starts moving data again, and may remove moves made by hand.",
  "balancer-on": "The balancer stops; data already moved stays where it is.",
  deviation: "Only the setting changes back; data already moved stays where it is.",
};

function WithActions({ tick, bump, list, tell }: { tick: number; bump: () => void; list: CephSuggestion[]; tell: (s: Said | null) => void }) {
  const { data, error } = useApi(`cephcare-actions-${tick}`, fetchCephCareActions);
  useHashScroll(data); // an alert's link to #cc-actions
  const [asking, setAsking] = useState<CephSuggestion | null>(null);
  const [undoing, setUndoing] = useState<CephAction | null>(null);
  const [busy, setBusy] = useState(false);
  const can = !!data?.key.ok;
  const act = async (go: () => Promise<CephAction>, what: string, undo: boolean) => {
    setBusy(true);
    tell(null);
    try {
      const a = await go();
      const failed = (undo ? (a.undo_results ?? []) : a.results).find((r) => !r.ok);
      const next = (undo ? AFTER_UNDO : AFTER)[a.kind] ?? "This page reads Ceph again.";
      tell(failed ? { ok: false, text: `${what} stopped: ${failed.line} said ${failed.said}` } : { ok: true, text: `${what}: done. ${next}` });
    } catch (e) {
      tell({ ok: false, text: `${what}: ${e instanceof Error ? e.message : String(e)}` });
    } finally {
      setBusy(false);
      setAsking(null);
      setUndoing(null);
      bump();
    }
  };
  return (
    <>
      {list.length > 0 && <Suggestions list={list} onRun={can ? setAsking : undefined} busy={busy} />}
      {error && <p role="alert">Couldn&apos;t read Ceph maintenance&apos;s actions: {error}</p>}
      {data && <Actions a={data} onUndo={setUndoing} busy={busy} />}
      {asking && (
        <Confirm
          title={`Run: ${asking.title}`}
          confirmLabel={busy ? "Running…" : "Run it"}
          danger
          confirmDisabled={busy}
          onConfirm={() => void act(() => runCephCareAction(asking.id), asking.title, false)}
          onCancel={() => !busy && setAsking(null)}
        >
          <p>{asking.effect}</p>
          <p>
            Ceph maintenance runs these, with its actions&apos; key, only if the cluster still gives exactly this suggestion, every placement group is
            active+clean and every disk up and below backfillfull:
          </p>
          <pre className="log">{asking.commands.join("\n")}</pre>
          {asking.undo.length > 0 && <p className="muted">You can undo it afterwards, under Actions.</p>}
        </Confirm>
      )}
      {undoing && (
        <Confirm
          title={`Undo: ${undoing.title}`}
          confirmLabel={busy ? "Undoing…" : "Undo it"}
          danger
          confirmDisabled={busy}
          onConfirm={() => void act(() => undoCephCareAction(undoing.id), `Undo of ${undoing.title}`, true)}
          onCancel={() => !busy && setUndoing(null)}
        >
          <p>Ceph maintenance runs these (for moves, only those that ran), even while data is moving:</p>
          <pre className="log">{undoing.undo.join("\n")}</pre>
          <p>{AFTER_UNDO[undoing.kind] ?? "It puts back what the action changed."}</p>
          <p className="muted">It puts things back as they were when the action ran.</p>
        </Confirm>
      )}
    </>
  );
}

function Actions({ a, onUndo, busy }: { a: CephCareActions; onUndo: (x: CephAction) => void; busy: boolean }) {
  const dir = a.key.path ? a.key.path.replace(/\/[^/]+$/, "") : "/etc/mcui/ceph";
  // only the newest action not undone, of which something ran, can be undone (the server
  // agrees): an older one's undo would overwrite what came after it (review)
  const undoable = a.history.find((x) => !x.undone_at && x.results.some((r) => r.ok));
  return (
    <section aria-labelledby="cc-actions">
      <h3 id="cc-actions">Actions</h3>
      {a.key.ok ? (
        <p>
          On: cluster admins can run a suggestion from here, with the actions&apos; key <code>{a.key.client}</code>. Its key can only move placement
          groups and set the balancer.
        </p>
      ) : (
        <>
          <p>
            Off: suggestions are for you to run by hand. To let cluster admins run them from here, give Ceph maintenance a second key that can only move
            placement groups and set the balancer. On a member:
          </p>
          <pre>{`(umask 077; sudo microceph.ceph auth get-or-create client.mcui-act ${a.caps} > mcui-act.keyring)`}</pre>
          <p>Copy it to the server running this app, put it beside the first key, then delete both copies you made:</p>
          <pre>{`sudo install -o mcui -g mcui -m 600 mcui-act.keyring '${dir}/mcui-act.keyring'\nrm mcui-act.keyring`}</pre>
          {a.key.problem && !a.key.problem.startsWith("no key at") && <p role="alert">The actions&apos; key is there but can&apos;t be used: {a.key.problem}</p>}
        </>
      )}
      {a.history.length > 0 && (
        <div className="scroll">
          <table aria-label="Actions run">
            <thead>
              <tr>
                <th>When</th>
                <th>Who</th>
                <th>What</th>
                <th>Result</th>
                <th>
                  <span className="sr-only">Undo</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {a.history.map((x) => (
                <tr key={x.id}>
                  <td>{new Date(x.at * 1000).toLocaleString()}</td>
                  <td>{x.username}</td>
                  <td>
                    {x.title}
                    <details>
                      <summary>What Ceph said</summary>
                      <ul>
                        {[...x.results, ...(x.undo_results ?? [])].map((r, i) => (
                          <li key={i}>
                            <code>{r.line}</code>: {r.ok ? r.said || "done" : `failed: ${r.said}`}
                          </li>
                        ))}
                      </ul>
                    </details>
                  </td>
                  <td>
                    {x.undone_at
                      ? `undone by ${x.undone_by}`
                      : x.undo_results?.some((r) => !r.ok)
                        ? "undo stopped"
                        : x.ok
                          ? "done"
                          : "stopped"}
                  </td>
                  <td>
                    {x === undoable && x.undo.length > 0 && a.key.ok && (
                      <button type="button" disabled={busy} onClick={() => onUndo(x)} aria-label={`Undo: ${x.title}`}>
                        Undo
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function Suggestions({ list, onRun, busy }: { list: CephSuggestion[]; onRun?: (t: CephSuggestion) => void; busy?: boolean }) {
  return (
    <>
      <h3>Suggestions</h3>
      <p className="muted">
        {onRun
          ? "Commands to run on a MicroCloud member, or from here (Run it), one step at a time. Most have an undo."
          : "Commands to run yourself on a MicroCloud member, one step at a time. Most have an undo."}
      </p>
      {list.map((t, i) => (
        <article key={i} className="card" aria-labelledby={`cc-s-${i}`}>
          <h4 id={`cc-s-${i}`}>{t.title}</h4>
          <p>{t.why}</p>
          <p>
            <strong>What it changes:</strong> {t.effect}
          </p>
          {t.before && (
            <p>
              <strong>First:</strong> <Words text={t.before} />
            </p>
          )}
          <Commands lines={t.commands} label={`Commands: ${t.title}`} />
          {onRun && t.runnable && (
            <p>
              <button type="button" className="primary" disabled={busy} onClick={() => onRun(t)}>
                Run it from here…
              </button>
            </p>
          )}
          {t.undo.length > 0 && (
            <details>
              <summary>Undo</summary>
              <Commands lines={t.undo} label={`Undo: ${t.title}`} />
            </details>
          )}
          {t.note && <p className="muted">{t.note}</p>}
        </article>
      ))}
    </>
  );
}

/** Commands to copy. The clipboard is only there on https (or localhost): say so. */
function Commands({ lines, label }: { lines: string[]; label: string }) {
  const [said, setSaid] = useState("");
  const copy = () => {
    setSaid(""); // so a second copy is announced again
    if (!navigator.clipboard) return setSaid("Can't copy here (the page isn't on https): select the text instead.");
    // no newline at the end: nothing runs on paste until you press Enter (review)
    navigator.clipboard.writeText(lines.join("\n")).then(
      () => setSaid("Copied."),
      () => setSaid("Couldn't copy: select the text instead."),
    );
  };
  return (
    <div role="group" aria-label={label}>
      <pre className="log">{lines.join("\n")}</pre>
      <button type="button" onClick={copy} aria-label={`Copy ${label}`}>
        Copy
      </button>{" "}
      <span role="status" className="muted">
        {said}
      </span>
    </div>
  );
}
