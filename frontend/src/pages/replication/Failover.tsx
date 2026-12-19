import { useState, type ReactNode } from "react";
import { copyBack, fetchCopyAge, standDown, stopForHandBack, takeOver, type ProjectReplication } from "../../api";
import { useApi } from "../../useApi";
import { useActions } from "../../actions";
import Confirm from "../../Confirm";
import { formatDuration } from "../../format";

/** Disaster recovery (beta, D114, R3): failover, planned switchover and failback, for
 *  cluster admins. Each side does its own part; the page says what comes next from both
 *  sides' roles (the other side as its microcloud-ui last said). */

function TakeOverDialog({ p, onClose }: { p: ProjectReplication; onClose: () => void }) {
  const { run } = useActions();
  const live = p.peer?.role === "leader";
  const [start, setStart] = useState(!live);
  const [force, setForce] = useState(false);
  const copy = useApi(`copy-age:${p.project}`, () => fetchCopyAge(p.project));
  const link = p.link || "the other side";
  // the page's view of the other side can be a minute old: the server asks it live, and
  // says when it needs this confirmed (review)
  const says = !p.peer
    ? `${link} isn't linked from microcloud-ui here, so the page can't ask it: check yourself that it's down, or cut off from your users.`
    : p.peer.role === "absent" || p.peer.role === "none"
      ? `${link} answers, but doesn't hold ${p.project} as protected: its instances may still be running. Check before you take over.`
      : p.peer.role === "standby"
        ? `${link} holds it as a standby too: one side must be live. Take over here only if it's meant to.`
        : `${link} doesn't answer. Make sure it's really down, or cut off from your users: if only the link between the sites is down, it may still be live.`;
  return (
    <Confirm
      title={`Take over ${p.project} here`}
      confirmLabel="Take over"
      // always: it drops whatever the other side wrote since the last copy (D115, U1.2)
      danger
      // while the other side says it's live, only once forcing is ticked (UX review)
      confirmDisabled={live && !force}
      typeToConfirm={p.project}
      onCancel={onClose}
      onConfirm={() => {
        onClose();
        void run(`Take over ${p.project}`, () =>
          takeOver(p.project, start, force).then((r) => ({ operation: null, metadata: null, warning: r.warning })),
        );
      }}
    >
      <p>
        This MicroCloud&apos;s copy becomes the live one. Then point your traffic (DNS, forwards, load balancers) at this
        MicroCloud.
      </p>
      <p>
        <strong>
          {copy.error
            ? `Couldn't tell how old the copy here is (${copy.error}).`
            : !copy.data
              ? "Checking how old the copy here is…"
              : copy.data.instances === 0
                ? "The project has no instances here."
                : copy.data.as_of == null
                  ? "No copy time here for any of its instances: never copied, or their snapshots expired."
                  : `The copy here is ${formatDuration(copy.data.age)} old: anything written on ${link} since then is lost.`}
        </strong>
        {!!copy.data?.unknown.length && copy.data.as_of != null && (
          <> No copy time for {copy.data.unknown.join(", ")} (never copied here, or its snapshots expired).</>
        )}
      </p>
      {live ? (
        <>
          <p role="alert">
            {p.link} says {p.project} is still live there. Taking over now makes both live (split brain): each changes apart, and
            one side&apos;s changes will be lost. Stand it down there instead, for a planned switchover.
          </p>
        </>
      ) : (
        <p className="muted">{says}</p>
      )}
      <p>
<label>
        <input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} /> Take over even if {link} is still
        live, or can&apos;t say: it must not be used any more
      </label>
</p>
      <p>
<label>
        <input type="checkbox" checked={start} onChange={(e) => setStart(e.target.checked)} /> Start its instances
      </label>
</p>
    </Confirm>
  );
}

function StandDownDialog({ p, onClose }: { p: ProjectReplication; onClose: () => void }) {
  const { run } = useActions();
  const copies = p.replicators.length > 0;
  const bothLive = p.peer?.role === "leader";
  const tookOver = !copies && p.peer?.role === "standby";
  const link = p.link || "the other side";
  const [last, setLast] = useState(copies && !bothLive);
  const [force, setForce] = useState(bothLive);
  const [copiedBack, setCopiedBack] = useState(false);
  return (
    <Confirm
      title={`Stand down ${p.project} here`}
      confirmLabel="Stand down"
      danger
      confirmDisabled={tookOver && !copiedBack}
      onCancel={onClose}
      onConfirm={() => {
        onClose();
        void run(`Stand down ${p.project}`, () => standDown(p.project, last, force, copiedBack).then(() => undefined));
      }}
    >
      {bothLive ? (
        <p role="alert">
          {link} says it&apos;s live there too. Standing down here keeps {link}&apos;s copy: anything written only here since it
          took over is lost, so take it off first if you need it. Then fail back as the page shows.
        </p>
      ) : tookOver ? (
        <>
          <p role="alert">
            Nothing is copied from here: stand down only after {link} has copied back (Stop for hand-back here, then Copy back
            there), or what was written here since it took over is lost.
          </p>
          <p>
<label>
            <input type="checkbox" checked={copiedBack} onChange={(e) => setCopiedBack(e.target.checked)} /> {link} has copied
            back
          </label>
</p>
        </>
      ) : (
        <p>
          Its instances here are stopped{copies && last ? `, a last copy is made to ${link}` : ""}, and it becomes the standby.
          Then take it over on {link}: a planned switchover{copies && last ? ", with nothing lost" : ""}.
        </p>
      )}
      {copies && (
        <p>
<label>
          <input type="checkbox" checked={last} onChange={(e) => setLast(e.target.checked)} /> Make a last copy first (if it fails,
          the instances stay stopped and it stays live here)
        </label>
</p>
      )}
      <p>
<label>
        <input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} /> Stop instances at once, without a
        clean shutdown
      </label>
</p>
    </Confirm>
  );
}

