/** A project's ``restricted.*`` keys as a form (PJ-2, Phase 7e). Empty means LXD's default,
 * which applies once ``restricted=true``. Allowing a "host" value lets the project's users
 * reach the host, which D81's operator and admin grants rely on LXD to prevent. */

import DocLink from "../../DocLink";
import { useState } from "react";
import RestrictedHelp from "../../RestrictedHelp";
import { DEVICE_KEYS, hostRoutes, KEYS, PATHS } from "./restrictionKeys";

// the ones most projects change; the rest are folded under Advanced (D115 U4.22)
const COMMON_KEYS = new Set(["restricted.snapshots", "restricted.backups", "restricted.cluster.target"]);
const COMMON = KEYS.filter((k) => COMMON_KEYS.has(k.key));
const rare = KEYS.filter((k) => !COMMON_KEYS.has(k.key));

export default function Restrictions({
  config,
  onChange,
  disabled,
}: {
  config: Record<string, string>;
  onChange: (config: Record<string, string>) => void;
  disabled: boolean;
}) {
  const restricted = config.restricted === "true";
  const set = (key: string, value: string) => {
    const next = { ...config };
    if (value) next[key] = value;
    else delete next[key];
    onChange(next);
  };
  // set away from LXD's default; the fold opens when the page opens with one, and when one more
  // is set (in the YAML below, say) (review)
  const rareSet = rare.filter((k) => config[k.key] && config[k.key] !== k.default).length;
  const [advancedOpen, setAdvancedOpen] = useState(rareSet > 0);
  const [seen, setSeen] = useState(rareSet);
  if (rareSet !== seen) {
    setSeen(rareSet);
    if (rareSet > seen) setAdvancedOpen(true);
  }
  const risky = hostRoutes(config);
  const devices = risky.filter((k) => DEVICE_KEYS.has(k.key)).map((k) => k.label);
  const others = risky.filter((k) => !DEVICE_KEYS.has(k.key)).map((k) => k.label);
  const anyDisk = config["restricted.devices.disk"] === "allow";
  const field = (k: (typeof KEYS)[number]) => (
    <label className="field" key={k.key}>
      {k.label}
      <select value={config[k.key] ?? ""} onChange={(e) => set(k.key, e.target.value)}>
        <option value="">default ({k.default})</option>
        {k.options.map((o) => (
          <option key={o} value={o}>
            {o}
            {k.host?.includes(o) ? " (reaches the host)" : ""}
          </option>
        ))}
      </select>
    </label>
  );
  return (
    <section aria-label="Restrictions">
      <h2>Restrictions</h2>
      <fieldset disabled={disabled}>
        <label>
          <input type="checkbox" checked={restricted} onChange={(e) => set("restricted", e.target.checked ? "true" : "")} />{" "}
          Restricted: LXD keeps this project&apos;s instances away from the host (needed for project operator and project admin grants)
        </label>
        <RestrictedHelp />
        {restricted && <div className="form-row">{COMMON.map(field)}</div>}
        {restricted && (
          // the rarely changed ones folded, open when one of them is set (D115 U4.22)
          <details className="advanced" open={advancedOpen} onToggle={(e) => setAdvancedOpen(e.currentTarget.open)}>
            <summary>
              Advanced: what may reach the host ({rare.length} more{rareSet ? `, ${rareSet} set` : ""})
            </summary>
            <div className="form-row">{rare.map(field)}</div>
          </details>
        )}
        {restricted && anyDisk && (
          <label className="field">
            Allowed host paths for disks <span className="muted">({PATHS}; comma-separated prefixes, empty = any)</span>
            <input value={config[PATHS] ?? ""} placeholder="/srv/nfs,/mnt/san" onChange={(e) => set(PATHS, e.target.value)} />
          </label>
        )}
        {restricted && anyDisk && !config[PATHS] && (
          <p role="alert">
            Any host path can be mounted: set allowed paths, or a writable shifted mount of a program folder gives root on the
            host.
          </p>
        )}
        {restricted && others.length > 0 && (
          <p role="alert">
            Allowed here: {others.join(", ")}. These let the project&apos;s users reach the host, so its operators and admins
            effectively have the host too (see <DocLink page="USERS.md#preparing-a-project">Preparing a project</DocLink> in the guide).
          </p>
        )}
        {restricted && devices.length > 0 && (
          <p className="muted">
            Allowed here: {devices.join(", ")}. The app lets only cluster admins, and project admins given the host-devices
            right (Users → Projects), add these to instances or profiles.
          </p>
        )}
      </fieldset>
      <p className="muted">
        Other <code>restricted.*</code> keys (networks, paths, idmaps) are in the YAML below.
      </p>
    </section>
  );
}
