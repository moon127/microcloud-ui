import { useState } from "react";
import {
  createReplicationLink,
  deleteReplicationLink,
  fetchReplicationLinks,
  joinReplicationLink,
  type ReplicationLink,
  type ReplicationView,
} from "../../api";
import { useActions } from "../../actions";
import Confirm from "../../Confirm";
import { useApi } from "../../useApi";

/** Disaster recovery (beta, D114): the linked MicroClouds, and for cluster admins linking
 *  another (a link code shown once, pasted into the other microcloud-ui) or unlinking. */

const NAME = /^[a-z0-9][a-z0-9-]{0,39}$/;

/** Shown once: the code to paste into the other app. */
function CodeShown({ link, code, expires, onClose }: { link: string; code: string; expires: string; onClose: () => void }) {
  const [said, setSaid] = useState("");
  const copy = () => {
    setSaid("");
    if (!navigator.clipboard) return setSaid("Can't copy here (the page isn't on https): select the text instead.");
    navigator.clipboard.writeText(code).then(
      () => setSaid("Copied."),
      () => setSaid("Couldn't copy: select the text instead."),
    );
  };
  return (
    <Confirm title={`Link code for ${link}`} confirmLabel="Done" onConfirm={onClose} onCancel={onClose}>
      <p>
        On the other MicroCloud&apos;s microcloud-ui, open <strong>Disaster recovery</strong>, choose{" "}
        <strong>I have a link code</strong> and paste this. It&apos;s shown only now, and works like a password: don&apos;t
        keep it.
        {expires && ` It expires ${new Date(expires).toLocaleDateString()} if it isn't used.`}
      </p>
      <textarea readOnly value={code} rows={4} aria-label="Link code" onFocus={(e) => e.target.select()} />
      <button type="button" onClick={copy}>
        Copy
      </button>{" "}
      <span role="status">{said}</span>
    </Confirm>
  );
}

function LinkDialog({ onCancel, onMade }: { onCancel: () => void; onMade: (link: string, code: string, expires: string) => void }) {
  const { run } = useActions();
  const [name, setName] = useState("");
  const ok = NAME.test(name);
  return (
    <Confirm
      title="Link another MicroCloud"
      confirmLabel="Get a link code"
      confirmDisabled={!ok}
      onCancel={onCancel}
      onConfirm={() =>
        void run(`Link ${name}`, () =>
          createReplicationLink(name).then((r) => {
            onMade(r.link, r.code, r.expires_at);
          }),
        )
      }
    >
      <p className="muted">
        Each side gets the other&apos;s identity in a group of its own, with no rights until you protect a project, and then
        only on that project.
      </p>
      <label className="field">
        This side&apos;s name for the other MicroCloud
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="site-b" />
      </label>
      {name && !ok && <p role="alert">Lower-case letters, digits and dashes, up to 40.</p>}
    </Confirm>
  );
}

function JoinDialog({ onCancel }: { onCancel: () => void }) {
  const { run } = useActions();
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const ok = NAME.test(name) && code.trim().startsWith("mcui-link:");
  return (
    <Confirm
      title="I have a link code"
      confirmLabel="Link"
      confirmDisabled={!ok}
      onCancel={onCancel}
      onConfirm={() => {
        onCancel();
        void run(`Link ${name}`, () => joinReplicationLink(name, code.trim()).then(() => undefined));
      }}
    >
      <label className="field">
        This side&apos;s name for the other MicroCloud
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="site-a" />
      </label>
      <label className="field">
        The link code from the other microcloud-ui
        <textarea value={code} rows={4} onChange={(e) => setCode(e.target.value)} placeholder="mcui-link:…" />
      </label>
    </Confirm>
  );
}

export default function Links({ view, admin }: { view: ReplicationView; admin: boolean }) {
  const { run, version } = useActions();
  const pairs = useApi(`replication:links:${version}`, fetchReplicationLinks);
  const [dialog, setDialog] = useState<"link" | "join" | null>(null);
  const [shown, setShown] = useState<{ link: string; code: string; expires: string } | null>(null);
  const [unlink, setUnlink] = useState<ReplicationLink | null>(null);
  const pairing = (name: string) => pairs.data?.find((p) => p.name === name)?.pairing ?? null;
  const answered = (name: string) => view.peers?.[name];
  // a pairing whose LXD link is gone (deleted with lxc) is shown too, so it can go (review)
  const orphans: ReplicationLink[] = (pairs.data ?? [])
    .filter((p) => p.pairing && !view.links.some((l) => l.name === p.name))
    .map((p) => ({ name: p.name, description: "", type: "", addresses: [], projects: [], replicators: 0 }));
  const rows = [...view.links, ...orphans];
  return (
    <section aria-label="Linked MicroClouds">
      <h2>Linked MicroClouds</h2>
      {rows.length === 0 ? (
        <p>No other MicroCloud is linked to this one yet.</p>
      ) : (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Addresses</th>
                <th scope="col">Type</th>
                <th scope="col">Projects</th>
                <th scope="col">Replicators</th>
                <th scope="col">Its microcloud-ui</th>
                {admin && <th scope="col">Actions</th>}
              </tr>
            </thead>
            <tbody>
              {rows.map((l) => {
                const p = pairing(l.name);
                const said = answered(l.name);
                return (
                  <tr key={l.name}>
                    <td>
                      {l.name}
                      {l.description && <div className="muted">{l.description}</div>}
                    </td>
                    <td>{l.addresses.join(", ") || "–"}</td>
                    <td>{l.type}</td>
                    <td>{l.projects.join(", ") || "–"}</td>
                    <td>{l.replicators}</td>
                    <td>
                      {!p
                        ? "not linked from here (made with lxc)"
                        : orphans.includes(l)
                          ? "its LXD link is gone: unlink it here too"
                          : p.state === "pending"
                            ? "waiting for its link code to be used"
                            : p.peer_url}
                      {said?.state === "error" && <div role="alert">Not answering: {said.error}</div>}
                    </td>
                    {admin && (
                      <td>
                        {p && (
                          <button type="button" className="danger" onClick={() => setUnlink(l)}>
                            Unlink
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
      )}
      {admin && (
        <div className="actions" role="toolbar" aria-label="Link actions">
          <button type="button" onClick={() => setDialog("link")}>
            Link another MicroCloud
          </button>
          <button type="button" onClick={() => setDialog("join")}>
            I have a link code
          </button>
        </div>
      )}
      {admin && (
        <p className="muted">
          Both microcloud-ui need <code>[server] public_url</code> set to their https address, and to reach each other on it.
        </p>
      )}
      {dialog === "link" && (
        <LinkDialog
          onCancel={() => setDialog(null)}
          onMade={(link, code, expires) => {
            setDialog(null);
            setShown({ link, code, expires });
          }}
        />
      )}
      {dialog === "join" && <JoinDialog onCancel={() => setDialog(null)} />}
      {shown && <CodeShown {...shown} expires={shown.expires} onClose={() => setShown(null)} />}
      {unlink && (
        <Confirm
          title={`Unlink ${unlink.name}?`}
          confirmLabel="Unlink"
          typeToConfirm={unlink.name}
          danger
          onCancel={() => setUnlink(null)}
          onConfirm={() => {
            const name = unlink.name;
            setUnlink(null);
            void run(`Unlink ${name}`, () => deleteReplicationLink(name).then(() => undefined));
          }}
        >
          <p>
            This side&apos;s half of the link goes, with its group. Projects still protected over it must stop first. The
            other MicroCloud keeps its half until it unlinks too.
          </p>
        </Confirm>
      )}
    </section>
  );
}