/** The failback checklist, on whichever side is looking. */
function FailBack({ p }: { p: ProjectReplication }) {
  const { run } = useActions();
  const [confirm, setConfirm] = useState<"stop" | "copy" | null>(null);
  const [force, setForce] = useState(false);
  const link = p.link || "the other side";
  const peer = p.peer?.role;
  // the original side: a standby here with the replicator, the other side live
  if (p.role === "standby" && p.replicators.length > 0 && peer === "leader") {
    const stopped = p.peer?.running === 0;
    const known = p.peer?.running != null;
    return (
      <section aria-label={`Fail back ${p.project}`}>
        <h4>Fail back here</h4>
        <ol>
          <li>
            On {link}: <strong>Stop for hand-back</strong>{" "}
            {stopped
              ? "(done: its instances are stopped)"
              : known
                ? "(its instances are still running)"
                : "(not known: its microcloud-ui doesn't say)"}
            .
          </li>
          <li>
            Here:{" "}
            <button type="button" disabled={!stopped} onClick={() => setConfirm("copy")}>
              Copy back from {link}
            </button>
          </li>
          <li>On {link}: <strong>Stand down</strong> (no last copy needed).</li>
          <li>Here: <strong>Take over</strong>, then move your traffic back.</li>
        </ol>
        {confirm === "copy" && (
          <Confirm
            title={`Copy ${p.project} back from ${link}`}
            confirmLabel="Copy back"
            danger
            onCancel={() => setConfirm(null)}
            onConfirm={() => {
              setConfirm(null);
              void run(`Copy ${p.project} back`, () => copyBack(p.project));
            }}
          >
            <p>
              This side&apos;s copy is replaced by {link}&apos;s. Anything only this side had (written after its last good copy,
              before it was lost) is overwritten: take it off first if you need it.
            </p>
          </Confirm>
        )}
      </section>
    );
  }
  // the side that took over: live here, the other side back as a standby with its replicator
  if (p.role === "leader" && p.replicators.length === 0 && peer === "standby") {
    return (
      <section aria-label={`Hand ${p.project} back`}>
        <h4>Hand back to {link}</h4>
        <ol>
          <li>
            Here:{" "}
            <button type="button" onClick={() => setConfirm("stop")}>
              Stop for hand-back
            </button>{" "}
            (it stays live here until the copy back is done).
          </li>
          <li>On {link}: <strong>Copy back</strong>.</li>
          <li>Here: <strong>Stand down</strong> (no last copy needed).</li>
          <li>On {link}: <strong>Take over</strong>.</li>
        </ol>
        {confirm === "stop" && (
          <Confirm
            title={`Stop ${p.project} for hand-back`}
            confirmLabel="Stop its instances"
            danger
            onCancel={() => setConfirm(null)}
            onConfirm={() => {
              setConfirm(null);
              void run(`Stop ${p.project} for hand-back`, () => stopForHandBack(p.project, force).then(() => undefined));
            }}
          >
            <p>Its instances here stop, cleanly, so {link} can copy their data back. Your services are down until {link} takes over.</p>
            <p>
<label>
              <input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} /> Stop them at once, without a clean
              shutdown (for one that won&apos;t stop)
            </label>
</p>
          </Confirm>
        )}
      </section>
    );
  }
  return null;
}

/** The project's actions in one row, everyday ones first and the dangerous last (D115
 *  U2.11): ``before`` and ``after`` are the protection's own (copy now, schedule; stop). */
export default function Failover({ p, before, after }: { p: ProjectReplication; before?: ReactNode; after?: ReactNode }) {
  const [dialog, setDialog] = useState<"take" | "stand" | null>(null);
  const bothLive = p.role === "leader" && p.peer?.role === "leader";
  return (
    <>
      {bothLive && (
        <p role="alert">
          <span className="badge critical">Live on both</span> {p.link} says {p.project} is live there too (split brain).{" "}
          {p.replicators.length > 0
            ? `This is the original side: if ${p.link} took over while it was away, stand down here (without a last copy), then fail back.`
            : `This side took over: usually ${p.link} (the original) stands down. Save anything only the other side has first.`}
        </p>
      )}
      <FailBack p={p} />
      <div className="actions" role="toolbar" aria-label={`Actions for ${p.project}`}>
        {before}
        {p.role === "leader" && (
          <button type="button" onClick={() => setDialog("stand")}>
            Stand down here
          </button>
        )}
        {p.role === "standby" && (
          <button type="button" className="danger" onClick={() => setDialog("take")}>
            Take over here
          </button>
        )}
        {after}
      </div>
      {(p.role === "standby" || p.role === "leader") && !bothLive && (
        // the guide's words (UX review)
        <p className="muted">
          {p.role === "standby"
            ? "Take over here makes this copy the live one: a failover, or the last step of a planned move or a failback."
            : "Stand down here hands the project over: the first step of a planned move or a failback."}
        </p>
      )}
      {dialog === "take" && <TakeOverDialog p={p} onClose={() => setDialog(null)} />}
      {dialog === "stand" && <StandDownDialog p={p} onClose={() => setDialog(null)} />}
    </>
  );
}
