import type { StatusLevel } from "./Status";

/** An LXD instance status as a Status level (D115 U4.23). */
export function instanceLevel(status: string): StatusLevel {
  // Ready: running, and its guest said so; Thawed: running again (review)
  if (status === "Running" || status === "Ready" || status === "Thawed") return "ok";
  if (status === "Error") return "critical";
  // frozen, or on its way somewhere
  if (["Frozen", "Freezing", "Aborting", "Starting", "Stopping", "Restarting", "Migrating"].includes(status)) return "warning";
  return "off";
}
