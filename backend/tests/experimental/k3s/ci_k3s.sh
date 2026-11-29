#!/usr/bin/env bash
# Start a one-node k3s on a CI runner, for test_k3s_real.py (D102, K3a): the same pinned
# release as clusters get, its binary checked against the release's sums; no Traefik or
# ServiceLB (the app doesn't use them yet). Writes the kubeconfig to $1.
set -euo pipefail
out=${1:?kubeconfig path}
# read from the source, not imported: the package needs the app's dependencies (D102 review)
version=$(sed -n 's/^DEFAULT_VERSION = "\(.*\)"$/\1/p' backend/mcui/experimental/k3s/nodes.py)
[ -n "$version" ] || { echo "no DEFAULT_VERSION in nodes.py" >&2; exit 1; }
tag=${version/+/%2B}
cd "$(mktemp -d)"
curl -fsSL --retry 3 -o k3s "https://github.com/k3s-io/k3s/releases/download/$tag/k3s"
curl -fsSL --retry 3 -o sums "https://github.com/k3s-io/k3s/releases/download/$tag/sha256sum-amd64.txt"
grep -E ' k3s$' sums | sha256sum -c -
sudo install -m 0755 k3s /usr/local/bin/k3s
sudo sh -c 'nohup /usr/local/bin/k3s server --disable traefik --disable servicelb --write-kubeconfig-mode 644 >/tmp/k3s.log 2>&1 &'
for _ in $(seq 90); do
  if sudo k3s kubectl get --raw /readyz >/dev/null 2>&1 && sudo k3s kubectl get serviceaccount default >/dev/null 2>&1; then
    cp /etc/rancher/k3s/k3s.yaml "$out"
    echo "k3s $version is up"
    exit 0
  fi
  sleep 2
done
tail -50 /tmp/k3s.log
exit 1
