import { lazy, type ComponentType, type LazyExoticComponent } from "react";

/** Disaster recovery (beta, D114): its page, routed only when an admin has switched it on
 *  (Settings), and loaded when it's opened. */
export const REPLICATION_ROUTES: { path: string; page: LazyExoticComponent<ComponentType> }[] = [
  { path: "disaster-recovery", page: lazy(() => import("./ReplicationPage")) },
];
