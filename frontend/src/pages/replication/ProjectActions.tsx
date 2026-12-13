import { useState } from "react";
import {
  acceptOffer,
  activateProject,
  copyProjectNow,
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

export function ProtectDialog({ project, onClose }: { project: string; onClose: () => void }) {
  const { run } = useActions();
  const links = useApi("replication:links", fetchReplicationLinks);
  const usable = (links.data ?? []).filter((l) => l.pairing?.state === "active");
  const [link, setLink] = useState("");
  const [schedule, setSchedule] = useState("@hourly");
  const chosen = link || usable[0]?.name || "";
  return (
    <Confirm
      title={`Protect ${project}`}
      confirmLabel="Protect"
      confirmDisabled={!chosen}
      onCancel={onClose}
      onConfirm={() => {
        onClose();
        void run(`Protect ${project}`, () => protectProject(project, chosen, schedule).then(() => undefined));
      }}
    >
      <p>
        Its instances, and the volumes each has of its own, are copied to the other MicroCloud on a schedule. That side needs
        the same storage pools, networks and profiles by name: the page says which instances couldn&apos;t be copied, and why.
        The project needs its own profiles and volumes.
      </p>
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
            A project {offer.project} is made here with the same settings and profiles as on {offer.link}, and set to receive
            its copies. Its instances can&apos;t start here until a failover. {offer.link}&apos;s side then finishes.
          </p>
          <p className="muted">
            You trust {offer.link}&apos;s admins with what runs here after a failover: its profiles and copies come as they
            are, and it gets the right to copy instances into this project.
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
        <p>
          {p.peer?.role === "standby" ? (
            <>
              {p.link} holds it as a standby now.{" "}
              <button type="button" className="primary" onClick={() => void run(`Finish protecting ${p.project}`, () => activateProject(p.project))}>
                Finish: make this the live copy and copy now
              </button>
            </>
          ) : (
            <>Waiting for {p.link} to accept it as a standby, on its Disaster recovery page.</>
          )}
        </p>
      )}
      <Failover p={p} />
      <div className="actions" role="toolbar" aria-label={`Protection of ${p.project}`}>
        {p.role === "leader" && rep && (
          <>
            <button type="button" onClick={() => void run(`Copy ${p.project} now`, () => copyProjectNow(p.project))}>
              Copy now
            </button>
            <button type="button" onClick={() => setDialog("schedule")}>
              Change schedule
            </button>
          </>
        )}
        <button type="button" className="danger" onClick={() => setDialog("stop")}>
          {p.role === "standby" ? "Stop being a standby" : "Stop protecting"}
        </button>
      </div>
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
