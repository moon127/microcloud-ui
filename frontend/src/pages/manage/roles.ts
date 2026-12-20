import type { ProjectRole, Role } from "../../api";

/** "cluster admin" and "project admin", never a bare "admin": the two roles don't read
 *  alike (D115 U3.15). */
export const ROLE_LABELS: Record<Role, string> = {
  admin: "cluster admin",
  viewer: "cluster viewer",
  project: "project user",
};

export const projectRole = (r: ProjectRole, host = false) => `project ${r}${host ? " + host devices" : ""}`;
