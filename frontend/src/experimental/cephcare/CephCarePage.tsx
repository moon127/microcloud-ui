import type { ReactNode } from "react";
import { useApi } from "../../useApi";
import { fetchCephCareStatus, type CephCareStatus } from "./api";

/** Ceph care (experimental, D110). For now its connection: the ceph command, the key and
 *  the monitors, and what to do about whichever is missing. */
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
