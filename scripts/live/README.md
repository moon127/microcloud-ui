# Live checks

Checks the development session runs against real systems, not fixtures: the test
projects on the test cloud, the `cephlab` MicroCeph sandbox, or throwaway Lima VMs on the
Mac. CI never runs them. They're kept here, rather than in a scratchpad, so they survive
and get reviewed like any other code (owner, 2026-12-13).

Rules for every script here:

- **It cleans up after itself, pass or fail:** VMs, images, volumes, load balancers,
  identities, and any limit it raised, put back.
- **Scripts that write to the test cloud check Ceph's OSD use first** (not starting over
  80%) and keep a guard that stops
  the run above 87.5%.
- **Lima VMs get no mounts from the Mac** (`--mount-none`): Lima's templates share the
  home folder, which holds the dev keys. (The long-lived `ceph` VM mounts only the Ceph
  key's folder, read-only, D110.)
- **No real addresses, hostnames, keys or identities in the code.** They come from the dev
  config or the command line. Examples use the documentation ranges (192.0.2.x).
- **Its results go in [`docs/dev/LIVE-TESTS.md`](../../docs/dev/LIVE-TESTS.md)** under
  "Already verified live by the session", with the date and the version checked.

| Script | What it checks | Where | How long |
|---|---|---|---|
| [`nested_kvm_probe.py`](nested_kvm_probe.py) | Whether a VM in `mcui-test` can run VMs of its own (nested KVM), on each member | The test project, one small VM at a time | About 3 minutes a member |
| [`nested_cloud.py`](nested_cloud.py) | `up`, `status`, `down` (`--cloud nested\|dr`): a three-node MicroCloud 3.4 for the cluster-wide tests, or two one-node MicroClouds for disaster recovery; a scratch app's config per cloud | The test project (3 or 2 VMs, 2 OVN networks, a forward on an agreed uplink address) | About 7 minutes up, 1 down |
| [`dr_tests.py`](dr_tests.py) | Through two scratch apps: a container and a custom volume backed up and downloaded on cloud A, A stopped hard, both imported on cloud B, files compared by SHA-256; the time from A's loss to the data checked | The DR clouds (`nested_cloud.py up --cloud dr` first) | About 2 minutes |
| [`dr_replicators.py`](dr_replicators.py) | LXD's cluster links and replicators seen through two scratch apps' Disaster recovery pages (D114): a link both ways, a replicated project, copies with the standby lacking a network, a pool and a profile (what LXD does), its readiness check, then fixed (an address outside the subnet left), and its alert | The DR clouds (`nested_cloud.py up --cloud dr` first) | About 5 minutes |
| [`dr_link_tests.py`](dr_link_tests.py) | Disaster recovery from the apps (R2): two scratch apps over https linked by a link code, a project protected, accepted, finished; an instance not copied named with its reason, fixed, Copy now; the schedule; unprotect and unlink with nothing left in LXD | The DR clouds | About 6 minutes |
| [`dr_failover_tests.py`](dr_failover_tests.py) | Failover and failback from the apps (R3): a planned switchover, a failback, a loss of A (its VM stopped hard), B taking over, A back and alerting "live on both", A standing down and failing back; a marker file checked at each step | The DR clouds | About 20 minutes |
| [`nested_cluster_tests.py`](nested_cluster_tests.py) | Through a scratch app on the nested cloud: members, projects (C4), evacuate and restore (C1, C2), a member offline (A3), Ceph manager failover (E2), warnings (C3) | The nested MicroCloud (`nested_cloud.py up` first) | About 6 minutes |
| [`k3s_templates.py`](k3s_templates.py) | App templates on a real cluster (D116): a one-node k3s cluster through a scratch app, a claim standing in for an old Minecraft server, Bedrock seeded from it on the next free address; the copy, its join endpoint, the load balancer's ports, a restart and letting go of the claim. `--batch home`, `work`, `third`, `part2` or `part3`: a batch of templates, each deployed, Ready and reached on its address (Node-RED's and the registry's passwords checked). `--vinylflow`: SMB and NFS servers on the node, our VinylFlow image built there, the template on each share (upload, tracks found, a write landing as the SMB account; NFS refused until the folder is 1000's) | The test project (one small VM; two uplink addresses the owner set aside, as arguments) | About 25 minutes |
| [`arm64_check.py`](arm64_check.py) | A release's (or edge's) aarch64 bundle and container image (under the bundle's Quadlet unit): install, `mcui check`, sign-in, an instance, a terminal, metrics | A throwaway Lima VM on an Apple-silicon Mac, with its own LXD and no mounts from the Mac | About 15 minutes |

[`common.py`](common.py) holds what the test-cloud scripts share: Ceph's fullness from the
managers' metrics and a guard, the project's limits raised and put back (after the run's
leftovers are removed: they count against them), and clean-up helpers.

Run them from the repository root with the project's Python, for example
`.venv/bin/python scripts/live/arm64_check.py edge`. Each script's docstring has its
options.
