output "vpc" {
  description = "All attributes of the VPC"
  value       = aws_vpc.this
}

output "public_subnets" {
  description = "All attributes of public subnets"
  value       = aws_subnet.public
}

output "private_subnets" {
  description = "All attributes of private subnets"
  value       = aws_subnet.private
}

output "internet_gateway" {
  description = "All attributes of the Internet Gateway"
  value       = aws_internet_gateway.this
}

output "nat_gateways" {
  description = "All attributes of NAT Gateways"
  value       = aws_nat_gateway.this
}

output "public_security_group" {
  description = "All attributes of the public security group"
  value       = aws_security_group.public
}

output "private_security_group" {
  description = "All attributes of the private security group"
  value       = aws_security_group.private
}

output "flow_logs_iam_role" {
  description = "All attributes of the flow logs IAM role"
  value       = aws_iam_role.flow_logs
}

output "flow_logs_iam_role_policy" {
  description = "All attributes of the flow logs IAM role policy"
  value       = aws_iam_role_policy.flow_logs
}

output "flow_logs_cloudwatch_log_group" {
  description = "All attributes of the flow logs CloudWatch log group"
  value       = aws_cloudwatch_log_group.flow_logs
}

output "flow_logs" {
  description = "All attributes of the flow logs"
  value       = aws_flow_log.this
}
