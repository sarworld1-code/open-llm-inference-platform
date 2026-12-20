variable "name_prefix" {
  type        = string
  description = "Prefix for resource Name tags (e.g. open-llm-prod)."
}

variable "vpc_cidr" {
  type        = string
  description = "VPC IPv4 CIDR."
}

variable "azs" {
  type        = list(string)
  description = "Availability zones (one per subnet index)."
}

variable "private_subnet_cidrs" {
  type        = list(string)
  description = "Private subnet CIDRs (same length as azs)."
}

variable "public_subnet_cidrs" {
  type        = list(string)
  description = "Public subnet CIDRs (same length as azs)."
}

variable "nat_gateway_count" {
  type        = number
  description = "Number of NAT gateways (1 for lab cost; routes all private subnets through NAT 0)."
  default     = 1
}

variable "enable_interface_endpoints" {
  type        = bool
  description = "Create interface VPC endpoints for ECR/STS/Logs/EC2/SSM."
  default     = true
}

variable "tags" {
  type        = map(string)
  description = "Extra tags (ExpiresAt etc.)."
  default     = {}
}
