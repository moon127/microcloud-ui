/** A project's ``restricted.*`` keys (PJ-2, Phase 7e): what each allows, and which values
 * open a route to the host. Shared by the Restrictions form and disaster recovery's
 * warnings (D114), so the two never disagree. */

export interface Key {
  key: string;
  label: string;
  /** LXD's default when restricted, shown for the empty choice */
  default: string;
  options: string[];
  /** values that open a route to the host */
  host?: string[];
}

/** Device keys whose use the app also limits to the host-devices right (D86). */
export const DEVICE_KEYS = new Set(["disk", "gpu", "usb", "pci", "unix-char", "unix-block"].map((d) => `restricted.devices.${d}`));
export const PATHS = "restricted.devices.disk.paths";

export const KEYS: Key[] = [
  { key: "restricted.snapshots", label: "Snapshots", default: "block", options: ["block", "allow"] },
  { key: "restricted.backups", label: "Backups", default: "block", options: ["block", "allow"] },
  { key: "restricted.cluster.target", label: "Choosing a member", default: "block", options: ["block", "allow"] },
  {
    key: "restricted.containers.privilege",
    label: "Container privilege",
    default: "unprivileged",
    options: ["unprivileged", "isolated", "allow"],
    host: ["allow"],
  },
  { key: "restricted.containers.nesting", label: "Container nesting", default: "block", options: ["block", "allow"], host: ["allow"] },
  {
    key: "restricted.containers.lowlevel",
    label: "Container low-level options (raw.lxc, volatile.*, …)",
    default: "block",
    options: ["block", "allow"],
    host: ["allow"],
  },
  {
    key: "restricted.virtual-machines.lowlevel",
    label: "VM low-level options (raw.qemu, …)",
    default: "block",
    options: ["block", "allow"],
    host: ["allow"],
  },
  { key: "restricted.devices.disk", label: "Disk devices", default: "managed", options: ["block", "managed", "allow"], host: ["allow"] },
  // any host interface (physical, macvlan, ipvlan)
  { key: "restricted.devices.nic", label: "NIC devices", default: "managed", options: ["block", "managed", "allow"], host: ["allow"] },
  { key: "restricted.devices.gpu", label: "GPU devices", default: "block", options: ["block", "allow"], host: ["allow"] },
  { key: "restricted.devices.usb", label: "USB devices", default: "block", options: ["block", "allow"], host: ["allow"] },
  { key: "restricted.devices.pci", label: "PCI devices", default: "block", options: ["block", "allow"], host: ["allow"] },
  { key: "restricted.devices.infiniband", label: "InfiniBand devices", default: "block", options: ["block", "allow"], host: ["allow"] },
  { key: "restricted.devices.unix-char", label: "Unix character devices", default: "block", options: ["block", "allow"], host: ["allow"] },
  { key: "restricted.devices.unix-block", label: "Unix block devices", default: "block", options: ["block", "allow"], host: ["allow"] },
  // connects on the host's side (its LXD socket, say)
  { key: "restricted.devices.proxy", label: "Proxy devices", default: "block", options: ["block", "allow"], host: ["allow"] },
];

/** The keys set to a value that reaches the host. */
export const hostRoutes = (config: Record<string, string>) => KEYS.filter((k) => k.host?.includes(config[k.key] ?? ""));

