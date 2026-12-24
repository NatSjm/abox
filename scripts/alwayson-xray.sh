#!/usr/bin/env bash
# Give the alwayson pod and the alwayson AX Task their own x-ray tenant, agent
# and key (make alwayson-xray). Needs an x-ray admin token in XRAY_ADMIN_TOKEN:
# x-ray prints it once, at its first start (releases/xray.yaml). Running it
# again replaces both keys.
#
# alwayson connects to x-ray once, at its start, so both copies are started
# again. The Task is replaced, not suspended and resumed: that would continue
# the same process, still without x-ray. The chart's upgrade hook replaces it,
# and a forced Flux upgrade runs the hook.
set -euo pipefail
: "${XRAY_ADMIN_TOKEN:?export XRAY_ADMIN_TOKEN first}"
export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/config}"
python3 "$(dirname "$0")/alwayson-xray.py"
kubectl -n alwayson rollout restart deploy/alwayson
kubectl -n alwayson rollout status deploy/alwayson --timeout=3m

now="$(date +%s)"
kubectl -n alwayson annotate helmrelease alwayson --overwrite \
  reconcile.fluxcd.io/requestedAt="$now" reconcile.fluxcd.io/forceAt="$now" >/dev/null
kubectl -n alwayson wait helmrelease/alwayson --timeout=5m \
  --for=jsonpath='{.status.lastHandledForceAt}'="$now"
kubectl -n alwayson wait helmrelease/alwayson --for=condition=Ready --timeout=15m
echo "the pod and the AX Task were started again with their x-ray keys"
