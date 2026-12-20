# Private-endpoint EKS with CPU (+ optional GPU) managed node groups, add-ons, access entries, Pod Identity.
# Docs: ADR 018 / Phase 8.4. Cost: control plane ~USD 0.10/h + nodes while this root exists.

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_region" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  region     = data.aws_region.current.region
}

resource "aws_iam_role" "cluster" {
  name                 = "${var.cluster_name}-cluster"
  permissions_boundary = var.permissions_boundary_arn
  tags                 = var.tags

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "eks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "cluster_AmazonEKSClusterPolicy" {
  role       = aws_iam_role.cluster.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/AmazonEKSClusterPolicy"
}

resource "aws_iam_role" "node" {
  name                 = "${var.cluster_name}-node"
  permissions_boundary = var.permissions_boundary_arn
  tags                 = var.tags

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "node_AmazonEKSWorkerNodePolicy" {
  role       = aws_iam_role.node.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/AmazonEKSWorkerNodePolicy"
}

resource "aws_iam_role_policy_attachment" "node_AmazonEKS_CNI_Policy" {
  role       = aws_iam_role.node.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/AmazonEKS_CNI_Policy"
}

resource "aws_iam_role_policy_attachment" "node_AmazonEC2ContainerRegistryReadOnly" {
  role       = aws_iam_role.node.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly"
}

resource "aws_iam_role_policy_attachment" "node_AmazonSSMManagedInstanceCore" {
  role       = aws_iam_role.node.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_security_group" "cluster" {
  name_prefix = "${var.cluster_name}-cluster-"
  description = "EKS cluster primary ENI"
  vpc_id      = data.aws_subnet.first.vpc_id

  tags = merge(var.tags, {
    Name = "${var.cluster_name}-cluster-sg"
  })
}

data "aws_subnet" "first" {
  id = var.subnet_ids[0]
}

resource "aws_security_group" "node" {
  name_prefix = "${var.cluster_name}-node-"
  description = "EKS managed nodes"
  vpc_id      = data.aws_subnet.first.vpc_id

  tags = merge(var.tags, {
    Name                                        = "${var.cluster_name}-node-sg"
    "kubernetes.io/cluster/${var.cluster_name}" = "owned"
  })
}

resource "aws_vpc_security_group_ingress_rule" "cluster_from_node" {
  security_group_id            = aws_security_group.cluster.id
  description                  = "Nodes to API"
  from_port                    = 443
  to_port                      = 443
  ip_protocol                  = "tcp"
  referenced_security_group_id = aws_security_group.node.id
}

resource "aws_vpc_security_group_ingress_rule" "cluster_from_admin" {
  count = length(var.admin_security_group_ids)

  security_group_id            = aws_security_group.cluster.id
  description                  = "Bastion/admin to API"
  from_port                    = 443
  to_port                      = 443
  ip_protocol                  = "tcp"
  referenced_security_group_id = var.admin_security_group_ids[count.index]
}

resource "aws_vpc_security_group_ingress_rule" "node_from_cluster" {
  security_group_id            = aws_security_group.node.id
  description                  = "Cluster to nodes"
  ip_protocol                  = "-1"
  referenced_security_group_id = aws_security_group.cluster.id
}

resource "aws_vpc_security_group_ingress_rule" "node_from_node" {
  security_group_id            = aws_security_group.node.id
  description                  = "Node to node"
  ip_protocol                  = "-1"
  referenced_security_group_id = aws_security_group.node.id
}

#trivy:ignore:AVD-AWS-0104 Managed nodes use NAT for non-endpoint pulls; VPC endpoints cover ECR/STS/logs; ephemeral
resource "aws_vpc_security_group_egress_rule" "node_egress" {
  security_group_id = aws_security_group.node.id
  description       = "Nodes egress via NAT/endpoints"
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

#trivy:ignore:AVD-AWS-0104 Control-plane ENIs require broad egress to nodes and AWS APIs; private endpoint only
resource "aws_vpc_security_group_egress_rule" "cluster_egress" {
  security_group_id = aws_security_group.cluster.id
  description       = "Cluster egress"
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_eks_cluster" "this" {
  name     = var.cluster_name
  role_arn = aws_iam_role.cluster.arn
  version  = var.kubernetes_version

  enabled_cluster_log_types = ["api", "audit", "authenticator"]

  vpc_config {
    subnet_ids              = var.subnet_ids
    endpoint_private_access = true
    endpoint_public_access  = var.endpoint_public_access
    security_group_ids      = concat([aws_security_group.cluster.id], var.cluster_security_group_ids)
  }

  kubernetes_network_config {
    service_ipv4_cidr = var.service_ipv4_cidr
  }

  access_config {
    # Creator (CI apply role) gets ClusterAdmin once; SSO principals are added below.
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = true
  }

  tags = var.tags

  depends_on = [
    aws_iam_role_policy_attachment.cluster_AmazonEKSClusterPolicy,
    aws_cloudwatch_log_group.cluster,
  ]
}

resource "aws_cloudwatch_log_group" "cluster" {
  # Create before the cluster so EKS reuses it (retention 30 days).
  name              = "/aws/eks/${var.cluster_name}/cluster"
  retention_in_days = 30 # NOSONAR S6295 - ephemeral cluster; 30d matches platform drill baseline
  tags              = var.tags
}

resource "aws_eks_access_entry" "this" {
  for_each = var.access_principal_arns

  cluster_name      = aws_eks_cluster.this.name
  principal_arn     = each.key
  type              = each.value.type
  kubernetes_groups = []
  tags              = var.tags
}

resource "aws_eks_access_policy_association" "this" {
  for_each = var.access_principal_arns

  cluster_name  = aws_eks_cluster.this.name
  principal_arn = each.key
  policy_arn    = each.value.policy_arn

  access_scope {
    type = "cluster"
  }

  depends_on = [aws_eks_access_entry.this]
}

resource "aws_eks_node_group" "cpu" {
  cluster_name    = aws_eks_cluster.this.name
  node_group_name = "cpu"
  node_role_arn   = aws_iam_role.node.arn
  subnet_ids      = var.subnet_ids
  instance_types  = var.node_instance_types
  disk_size       = var.node_disk_size_gb
  capacity_type   = "ON_DEMAND"

  scaling_config {
    desired_size = var.node_desired_size
    min_size     = var.node_min_size
    max_size     = var.node_max_size
  }

  update_config {
    max_unavailable = 1
  }

  labels = {
    workload = "cpu"
  }

  tags = merge(var.tags, {
    "k8s.io/cluster-autoscaler/enabled"             = "true"
    "k8s.io/cluster-autoscaler/${var.cluster_name}" = "owned"
  })

  depends_on = [
    aws_iam_role_policy_attachment.node_AmazonEKSWorkerNodePolicy,
    aws_iam_role_policy_attachment.node_AmazonEKS_CNI_Policy,
    aws_iam_role_policy_attachment.node_AmazonEC2ContainerRegistryReadOnly,
  ]

  lifecycle {
    ignore_changes = [scaling_config[0].desired_size]
  }
}

# Phase 8.4: single T4 lab node. AMI ships NVIDIA drivers; install NVIDIA device plugin after Up.
resource "aws_eks_node_group" "gpu" {
  count = var.enable_gpu_node_group ? 1 : 0

  cluster_name    = aws_eks_cluster.this.name
  node_group_name = "gpu"
  node_role_arn   = aws_iam_role.node.arn
  subnet_ids      = var.gpu_subnet_ids != null ? var.gpu_subnet_ids : var.subnet_ids
  instance_types  = var.gpu_instance_types
  ami_type        = var.gpu_ami_type
  disk_size       = var.gpu_disk_size_gb
  capacity_type   = var.gpu_capacity_type

  scaling_config {
    desired_size = var.gpu_desired_size
    min_size     = var.gpu_min_size
    max_size     = var.gpu_max_size
  }

  update_config {
    max_unavailable = 1
  }

  labels = {
    workload         = "gpu"
    "nvidia.com/gpu" = "true"
  }

  taint {
    key    = "nvidia.com/gpu"
    value  = "true"
    effect = "NO_SCHEDULE"
  }

  tags = merge(var.tags, {
    Workload                                        = "gpu"
    "k8s.io/cluster-autoscaler/enabled"             = "true"
    "k8s.io/cluster-autoscaler/${var.cluster_name}" = "owned"
  })

  depends_on = [
    aws_iam_role_policy_attachment.node_AmazonEKSWorkerNodePolicy,
    aws_iam_role_policy_attachment.node_AmazonEKS_CNI_Policy,
    aws_iam_role_policy_attachment.node_AmazonEC2ContainerRegistryReadOnly,
  ]

  lifecycle {
    ignore_changes = [scaling_config[0].desired_size]
  }
}

resource "aws_eks_addon" "vpc_cni" {
  cluster_name                = aws_eks_cluster.this.name
  addon_name                  = "vpc-cni"
  addon_version               = var.addon_versions.vpc_cni
  resolve_conflicts_on_create = "OVERWRITE"
  resolve_conflicts_on_update = "OVERWRITE"
  tags                        = var.tags
}

resource "aws_eks_addon" "coredns" {
  cluster_name                = aws_eks_cluster.this.name
  addon_name                  = "coredns"
  addon_version               = var.addon_versions.coredns
  resolve_conflicts_on_create = "OVERWRITE"
  resolve_conflicts_on_update = "OVERWRITE"
  tags                        = var.tags

  depends_on = [aws_eks_node_group.cpu]
}

resource "aws_eks_addon" "kube_proxy" {
  cluster_name                = aws_eks_cluster.this.name
  addon_name                  = "kube-proxy"
  addon_version               = var.addon_versions.kube_proxy
  resolve_conflicts_on_create = "OVERWRITE"
  resolve_conflicts_on_update = "OVERWRITE"
  tags                        = var.tags
}

resource "aws_eks_addon" "pod_identity" {
  cluster_name                = aws_eks_cluster.this.name
  addon_name                  = "eks-pod-identity-agent"
  resolve_conflicts_on_create = "OVERWRITE"
  resolve_conflicts_on_update = "OVERWRITE"
  tags                        = var.tags
}

# EBS CSI controller needs EC2 volume APIs; without this role the addon stays
# CREATING and ebs-plugin / CSI sidecars CrashLoopBackOff (liveness 500).
resource "aws_iam_role" "ebs_csi" {
  name                 = "${var.cluster_name}-ebs-csi"
  permissions_boundary = var.permissions_boundary_arn
  tags                 = var.tags

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action = [
        "sts:AssumeRole",
        "sts:TagSession",
      ]
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ebs_csi" {
  role       = aws_iam_role.ebs_csi.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/AmazonEBSCSIDriverPolicyV2"
}

resource "aws_eks_pod_identity_association" "ebs_csi" {
  cluster_name    = aws_eks_cluster.this.name
  namespace       = "kube-system"
  service_account = "ebs-csi-controller-sa"
  role_arn        = aws_iam_role.ebs_csi.arn
  tags            = var.tags

  depends_on = [aws_eks_addon.pod_identity]
}

resource "aws_eks_addon" "ebs_csi" {
  cluster_name                = aws_eks_cluster.this.name
  addon_name                  = "aws-ebs-csi-driver"
  addon_version               = var.addon_versions.ebs_csi
  resolve_conflicts_on_create = "OVERWRITE"
  resolve_conflicts_on_update = "OVERWRITE"
  tags                        = var.tags

  timeouts {
    create = "30m"
    update = "30m"
    delete = "30m"
  }

  depends_on = [
    aws_eks_node_group.cpu,
    aws_eks_addon.pod_identity,
    aws_eks_pod_identity_association.ebs_csi,
  ]
}

resource "aws_iam_role" "predictor" {
  name                 = "${var.cluster_name}-predictor"
  permissions_boundary = var.permissions_boundary_arn
  tags                 = var.tags

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action = [
        "sts:AssumeRole",
        "sts:TagSession",
      ]
    }]
  })
}

