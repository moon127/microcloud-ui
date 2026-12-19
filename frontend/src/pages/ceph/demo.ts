import capacity from "./capacity.demo.json" with { type: "json" };
import health from "./health.demo.json" with { type: "json" };

/** Ceph care's demo data (beta, D110, D111), for the screenshots. The health answer is
 *  the backend's, for a lab cluster with a disk down; the capacity answer the backend's for
 *  an invented cluster (test_health.py and test_capacity.py keep them current). */
export const CEPHCARE_DEMO: Record<string, unknown> = {
  "/api/ceph/maintenance/status": {
    command: "ceph",
    caps: "mon 'allow r' mgr 'allow command \"osd df\", allow command \"pg stat\", allow command \"pg ls-by-pool\", allow command \"balancer status\", allow command \"osd pool autoscale-status\"'",
    keyring: { path: "/etc/mcui/ceph/mcui.keyring", ok: true, client: "client.mcui", problem: "" },
    client_version: "20.2.0 tentacle",
    mons: 3,
    connected: true,
    error: "",
    cluster: {
      fsid: "8d0c7a5e-3f1b-4c2d-9e6a-1b2c3d4e5f60",
      health: "HEALTH_WARN",
      versions: ["ceph version 20.2.1 (6a49aff47758778a5f5951e731d437c317f72fb2) tentacle (stable)"],
    },
  },
  // a member's maintenance (D115, U1.1): node-2's two disks, the actions' key in place
  ...Object.fromEntries(
    ["node-1", "node-2", "node-3"].map((h, i) => [
      `/api/ceph/maintenance/members/${h}`,
      {
        host: h,
        known: true,
        osds: [2 * i, 2 * i + 1],
        noout: false,
        cluster_noout: false,
        can_run: true,
        error: "",
        commands: { set: `sudo microceph.ceph osd set-group noout ${h}`, unset: `sudo microceph.ceph osd unset-group noout ${h}` },
      },
    ]),
  ),
  "/api/ceph/maintenance/health": health,
  "/api/ceph/maintenance/capacity": capacity,
  "/api/ceph/maintenance/actions": {
    key: { path: "/etc/mcui/ceph/mcui-act.keyring", ok: true, client: "client.mcui-act", problem: "" },
    caps: "",
    history: [
      {
        id: 1,
        at: 1796731200,
        username: "admin",
        kind: "deviation",
        title: "Let the balancer even out the disks more closely",
        commands: ["sudo microceph.ceph config set mgr mgr/balancer/upmap_max_deviation 1"],
        undo: ["sudo microceph.ceph config set mgr mgr/balancer/upmap_max_deviation 5"],
        results: [{ line: "sudo microceph.ceph config set mgr mgr/balancer/upmap_max_deviation 1", ok: true, said: "" }],
        ok: true,
        undone_at: null,
        undone_by: null,
        undo_results: null,
      },
    ],
  },
};
