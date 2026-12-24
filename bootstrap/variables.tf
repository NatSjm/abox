variable "cluster_name" {
  description = "Cluster Name"
  type        = string
  default     = "abox"
}

variable "releases_git_url" {
  description = "Public Git repository Flux reads releases/ and alwayson/chart from"
  type        = string
  default     = "https://github.com/NatSjm/abox"
}

variable "releases_git_branch" {
  description = "Branch of releases_git_url the cluster follows"
  type        = string
  default     = "lab-4"
}

variable "flux_operator_version" {
  description = "flux-operator Helm chart version. Unset in the module defaults, which floats to latest."
  type        = string
  default     = "0.64.0"
}

variable "bootstrap_revision" {
  description = "Bump to force the flux-operator bootstrap Job to re-run without an input change"
  type        = number
  default     = 1
}

variable "kind_node_image" {
  description = "kind node image. kagent 1.0 / Agent Substrate need Kubernetes 1.37 or later (PodCertificateRequest, ClusterTrustBundle GA); kind v0.32 or later."
  type        = string
  default     = "kindest/node:v1.37.0"
}
