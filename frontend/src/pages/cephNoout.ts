import { useActions } from "../actions";
import { useApi } from "../useApi";
import { useCephMaintenance } from "../serverInfo";
import { fetchMemberCeph, setNoout, type MemberCeph } from "./ceph/api";

/** Ceph's side of a member's maintenance (D115, U1.1): its disks, and noout on them.
 * Null while loading, or when Ceph maintenance is off (then the dialogs give the commands). */
export function useMemberCeph(name: string): MemberCeph | null {
  const on = useCephMaintenance();
  const { version } = useActions();
  const info = useApi(`member-ceph:${on}:${name}:${version}`, () => (on ? fetchMemberCeph(name) : Promise.resolve(null)));
  return on ? info.data : null; // with its error, if any: the dialogs say so (review)
}

/** After a successful evacuation or restore: the noout step, as its own toast. */
export function nooutStep(run: ReturnType<typeof useActions>["run"], name: string, on: boolean) {
  return run(`${on ? "Set" : "Unset"} noout on ${name}`, () => setNoout(name, on).then(() => undefined));
}