resource "aws_iam_role_policy" "predictor" {
  name = "ecr-and-artifacts"
  role = aws_iam_role.predictor.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [
        {
          Sid      = "EcrPull"
          Effect   = "Allow"
          Action   = ["ecr:GetAuthorizationToken"]
          Resource = ["*"]
        },
        {
          Sid    = "EcrPullRepos"
          Effect = "Allow"
          Action = [
            "ecr:BatchCheckLayerAvailability",
            "ecr:GetDownloadUrlForLayer",
            "ecr:BatchGetImage",
            "ecr:DescribeImages",
          ]
          Resource = var.ecr_repository_arns
        },
        {
          Sid    = "ArtifactRead"
          Effect = "Allow"
          Action = ["s3:GetObject", "s3:ListBucket"]
          Resource = [
            var.artifact_bucket_arn,
            "${var.artifact_bucket_arn}/*",
          ]
        },
      ],
      var.artifact_kms_key_arn == null ? [] : [
        {
          Sid      = "ArtifactKms"
          Effect   = "Allow"
          Action   = ["kms:Decrypt", "kms:DescribeKey"]
          Resource = [var.artifact_kms_key_arn]
          Condition = {
            StringEquals = {
              "kms:ViaService" = "s3.${local.region}.amazonaws.com"
            }
          }
        },
      ]
    )
  })
}

