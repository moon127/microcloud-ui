import { useCurrentProject, useProject } from "./project";

/** Under the heading of a page kept per project (D115 U4.23): with All projects chosen at
 *  the top, it says which one it shows and how to see another, the same on every page. */
export default function ProjectScope() {
  const { project } = useProject();
  const current = useCurrentProject();
  // nothing to say when the page shows what's chosen at the top; with All projects, or a
  // choice this user can't see (a grant since removed), it says what it shows (review)
  if (project && project === current) return null;
  return (
    <p className="muted">
      Showing <strong>{current}</strong> only: this page is kept per project. Choose another under <strong>Project</strong> at
      the top.
    </p>
  );
}
