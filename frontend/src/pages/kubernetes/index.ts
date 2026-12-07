import { lazy, type ComponentType, type LazyExoticComponent } from "react";

/** Kubernetes clusters with k3s (beta: D102, D105): its pages, loaded only when it's on,
 *  so its code isn't downloaded otherwise. */
export const KUBERNETES_ROUTES: { path: string; page: LazyExoticComponent<ComponentType> }[] = [
  { path: "kubernetes", page: lazy(() => import("./ClustersPage")) },
  { path: "kubernetes/:project", page: lazy(() => import("./ClusterPage")) },
  { path: "kubernetes/:project/deploy", page: lazy(() => import("./DeployPage")) },
  { path: "kubernetes/:project/compose", page: lazy(() => import("./ComposePage")) },
  { path: "kubernetes/:project/storage", page: lazy(() => import("./StoragePage")) },
  { path: "kubernetes/:project/templates", page: lazy(() => import("./TemplatesPage")) },
  { path: "kubernetes/:project/helm", page: lazy(() => import("./HelmPage")) },
  { path: "kubernetes/:project/apps/:stack/:app", page: lazy(() => import("./AppPage")) },
  { path: "kubernetes/:project/apps/:stack/:app/edit", page: lazy(() => import("./DeployPage").then((m) => ({ default: m.EditPage }))) },
];
