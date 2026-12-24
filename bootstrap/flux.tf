# ==========================================
# Bootstrap Flux Operator + FluxInstance
# ==========================================
# The bootstrap module runs a Job in the cluster that installs the
# flux-operator Helm chart, applies the FluxInstance with create-if-missing
# semantics and waits for it to become Ready. Resources adopted by Flux are
# left alone on subsequent applies, so Terraform never fights reconciliation.
module "flux_operator" {
  source  = "controlplaneio-fluxcd/flux-operator-bootstrap/kubernetes"
  version = "0.10.0"

  depends_on = [kind_cluster.this]

  revision = var.bootstrap_revision

  gitops_resources = {
    instance_yaml = file("${path.module}/flux-instance.yaml")
    operator_chart = {
      version = var.flux_operator_version
    }
  }
}

# ==========================================
# Bootstrap Flux ResourceSet
# ==========================================
# THIS FORK reads releases/ and alwayson/chart from its own Git branch, so a
# pushed commit reaches the cluster with no tag, CI run or public package. The
# upstream repository follows an OCI artifact instead.
#
# Applied after the module because the ResourceSet CRD ships with the
# flux-operator chart, which the bootstrap Job installs.
resource "kubectl_manifest" "rset" {
  depends_on = [module.flux_operator]

  yaml_body = <<-YAML
    apiVersion: fluxcd.controlplane.io/v1
    kind: ResourceSet
    metadata:
      name: releases
      namespace: flux-system
    spec:
      resources:
      - apiVersion: source.toolkit.fluxcd.io/v1
        kind: GitRepository
        metadata:
          name: releases
          namespace: flux-system
        spec:
          interval: 1m
          url: ${var.releases_git_url}
          ref:
            branch: ${var.releases_git_branch}
      - apiVersion: kustomize.toolkit.fluxcd.io/v1
        kind: Kustomization
        metadata:
          name: releases-crds
          namespace: flux-system
        spec:
          interval: 2m
          sourceRef:
            kind: GitRepository
            name: releases
          path: ./releases/crds
          prune: true
          wait: true
      - apiVersion: kustomize.toolkit.fluxcd.io/v1
        kind: Kustomization
        metadata:
          name: releases
          namespace: flux-system
        spec:
          interval: 2m
          dependsOn:
            - name: releases-crds
          sourceRef:
            kind: GitRepository
            name: releases
          path: ./releases
          prune: true
          wait: true
          retryInterval: 30s
  YAML
}
