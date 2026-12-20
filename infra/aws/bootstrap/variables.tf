variable "aws_region" {
  type        = string
  default     = "us-east-2"
  description = "AWS region for the Terraform state bucket."
}

variable "project_prefix" {
  type        = string
  default     = "open-llm-prod"
  description = "Prefix used for S3 state bucket and IAM role names."
}

variable "github_repo" {
  type        = string
  description = "Your GitHub fork in 'OWNER/REPO' format (e.g. 'acme/open-llm-inference-platform') allowed to assume the OIDC deploy role."
}

variable "create_oidc_provider" {
  type        = bool
  default     = true
  description = "Set false if your AWS account already has an IAM OIDC provider for token.actions.githubusercontent.com."
}

variable "monthly_budget_usd" {
  type        = number
  default     = 50
  description = "Monthly AWS cost budget threshold in USD (created only when budget_alert_email is set)."
}

variable "budget_alert_email" {
  type        = string
  default     = ""
  description = "Optional email address to receive 80% / 100% AWS Budget spend alerts."
}
