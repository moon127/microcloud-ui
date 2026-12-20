import { Fragment } from "react";
import { Link } from "react-router";

/** Pages that go with this one, on their own line: not links among the action buttons
 *  (D115, deferred from U4.23). */
export default function SeeAlso({ links }: { links: { to: string; label: string }[] }) {
  if (links.length === 0) return null;
  return (
    <p className="muted see-also">
      See also:{" "}
      {links.map((l, i) => (
        <Fragment key={l.to}>
          {i > 0 && " · "}
          <Link to={l.to}>{l.label}</Link>
        </Fragment>
      ))}
    </p>
  );
}
