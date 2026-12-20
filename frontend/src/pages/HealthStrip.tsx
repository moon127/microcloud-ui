import { Link } from "react-router";
import { fetchAlerts, fetchCeph, fetchMembers, fetchOvn, fetchReplication } from "../api";
import { useAccess } from "../access";
import { formatDuration } from "../format";
import { useKubernetes, useReplication } from "../serverInfo";
import { useApi } from "../useApi";
import { fetchClusters } from "./kubernetes/api";

type Level = "ok" | "warn" | "bad" | "unknown";

/** One answer to "is everything all right?" (D115 U2.8): a tile per area, in words as well
 *  as colour, each linking to where the detail is. Hidden where there's nothing to say. */
// the state as a sign and a word, not by the border's colour alone (D115 U4.20)
const MARK: Record<Level, { sign: string; word: string }> = {
  ok: { sign: "✓", word: "fine" },
  warn: { sign: "!", word: "needs a look" },
  bad: { sign: "✗", word: "problem" },
  unknown: { sign: "?", word: "unknown" },
};

export default function HealthStrip() {
  const access = useAccess();
  const kube = useKubernetes() && access.cluster;
  const dr = useReplication() && access.cluster;
  const REFRESH = 60_000;
  const members = useApi(`strip:members:${access.cluster}`, () => (access.cluster ? fetchMembers() : Promise.resolve(null)), REFRESH);
  const ceph = useApi(`strip:ceph:${access.cluster}`, () => (access.cluster ? fetchCeph() : Promise.resolve(null)), REFRESH);
  // the OVN page's full query: every five minutes is enough for a tile (review)
  const ovn = useApi(`strip:ovn:${access.cluster}`, () => (access.cluster ? fetchOvn() : Promise.resolve(null)), 300_000);
  const alerts = useApi("strip:alerts", () => fetchAlerts("active"), 30_000);
  const repl = useApi(`strip:dr:${dr}`, () => (dr ? fetchReplication() : Promise.resolve(null)), REFRESH);
  const clusters = useApi(`strip:k8s:${kube}`, () => (kube ? fetchClusters() : Promise.resolve(null)), REFRESH);

  const tiles: { label: string; to: string; level: Level; text: string }[] = [];
  if (access.cluster) {
    const m = members.data;
    const out = (m ?? []).filter((x) => x.status !== "Online");
    tiles.push({
      label: "Members",
      to: out.length ? `/members/${encodeURIComponent(out[0].name)}` : "",
      level: members.error ? "unknown" : !m ? "unknown" : out.length ? (out.some((x) => x.status !== "Evacuated") ? "bad" : "warn") : "ok",
      text: members.error
        ? "couldn't read"
        : !m
          ? "…"
          : out.length
            ? out.map((x) => `${x.name} ${x.status.toLowerCase()}`).join(", ")
            : `all ${m.length} online`,
    });
    const c = ceph.data;
    if (c?.enabled) {
      const st = c.health?.status ?? "";
      tiles.push({
        label: "Ceph",
        to: "/ceph",
        level: st === "HEALTH_OK" ? "ok" : st === "HEALTH_WARN" ? "warn" : st === "HEALTH_ERR" ? "bad" : "unknown",
        text: st === "HEALTH_OK" ? "OK" : st === "HEALTH_WARN" ? "Warning (HEALTH_WARN)" : st === "HEALTH_ERR" ? "Error (HEALTH_ERR)" : st || (c.error ? "couldn't read" : "…"),
      });
    }
    const o = ovn.data;
    if (o && o.networks.length > 0) {
      const lost = o.networks.filter((n) => !n.chassis || n.state_error);
      tiles.push({
        label: "OVN",
        to: "/ovn",
        level: lost.length ? "bad" : "ok",
        text: lost.length
          ? `${lost.length} of ${o.networks.length} network${o.networks.length === 1 ? "" : "s"} with problems`
          : `${o.networks.length} network${o.networks.length === 1 ? "" : "s"}, gateways up`,
      });
    }
  }
  const a = alerts.data;
  const crit = (a ?? []).filter((x) => x.severity === "critical").length;
  const warn = (a ?? []).filter((x) => x.severity === "warning").length;
  const info = (a ?? []).filter((x) => x.severity === "info").length;
  tiles.push({
    label: "Alerts",
    to: "/alerts",
    level: alerts.error ? "unknown" : !a ? "unknown" : crit ? "bad" : warn ? "warn" : "ok",
    text: alerts.error
      ? "couldn't read"
      : !a
        ? "…"
        : [crit && `${crit} critical`, warn && `${warn} warning`, info && `${info} info`].filter(Boolean).join(", ") || "none",
  });
  // as the page's badges and the copy-age alert judge it (review): failing or never
  // copied, late, unreadable, live on both sides
  const r = repl.data;
  const leaders = (r?.projects ?? []).filter((p) => p.role === "leader" && p.replicators.length > 0);
  if (r && r.projects.length > 0) {
    const bad = r.projects.filter(
      (p) => p.state === "failing" || p.late === "critical" || (p.role === "leader" && p.peer?.role === "leader"),
    );
    // warnings on the page too: unread, live with nothing copying it out (review)
    const unsure = r.projects.filter((p) => p.state === "unread" || p.state === "unprotected");
    const never = r.projects.filter((p) => p.state === "never");
    const late = r.projects.filter((p) => p.late === "warning");
    const timed = leaders.filter((p) => p.age != null);
    const oldest = timed.length ? Math.max(...timed.map((p) => p.age as number)) : null;
    const names = (ps: typeof bad) => ps.map((p) => p.project).join(", ");
    tiles.push({
      label: "Disaster recovery",
      to: "/disaster-recovery",
      level: bad.length ? "bad" : late.length || never.length || unsure.length ? "warn" : "ok",
      text: bad.length
        ? `needs attention: ${names(bad)}`
        : late.length
          ? `copies late for ${names(late)}`
          : never.length
            ? `not copied yet: ${names(never)}`
            : unsure.length
              ? `check ${names(unsure)}`
            : oldest != null
              ? `oldest copy ${formatDuration(oldest)} old`
              : leaders.length
                ? `${leaders.length} protected`
                : `${r.projects.length} standby or unprotected`,
    });
  }
  const k = clusters.data;
  if (k && k.length > 0) {
    const notReady = k.filter((c) => c.state !== "ready");
    tiles.push({
      label: "Kubernetes",
      to: "/kubernetes",
      level: notReady.some((c) => c.state === "failed") ? "bad" : notReady.length ? "warn" : "ok",
      text: notReady.length ? notReady.map((c) => `${c.name} ${c.state}`).join(", ") : `${k.length} cluster${k.length === 1 ? "" : "s"} ready`,
    });
  }
  return (
    <ul className="health-strip" aria-label="Health">
      {tiles.map((t) => (
        <li key={t.label}>
          {/* the label and text read as "Members: all 3 online" (review) */}
          {t.to ? (
            <Link to={t.to} className={`tile ${t.level}`}>
              <span className="tile-label">
                <span className="tile-mark" aria-hidden="true">
                  {MARK[t.level].sign}
                </span>{" "}
                {t.label}
              </span>
              <span className="visually-hidden">:</span>{" "}
              <span className="tile-text">{t.text}</span>
              <span className="visually-hidden">, {MARK[t.level].word}</span>
            </Link>
          ) : (
            <span className={`tile ${t.level}`}>
              <span className="tile-label">
                <span className="tile-mark" aria-hidden="true">
                  {MARK[t.level].sign}
                </span>{" "}
                {t.label}
              </span>
              <span className="visually-hidden">:</span>{" "}
              <span className="tile-text">{t.text}</span>
              <span className="visually-hidden">, {MARK[t.level].word}</span>
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}
