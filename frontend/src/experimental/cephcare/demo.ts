import capacity from "./capacity.demo.json" with { type: "json" };
import health from "./health.demo.json" with { type: "json" };

/** Ceph care's demo data (experimental, D110), for the screenshots. The health answer is
 *  the backend's, for a lab cluster with a disk down; the capacity answer the backend's for
 *  an invented cluster (test_health.py and test_capacity.py keep them current). */
export const CEPHCARE_DEMO: Record<string, unknown> = {
  "/api/experimental/cephcare/status": {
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
  "/api/experimental/cephcare/health": health,
  "/api/experimental/cephcare/capacity": capacity,
  "/api/experimental/cephcare/actions": {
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
