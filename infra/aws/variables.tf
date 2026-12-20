variable "aws_region" {
  type        = string
  default     = "us-east-2"
  description = "AWS region for the VPC and EKS cluster."
}

variable "environment" {
  type        = string
  default     = "prod"
  description = "Environment label."
}

variable "cluster_name" {
  type        = string
  default     = "open-llm-prod"
  description = "EKS cluster and VPC resource name prefix."
}

variable "kubernetes_version" {
  type        = string
  default     = "1.37"
  description = "EKS Kubernetes control-plane version."
}

variable "vpc_cidr" {
  type        = string
  default     = "10.40.0.0/16"
  description = "VPC CIDR block."
}

variable "azs" {
  type        = list(string)
  default     = ["us-east-2a", "us-east-2b", "us-east-2c"]
  description = "Three availability zones in aws_region."
}

variable "endpoint_public_access" {
  type        = bool
  default     = false
  description = "Enterprise default is false (strictly private EKS API accessed via the SSM bastion). Set true only if you explicitly want public kubectl access."
}

variable "enable_bastion" {
  type        = bool
  default     = true
  description = "Deploy a private-subnet, zero-SSH SSM bastion (t3.micro, IMDSv2) to administer the private EKS cluster."
}

variable "bastion_instance_type" {
  type        = string
  default     = "t3.micro"
  description = "EC2 instance type for the private SSM bastion."
}

variable "gpu_instance_types" {
  type        = list(string)
  default     = ["g4dn.xlarge"]
  description = "GPU EC2 instance types (e.g. [\"g4dn.xlarge\"] for 1x T4, [\"g4dn.12xlarge\"] for 4x T4 TP=4, [\"g6.12xlarge\"] for 4x L4)."
}

variable "gpu_availability_zone" {
  type        = string
  default     = ""
  description = "Optional AZ pin (e.g. us-east-2b) if GPU capacity is concentrated in one AZ. Empty uses all private subnets."
}

variable "gpu_desired_size" {
  type        = number
  default     = 1
  description = "Desired GPU node count."
}

variable "gpu_max_size" {
  type        = number
  default     = 2
  description = "Max GPU node count."
}

variable "gpu_capacity_type" {
  type        = string
  default     = "ON_DEMAND"
  description = "ON_DEMAND or SPOT."
}
