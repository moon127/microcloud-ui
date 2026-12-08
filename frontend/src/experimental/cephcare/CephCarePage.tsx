import { useState, type ReactNode } from "react";
import { formatBytes } from "../../format";
import { useApi } from "../../useApi";
import {
  fetchCephCareCapacity,
  fetchCephCareHealth,
  fetchCephCareStatus,
  type CephCareCapacity,
  type CephCareHealth,
  type CephCareStatus,
  type CephCheck,
  type CephDisk,
  type CephSuggestion,
} from "./api";

/** Ceph care (experimental, D110): Ceph's health checks explained and what Ceph is doing
 *  now (C1), where the space goes and why one disk fills first (C2), then its connection: the ceph command, the key and the monitors, and what to
 *  do about whichever is missing. */
export default function CephCarePage() {
  const { data, error } = useApi("cephcare-status", fetchCephCareStatus, 30_000);
  return (
    <>
      <h1>Ceph care</h1>
      <p className="muted">
        Ceph&apos;s own view of the cluster, read with a key of the app&apos;s own: what its warnings mean, where the space goes,
        and what to do about it. Experimental.
      </p>
      {error && <p role="alert">{error}</p>}
      {data?.connected && <Health />}
      {data?.connected && <Capacity />}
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
          <pre>(umask 077; sudo microceph.ceph auth get-or-create client.mcui mon &apos;allow r&apos; mgr &apos;allow r&apos; &gt; mcui.keyring)</pre>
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

function Capacity() {
  const { data, error } = useApi("cephcare-capacity", fetchCephCareCapacity, 60_000);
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
      {data.suggestions.length > 0 && <Suggestions list={data.suggestions} />}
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

function Suggestions({ list }: { list: CephSuggestion[] }) {
  return (
    <>
      <h3>Suggestions</h3>
      <p className="muted">
        Commands to run yourself on a MicroCloud member, one step at a time: Ceph care only reads, and its key can&apos;t run them. Most
        have an undo.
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