resource "aws_eks_pod_identity_association" "predictor" {
  cluster_name    = aws_eks_cluster.this.name
  namespace       = var.predictor_namespace
  service_account = var.predictor_service_account
  role_arn        = aws_iam_role.predictor.arn
  tags            = var.tags

  depends_on = [aws_eks_addon.pod_identity]
}

# Phase 8.2 — train Workflow executor (PaySim read, run/mlflow write, model push).
resource "aws_iam_role" "train" {
  count = length(var.train_ecr_pull_arns) > 0 ? 1 : 0

  name                 = "${var.cluster_name}-argo-train"
  permissions_boundary = var.permissions_boundary_arn
  tags                 = var.tags

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action = [
        "sts:AssumeRole",
        "sts:TagSession",
      ]
    }]
  })
}

resource "aws_iam_role_policy" "train" {
  count = length(var.train_ecr_pull_arns) > 0 ? 1 : 0

  name = "train-s3-ecr"
  role = aws_iam_role.train[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [
        {
          Sid      = "EcrAuth"
          Effect   = "Allow"
          Action   = ["ecr:GetAuthorizationToken"]
          Resource = ["*"]
        },
        {
          Sid    = "EcrPull"
          Effect = "Allow"
          Action = [
            "ecr:BatchCheckLayerAvailability",
            "ecr:GetDownloadUrlForLayer",
            "ecr:BatchGetImage",
            "ecr:DescribeImages",
          ]
          Resource = var.train_ecr_pull_arns
        },
        {
          Sid    = "EcrPushModel"
          Effect = "Allow"
          Action = [
            "ecr:BatchCheckLayerAvailability",
            "ecr:GetDownloadUrlForLayer",
            "ecr:BatchGetImage",
            "ecr:DescribeImages",
            "ecr:InitiateLayerUpload",
            "ecr:UploadLayerPart",
            "ecr:CompleteLayerUpload",
            "ecr:PutImage",
          ]
          Resource = var.train_ecr_push_arns
        },
        {
          Sid      = "ArtifactList"
          Effect   = "Allow"
          Action   = ["s3:ListBucket"]
          Resource = [var.artifact_bucket_arn]
          Condition = {
            StringLike = {
              "s3:prefix" = [
                "data/paysim/*",
                "training-runs/*",
                "mlflow/*",
                "tools/bootstrap/*",
              ]
            }
          }
        },
        {
          Sid      = "PaysimRead"
          Effect   = "Allow"
          Action   = ["s3:GetObject"]
          Resource = ["${var.artifact_bucket_arn}/data/paysim/*"]
        },
        {
          # Publish step pulls pinned oras + cosign binaries staged by phase8_train_submit.
          Sid      = "BootstrapToolsRead"
          Effect   = "Allow"
          Action   = ["s3:GetObject"]
          Resource = ["${var.artifact_bucket_arn}/tools/bootstrap/*"]
        },
        {
          Sid    = "TrainWrite"
          Effect = "Allow"
          Action = ["s3:PutObject", "s3:GetObject", "s3:AbortMultipartUpload"]
          Resource = [
            "${var.artifact_bucket_arn}/training-runs/*",
            "${var.artifact_bucket_arn}/mlflow/*",
          ]
        },
      ],
      var.artifact_kms_key_arn == null ? [] : [
        {
          Sid    = "ArtifactKms"
          Effect = "Allow"
          Action = [
            "kms:Decrypt",
            "kms:Encrypt",
            "kms:GenerateDataKey",
            "kms:DescribeKey",
          ]
          Resource = [var.artifact_kms_key_arn]
          Condition = {
            StringEquals = {
              "kms:ViaService" = "s3.${local.region}.amazonaws.com"
            }
          }
        },
      ]
    )
  })
}

