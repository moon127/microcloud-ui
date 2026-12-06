import { lazy } from "react";
import type { ExperimentalFeature } from "..";

/** Kubernetes clusters with k3s (experimental, D102). */
const k3s: ExperimentalFeature = {
  name: "k3s",
  title: "Kubernetes clusters (k3s)",
  nav: { to: "/kubernetes", label: "Kubernetes" },
  routes: [
    { path: "kubernetes", page: lazy(() => import("./ClustersPage")) },
    { path: "kubernetes/:project", page: lazy(() => import("./ClusterPage")) },
    { path: "kubernetes/:project/deploy", page: lazy(() => import("./DeployPage")) },
    { path: "kubernetes/:project/compose", page: lazy(() => import("./ComposePage")) },
    { path: "kubernetes/:project/storage", page: lazy(() => import("./StoragePage")) },
    { path: "kubernetes/:project/templates", page: lazy(() => import("./TemplatesPage")) },
    { path: "kubernetes/:project/helm", page: lazy(() => import("./HelmPage")) },
    { path: "kubernetes/:project/apps/:stack/:app", page: lazy(() => import("./AppPage")) },
    { path: "kubernetes/:project/apps/:stack/:app/edit", page: lazy(() => import("./DeployPage").then((m) => ({ default: m.EditPage }))) },
  ],
};

export default k3s;
