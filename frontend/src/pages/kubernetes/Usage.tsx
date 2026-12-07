import type { Point } from "../../api";
import MetricPanel from "../../chart/MetricPanel";
import type { ChartSeries } from "../../chart/series";
import { formatBytes, formatPercent } from "../../format";
import Gauge from "../../Gauge";
import { useRange } from "../../range";
import RangePicker from "../../RangePicker";
import { byName, cpuSeries, diskSeries, queries, type NodeUse } from "./nodeUsage";

const pct = (part: number | null, whole: number | null) => (part != null && whole ? (part / whole) * 100 : null);

/** One cell: a meter and its numbers, or a dash when there's nothing yet. */
export function UseCell({ node, what, use }: { node: string; what: "CPU" | "memory" | "disk"; use?: NodeUse }) {
  if (!use) return <td className="muted">—</td>;
  const [value, text] =
    what === "CPU"
      ? [use.cpu, formatPercent(use.cpu)]
      : what === "memory"
        ? [pct(use.memory, use.memoryTotal), `${formatBytes(use.memory)} / ${formatBytes(use.memoryTotal)}`]
        : [pct(use.disk, use.diskTotal), `${formatBytes(use.disk)} / ${formatBytes(use.diskTotal)}`];
  if (value == null) return <td className="muted">—</td>;
  return (
    <td>
      <Gauge value={value} label={`${node} ${what}`} /> {text}
    </td>
  );
}

/** The nodes' graphs over a range: one line per node. */
export function UsageGraphs({ project, names }: { project: string; names: string[] }) {
  const range = useRange();
  const q = queries(project);
  const each = (f: (n: string) => Point[]): ChartSeries[] => names.map((n) => ({ label: n, points: f(n) }));
  return (
    <>
      <RangePicker />
      <div className="grid">
        <MetricPanel
          title="CPU (% of each node's CPUs)"
          range={range}
          format={formatPercent}
          queries={[q.busy, q.cpus]}
          compute={([busy, cpus]) => each((n) => cpuSeries(busy, cpus, n))}
        />
        <MetricPanel
          title="Memory used"
          range={range}
          format={formatBytes}
          queries={[q.used]}
          compute={([used]) => each((n) => byName(used, n)?.points ?? [])}
        />
        <MetricPanel
          title="Root filesystem used"
          range={range}
          format={formatBytes}
          queries={[q.size, q.avail]}
          compute={([size, avail]) => each((n) => diskSeries(size, avail, n))}
        />
      </div>
    </>
  );
}