resource "aws_eks_pod_identity_association" "train" {
  count = length(var.train_ecr_pull_arns) > 0 ? 1 : 0

  cluster_name    = aws_eks_cluster.this.name
  namespace       = var.train_namespace
  service_account = var.train_service_account
  role_arn        = aws_iam_role.train[0].arn
  tags            = var.tags

  depends_on = [aws_eks_addon.pod_identity]
}

resource "aws_iam_role" "mlflow" {
  count = length(var.train_ecr_pull_arns) > 0 ? 1 : 0

  name                 = "${var.cluster_name}-mlflow"
  permissions_boundary = var.permissions_boundary_arn
  tags                 = var.tags

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action = [
        "sts:AssumeRole",
        "sts:TagSession",
      ]
    }]
  })
}

resource "aws_iam_role_policy" "mlflow" {
  count = length(var.train_ecr_pull_arns) > 0 ? 1 : 0

  name = "mlflow-artifacts"
  role = aws_iam_role.mlflow[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [
        {
          Sid      = "ArtifactList"
          Effect   = "Allow"
          Action   = ["s3:ListBucket"]
          Resource = [var.artifact_bucket_arn]
          Condition = {
            StringLike = {
              "s3:prefix" = ["mlflow/*"]
            }
          }
        },
        {
          Sid      = "MlflowObjects"
          Effect   = "Allow"
          Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload"]
          Resource = ["${var.artifact_bucket_arn}/mlflow/*"]
        },
      ],
      var.artifact_kms_key_arn == null ? [] : [
        {
          Sid    = "ArtifactKms"
          Effect = "Allow"
          Action = [
            "kms:Decrypt",
            "kms:Encrypt",
            "kms:GenerateDataKey",
            "kms:DescribeKey",
          ]
          Resource = [var.artifact_kms_key_arn]
          Condition = {
            StringEquals = {
              "kms:ViaService" = "s3.${local.region}.amazonaws.com"
            }
          }
        },
      ]
    )
  })
}

