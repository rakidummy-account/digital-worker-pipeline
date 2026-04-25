output "vpc_id" {
  description = "ID of the VPC"
  value       = module.vpc.vpc.id
}

output "public_subnet_ids" {
  description = "IDs of the public subnets"
  value       = [for s in module.vpc.public_subnets : s.id]
}

output "private_subnet_ids" {
  description = "IDs of the private subnets"
  value       = [for s in module.vpc.private_subnets : s.id]
}
