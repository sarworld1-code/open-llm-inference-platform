output "cluster_name" {
  value = module.eks.cluster_name
}

output "cluster_endpoint" {
  value = module.eks.cluster_endpoint
}

output "vpc_id" {
  value = module.vpc.vpc_id
}

output "models_bucket_name" {
  value = aws_s3_bucket.models.bucket
}

output "bastion_instance_id" {
  value = try(aws_instance.bastion[0].id, null)
}

output "ssm_session_command" {
  value = var.enable_bastion ? "aws ssm start-session --target ${aws_instance.bastion[0].id} --region ${var.aws_region}" : null
}