resource "aws_eks_pod_identity_association" "mlflow" {
  count = length(var.train_ecr_pull_arns) > 0 ? 1 : 0

  cluster_name    = aws_eks_cluster.this.name
  namespace       = var.mlflow_namespace
  service_account = var.mlflow_service_account
  role_arn        = aws_iam_role.mlflow[0].arn
  tags            = var.tags

  depends_on = [aws_eks_addon.pod_identity]
}

resource "aws_eks_pod_identity_association" "external_secrets" {
  count = var.external_secrets_role_arn == null ? 0 : 1

  cluster_name    = aws_eks_cluster.this.name
  namespace       = var.external_secrets_namespace
  service_account = var.external_secrets_service_account
  role_arn        = var.external_secrets_role_arn
  tags            = var.tags

  depends_on = [aws_eks_addon.pod_identity]
}

# --- Phase 8.1 public-edge IAM (ephemeral with the cluster) ---
# Created only when the retained Route 53 zone ARN is passed in.

locals {
  public_dns_iam = var.route53_zone_arn != null

  pod_identity_assume_this_cluster = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "AllowEksPodIdentityThisClusterOnly"
      Effect    = "Allow"
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action = [
        "sts:AssumeRole",
        "sts:TagSession",
      ]
      Condition = {
        StringEquals = {
          "aws:SourceAccount" = local.account_id
        }
        ArnEquals = {
          "aws:SourceArn" = aws_eks_cluster.this.arn
        }
      }
    }]
  })
}

resource "aws_iam_role" "external_dns" {
  count = local.public_dns_iam ? 1 : 0

  name                 = "${var.cluster_name}-external-dns"
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy   = local.pod_identity_assume_this_cluster
  tags                 = merge(var.tags, { Service = "external-dns" })
}

