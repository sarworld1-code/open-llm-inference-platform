output "cluster_name" {
  value = aws_eks_cluster.this.name
}

output "cluster_endpoint" {
  value = aws_eks_cluster.this.endpoint
}

output "cluster_certificate_authority_data" {
  value     = aws_eks_cluster.this.certificate_authority[0].data
  sensitive = true
}

output "cluster_security_group_id" {
  value = aws_security_group.cluster.id
}

output "node_security_group_id" {
  value = aws_security_group.node.id
}

output "node_role_arn" {
  value = aws_iam_role.node.arn
}

output "gpu_node_group_name" {
  value = try(aws_eks_node_group.gpu[0].node_group_name, null)
}

output "predictor_role_arn" {
  value = aws_iam_role.predictor.arn
}

output "train_role_arn" {
  value = try(aws_iam_role.train[0].arn, null)
}

output "mlflow_role_arn" {
  value = try(aws_iam_role.mlflow[0].arn, null)
}

output "ebs_csi_role_arn" {
  value = aws_iam_role.ebs_csi.arn
}

output "oidc_issuer_url" {
  value = try(aws_eks_cluster.this.identity[0].oidc[0].issuer, null)
}
