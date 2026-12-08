import type { ReactNode } from "react";
import { formatBytes } from "../../format";
import { useApi } from "../../useApi";
import { fetchCephCareHealth, fetchCephCareStatus, type CephCareHealth, type CephCareStatus, type CephCheck } from "./api";

/** Ceph care (experimental, D110): Ceph's health checks explained and what Ceph is doing
 *  now (C1), then its connection: the ceph command, the key and the monitors, and what to
 *  do about whichever is missing. */
export default function CephCarePage() {
  const { data, error } = useApi("cephcare-status", fetchCephCareStatus, 30_000);
  return (
    <>
      <h1>Ceph care</h1>
      <p className="muted">
        Ceph&apos;s own view of the cluster, read with a key of the app&apos;s own: what its warnings mean and what to do about
        them. Experimental.
      </p>
      {error && <p role="alert">{error}</p>}
      {data?.connected && <Health />}
      {data && <Connection s={data} />}
    </>
  );
}

function Check({ ok, label, children }: { ok: boolean; label: string; children: ReactNode }) {
  return (
    <li>
      <span aria-label={ok ? "ok" : "missing"}>{ok ? "✓" : "✗"}</span> <strong>{label}:</strong> {children}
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
  return (
    <article className="card" aria-labelledby={`cc-check-${c.code}`}>
      <h3 id={`cc-check-${c.code}`}>
        <span className={`badge ${c.severity === "error" ? "critical" : "warning"}`}>{c.severity}</span> {c.title || c.summary}{" "}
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
