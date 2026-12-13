import { Link } from "react-router";
import type { VolumeClaim } from "../../api";

/** The Kubernetes claim a csi- volume holds (D112): linked to its app, or to the
 *  cluster's Storage page when it has none, or several. */
export default function KubeClaim({ k }: { k: VolumeClaim }) {
  const project = encodeURIComponent(k.project);
  const app = k.managed && k.apps.length === 1 ? k.apps[0] : null;
  return (
    <>
      Kubernetes claim{" "}
      <Link to={`/kubernetes/${project}/storage`}>
        {k.namespace}/{k.claim}
      </Link>
      {app ? (
        <>
          {" "}
          of app <Link to={`/kubernetes/${project}/apps/${encodeURIComponent(k.namespace)}/${encodeURIComponent(app)}`}>{app}</Link>
        </>
      ) : k.apps.length ? (
        <> of {k.apps.join(", ")}</>
      ) : (
        <span className="muted"> (no app uses it now)</span>
      )}
    </>
  );
}
