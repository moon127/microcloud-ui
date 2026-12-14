import { hostRoutes, PATHS } from "../manage/restrictionKeys";

/** As LXD reads a boolean: "true", "1", "yes", "on". */
export const isTrue = (v: string | undefined) => ["true", "1", "yes", "on"].includes((v ?? "").toLowerCase());

/** Why a project's instances could reach the hosts, or "" when it's confined: unrestricted,
 *  or restricted but allowing something that reaches the host (the Restrictions form's own
 *  list, disks only when no host paths confine them, and the keys it doesn't show). */
export function hostReach(config: Record<string, string> | undefined): string {
  if (!config) return "unknown";
  if (!isTrue(config.restricted)) return "isn't restricted";
  const open = hostRoutes(config)
    .filter((k) => !(k.key === "restricted.devices.disk" && config[PATHS]))
    .map((k) => k.label.toLowerCase());
  if (config["restricted.devices.unix-hotplug"] === "allow") open.push("unix hotplug devices");
  if (config["restricted.containers.interception"] === "full") open.push("mount interception");
  if (config["restricted.idmap.uid"] || config["restricted.idmap.gid"]) open.push("raw id maps"); // as the server reads it
  return open.length ? `is restricted but allows ${open.join(", ")}` : "";
}

/** A restricted project with snapshots blocked can't be copied: a copy snapshots each
 *  instance first (live, 2026-12-14). */
export const snapshotsBlocked = (config: Record<string, string> | undefined) =>
  !!config && isTrue(config.restricted) && config["restricted.snapshots"] !== "allow";
