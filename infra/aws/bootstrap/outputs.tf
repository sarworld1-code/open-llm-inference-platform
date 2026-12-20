output "tfstate_bucket_name" {
  description = "S3 bucket for Terraform remote state (use_lockfile = true)."
  value       = aws_s3_bucket.tfstate.bucket
}

output "github_actions_role_arn" {
  description = "Paste this ARN into GitHub repo secret AWS_ROLE_ARN for .github/workflows/terraform-aws.yml."
  value       = aws_iam_role.github_terraform.arn
}

output "remote_backend_snippet" {
  description = "Optional: paste into infra/aws/versions.tf to store Terraform state in S3."
  value       = <<-EOT
    backend "s3" {
      bucket       = "${aws_s3_bucket.tfstate.bucket}"
      key          = "eks/terraform.tfstate"
      region       = "${var.aws_region}"
      encrypt      = true
      use_lockfile = true
    }
  EOT
}
