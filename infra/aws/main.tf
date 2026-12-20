data "aws_caller_identity" "current" {}

data "aws_eks_addon_version" "vpc_cni" {
  addon_name         = "vpc-cni"
  kubernetes_version = var.kubernetes_version
  most_recent        = true
}

data "aws_eks_addon_version" "coredns" {
  addon_name         = "coredns"
  kubernetes_version = var.kubernetes_version
  most_recent        = true
}

data "aws_eks_addon_version" "kube_proxy" {
  addon_name         = "kube-proxy"
  kubernetes_version = var.kubernetes_version
  most_recent        = true
}

data "aws_eks_addon_version" "ebs_csi" {
  addon_name         = "aws-ebs-csi-driver"
  kubernetes_version = var.kubernetes_version
  most_recent        = true
}

resource "aws_s3_bucket" "models" {
  bucket        = "${var.cluster_name}-${data.aws_caller_identity.current.account_id}-${var.aws_region}-models"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "models" {
  bucket                  = aws_s3_bucket.models.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

module "vpc" {
  source = "./modules/vpc"

  name_prefix                = var.cluster_name
  vpc_cidr                   = var.vpc_cidr
  azs                        = var.azs
  private_subnet_cidrs       = [for i in range(length(var.azs)) : cidrsubnet(var.vpc_cidr, 4, i)]
  public_subnet_cidrs        = [for i in range(length(var.azs)) : cidrsubnet(var.vpc_cidr, 4, i + 8)]
  nat_gateway_count          = 1
  enable_interface_endpoints = false
}

locals {
  gpu_subnet_ids = var.gpu_availability_zone != "" ? [
    for idx, az in var.azs : module.vpc.private_subnet_ids[idx] if az == var.gpu_availability_zone
  ] : module.vpc.private_subnet_ids
}

module "eks" {
  source = "./modules/eks"

  cluster_name             = var.cluster_name
  kubernetes_version       = var.kubernetes_version
  service_ipv4_cidr        = "172.20.0.0/16"
  subnet_ids               = module.vpc.private_subnet_ids
  gpu_subnet_ids           = local.gpu_subnet_ids
  admin_security_group_ids = var.enable_bastion ? [aws_security_group.bastion[0].id] : []
  node_instance_types      = ["t3.large"]
  node_desired_size        = 2
  node_min_size            = 1
  node_max_size            = 4
  node_disk_size_gb        = 50
  enable_gpu_node_group    = true
  gpu_instance_types       = var.gpu_instance_types
  gpu_desired_size         = var.gpu_desired_size
  gpu_min_size             = 0
  gpu_max_size             = var.gpu_max_size
  gpu_disk_size_gb         = 100
  gpu_ami_type             = "AL2023_x86_64_NVIDIA"
  gpu_capacity_type        = var.gpu_capacity_type
  endpoint_public_access   = var.endpoint_public_access
  access_principal_arns    = {}
  artifact_bucket_arn      = aws_s3_bucket.models.arn
  ecr_repository_arns      = ["arn:aws:ecr:${var.aws_region}:${data.aws_caller_identity.current.account_id}:repository/*"]
  addon_versions = {
    vpc_cni    = data.aws_eks_addon_version.vpc_cni.version
    coredns    = data.aws_eks_addon_version.coredns.version
    kube_proxy = data.aws_eks_addon_version.kube_proxy.version
    ebs_csi    = data.aws_eks_addon_version.ebs_csi.version
  }
}
