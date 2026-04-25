# VPC
resource "aws_vpc" "this" {
  provider = aws.target_region
  cidr_block           = var.cidr_block
  enable_dns_hostnames = true
  enable_dns_support   = true
  tags                 = local.tags
}

# Public subnets
resource "aws_subnet" "public" {
  provider          = aws.target_region
  count             = length(var.public_subnet_cidrs)
  vpc_id            = aws_vpc.this.id
  cidr_block        = var.public_subnet_cidrs[count.index]
  availability_zone = var.availability_zones[count.index]
  tags              = local.tags
}

# Private subnets
resource "aws_subnet" "private" {
  provider          = aws.target_region
  count             = length(var.private_subnet_cidrs)
  vpc_id            = aws_vpc.this.id
  cidr_block        = var.private_subnet_cidrs[count.index]
  availability_zone = var.availability_zones[count.index]
  tags              = local.tags
}

# Internet Gateway
resource "aws_internet_gateway" "this" {
  provider = aws.target_region
  vpc_id   = aws_vpc.this.id
  tags     = local.tags
}

# NAT Gateways
resource "aws_eip" "this" {
  provider = aws.target_region
  count    = length(var.private_subnet_cidrs)
  domain   = "vpc"
  tags     = local.tags
}

resource "aws_nat_gateway" "this" {
  provider          = aws.target_region
  count             = length(var.private_subnet_cidrs)
  connectivity_type = "public"
  allocation_id     = aws_eip.this[count.index].id
  subnet_id         = aws_subnet.public[count.index].id
  depends_on        = [aws_internet_gateway.this]
  tags              = local.tags
}

# Security Groups
resource "aws_security_group" "public" {
  provider    = aws.target_region
  name        = "${var.name_prefix}-public-sg"
  description = "Public security group"
  vpc_id      = aws_vpc.this.id
  tags        = local.tags
}

resource "aws_security_group" "private" {
  provider    = aws.target_region
  name        = "${var.name_prefix}-private-sg"
  description = "Private security group"
  vpc_id      = aws_vpc.this.id
  tags        = local.tags
}

# Security Group Rules
resource "aws_vpc_security_group_ingress_rule" "https" {
  provider          = aws.target_region
  security_group_id = aws_security_group.public.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  description       = "Allow HTTPS inbound"
}

resource "aws_vpc_security_group_egress_rule" "all_out" {
  provider          = aws.target_region
  security_group_id = aws_security_group.public.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
  description       = "Allow all outbound"
}

# Route Tables
resource "aws_route_table" "public" {
  provider = aws.target_region
  vpc_id   = aws_vpc.this.id
  tags     = local.tags
}

resource "aws_route" "public_internet" {
  provider               = aws.target_region
  route_table_id         = aws_route_table.public.id
  destination_cidr_block = "0.0.0.0/0"
  gateway_id             = aws_internet_gateway.this.id
}

resource "aws_route_table" "private" {
  provider = aws.target_region
  count    = length(var.private_subnet_cidrs)
  vpc_id   = aws_vpc.this.id
  tags     = local.tags
}

resource "aws_route" "private_nat" {
  provider               = aws.target_region
  count                  = length(var.private_subnet_cidrs)
  route_table_id         = aws_route_table.private[count.index].id
  destination_cidr_block = "0.0.0.0/0"
  nat_gateway_id         = aws_nat_gateway.this[count.index].id
}

resource "aws_route_table_association" "public" {
  provider       = aws.target_region
  count          = length(var.public_subnet_cidrs)
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

resource "aws_route_table_association" "private" {
  provider       = aws.target_region
  count          = length(var.private_subnet_cidrs)
  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private[count.index].id
}

# Flow Logs
resource "aws_iam_role" "flow_logs" {
  provider = aws.target_region
  name     = "${var.name_prefix}-flow-logs-role"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Allow"
        Action    = "sts:AssumeRole"
        Principal = { Service = "vpc-flow-logs.amazonaws.com" }
      }
    ]
  })
  tags = local.tags
}

resource "aws_iam_role_policy" "flow_logs" {
  provider = aws.target_region
  name     = "${var.name_prefix}-flow-logs-policy"
  role     = aws_iam_role.flow_logs.id
  policy   = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = [
          "logs:CreateLogGroup",
          "logs:CreateLogStream",
          "logs:PutLogEvents",
          "logs:DescribeLogGroups",
          "logs:DescribeLogStreams"
        ]
        Resource = "*"
      }
    ]
  })
}

resource "aws_cloudwatch_log_group" "flow_logs" {
  provider      = aws.target_region
  name          = "/${var.name_prefix}/flow-logs"
  retention_in_days = var.log_retention_days
  kms_key_id    = local.kms_key_arn
  tags          = local.tags
}

resource "aws_flow_log" "this" {
  provider           = aws.target_region
  log_destination_type = "cloud-watch-logs"
  log_destination      = aws_cloudwatch_log_group.flow_logs.arn
  traffic_type         = "ALL"
  iam_role_arn         = aws_iam_role.flow_logs.arn
  vpc_id               = aws_vpc.this.id
  tags                 = local.tags
}
