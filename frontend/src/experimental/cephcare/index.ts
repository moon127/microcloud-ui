import { lazy } from "react";
import type { ExperimentalFeature } from "..";

/** Ceph care (experimental, D110): Ceph's warnings explained, capacity and balance,
 *  suggestions and actions, through ceph with a key of its own. */
const cephcare: ExperimentalFeature = {
  name: "cephcare",
  title: "Ceph care",
  nav: { to: "/ceph-care", label: "Ceph care", who: "cluster" },
  routes: [{ path: "ceph-care", page: lazy(() => import("./CephCarePage")) }],
};

export default cephcare;
