"""Per-user kubeconfigs (D102, K5f): each person their own credentials, for as long as their
role in the app says.

A kubeconfig is a token for a ServiceAccount of the person's own in the namespace
``mcui-users`` (named from a hash of their username), from the TokenRequest API, valid for
the days asked (at most ``MAX_DAYS``). What it may do follows their role in the app:

- **cluster admins**: Kubernetes' ``cluster-admin`` (a project admin's manage right
  needs a restricted project, which a cluster's never is: D81);
- **anyone else who can see the project**: Kubernetes' ``view`` (read, but not Secrets) in
  the app's stacks only, as the app shows them: never the cluster's own namespaces.

Revoking deletes the ServiceAccount: every token made for it stops working within
seconds (Kubernetes checks a token's account, by its UID, still exists). The app checks
the accounts it made every minute, on its own loop: a person deleted (or another of that
name since), no longer able to see the project, or whose role changed has theirs
deleted or bound again. The token is never kept by the app.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

from mcui.experimental.k3s.apps import MANAGED

NAMESPACE = "mcui-users"
USER_ANNOTATION = "microcloud-ui/user"
ROLE_LABEL = "microcloud-ui/kube-role"
USER_LABEL = "microcloud-ui/kube-user"  # on a viewer's RoleBindings: whose account
PERSON = "microcloud-ui/person"  # which user of that name (id, when made)
OWN = "microcloud-ui/kube-users"  # the namespace's label
ADMIN = "cluster-admin"
VIEW = "view"
MAX_DAYS = 90
DEFAULT_DAYS = 30


def account(username: str) -> str:
    """Their ServiceAccount's name: a hash, as usernames needn't be DNS names."""
    return "u-" + hashlib.sha256(username.encode()).hexdigest()[:40]


def namespace() -> dict[str, Any]:
    return {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {
            "name": NAMESPACE,
            # not the app's stacks' label: never listed, deployed into or deleted as one
            "labels": {OWN: "true", "pod-security.kubernetes.io/enforce": "restricted"},
        },
    }


def service_account(username: str, person: str, role: str) -> dict[str, Any]:
    return {
        "apiVersion": "v1",
        "kind": "ServiceAccount",
        "metadata": {
            "name": account(username),
            "namespace": NAMESPACE,
            "labels": {**MANAGED, ROLE_LABEL: role},
            "annotations": {USER_ANNOTATION: username, PERSON: person},
        },
        # no Secret-based tokens, only requested ones
        "automountServiceAccountToken": False,
    }


def subject(username: str) -> dict[str, str]:
    return {"kind": "ServiceAccount", "name": account(username), "namespace": NAMESPACE}


def cluster_binding(username: str) -> dict[str, Any]:
    """A cluster admin's: ``cluster-admin`` everywhere."""
    return {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "kind": "ClusterRoleBinding",
        "metadata": {"name": f"mcui-{account(username)}", "labels": dict(MANAGED)},
        "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": ADMIN},
        "subjects": [subject(username)],
    }


def view_binding(username: str, stack: str) -> dict[str, Any]:
    """A viewer's, in one stack: Kubernetes' ``view`` (no Secrets)."""
    return {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "kind": "RoleBinding",
        "metadata": {
            "name": f"mcui-{account(username)}",
            "namespace": stack,
            "labels": {**MANAGED, USER_LABEL: account(username)},
        },
        "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": VIEW},
        "subjects": [subject(username)],
    }


def token_request(days: int) -> dict[str, Any]:
    return {
        "apiVersion": "authentication.k8s.io/v1",
        "kind": "TokenRequest",
        "spec": {"expirationSeconds": days * 86400},
    }


def kubeconfig(server: str, ca_pem: str, cluster: str, username: str, token: str) -> str:
    """A kubeconfig for ``token`` (YAML; the CA as the admin kubeconfig has it)."""
    ca = base64.b64encode(ca_pem.encode()).decode()
    user = f"{username}@{cluster}"
    return (
        "apiVersion: v1\n"
        "kind: Config\n"
        "clusters:\n"
        f"- name: {cluster}\n"
        "  cluster:\n"
        f"    server: {server}\n"
        f"    certificate-authority-data: {ca}\n"
        "users:\n"
        f"- name: {_quote(user)}\n"
        "  user:\n"
        f"    token: {token}\n"
        "contexts:\n"
        f"- name: {cluster}\n"
        "  context:\n"
        f"    cluster: {cluster}\n"
        f"    user: {_quote(user)}\n"
        f"current-context: {cluster}\n"
    )


def _quote(text: str) -> str:
    """A YAML double-quoted string: JSON's, every control character escaped (review)."""
    return json.dumps(text)
