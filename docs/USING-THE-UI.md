# Using the UI

Small things that make microcloud-ui quicker to use: what the notifications of your own
changes do, phones and tablets, the keyboard, and the short explanations that open. The
tour of the pages is in [Getting started](GETTING-STARTED.md#5-sign-in).

## Your changes' notifications

What you start shows its progress at the bottom right. When it's done:

- a success clears itself after about 6 seconds; one with **Open** (a new instance, a
  copy) stays about 20 seconds, so you can follow it there;
- pointing at a notification, or tabbing into it, keeps it while you read;
- a failure, or a success with a warning, stays until you close it (×), with the reason.

The top bar counts what's still going. Reloading the page doesn't stop a change, as it
runs in LXD: **Operations** (under Manage) lists what's still running.

## Phones and tablets

On a phone, or a tablet held upright, the menu folds behind **Menu** at the top, and the
**Project** box reads **All projects** (or the project's name). On a phone:

- **Alerts** shows each alert as a block with its **Acknowledge** button, and new alerts
  pop up at the bottom of the screen;
- wide tables (the Overview's members, Instances, Ceph's disks) scroll sideways: swipe the
  table, not the page.

![Alerts on a phone](screenshots/phone-alerts.png)

A tablet held upright keeps the tables as tables. Held sideways, it gets the full menu on
the left.

## The keyboard

- **Ctrl+K** (**⌘K** on a Mac) opens **Go to…**.
- In a row of tabs, the arrow keys (and Home, End) move between them and Enter opens one.
- A dialog keeps the focus until you close it; Escape cancels it from anywhere in it.
- **Skip to the page**, the first thing Tab reaches, jumps past the menu.

## Short explanations

Long explanations start as one line: **More** (or **How it works**, or **What the columns
mean** under a table) opens the rest. **What's a restricted project?** opens the same
explanation wherever the term comes up.

---

Back to [the docs](README.md) · [Glossary](GLOSSARY.md)
