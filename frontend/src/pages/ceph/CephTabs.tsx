import { Link, Navigate, useLocation } from "react-router";
import { useCephMaintenance } from "../../serverInfo";

/** The Ceph page's tabs (D111): Status (its metrics) and, when switched on, Ceph
 *  maintenance's Health & space (beta; "Maintenance" until D115 U1.1). Real paths, so an alert can link straight to either. */
export default function CephTabs({ at }: { at: "status" | "maintenance" }) {
  const on = useCephMaintenance();
  if (!on) return null;
  // each is a page of its own (an alert links straight to either): links in a nav, not tabs,
  // so the keyboard doesn't change page on an arrow key (review)
  return (
    <nav className="tabs" aria-label="Ceph sections">
      <Link to="/ceph" aria-current={at === "status" ? "page" : undefined}>
        Status
      </Link>
      <Link to="/ceph/maintenance" aria-current={at === "maintenance" ? "page" : undefined}>
        Health &amp; space <span className="beta-badge">beta</span>
      </Link>
    </nav>
  );
}

/** /ceph-care, Ceph care's address while it was experimental: the Health & space tab now,
 *  with the alert's #section kept. */
export function OldAddress() {
  const { hash } = useLocation();
  return <Navigate to={{ pathname: "/ceph/maintenance", hash }} replace />;
}
