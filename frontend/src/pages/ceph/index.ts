import { lazy, type ComponentType, type LazyExoticComponent } from "react";

/** Ceph maintenance (beta, D110, D111): the Ceph page's Maintenance tab, routed only when
 *  an admin has switched it on (Settings), and loaded when it's opened. The old address
 *  (/ceph-care, which alerts stored before 0.7.0 link to) leads there, its #section kept. */
export const CEPH_MAINTENANCE_ROUTES: { path: string; page: LazyExoticComponent<ComponentType> }[] = [
  { path: "ceph/maintenance", page: lazy(() => import("./MaintenancePage")) },
  { path: "ceph-care", page: lazy(() => import("./CephTabs").then((m) => ({ default: m.OldAddress }))) },
];
