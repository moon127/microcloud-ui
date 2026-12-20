import { Link } from "react-router";
import type { ReactNode } from "react";
import type { InstanceFull } from "../../api";
import { addresses, agentDown } from "./state";

function image(inst: InstanceFull): string {
  const c = inst.config ?? {};
  return c["image.description"] || [c["image.os"], c["image.release"]].filter(Boolean).join(" ");
}

function limits(inst: InstanceFull): string {
  const c = inst.expanded_config ?? inst.config ?? {};
  const root = Object.values(inst.expanded_devices ?? inst.devices ?? {}).find((d) => d.type === "disk" && d.path === "/");
  return [
    // a count, or a set of CPUs ("0-3", "1,5") (review)
    c["limits.cpu"] && (/[-,]/.test(c["limits.cpu"]) ? `CPUs ${c["limits.cpu"]}` : `${c["limits.cpu"]} CPU`),
    c["limits.memory"] && `${c["limits.memory"]} memory`,
    root?.size && `${root.size} disk`,
  ]
    .filter(Boolean)
    .join(", ");
}

/** The line under an instance's name: where it's reached, what it runs, what it may use
 *  and its profiles, so the common questions need no tab (D115 U3.13). */
export default function Summary({ inst }: { inst: InstanceFull }) {
  const addrs = addresses(inst);
  const shown = addrs.slice(0, 4);
  const img = image(inst);
  const lim = limits(inst);
  const profiles = inst.profiles ?? [];
  const items: { label: string; value: ReactNode }[] = [];
  // LXD often still knows a VM's addresses without its agent (from DHCP or OVN): show them if so (review)
  if (inst.status === "Running" && (addrs.length > 0 || !agentDown(inst)))
    items.push({
      label: "Addresses",
      value: shown.length ? `${shown.join(", ")}${addrs.length > shown.length ? ` and ${addrs.length - shown.length} more` : ""}` : "none yet",
    });
  if (img) items.push({ label: "Image", value: img });
  items.push({ label: "Limits", value: lim || "none set" });
  items.push({
    label: "Profiles",
    value: profiles.length
      ? profiles.map((p, i) => (
          <span key={p}>
            {i > 0 && ", "}
            <Link to={`/profiles/${encodeURIComponent(inst.project)}/${encodeURIComponent(p)}`}>{p}</Link>
          </span>
        ))
      : "none",
  });
  return (
    <dl className="summary" role="group" aria-label="Summary">
      {items.map((i) => (
        <div key={i.label}>
          <dt>{i.label}</dt>
          <dd>{i.value}</dd>
        </div>
      ))}
    </dl>
  );
}
