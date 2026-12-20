import { useState } from "react";
import RestrictedHelp from "../../RestrictedHelp";
import {
  acceptOffer,
  activateProject,
  copyProjectNow,
  fetchProject,
  fetchReplicationLinks,
  protectProject,
  setReplicationSchedule,
  unprotectProject,
  type ProjectReplication,
  type ReplicationOffer,
} from "../../api";
import { useActions } from "../../actions";
import Confirm from "../../Confirm";
import Failover from "./Failover";
import { hostReach, isTrue, snapshotsBlocked } from "./restricted";
import { useApi } from "../../useApi";

/** Disaster recovery (beta, D114): what a cluster admin can do with a project's protection. */

const SCHEDULES: [string, string][] = [
  ["@hourly", "Every hour"],
  ["@daily", "Every day"],
  ["custom", "A cron line"],
  ["", "Only when I ask (Copy now)"],
];

function ScheduleField({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const preset = SCHEDULES.some(([v]) => v === value && v !== "custom") ? value : "custom";
  return (
    <>
      <label className="field">
        Copy
        <select value={preset} onChange={(e) => onChange(e.target.value === "custom" ? "0 */6 * * *" : e.target.value)}>
          {SCHEDULES.map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
        </select>
      </label>
      {preset === "custom" && (
        <label className="field">
          Cron line (minute hour day month weekday)
          <input value={value} onChange={(e) => onChange(e.target.value)} />
        </label>
      )}
    </>
  );
}

export function ProtectDialog({
  project,
  config,
  onClose,
}: {
  project: string;
  /** the project's config when the page has it already (no fetch, no flash of a warning) */
  config?: Record<string, string>;
  onClose: () => void;
}) {
  const { run } = useActions();
  const links = useApi("replication:links", fetchReplicationLinks);
  const info = useApi(`project:${project}`, () =>
    config ? Promise.resolve({ name: project, description: "", config, used_by: [] }) : fetchProject(project),
  );
  const known = config ?? info.data?.config;
  // warned unless known to be confined: a failed load counts as not known (review)
  const [restrict, setRestrict] = useState(false);
  // as it will be: restricting sets restricted and allows snapshots, nothing else (review)
  const after = restrict && known ? { ...known, restricted: "true", "restricted.snapshots": "allow" } : known;
  const blocked = snapshotsBlocked(after);
  const reachAfter = hostReach(after);
  const offerRestrict = !!known && (!isTrue(known.restricted) || snapshotsBlocked(known));
  const usable = (links.data ?? []).filter((l) => l.pairing?.state === "active");
  const [link, setLink] = useState("");
  const [schedule, setSchedule] = useState("@hourly");
  const chosen = link || usable[0]?.name || "";
  return (
    <Confirm
      title={`Protect ${project}`}
      confirmLabel="Protect"
      confirmDisabled={!chosen || blocked || (restrict && !!reachAfter)}
      onCancel={onClose}
      onConfirm={() => {
        onClose();
        void run(`Protect ${project}`, () => protectProject(project, chosen, schedule, restrict).then(() => undefined));
      }}
    >
      <p>
        Its instances, and the volumes each has of its own, are copied to the other MicroCloud on a schedule. That side needs
        the same storage pools, networks and profiles by name: the page says which instances couldn&apos;t be copied, and why.
        The project needs its own profiles and volumes.
      </p>
      <RestrictedHelp />
      {!known && !info.error && <p className="muted">Checking whether {project} is restricted…</p>}
      {offerRestrict && (
        <p>
          <label>
            <input type="checkbox" checked={restrict} onChange={(e) => setRestrict(e.target.checked)} />{" "}
            {isTrue(known?.restricted) ? "Allow its snapshots (replication needs them)" : "Restrict it first, with its snapshots allowed"}
          </label>
          <br />
          <span className="muted">
            LXD refuses while its instances use what a restriction forbids (privileged, nesting, host devices or paths), and
            says which.
          </span>
        </p>
      )}
      {blocked && (
        <p role="alert">
          {project} is restricted with snapshots blocked: every copy would fail (a copy snapshots each instance first). Allow
          its snapshots (tick the box above), then protect it.
        </p>
      )}
      {reachAfter && (known || info.error) && (
        // one or two sentences (owner, 2026-12-19: keep restricting opt-in, say it shorter)
        <p role="alert">
          {info.error
            ? `Couldn't check whether ${project} is restricted (${info.error}). Unless it's confined, the linked MicroCloud's right to manage its instances reaches this MicroCloud's hosts.`
            : !reachAfter.startsWith("is restricted")
              ? `${project} isn't restricted, so the linked MicroCloud's right to manage its instances reaches this MicroCloud's hosts. Protect it only towards a MicroCloud run by the same people, or tick Restrict it first above.`
              : restrict
                ? `${project} ${isTrue(known?.restricted) ? reachAfter : reachAfter.replace("is restricted", "would be restricted")}, which the linked MicroCloud's right to manage its instances would reach: Protect refuses that. Block them under Restrictions on this page${isTrue(known?.restricted) ? "" : ", or untick restricting"}.`
                : `${project} ${reachAfter}, which the linked MicroCloud's right to manage its instances would reach. Block them under Restrictions on this page, or protect it only towards a MicroCloud run by the same people.`}
        </p>
      )}
      {links.data && usable.length === 0 && (
        <p role="alert">No MicroCloud is linked from this microcloud-ui yet: link one on the Disaster recovery page first.</p>
      )}
      {usable.length > 0 && (
        <label className="field">
          To
          <select value={chosen} onChange={(e) => setLink(e.target.value)}>
            {usable.map((l) => (
              <option key={l.name} value={l.name}>
                {l.name} ({l.pairing?.peer_url})
              </option>
            ))}
          </select>
        </label>
      )}
      <ScheduleField value={schedule} onChange={setSchedule} />
      <p className="muted">
        Then accept it as a standby on the other MicroCloud&apos;s Disaster recovery page, and come back here to finish.
      </p>
    </Confirm>
  );
}

export function AcceptButton({ offer }: { offer: ReplicationOffer }) {
  const { run } = useActions();
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Accept as a standby
      </button>
      {open && (
        <Confirm
          title={`Accept ${offer.project} as a standby`}
          confirmLabel="Accept"
          onCancel={() => setOpen(false)}
          onConfirm={() => {
            setOpen(false);
            // said in the toast: the offer (and anything shown with it) goes once accepted
            void run(`Accept ${offer.project}`, () =>
              acceptOffer(offer.link, offer.project).then((r) =>
                r.problems.length
                  ? {
                      operation: null,
                      metadata: null,
                      warning: `LXD refused some of its profiles here: ${r.problems.join("; ")}. Create what they need, then copy them by hand.`,
                    }
                  : undefined,
              ),
            );
          }}
        >
          <p>
            A project {offer.project} is made here with the same features and profiles as on {offer.link}, and set to receive
            its copies. Its instances can&apos;t start here until a failover. {offer.link}&apos;s side then finishes.
          </p>
          <p role="alert">
            You trust {offer.link}&apos;s admins with what runs here after a failover: its profiles and copies come as they
            are, and it gets the right to manage instances in this project. The project is made unrestricted (LXD can&apos;t
            keep a restricted standby up to date), so that right reaches this MicroCloud&apos;s hosts: accept only from a
            MicroCloud run by the same people.
          </p>
        </Confirm>
      )}
    </>
  );
}

export default function ProjectActions({ p }: { p: ProjectReplication }) {
  const { run } = useActions();
  const [dialog, setDialog] = useState<"schedule" | "stop" | null>(null);
  const rep = p.replicators[0];
  const [schedule, setSchedule] = useState(rep?.schedule ?? "@hourly");
  const waiting = p.role === "" && !!p.link && p.replicators.length > 0;
  return (
    <>
      {waiting && (
        // protecting spans both sites: where it's got to (D115 U2.11)
        // done and current said in words, not only by colour and the ✓ (review)
        <ol className="steps" aria-label={`Protecting ${p.project}`}>
          <li className="done">
            <span className="visually-hidden">Done: </span>Protected here, to copy to {p.link}
          </li>
          {p.peer?.role === "standby" ? (
            <li className="done">
              <span className="visually-hidden">Done: </span>Accepted as a standby on {p.link}
            </li>
          ) : (
            <li className="current" aria-current="step">
              <span className="visually-hidden">Next: </span>On {p.link}: <strong>Accept as a standby</strong>, on its Disaster
              recovery page under <strong>Waiting to be accepted here</strong>
            </li>
          )}
          {p.peer?.role === "standby" ? (
            <li className="current" aria-current="step">
              <span className="visually-hidden">Next: </span>Here:{" "}
              <button type="button" className="primary" onClick={() => void run(`Finish protecting ${p.project}`, () => activateProject(p.project))}>
                Finish: make this the live copy and copy now
              </button>
            </li>
          ) : (
            <li>Here: finish, once it&apos;s accepted</li>
          )}
        </ol>
      )}
      <Failover
        p={p}
        before={
          p.role === "leader" &&
          rep && (
            <>
              <button type="button" onClick={() => void run(`Copy ${p.project} now`, () => copyProjectNow(p.project))}>
                Copy now
              </button>
              <button type="button" onClick={() => setDialog("schedule")}>
                Change schedule
              </button>
            </>
          )
        }
        after={
          <button type="button" className="danger" onClick={() => setDialog("stop")}>
            {p.role === "standby" ? "Stop being a standby" : "Stop protecting"}
          </button>
        }
      />
      {dialog === "schedule" && rep && (
        <Confirm
          title={`Schedule of ${p.project}'s copies`}
          confirmLabel="Save"
          onCancel={() => setDialog(null)}
          onConfirm={() => {
            setDialog(null);
            void run(`Change ${p.project}'s schedule`, () =>
              setReplicationSchedule(p.project, rep.name, schedule).then(() => undefined),
            );
          }}
        >
          <ScheduleField value={schedule} onChange={setSchedule} />
        </Confirm>
      )}
      {dialog === "stop" && (
        <Confirm
          title={p.role === "standby" ? `Stop ${p.project} being a standby?` : `Stop protecting ${p.project}?`}
          confirmLabel={p.role === "standby" ? "Stop being a standby" : "Stop protecting"}
          typeToConfirm={p.project}
          danger
          onCancel={() => setDialog(null)}
          onConfirm={() => {
            setDialog(null);
            const label = p.role === "standby" ? `Stop ${p.project} being a standby` : `Stop protecting ${p.project}`;
            void run(label, () => unprotectProject(p.project).then(() => undefined));
          }}
        >
          <p>
            {p.role === "standby"
              ? `It stops receiving copies and becomes an ordinary project here, with the copies it has, and ${p.link || "the other side"} loses its rights on it (its copies then fail until it stops protecting too). Its instances can then start: make sure the other side isn't live too.`
              : `No more copies go to ${p.link || "the other side"}, and its rights on this project are taken away. The copies there stay until removed there.`}
          </p>
        </Confirm>
      )}
    </>
  );
}
