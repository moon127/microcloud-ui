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
  ],
};

export default k3s;