data "aws_iam_policy_document" "external_dns" {
  count = local.public_dns_iam ? 1 : 0

  statement {
    sid       = "ChangeRecordsInLabZone"
    effect    = "Allow"
    actions   = ["route53:ChangeResourceRecordSets"]
    resources = [var.route53_zone_arn]
  }

  statement {
    sid    = "ListRecordsInLabZone"
    effect = "Allow"
    actions = [
      "route53:ListResourceRecordSets",
      "route53:ListTagsForResource",
    ]
    resources = [var.route53_zone_arn]
  }

  # AWS IAM does not support a hosted-zone ARN for ListHostedZones.
  statement {
    sid       = "ListHostedZonesAccount"
    effect    = "Allow"
    actions   = ["route53:ListHostedZones"]
    resources = ["*"] # NOSONAR S6304 - AWS ListHostedZones has no resource-level ARN; mutations stay zone-scoped above
  }
}

resource "aws_iam_role_policy" "external_dns" {
  count = local.public_dns_iam ? 1 : 0

  name   = "route53-zone-records"
  role   = aws_iam_role.external_dns[0].id
  policy = data.aws_iam_policy_document.external_dns[0].json
}

resource "aws_eks_pod_identity_association" "external_dns" {
  count = local.public_dns_iam ? 1 : 0

  cluster_name    = aws_eks_cluster.this.name
  namespace       = var.external_dns_namespace
  service_account = var.external_dns_service_account
  role_arn        = aws_iam_role.external_dns[0].arn
  tags            = var.tags

  depends_on = [aws_eks_addon.pod_identity]
}

resource "aws_iam_role" "cert_manager" {
  count = local.public_dns_iam ? 1 : 0

  name                 = "${var.cluster_name}-cert-manager"
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy   = local.pod_identity_assume_this_cluster
  tags                 = merge(var.tags, { Service = "cert-manager" })
}

data "aws_iam_policy_document" "cert_manager" {
  count = local.public_dns_iam ? 1 : 0

  statement {
    sid       = "GetChange"
    effect    = "Allow"
    actions   = ["route53:GetChange"]
    resources = ["arn:aws:route53:::change/*"]
  }

  statement {
    sid    = "ChangeRecordsInLabZone"
    effect = "Allow"
    actions = [
      "route53:ChangeResourceRecordSets",
      "route53:ListResourceRecordSets",
    ]
    resources = [var.route53_zone_arn]
  }

  # AWS IAM does not support a hosted-zone ARN for ListHostedZonesByName.
  statement {
    sid       = "ListHostedZonesByNameAccount"
    effect    = "Allow"
    actions   = ["route53:ListHostedZonesByName"]
    resources = ["*"] # NOSONAR S6304 - AWS ListHostedZonesByName has no resource-level ARN; mutations stay zone-scoped above
  }
}

resource "aws_iam_role_policy" "cert_manager" {
  count = local.public_dns_iam ? 1 : 0

  name   = "route53-dns01"
  role   = aws_iam_role.cert_manager[0].id
  policy = data.aws_iam_policy_document.cert_manager[0].json
}

resource "aws_eks_pod_identity_association" "cert_manager" {
  count = local.public_dns_iam ? 1 : 0

  cluster_name    = aws_eks_cluster.this.name
  namespace       = var.cert_manager_namespace
  service_account = var.cert_manager_service_account
  role_arn        = aws_iam_role.cert_manager[0].arn
  tags            = var.tags

  depends_on = [aws_eks_addon.pod_identity]
}

resource "aws_iam_role" "aws_load_balancer_controller" {
  count = local.public_dns_iam ? 1 : 0

  name                 = "${var.cluster_name}-aws-load-balancer-controller"
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy   = local.pod_identity_assume_this_cluster
  tags                 = merge(var.tags, { Service = "aws-load-balancer-controller" })
}

resource "aws_iam_role_policy" "aws_load_balancer_controller" {
  count = local.public_dns_iam ? 1 : 0

  name   = "aws-load-balancer-controller-v3-6-3"
  role   = aws_iam_role.aws_load_balancer_controller[0].id
  policy = file("${path.module}/iam_aws_load_balancer_controller.json")
}

resource "aws_eks_pod_identity_association" "aws_load_balancer_controller" {
  count = local.public_dns_iam ? 1 : 0

  cluster_name    = aws_eks_cluster.this.name
  namespace       = var.aws_load_balancer_controller_namespace
  service_account = var.aws_load_balancer_controller_service_account
  role_arn        = aws_iam_role.aws_load_balancer_controller[0].arn
  tags            = var.tags

  depends_on = [aws_eks_addon.pod_identity]
}

