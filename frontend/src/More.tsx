import type { ReactNode } from "react";

/** A page's explanation as one line, with the rest a click away (D115 U4.22): ``lead`` is
 *  what most people need; ``children`` the detail, behind ``label`` ("More", "Why?"). */
export default function More({
  lead,
  label = "More",
  about,
  children,
}: {
  lead?: ReactNode;
  label?: string;
  /** what it's about, read out after the label, so several on a page differ (review) */
  about?: string;
  children: ReactNode;
}) {
  return (
    <div className="more">
      {lead && <p className="muted">{lead}</p>}
      <details>
        <summary>
          {label}
          {about && <span className="visually-hidden"> about {about}</span>}
        </summary>
        <div className="muted">{children}</div>
      </details>
    </div>
  );
}
