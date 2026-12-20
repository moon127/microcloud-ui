import type { InstanceFull, StateAction } from "../../api";

/** Which lifecycle buttons make sense for a status. */
export function stateActions(status: string): StateAction[] {
  switch (status) {
    case "Running":
      return ["stop", "restart", "freeze"];
    case "Frozen":
      return ["unfreeze", "stop"];
    default:
      return ["start"];
  }
}

/** Coerce parsed YAML into LXD's string-only config map, or explain why not. */
export function asConfig(v: unknown): Record<string, string> | string {
  if (v === null || v === undefined) return {};
  if (typeof v !== "object" || Array.isArray(v)) return "config must be a mapping of keys to values";
  const out: Record<string, string> = {};
  for (const [k, x] of Object.entries(v as Record<string, unknown>)) {
    if (x !== null && typeof x === "object") return `${k}: values must be plain text, numbers or booleans`;
    out[k] = x === null || x === undefined ? "" : String(x);
  }
  return out;
}

/** Same for devices: a mapping of device name to its string config. */
export function asDevices(v: unknown): Record<string, Record<string, string>> | string {
  if (v === null || v === undefined) return {};
  if (typeof v !== "object" || Array.isArray(v)) return "devices must be a mapping of device names";
  const out: Record<string, Record<string, string>> = {};
  for (const [name, d] of Object.entries(v as Record<string, unknown>)) {
    const c = asConfig(d);
    if (typeof c === "string") return `${name}: ${c}`;
    if (!c.type) return `${name}: every device needs a type`;
    out[name] = c;
  }
  return out;
}

/** Interfaces that are the instance's own plumbing, not where it's reached: Docker's and
 *  Podman's bridges, veths, CNI and flannel, a nested LXD's or OVN's (D115 U3.13). */
const PLUMBING = /^(lo$|docker\d*|br-|veth|cni|flannel|virbr|podman|kube-ipvs|cali|vxlan|lxdbr|lxdovn|incusbr|lxcbr|ovs-|genev)/;

/** A running VM whose agent isn't answering: LXD reports -1 processes, and has no addresses,
 *  terminal or files for it until the agent starts (with the OS, if the image has it). */
export const agentDown = (inst: InstanceFull) =>
  inst.type === "virtual-machine" && inst.status === "Running" && inst.state?.processes === -1;

export function addresses(inst: InstanceFull): string[] {
  const out: string[] = [];
  for (const [iface, n] of Object.entries(inst.state?.network ?? {})) {
    if (PLUMBING.test(iface)) continue;
    for (const a of n.addresses ?? []) if (a.scope === "global") out.push(a.address);
  }
  // IPv4 first, as people usually look for it
  return out.sort((a, b) => Number(a.includes(":")) - Number(b.includes(":")));
}
