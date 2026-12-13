import type { ProjectReplication, QueryResult, ReplicationLinkRow, ReplicationView } from "../../api";

/** Disaster recovery's demo data (D114), for the screenshots: this cloud copies project
 *  web to a second site hourly, and keeps a ready standby of that site's project lab. */

export function replicationDemo(now: number): ReplicationView {
  const t = (ago: number) => now - ago;
  const web: ProjectReplication = {
    project: "web",
    role: "leader",
    link: "site-b",
    replicators: [
      {
        name: "to-site-b",
        link: "site-b",
        schedule: "@hourly",
        interval: 3600,
        last_run_at: t(23 * 60 + 40),
        last_run_status: "Completed",
        failed: false,
        warning: "",
        last_success_at: t(23 * 60),
        oldest_snapshot_at: t(23 * 60 + 38),
      },
    ],
    state: "ok",
    last_good: t(23 * 60),
    age: 23 * 60,
    interval: 3600,
    copies: null,
    checks: [],
  };
  const lab: ProjectReplication = {
    project: "lab",
    role: "standby",
    // site-b's side of it, as last seen: not answering (the take-over screenshot)
    peer: { link: "site-b", role: "" },
    link: "site-b",
    replicators: [],
    state: "standby",
    last_good: null,
    age: null,
    interval: null,
    copies: 4,
    checks: [],
  };
  const shop: ProjectReplication = {
    ...web,
    project: "shop",
    replicators: [
      {
        ...web.replicators[0],
        name: "to-site-b",
        last_run_status: "Failed",
        failed: true,
        warning: "Replication of 1 out of 3 instances failed",
      },
    ],
    state: "failing",
    peer: { link: "site-b", role: "standby" },
    missing: [{ instance: "shop-db", reasons: ["network shop-backend doesn't exist there"] }],
  };
  return {
    supported: true,
    read_at: now,
    peers: { "site-b": { state: "ok", error: "" } },
    offers: [{ link: "site-b", project: "photos", role: "" }],
    links: [
      {
        name: "site-b",
        description: "The second site, across town",
        type: "bidirectional",
        addresses: ["198.51.100.10:8443", "198.51.100.11:8443", "198.51.100.12:8443"],
        projects: ["lab", "shop", "web"],
        replicators: 2,
      },
    ],
    projects: [lab, shop, web],
  };
}

/** The age of web's last good copy over ``range``: a saw, back to a minute or two at each
 *  hourly copy, with one copy missed in the night. */
export function replicationAge(now: number, range: number, match: Record<string, string>): QueryResult {
  const step = Math.max(60, Math.floor(range / 240));
  const points: [number, number][] = [];
  if (["web", "shop"].includes(match.project) || !match.project) {
    for (let at = now - range; at <= now; at += step) {
      const missed = Math.floor(at / 3600) % 24 === 3; // the 03:00 copy failed; 04:00 caught up
      points.push([at, (at % 3600) + 90 + (missed ? 3600 : 0)]);
    }
  }
  return {
    name: "mcui_replication_age_seconds",
    kind: "gauge",
    resolution: 0,
    fn: "value",
    start: now - range,
    end: now,
    series: points.length ? [{ labels: { project: "web" }, points }] : [],
  } as QueryResult;
}

/** The links' pairings with the other microcloud-ui. */
export function replicationLinksDemo(now: number): ReplicationLinkRow[] {
  return [
    {
      name: "site-b",
      type: "bidirectional",
      pairing: { link: "site-b", peer_url: "https://mcui.site-b.example.org", pinned: false, state: "active", created_at: now - 40 * 86400, created_by: "admin" },
    },
  ];
}
