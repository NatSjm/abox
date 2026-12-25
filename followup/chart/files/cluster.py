"""The activities of the approved fix: one deployment in Kubernetes, and tags on Docker Hub.

The Role of this pod names the one deployment it may read and patch.
"""

import asyncio
import json
import os
import ssl
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from temporalio import activity
from temporalio.exceptions import ApplicationError

from fix import Change, parse_image

API = os.environ.get("KUBERNETES_API", "https://kubernetes.default.svc")
ACCOUNT = Path(os.environ.get("KUBERNETES_ACCOUNT", "/var/run/secrets/followup"))
NAMESPACE = os.environ.get("FIX_NAMESPACE", "default")
MANIFESTS = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)


def refuse(text: str) -> ApplicationError:
    """An error that a retry cannot help."""
    return ApplicationError(text, non_retryable=True)


def _kube(deployment: str, patch: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    request = urllib.request.Request(
        f"{API}/apis/apps/v1/namespaces/{NAMESPACE}/deployments/{deployment}",
        method="GET" if patch is None else "PATCH",
        data=None if patch is None else json.dumps(patch).encode(),
        headers={
            # Read each time: the kubelet renews it.
            "Authorization": f"Bearer {(ACCOUNT / 'token').read_text().strip()}",
            "Content-Type": "application/json-patch+json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=10, context=ssl.create_default_context(cafile=ACCOUNT / "ca.crt")) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as err:
        if err.code in (403, 404, 422):
            raise refuse({403: "I may not touch", 404: "there is no", 422: "Kubernetes refused the change of"}[err.code] + f" deployment {NAMESPACE}/{deployment}") from err
        raise


def _image(found: dict[str, Any]) -> str:
    containers = found["spec"]["template"]["spec"]["containers"]
    if len(containers) != 1:
        raise refuse("I only change a deployment with one container")
    return containers[0]["image"]


@activity.defn
async def read_image(deployment: str) -> str:
    return _image(await asyncio.to_thread(_kube, deployment))


@activity.defn
async def set_image(change: Change) -> None:
    """Change old to new. Safe to repeat; refuses if somebody else changed the image."""
    now = _image(await asyncio.to_thread(_kube, change.deployment))
    if now == change.new:
        return
    if now != change.old:
        raise refuse(f"the image is {now} now, not {change.old}: somebody changed it")
    path = "/spec/template/spec/containers/0/image"
    await asyncio.to_thread(
        _kube,
        change.deployment,
        [{"op": "test", "path": path, "value": change.old}, {"op": "replace", "path": path, "value": change.new}],
    )


@activity.defn
async def is_ready(change: Change) -> bool:
    """The rollout of the new image is complete."""
    found = await asyncio.to_thread(_kube, change.deployment)
    status, want = found.get("status", {}), found["spec"].get("replicas", 1)
    return (
        _image(found) == change.new
        and status.get("observedGeneration", 0) >= found["metadata"]["generation"]
        and status.get("updatedReplicas", 0) == status.get("replicas", 0) == status.get("availableReplicas", 0) == want
    )


def _tag_exists(image: str) -> bool:
    parsed = parse_image(image)
    if parsed is None:
        return False
    name, tag = parsed
    with urllib.request.urlopen(
        f"https://auth.docker.io/token?service=registry.docker.io&scope=repository:{name}:pull", timeout=10
    ) as answer:
        token = json.load(answer)["token"]
    request = urllib.request.Request(
        f"https://registry-1.docker.io/v2/{name}/manifests/{tag}",
        method="HEAD",
        headers={"Authorization": f"Bearer {token}", "Accept": MANIFESTS},
    )
    try:
        with urllib.request.urlopen(request, timeout=10):
            return True
    except urllib.error.HTTPError as err:
        if err.code in (401, 404):  # 401: no such repository
            return False
        raise


@activity.defn
async def tag_exists(image: str) -> bool:
    return await asyncio.to_thread(_tag_exists, image)
