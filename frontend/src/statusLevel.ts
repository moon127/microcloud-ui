import type { StatusLevel } from "./Status";

/** LXD states as Status levels (D115 U4.23): one look for them across the app. */

/** An instance's status. */
export function instanceLevel(status: string): StatusLevel {
  // Ready: running, and its guest said so; Thawed: running again (review)
  if (status === "Running" || status === "Ready" || status === "Thawed") return "ok";
  if (status === "Error") return "critical";
  // frozen, or on its way somewhere
  if (["Frozen", "Freezing", "Aborting", "Starting", "Stopping", "Restarting", "Migrating"].includes(status)) return "warning";
  return "off";
}

/** A cluster member's status (D115, deferred from U4.23): evacuated is on purpose but worth
 *  seeing; offline or blocked is trouble. */
export function memberLevel(status: string): StatusLevel {
  if (status === "Online") return "ok";
  // Blocked: waiting for the others to upgrade, as in any rolling snap refresh (review)
  if (status === "Evacuated" || status === "Blocked" || status === "Unknown") return "warning";
  if (status === "Offline") return "critical";
  return "off";
}

/** A managed network's or a storage pool's status, as LXD reports them; an unmanaged
 *  network (no status) is off. */
export function resourceLevel(status: string | undefined): StatusLevel {
  if (status === "Created") return "ok";
  if (status === "Pending" || status === "Unknown") return "warning"; // Unknown: LXD couldn't tell (review)
  if (status === "Errored" || status === "Unavailable") return "critical";
  return "off";
}
