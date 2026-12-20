# Users and project access

microcloud-ui has its own users (stored in the config's `data_dir`). A user can be
limited to some LXD projects, with a role in each. The app still
talks to LXD as one admin; it decides what each user may see and do, and LXD's project
restrictions guard the host.

## Read this before deploying: one admin connection to LXD

microcloud-ui talks to LXD with **one certificate that has full admin rights over the
whole cluster**. Every user's action, whoever they are, reaches LXD as that certificate.
LXD never learns who the person is, so it can't apply its own access control to them.

So for its users, **microcloud-ui re-implements part of LXD's security model itself**:
who may see and do what in which project. It does not use LXD's own fine-grained
authorization (identities, groups, OIDC). What follows from that:

- **The app is the boundary between users.** A project user is kept out of other
  projects by microcloud-ui's checks alone, not by LXD. A bug in those checks could let
  them see or change another project. Every API route declares a policy, and the tests
  check each one, because of this.
- **LXD still guards the host, but only in restricted projects.** In a
  `restricted=true` project, LXD refuses privileged instances, host disks and similar
  even from the admin connection. That's why project operator and admin grants need one.
  Restrictions don't separate projects from each other, though; only the app does that.
- **Whoever controls microcloud-ui controls the cluster.** The server's certificate and
  key, its config and its data directory are as sensitive as LXD's own admin access.
  Anyone with a shell on the machine running it, or with a cluster admin account in it,
  can do anything to the cluster. Run it on a trusted machine, as the hardened service
  the bundle installs (`docs/DEPLOY.md`), behind HTTPS, and don't expose it to untrusted
  networks.
- **LXD's own logs show the certificate, not the person.** LXD's events and operations
  credit every change to microcloud-ui. Who actually did it is only in microcloud-ui's
  audit log (the **Audit** page).
- **Users live in microcloud-ui, not in LXD.** Its users, passwords and grants are in its
  own database. Disabling someone in LXD, or in an identity provider, doesn't affect them
  here, and the other way round.
- **A linked MicroCloud is trusted with the projects you protect towards it.** With
  [disaster recovery](DISASTER-RECOVERY.md), the other cloud's LXD may make, change and
  run commands in instances in each protected project, on both sides (that's how copies
  arrive and come back), and in an unrestricted project that reaches its hosts. Link only
  MicroClouds run by the same people.

Using LXD's own identities, so LXD enforces each user's rights itself (for example
through OIDC), would remove most of this. It may come in a later release.
Until then, treat microcloud-ui as an admin tool that can safely *delegate* parts of
LXD to other people, not as a substitute for LXD's own access control.

## Roles

Every user has one of three roles:

| Role | Sees | Changes |
|---|---|---|
| **Cluster admin** | everything | everything, including users, projects, members, storage pools and cluster settings |
| **Cluster viewer** | everything, including the audit log | nothing |
| **Project user** | only the projects granted to them | according to their role in each project |

A project user has a **grant** per project, with one of three project roles. A project
admin runs one project; a cluster admin runs everything. Not sure? Give **project
operator**:

| Project role | Can |
|---|---|
| **project viewer** | see the project's instances, volumes, networks, profiles, images and placement groups; their graphs; its operations and audit entries |
| **project operator** | project viewer, plus start, stop, restart, freeze; consoles and the terminal; files; instance and volume snapshots; instance and volume backups (make, rename, delete, download) |
| **project admin** | project operator, plus create, change, rename, copy, move (to another project only if admin there too), publish and delete instances, import volume backups, copy and move volumes (to another project only if admin there too), upload ISOs and attach them, and manage the project's own profiles, volumes, images, networks, ACLs, forwards, load balancers and placement groups, within its limits |

Files, consoles and backup downloads need **project operator** at least, because they can
expose secrets.

**Instance backups are imported by cluster admins only.** A backup names its own
devices, which the app can't check as the file streams through, so a project admin could
otherwise bring in host paths or USB devices. LXD 6.10 refuses imports into restricted
projects anyway; the way round is below (import, then move).

### The host-devices right

Host paths and USB devices (and the other device types that reach a member's hardware:
PCI, GPU, unix devices) are for **cluster admins only**, by default. A cluster admin can
give a **project admin** the **host-devices** right too:
- in the app: **Also host paths and USB devices** when you create the user or grant
  a project (**Users → Create user** or **Users → Projects**), or **Allow host
  devices** on an existing project admin grant;
- with the CLI: `mcui user grant pat web admin --host-devices`.

It's per project, and only on project admin grants. Granting the project again without
it, or with another role, takes it away. **Withdraw host devices** does the same.

With the right, a project admin can add and remove host paths and USB devices on the
project's instances ([how](WORKFLOWS.md#attach-host-paths-and-usb-devices)). Without
it, the app refuses adding or changing any such device, whether through the **Host
devices** tab, the YAML editor, the create wizard or a profile. They may still edit an
instance that keeps the host devices a cluster admin gave it, and may remove them from
its configuration. The same check covers what arrives from elsewhere: copying an
instance, moving one into another project, and restoring a snapshot that brings back a
device removed since. "Host devices" means USB, PCI, GPU, unix, InfiniBand and proxy
devices, NICs on a host interface (not a managed network), and disks that aren't pool
volumes: host paths and Ceph sources (`ceph:`/`cephfs:`, which could name any RBD image or
CephFS share in the cluster). (As of LXD 6.10.)

**LXD still has to allow them in the project.** The right is the app's check; the
project's restrictions are LXD's, and both apply:
- host paths: `restricted.devices.disk=allow`, and set `restricted.devices.disk.paths`
  to the folders you mean (for example `/srv/nfs`). Without allowed paths, any host path
  can be mounted, and a writable shifted mount of, say, `/usr/local/bin` gives root on the
  host. The Restrictions form has a field for it. LXD checks it on the path as written
  (no symlinks resolved), so allow folders instances can't write to.
- USB devices: `restricted.devices.usb=allow`.

**Hidden folders (the app's check):** a project admin with the right still can't see or
attach anything in the folders a cluster admin hides, nor a folder that contains one (`/`,
`/var`), under **Settings → Host devices** (or
`[host_devices] hidden_paths`). The built-in list covers personal files, host config,
snap state with LXD's, MicroCeph's and MicroOVN's keys, `/run` with the LXD socket, logs,
kernel and device folders, programs and libraries, and cron's spool. It covers disks,
unix devices and a proxy's unix sockets. Project admins can add a `shift`ed path only
read-only: writable, the container's root would write there as the host's root.
Both the app's check and LXD's `restricted.devices.disk.paths` are on the path as typed,
not following symlinks, so allow folders instances can't write to, or attach read-only.

So the safe pattern for, say, an NFS share every member mounts: allow disks with the
share's folder as the only allowed path, then give that project's admins the right.
Anyone with the right can attach any USB device a member has, so allow USB only where
you trust the project's admins with the hardware.

## Give someone access to a project

**Before you start:** sign in as a cluster admin. If they'll do more than look, the
project must be **restricted**: in the dialog below it reads "web (restricted)". If it
isn't, open it from **Projects**, tick **Restricted** under **Restrictions** and save
([why](#preparing-a-project)).

1. **Users → Create user.**
2. Enter a username and a password. Leave **Role** on **project user**.
3. Under **Their first project**, choose the project and their role in it. Not sure?
   **Project operator**: they can start and stop instances, use the console and files,
   and make snapshots, but not create or delete instances.
4. Choose **Create**.

They now appear under **Who has access** at the end of the project's page. Send them the
address (`https://<server>:8843`), their username and password; they can change the
password after they sign in. To give an existing user another project, use **Projects**
on their row.

![Creating a project user with their first project](screenshots/create-user.png)

## Preparing a project

**Project operator and project admin grants need a restricted project**
(`restricted=true`); the app refuses them otherwise. A restricted project makes LXD itself
refuse anything that could reach the host (privileged containers, host folders, nesting,
raw options). Without it, a project operator or admin could take over a member. Project
viewer grants work on any project.

Not sure? Create a new project from **Projects → Create project** with **Restricted**
ticked and leave the rest as it is: snapshots and backups are allowed, and it gets its
own profiles, images and volumes. Or with `lxc`:

```
lxc project create web -c restricted=true -c features.storage.volumes=true
```

**Allow snapshots and backups if project operators should make them.** A restricted
project refuses both by default, even from the app, until `restricted.snapshots=allow`
and `restricted.backups=allow` are set. Set them with
`lxc project set web restricted.snapshots=allow restricted.backups=allow`, or on the
project's page under **Restrictions**. **Create project** allows both when Restricted is
ticked, unless you untick it.

![A project's restrictions](screenshots/restrictions.png)

**The Restrictions form** on a project's page sets LXD's `restricted.*` keys; "default"
leaves a key unset, which means LXD's default. Choices marked "reaches the host" (low-level
options, privileged containers, host disks, unix, USB, PCI and GPU devices, nesting) undo
what project operator and admin grants rely on, and the page says so. With Disk devices
allowed, the form also asks for the **allowed host paths**. For disk, USB, PCI, GPU and
unix devices, the app additionally limits them to cluster admins and project admins with
the [host-devices right](#the-host-devices-right). Other keys (networks, idmaps) are in
the YAML editor.

### Advanced: imports, moves and other restrictions

**Importing a backup into a restricted project doesn't work** on LXD 6.10. LXD counts the
backup's own `volatile.*` keys as low-level options and refuses them in any project with
`restricted` or `limits.*` set. Only `restricted.containers.lowlevel=allow` lets the
import through. Don't set that on a restricted project: it also lets the project's users
set `raw.lxc` and similar, which reach the host. LXD still refused a backup edited to be
privileged, with low-level options allowed (CVE-2026-34178, fixed in 6.8, was a bypass of
exactly that check). The import dialog warns when a project is affected.

**The way round:** a cluster admin imports the backup into an unrestricted project without
`limits.*` (one kept for the purpose, for example), then moves the instance into the
restricted project (**Move** → To project, with it stopped). The move checks the target's
restrictions without the `volatile.*` keys, and still refuses a privileged instance.

**Moving between projects:** a project admin can move a stopped instance to another
project where they're also an admin. Its snapshots go with it only if the target allows
snapshots; otherwise leave them behind, which deletes them with the original. Volume
backups aren't affected: they import into a restricted project.

Keep **own storage volumes** (`features.storage.volumes=true`, LXD's default for new
projects). LXD answers queries on a project without them with `default`'s volumes, so
project users would see those. A project without its own networks, profiles or images
shares `default`'s: project users can see them and use them when creating an instance,
but not change them. The app refuses their writes there: without the feature, LXD
would apply a project's profile change to `default`'s profile and check restrictions
against `default`, which has none. Give projects for users their own profiles, images
and volumes (`features.profiles`, `features.images`, `features.storage.volumes`, LXD's
defaults for new projects).

The project's own settings, `restricted` included, can only be changed by a cluster
admin. If someone unsets `restricted` behind the app's back (with `lxc`), its project
operators and admins become read-only until it's set again. The app re-checks every 30
seconds.

LXD's other restriction keys (`restricted.devices.*`, `restricted.cluster.target`,
`restricted.networks.*` and so on) apply as usual. With the defaults, a project user
can't, for example, choose which member an instance runs on.

## Sign-in and sessions

- **Failed sign-ins are throttled:** after 5 failures for a username, or 30 from
  one address, within 5 minutes, sign-in answers "too many failed sign-ins" (HTTP 429)
  until the oldest failure is 5 minutes old. A success clears that username's count. The
  count is in memory, so a restart clears it. Behind a reverse proxy, set
  `forwarded_allow_ips` so the address is the client's, not the proxy's.
- **Failed sign-ins with an unknown username are audited without it**: people sometimes
  type a password there.
- **Open connections follow access changes:** a terminal or console re-checks the
  operate right when (re)attached and belongs to the login session that started it, so it
  ends with a logout, a removed grant or a deleted user. The live event stream re-reads
  its session every 30 seconds.
- **Grants go with their project**: renaming a project moves its grants, deleting it
  removes them, so a later project with the old name starts with none.

## Two-factor sign-in

Local accounts can sign in with a code from an authenticator app as well as their
password: Google Authenticator, Microsoft Authenticator, 1Password, Bitwarden, Aegis, or
Yubico Authenticator with a YubiKey (they all use the same standard, TOTP). Or with a
security key or passkey (WebAuthn), below.

![Setting up two-factor on Your account](screenshots/two-factor-setup.png)

**Setting it up:** click your name at the top right (**Your account**) → **Add an
authenticator app** (in **Your sign-in methods**). Scan the QR code with the app (or type the
key it shows), enter the six-digit code the app shows, and **Turn on**. You then get ten
**recovery codes**: each signs you in once if you lose the phone or key. Keep them in a
password manager or on paper; they aren't shown again. Turning two-factor on signs you
out of your other sessions (they were signed in by password alone).

**Signing in** then takes two steps: the password, then the code, within five minutes.
**Use a recovery code** takes one of those instead. Wrong codes count towards the same
limits as wrong passwords; on top of that, ten wrong codes for an account within 15
minutes, from wherever, stop its codes being tried for a while, and three in an hour
raise an alert ("Wrong two-factor codes for … after the right password": someone may
know the password).

![Signing in: the second step](screenshots/sign-in-code.png)

**Several methods at once:** one authenticator app and up to ten security keys and
passkeys (a YubiKey, Windows Hello, Touch ID, a phone), with recovery codes as the fallback;
signing in takes any one of them. **Your account** lists them (**Your sign-in methods**),
each with what can be done with it.

**Your account** also has: **Use a new app instead** (a new phone: it takes a code from
the old app, or a recovery code, as well; the old app stops working once the new one is
confirmed), **New recovery codes** (the old ones stop working), **Turn two-factor off (all
methods)** (with a current code; not when it's required), and changing your own password
(with the current one; it signs you out everywhere). **Copy them** needs the page on https
(or localhost); otherwise write the codes down.

**Security keys and passkeys:** a YubiKey or other FIDO2 key, Windows Hello, Touch ID, or
a passkey on your phone, instead of (or as well as) an authenticator app. On **Your
account → Security keys and passkeys → Add a security key or passkey**, give it a name and
touch the key (or unlock) when the browser asks. If it's your first second factor you get
recovery codes then; if you have two-factor already, adding a key asks for your password
and a current code (or a key you already have), so neither someone at your unlocked
browser nor someone who knows your password can add theirs. Signing in, **Use your
security key** after the password. Removing a key asks for the same; removing your only
second factor turns two-factor off (the page says so), and while it's required for you the
last one doesn't come off until you add an app or another key. Wherever a current code is
asked for (new recovery codes, turning it off, an admin's confirmation) **Use my security
key** works too. With both an app and keys, **Remove** on the app's row drops just the app
(with the app as your only method, it turns two-factor off, so it isn't offered when
two-factor is required); **Turn two-factor off (all methods)** removes the app, every key
and the recovery codes.

![Security keys on Your account](screenshots/security-keys.png)

Keys need the app at a **name**, not an IP address, on **https with a certificate the
browser trusts** (a self-signed one you've clicked past won't do), or at
`http://localhost`. They're tied to that name: `[server] public_url`'s host, or the
address the browser used if that isn't set. Set `public_url` before adding keys: a key
added under one name isn't offered or accepted under another. A key keeps a count each
time it's used, and one whose count goes backwards (a copy of the key) is refused. The app
doesn't ask which make of key it is.

**Requiring it:** **Settings → Sign-in → Must sign in with two-factor**: nobody (each user
chooses), cluster admins, or every local account. Someone who must and hasn't set it up is
asked to before they can do anything else: at their next sign-in, and at once in sessions
already open (the admin changing the setting carries on until they sign in again).
**Settings → Sign-in** lists who hasn't set it up yet.

**Lost phone:** a cluster admin opens **Users** → **Reset two-factor** on that user. They're
signed out and sign in with their password alone until they set it up again (at once, if
it's required). Resetting someone's two-factor or setting their password asks for the
admin's own password, and code if they have two-factor, first. On the host, `mcui user
reset-2fa NAME` does the same, for when no admin can sign in.

## Single sign-on with OpenID Connect

People can sign in with their organisation's account instead of a password here: Google
Workspace, Microsoft Entra ID, or any OpenID Connect provider. This is signing in to the
app only: the app still talks to LXD with its own certificate.

![The sign-in page with two providers](screenshots/sign-in.png)

**Setting it up (a cluster admin):** **Settings → Sign-in → Add a sign-in provider**. The
form shows the provider's own **redirect URI** (`public_url`, then
`/api/auth/oidc/callback/` and a code made for it): register that with the provider, then
save. Each provider has its own, so a code meant for one can't be used at another. Set
`[server] public_url` first: Google takes only https, a name rather than an IP address,
under a real public domain (not `.lan`, `.local` or `.internal`; a private DNS name under
your own domain is fine, as it's the browser that goes there); Entra takes https or
`http://localhost`. **Settings → Sign-in** warns when the address won't do.

![Adding a provider](screenshots/sign-in-provider.png)

- **Google Workspace** (as SSO into other apps at work): in the Google Cloud console, a
  project in your Workspace organisation → **Google Auth Platform → Audience: Internal**
  (only your organisation's accounts get past Google; no review, no warning) → **Clients →
  Create client → Web application**, with the redirect URI. In the app: kind Google
  Workspace, the client ID and secret, and your **Workspace's primary domain**: the app
  checks the hosted domain (`hd`) Google puts in each sign-in, which is the primary domain
  even for people whose address is on an alias or secondary domain, so a personal Gmail
  account is refused even if the audience were set wrongly. For a personal setup, list
  addresses instead of domains (the audience then has to be External, with you as a test
  user).
- **Microsoft Entra ID:** Entra admin center → **App registrations → New registration**,
  single tenant, redirect URI (Web) as above → **Certificates & secrets → New client
  secret**. In the app: kind Microsoft Entra ID, the **tenant** (directory ID, or its
  domain; never `common` or `organizations`, which would let any Microsoft tenant in), the
  client (application) ID and secret. Everyone in that tenant may sign in, its B2B guests
  too; to narrow it, set **Assignment required** on the Enterprise application and assign
  people or groups. Client secrets expire (at most 24 months): sign-ins then fail with
  "didn't work", and the audit log says `invalid_client`.
- **Others** (Okta, Auth0, Keycloak, Authentik, Authelia, Zitadel, Dex, JumpCloud, Ping,
  OneLogin, AWS Cognito, GitLab and the like): a confidential client ("web" app) with the
  redirect URI and the scopes `openid email profile`. In the app: kind "Another OpenID
  Connect provider", its **issuer URL** (the one its
  `/.well-known/openid-configuration` names), the client ID and secret, and who may sign
  in: email domains or addresses (the provider must mark the address verified), or
  **anyone the provider signs in**, when its own assignment of users to the app decides.
  (Keycloak and some others mark addresses unverified unless set otherwise: such people
  are refused under a domain or address rule, and the audit log says so.)

**Signing in:** the sign-in page shows a button per provider. The browser goes to the
provider and back; a new person gets an account named by their (verified) email address,
or by the provider and a code when it gives none, with **no access**, until a cluster
admin gives them a role or project grants on **Users** (shown "via" their provider). Their
password and two-factor are the provider's; the app's two-factor requirement doesn't apply
to them. A person is known by the provider's permanent ID for them, not by email address,
so a changed or reused address doesn't move an account. If a sign-in comes back without a
session, the page says why in plain words; the audit log has the detail.

**Passwords:** local accounts stay, and a cluster admin can still add them. With a
provider set up, **Settings → Sign-in → Switch password sign-in off** leaves only the
break-glass account and the local accounts named there signing in with a password.

**What's checked:** the authorization code flow with PKCE, `state` and `nonce`; the
sign-in is tied to the browser that started it (a link to the provider sent to someone
else doesn't finish in their browser); the ID token's signature against the provider's
published keys, its issuer (Entra: your tenant's), audience, expiry and nonce. Tested in
CI against a real provider (Dex) on every build; Google Workspace, Entra ID, Keycloak and
Authelia haven't been tried with it yet, but follow the same standard and should work.

**Changing a provider** (switching it off, editing its rules or issuer) signs its people
out: they sign in again under the new settings. Pointing it at another issuer doesn't
carry accounts over: a person is known by issuer and ID. **Removing** a provider signs its
people out and keeps their accounts, but adding it back gives them new, empty ones: to
stop sign-ins for a while, switch it off instead.

**Cluster admins from a provider** can do everything except what asks for an admin's own
password again (resetting someone's two-factor, setting a password): that needs a local
cluster admin, or the host (`mcui user passwd`, `mcui user reset-2fa`).

**Not yet:** mapping the provider's groups to roles (grants are set on Users), signing out
at the provider, and ending someone's sessions when the provider drops them (a session
lasts `session_hours`). Deleting someone on Users signs them out, but they can sign in
again as a new, empty account while the provider lets them: block them at the provider
(or by the rule here).

## The break-glass account

The first cluster admin, the one made on the host with `mcui user add NAME --role admin`
when the app is set up, is the **break-glass account**: the local admin for when other
ways of signing in don't work (with single sign-on, when the identity provider is down).
There's exactly one.

- It can't be deleted or demoted in the app (Users shows it as "break-glass"), and its
  password and two-factor are changed only by itself, or on the host: another admin can't
  take it over in the app.
- Every sign-in with it raises a critical alert, "The break-glass account … signed in",
  for an hour (each sign-in its own), sent to the cluster's notification channels like
  any other alert. That rule can't be switched off: its use is never quiet (unless alerts
  are off altogether, `[alerts] enabled = false`).
- Give it two-factor too, and keep its password and recovery codes somewhere safe and
  separate (a sealed envelope, a team password vault).
- To make another cluster admin the break-glass account: `mcui user break-glass NAME` on
  the host. The old one can then be deleted or demoted.
- Locked out of it: on the host, `mcui user passwd NAME` and `mcui user reset-2fa NAME`.
  Whoever can run those is root on the machine anyway.

When there's no break-glass account yet (an install from before 0.5.0), the oldest
cluster admin becomes it.

## What a project user sees

`ops-oncall`, a project operator in `web` and `lab`, on the invented demo cluster:

![A project user's Overview](screenshots/project-user.png)

![A project operator's instance page](screenshots/project-user-instance.png)

- **Menu:** Overview and Alerts at the top; Instances, Profiles and Images (Compute);
  Custom volumes (Storage); Networks (Networking); Projects, Operations and Audit
  (Manage); and **Kubernetes** under Beta when it's switched on. No Storage pools, Ceph,
  Disaster recovery, Users or Settings.
- **Alerts:** only their projects' (instances out of memory or root disk, the project
  near its limits, the project's own networks running out of addresses); a project admin
  can acknowledge them, for everyone ([`ALERTS.md`](ALERTS.md)). A project admin can
  also send them out, to chat, Telegram, ntfy or a webhook, from the project's page
  (only to public servers, over https).
- **Project picker:** only their projects. "All projects" means all of theirs.
- **Overview:** their instances only, with no hosts or members table.
- **Instance pages:** actions and tabs by their role. A project viewer gets no Console
  or Files tab, a project operator no Rename, Copy, Move, Publish or Delete.
- **Lists:** instances, operations, network allocations, DHCP leases, metrics, the audit
  log and the live event stream all keep to their projects.
- **Anything else** answers "not found", so it doesn't reveal what exists.

## Managing users

![The Users page](screenshots/users.png)

**The audit log:** the **Audit** page lists every change and who made it, with LXD's
operation for each. Cluster admins and viewers see everything; a project user sees their
projects' changes.

![The audit log](screenshots/audit.png)

**In the UI:** **Users** (cluster admins only):

- **Create user:** a username, a password and a role. For a project user you can choose
  their first project and their role in it in the same dialog. Leave it empty and they
  can sign in but see nothing until you grant a project. If the grant would be refused,
  nothing is created, and the dialog stays open with what you typed.
- **Edit:** change the role, or reset the password (which signs them out). Giving a
  project user a cluster role makes their project grants stop applying, but they're
  kept: change them back to project user and the grants (and any host-devices right)
  return. Remove the grants first (**Projects**) if you don't want that.
- **Projects:** grant or remove projects for a project user. **Remove** asks you to
  confirm in the row.
- **Delete** a user.

Granting project operator or project admin needs a
[restricted project](GLOSSARY.md#microcloud-and-lxd). If the project you choose isn't
restricted, **Grant** (or **Create**) is greyed out and a message under the fields links
to the project's page, where you can restrict it. You can still grant project viewer
there.

**Who has access to a project:** for cluster admins, each project's page (**Projects**,
then the project) ends with **Who has access**. It lists the project users granted the
project, with their role there ("+ host devices" if they have that right; "via …" for
someone who signs in through a sign-in provider). Below that it names everyone with a
cluster role: cluster admins can change every project, and cluster viewers can see every
project. **Give someone access on Users** takes you to the Users page.

![Who has access to a project](screenshots/who-has-access.png)

**From the command line** (on the server, as the service user):

```
mcui user add pat --role project      # admin = cluster admin, viewer = cluster viewer (the
                                      # default), project = project user; prompts for a password
mcui user grant pat web operator      # a project role: viewer, operator or admin
mcui user revoke pat web
mcui user list                        # role and grants
mcui user passwd pat
mcui user delete pat
mcui user reset-2fa pat               # two-factor off for pat (they set it up again)
mcui user break-glass alice           # alice, a cluster admin, is now the break-glass account
```

`mcui user list` marks the break-glass account and who has two-factor.

`mcui user grant` asks LXD whether the project is restricted, so it needs the `[lxd]`
section of the config.

**Through the API** (cluster admins; with the session's CSRF token):

| Request | Does |
|---|---|
| `GET /api/users` | users, their role and grants |
| `POST /api/users` | `{"username", "password", "role"}`, and for a project user optionally `"grants": {"web": {"role": "operator"}}` (`"host_devices": true` only on an admin grant). If any grant is refused, nothing is created. `role` is `admin` (cluster admin), `viewer` (cluster viewer) or `project`; left out, you get a **cluster viewer**, who can see every project |
| `PATCH /api/users/{user}` | `{"role"}` and/or `{"password"}`; a password with `"confirm_password"` (yours) and `"confirm_code"` (if you have two-factor) |
| `POST /api/users/{user}/2fa/reset` | `{"confirm_password", "confirm_code"}`: removes their two-factor and signs them out |
| `PUT /api/users/{user}/grants/{project}` | `{"role": "viewer" \| "operator" \| "admin"}` |
| `DELETE /api/users/{user}/grants/{project}` | removes the grant |
| `DELETE /api/users/{user}` | deletes the user |

Every change is in the audit log (`user.create`, `user.grant`, `user.revoke`,
`user.reset_2fa`, `user.2fa_on` and so on), and each sign-in records the address and
whether a code or a recovery code was used.

Signing in through the API with two-factor: `POST /api/auth/login` answers
`{"second_factor": true, "ticket": …}` instead of a session; `POST /api/auth/login/second`
with `{"ticket", "code"}` signs in.

## How it's enforced

- **One check in the backend** (`mcui/auth/policy.py`, `mcui/api/deps.py`) decides every
  request. Every API route declares one access policy: project read, operate or manage;
  cluster read or admin; or a filtered list. A test fails if a route has none
  (`backend/tests/test_policy.py`).
- **Lists are filtered on the server,** never in the browser.
- **A metrics query by a project user must name one of their projects,** because a sum
  across series would mix projects.
- **LXD's operations and network allocations don't carry a project field.** Their
  project is read from the object's URL (`mcui/lxd/entities.py`).
- **The UI only stops offering what the server would refuse** (`frontend/src/access.ts`).
- **LXD's `restricted=true` is the second line:** whatever the app sends, LXD keeps
  project users' instances away from the host.

## Upgrading from 0.1.x

The user store is migrated automatically the first time 0.2.0 or later starts: existing
`admin` and `viewer` users become cluster admins and cluster viewers, so nothing changes
for them. Two things do change:
- **Files and the console log** now need operate, so cluster viewers no longer see an
  instance's Console and Files tabs.
- **Grants in a backup:** a backup of `data_dir` taken before the upgrade lacks the new
  grants table, which is recreated empty if restored.

Not yet: groups, users managed by project admins, and per-user LXD identities.

---

Back to [the docs](README.md) · [Glossary](GLOSSARY.md)
