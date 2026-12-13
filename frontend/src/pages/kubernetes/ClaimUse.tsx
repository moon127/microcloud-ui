import { formatBytes } from "../../format";
import { CRIT, WARN } from "./fillTime";

/** What a claim's use says (D112): from the nodes' kubelets, against the claim's own size. */
export interface Use {
  namespace?: string;
  name: string;
  share?: "" | "nfs" | "smb";
  /** a raw block device: never measured */
  block?: boolean;
  size_bytes?: number;
  used_bytes?: number | null;
  used_pct?: number | null;
  mounted?: boolean;
}

/** How full a claim is: a bar, the figures, and a word once it's past the claim alert's
 *  levels (``levels``: warning and critical %, as Settings → Alerts has them). */
export default function ClaimUse({ c, levels }: { c: Use; levels?: number[] }) {
  const [warn, crit] = levels && levels.length === 2 ? levels : [WARN, CRIT];
  if (c.share) return <span className="muted">on its server</span>;
  if (c.block) return <span className="muted">raw block: not measured</span>;
  if (c.used_pct == null || c.used_bytes == null) return <span className="muted">not mounted</span>;
  const pct = c.used_pct;
  const label = c.namespace ? `${c.namespace}/${c.name}` : c.name;
  return (
    <>
      <meter min={0} max={100} low={Math.min(70, warn)} high={warn} optimum={0} value={Math.min(pct, 100)} aria-label={`${label} used`} />{" "}
      {pct.toFixed(0)}%{" "}
      <span className="muted">
        ({formatBytes(c.used_bytes)} of {formatBytes(c.size_bytes ?? 0)})
      </span>
      {pct >= crit ? <strong> nearly full</strong> : pct >= warn ? <strong> filling up</strong> : null}
    </>
  );
}
