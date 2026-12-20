variable "cluster_name" {
  type        = string
  description = "EKS cluster name."
}

variable "kubernetes_version" {
  type        = string
  description = "EKS Kubernetes version (e.g. 1.37)."
}

variable "service_ipv4_cidr" {
  type        = string
  description = "Kubernetes service CIDR (must not overlap VPC)."
}

variable "subnet_ids" {
  type        = list(string)
  description = "Private subnet IDs for the control plane and nodes."
}

variable "gpu_subnet_ids" {
  type        = list(string)
  description = "Optional subset of private subnet IDs for the GPU node group (defaults to var.subnet_ids)."
  default     = null
}

variable "cluster_security_group_ids" {
  type        = list(string)
  description = "Additional security groups for the cluster ENIs."
  default     = []
}

variable "admin_security_group_ids" {
  type        = list(string)
  description = "Security groups allowed to reach the private API (e.g. bastion)."
  default     = []
}

variable "node_instance_types" {
  type        = list(string)
  description = "Managed node group instance types (CPU only)."
}

variable "node_desired_size" {
  type    = number
  default = 2
}

variable "node_min_size" {
  type    = number
  default = 0
}

variable "node_max_size" {
  type    = number
  default = 4
}

variable "node_disk_size_gb" {
  type    = number
  default = 40
}

variable "enable_gpu_node_group" {
  type        = bool
  description = "Create a managed GPU node group (g4dn.xlarge lab default)."
  default     = false
}

variable "gpu_instance_types" {
  type        = list(string)
  description = "GPU managed node group instance types (must stay within SCP allow-list)."
  default     = ["g4dn.xlarge"]
}

variable "gpu_desired_size" {
  type    = number
  default = 0
}

variable "gpu_min_size" {
  type    = number
  default = 0
}

variable "gpu_max_size" {
  type    = number
  default = 1
}

variable "gpu_disk_size_gb" {
  type    = number
  default = 100
}

variable "gpu_ami_type" {
  type        = string
  description = "EKS accelerated AMI with NVIDIA drivers (device plugin still required in-cluster)."
  default     = "AL2023_x86_64_NVIDIA"
}

variable "gpu_capacity_type" {
  type        = string
  description = "ON_DEMAND or SPOT for the GPU node group."
  default     = "ON_DEMAND"
}

variable "endpoint_public_access" {
  type        = bool
  description = "Must stay false for Phase 5 (ADR 018)."
  default     = false
}

variable "access_principal_arns" {
  type = map(object({
    policy_arn = string
    type       = optional(string, "STANDARD")
  }))
  description = "IAM principal ARN → access policy (e.g. AmazonEKSClusterAdminPolicy)."
  default     = {}
}

variable "addon_versions" {
  type = object({
    vpc_cni    = string
    coredns    = string
    kube_proxy = string
    ebs_csi    = string
  })
  description = "Pinned EKS add-on versions from versions.yaml."
}

variable "predictor_namespace" {
  type    = string
  default = "predictor"
}

variable "predictor_service_account" {
  type    = string
  default = "predictor"
}

variable "ecr_repository_arns" {
  type        = list(string)
  description = "ECR repo ARNs the predictor Pod Identity role may pull."
}

variable "train_namespace" {
  type    = string
  default = "training"
}

variable "train_service_account" {
  type    = string
  default = "argo-train"
}

variable "train_ecr_pull_arns" {
  type        = list(string)
  description = "ECR repo ARNs the train Workflow SA may pull (train image + tools)."
  default     = []
}

variable "train_ecr_push_arns" {
  type        = list(string)
  description = "ECR repo ARNs the train Workflow SA may push (fraud-model candidates)."
  default     = []
}

variable "mlflow_namespace" {
  type    = string
  default = "mlflow"
}

variable "mlflow_service_account" {
  type    = string
  default = "mlflow"
}

variable "artifact_bucket_arn" {
  type        = string
  description = "Artifact bucket ARN for model object reads."
}

variable "artifact_kms_key_arn" {
  type        = string
  description = "KMS key ARN for artifact bucket objects (optional decrypt)."
  default     = null
}

variable "permissions_boundary_arn" {
  type        = string
  description = "Permission boundary for roles created in ai-prod."
  default     = null
}

variable "external_secrets_role_arn" {
  type        = string
  description = "Retained ESO IAM role ARN from prod/05-platform-secrets (Pod Identity)."
  default     = null
}

variable "external_secrets_namespace" {
  type    = string
  default = "external-secrets"
}

variable "external_secrets_service_account" {
  type    = string
  default = "external-secrets"
}

variable "route53_zone_arn" {
  type        = string
  description = "When set (from retained prod/06-public-dns), create ephemeral ExternalDNS / cert-manager / LBC IAM + Pod Identity."
  default     = null
}

variable "external_dns_namespace" {
  type    = string
  default = "external-dns"
}

variable "external_dns_service_account" {
  type    = string
  default = "external-dns"
}

variable "cert_manager_namespace" {
  type    = string
  default = "cert-manager"
}

variable "cert_manager_service_account" {
  type    = string
  default = "cert-manager"
}

variable "aws_load_balancer_controller_namespace" {
  type    = string
  default = "kube-system"
}

variable "aws_load_balancer_controller_service_account" {
  type    = string
  default = "aws-load-balancer-controller"
}

variable "tags" {
  type    = map(string)
  default = {}
}
