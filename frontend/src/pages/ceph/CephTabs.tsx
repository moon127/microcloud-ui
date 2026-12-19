import { Navigate, useLocation, useNavigate } from "react-router";
import { useCephMaintenance } from "../../serverInfo";

/** The Ceph page's tabs (D111): Status (its metrics) and, when switched on, Ceph
 *  maintenance's Health & space (beta; "Maintenance" until D115 U1.1). Real paths, so an alert can link straight to either. */
export default function CephTabs({ at }: { at: "status" | "maintenance" }) {
  const on = useCephMaintenance();
  const go = useNavigate();
  if (!on) return null;
  return (
    <nav className="tabs" aria-label="Ceph sections">
      <button type="button" aria-pressed={at === "status"} onClick={() => void go("/ceph")}>
        Status
      </button>
      <button type="button" aria-pressed={at === "maintenance"} onClick={() => void go("/ceph/maintenance")}>
        Health &amp; space <span className="beta-badge">beta</span>
      </button>
    </nav>
  );
}

/** /ceph-care, Ceph care's address while it was experimental: the Health & space tab now,
 *  with the alert's #section kept. */
export function OldAddress() {
  const { hash } = useLocation();
  return <Navigate to={{ pathname: "/ceph/maintenance", hash }} replace />;
}
