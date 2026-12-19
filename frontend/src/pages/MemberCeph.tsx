import { fetchStoragePools } from "../api";
import { useActions } from "../actions";
import { useApi } from "../useApi";
import Commands from "./ceph/Commands";
import { setNoout, type MemberCeph } from "./ceph/api";

const SET = (name: string) => `sudo microceph.ceph osd set-group noout ${name}`;
const UNSET = (name: string) => `sudo microceph.ceph osd unset-group noout ${name}`;

/** What the app knows of the member's disks, or null when it can't tell: Ceph maintenance
 *  off, Ceph unreadable, or no Ceph host of the member's name (review: then the commands). */
const usable = (info: MemberCeph | null) => (info && !info.error && info.known ? info : null);

/** Whether the cluster has a Ceph pool at all (for the commands when the app can't tell). */
function useHasCeph(skip: boolean): boolean {
  const pools = useApi(`pools:${skip}`, () => (skip ? Promise.resolve(null) : fetchStoragePools()));
  return !!pools.data?.some((p) => p.driver === "ceph" || p.driver === "cephfs");
}

const disks = (n: number) => `${n} Ceph disk${n === 1 ? "" : "s"}`;

function Unknown({ info }: { info: MemberCeph | null }) {
  return info?.error ? <p className="muted">Couldn&apos;t ask Ceph about its disks ({info.error}).</p> : null;
}

/** In Evacuate's dialog: set noout with it (ticked when the app can), or the command. */
export function CephOnEvacuate({ name, info, admin, set, onSet }: { name: string; info: MemberCeph | null; admin: boolean; set: boolean; onSet: (v: boolean) => void }) {
  const known = usable(info);
  const hasCeph = useHasCeph(!!known);
  if (known && known.osds.length === 0) return null;
  if (known?.noout) return <p className="muted">noout is already set on its {disks(known.osds.length)}.</p>;
  if (known && admin && known.can_run) {
    return (
      <label>
        <input type="checkbox" checked={set} onChange={(e) => onSet(e.target.checked)} /> Also set Ceph&apos;s{" "}
        <code>noout</code> on its {disks(known.osds.length)}, so Ceph doesn&apos;t start copying their data elsewhere while
        it&apos;s down (you unset it when you restore it)
      </label>
    );
  }
  if (!known && !hasCeph) return null;
  return (
    <>
      <Unknown info={info} />
      <p>
        {known ? `It has ${disks(known.osds.length)}.` : "If it has Ceph disks:"} Before you shut it down, stop Ceph copying
        their data elsewhere (on any member):
      </p>
      <Commands lines={[known?.commands.set ?? SET(name)]} label={`noout for ${name}`} />
    </>
  );
}

/** In Restore's dialog: unset noout with it (ticked), or the command. */
export function CephOnRestore({ name, info, admin, unset, onUnset }: { name: string; info: MemberCeph | null; admin: boolean; unset: boolean; onUnset: (v: boolean) => void }) {
  const known = usable(info);
  const hasCeph = useHasCeph(!!known);
  if (known && !known.noout) return null;
  if (known && admin && known.can_run) {
    return (
      <label>
        <input type="checkbox" checked={unset} onChange={(e) => onUnset(e.target.checked)} /> Also unset Ceph&apos;s{" "}
        <code>noout</code> on its disks, so Ceph heals normally again
      </label>
    );
  }
  if (!known && !hasCeph) return null;
  return (
    <>
      <Unknown info={info} />
      <p>{known ? "Ceph's noout is set on its disks." : "If you set Ceph's noout for it:"} Once it&apos;s back, let Ceph heal again:</p>
      <Commands lines={[known?.commands.unset ?? UNSET(name)]} label={`unset noout for ${name}`} />
    </>
  );
}

/** On the member's page: while noout is set on its disks, and (review) while it's
 *  evacuated with its disks unprotected, e.g. when setting noout failed after evacuating. */
export function NooutBanner({ name, info, admin, evacuated }: { name: string; info: MemberCeph | null; admin: boolean; evacuated: boolean }) {
  const { run } = useActions();
  const known = usable(info);
  if (!known || known.osds.length === 0) return null;
  const can = admin && known.can_run;
  if (known.noout) {
    return (
      <div role="note" className="notice">
        <p>
          <strong>
            Ceph&apos;s noout is set on {name}&apos;s {disks(known.osds.length)}:
          </strong>{" "}
          if one of them fails, Ceph won&apos;t replace its copies elsewhere. Unset it when the maintenance is over.{" "}
          {can && (
            <button type="button" onClick={() => void run(`Unset noout on ${name}`, () => setNoout(name, false).then(() => undefined))}>
              Unset noout
            </button>
          )}
        </p>
        {!can && <Commands lines={[known.commands.unset]} label={`unset noout for ${name}`} />}
      </div>
    );
  }
  if (!evacuated) return null;
  return (
    <div role="note" className="notice">
      <p>
        <strong>
          {name} is evacuated, but Ceph&apos;s noout isn&apos;t set on its {disks(known.osds.length)}:
        </strong>{" "}
        if you shut it down, Ceph starts copying their data elsewhere after ten minutes.{" "}
        {can && (
          <button type="button" onClick={() => void run(`Set noout on ${name}`, () => setNoout(name, true).then(() => undefined))}>
            Set noout
          </button>
        )}
      </p>
      {!can && <Commands lines={[known.commands.set]} label={`noout for ${name}`} />}
    </div>
  );
}