# --- Production autoscaling & private LLM weights IAM (ephemeral with cluster) ---

resource "aws_iam_role" "cluster_autoscaler" {
  name                 = "${var.cluster_name}-cluster-autoscaler"
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy   = local.pod_identity_assume_this_cluster
  tags                 = merge(var.tags, { Service = "cluster-autoscaler" })
}

data "aws_iam_policy_document" "cluster_autoscaler" {
  statement {
    sid    = "DescribeScalingResources"
    effect = "Allow"
    actions = [
      "autoscaling:DescribeAutoScalingGroups",
      "autoscaling:DescribeAutoScalingInstances",
      "autoscaling:DescribeLaunchConfigurations",
      "autoscaling:DescribeScalingActivities",
      "autoscaling:DescribeTags",
      "ec2:DescribeImages",
      "ec2:DescribeInstanceTypes",
      "ec2:DescribeLaunchTemplateVersions",
      "ec2:GetInstanceTypesFromInstanceRequirements",
      "eks:DescribeNodegroup",
    ]
    resources = ["*"] # NOSONAR S6304 - AWS Describe* actions for Cluster Autoscaler discovery require wildcard resource
  }

  statement {
    sid    = "ScaleClusterOwnedAsgs"
    effect = "Allow"
    actions = [
      "autoscaling:SetDesiredCapacity",
      "autoscaling:TerminateInstanceInAutoScalingGroup",
    ]
    resources = ["*"] # NOSONAR S6304 - Restricted to ASGs tagged with this cluster via ResourceTag condition
    condition {
      test     = "StringEquals"
      variable = "autoscaling:ResourceTag/k8s.io/cluster-autoscaler/${var.cluster_name}"
      values   = ["owned"]
    }
    condition {
      test     = "StringEquals"
      variable = "autoscaling:ResourceTag/k8s.io/cluster-autoscaler/enabled"
      values   = ["true"]
    }
  }
}

resource "aws_iam_role_policy" "cluster_autoscaler" {
  name   = "cluster-autoscaler-asg"
  role   = aws_iam_role.cluster_autoscaler.id
  policy = data.aws_iam_policy_document.cluster_autoscaler.json
}

resource "aws_eks_pod_identity_association" "cluster_autoscaler" {
  cluster_name    = aws_eks_cluster.this.name
  namespace       = "kube-system"
  service_account = "cluster-autoscaler"
  role_arn        = aws_iam_role.cluster_autoscaler.arn
  tags            = var.tags

  depends_on = [aws_eks_addon.pod_identity]
}

# Read-only S3 (+ KMS) Pod Identity for llm/vllm private model weight mirroring.
resource "aws_iam_role" "llm_vllm" {
  name                 = "${var.cluster_name}-llm-vllm"
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy   = local.pod_identity_assume_this_cluster
  tags                 = merge(var.tags, { Service = "llm-vllm" })
}

resource "aws_iam_role_policy" "llm_vllm" {
  name = "artifact-models-readonly"
  role = aws_iam_role.llm_vllm.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [
        {
          Sid    = "ReadModelArtifacts"
          Effect = "Allow"
          Action = ["s3:GetObject", "s3:ListBucket"]
          Resource = [
            var.artifact_bucket_arn,
            "${var.artifact_bucket_arn}/models/*",
          ]
        },
      ],
      var.artifact_kms_key_arn == null ? [] : [
        {
          Sid      = "DecryptModelArtifacts"
          Effect   = "Allow"
          Action   = ["kms:Decrypt", "kms:DescribeKey"]
          Resource = [var.artifact_kms_key_arn]
          Condition = {
            StringEquals = {
              "kms:ViaService" = "s3.${local.region}.amazonaws.com"
            }
          }
        },
      ]
    )
  })
}

resource "aws_eks_pod_identity_association" "llm_vllm" {
  cluster_name    = aws_eks_cluster.this.name
  namespace       = "llm"
  service_account = "vllm"
  role_arn        = aws_iam_role.llm_vllm.arn
  tags            = var.tags

  depends_on = [aws_eks_addon.pod_identity]
}
