/** The ids the tabs (Tabs.tsx, D115 U4.20) and their panel share. */
export const tabId = (name: string, id: string) => `${name}-tab-${id}`;

/** The props of the panel a set of tabs shows: ``<div {...tabPanel("instance", tab)}>``. */
export const tabPanel = (name: string, current: string) => ({
  role: "tabpanel",
  id: `${name}-panel`,
  "aria-labelledby": tabId(name, current),
  // no tab stop of its own: every panel starts with something focusable (APG allows it) (review)
});
