import type { Point, QueryResult, Series } from "../../api";
import { queryMetric } from "../../api";
import { ratioPercent, subtract } from "../../chart/series";
import { useApi } from "../../useApi";

/** Each node VM's use of what it was given (K5j): CPU, memory, its root filesystem, from
 *  the app's own metrics of LXD's instances, as the instance page has them. */
export interface NodeUse {
  cpu: number | null; // % of its CPUs, its latest figure
  memory: number | null; // bytes used
  memoryTotal: number | null;
  disk: number | null; // bytes used on /
  diskTotal: number | null;
}

const NOW = 300; // the table's window: the latest figure from the last five minutes
const FRESH = 90; // older than this (a VM stopped, or its agent gone): no figure (review)

/** A series' latest value, unless it's older than ``FRESH`` at the query's end. */
const last = (points: Point[] | undefined, end: number): number | null => {
  const p = points?.[points.length - 1];
  return p && end - p[0] <= FRESH ? p[1] : null;
};
export const byName = (r: QueryResult, name: string): Series | undefined => r.series.find((s) => s.labels.name === name);

/** The queries both the table and the graphs ask: per VM (``by`` name), in the project. */
export function queries(project: string) {
  const m = { project };
  return {
    busy: { name: "mcui_instance_cpu_busy_seconds_total", match: m, fn: "rate" as const, by: ["name"] },
    cpus: { name: "mcui_instance_cpus", match: m, by: ["name"] },
    used: { name: "mcui_instance_memory_used_bytes", match: m, by: ["name"] },
    total: { name: "lxd_memory_MemTotal_bytes", match: m, by: ["name"] },
    // "/", or the D62 fallback when a bind mount of the root disk (a pod's subPath)
    // replaces it in the VM agent's list (review)
    size: { name: "mcui_instance_rootfs_size_bytes", match: m, by: ["name"] },
    avail: { name: "mcui_instance_rootfs_avail_bytes", match: m, by: ["name"] },
  };
}

export function cpuSeries(busy: QueryResult, cpus: QueryResult, name: string): Point[] {
  return ratioPercent(byName(busy, name)?.points ?? [], byName(cpus, name)?.points ?? []);
}

export function diskSeries(size: QueryResult, avail: QueryResult, name: string): Point[] {
  return subtract(byName(size, name)?.points ?? [], byName(avail, name)?.points ?? []);
}

/** Now's use of each of ``names`` (``usage`` null while loading or on an error). */
export function useNodeUsage(project: string, names: string[]): { usage: Record<string, NodeUse> | null; error: string | null } {
  const q = queries(project);
  const got = useApi(
    `k3s:usage:${project}:${names.join(",")}`,
    () =>
      names.length
        ? Promise.all([q.busy, q.cpus, q.used, q.total, q.size, q.avail].map((x) => queryMetric({ ...x, range: NOW })))
        : Promise.resolve(null),
    30_000,
  );
  const r = got.data;
  if (!r) return { usage: null, error: got.error };
  const [busy, cpus, used, total, size, avail] = r;
  const end = busy.end;
  const usage = Object.fromEntries(
    names.map((n) => [
      n,
      {
        cpu: last(cpuSeries(busy, cpus, n), end),
        memory: last(byName(used, n)?.points, end),
        memoryTotal: last(byName(total, n)?.points, end),
        disk: last(diskSeries(size, avail, n), end),
        diskTotal: last(byName(size, n)?.points, end),
      },
    ]),
  );
  return { usage, error: got.error };
}

