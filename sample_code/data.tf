# Core tags from SSM Parameter Store
data "aws_ssm_parameter" "core_tags" {
  provider = aws.target_region
  name     = "/aft/account-request/custom-fields/core_tags"
}

data "aws_kms_alias" "account_kms_key" {
  provider = aws.target_region
  name     = "alias/aft/account_kms_cmk"
}

locals {
  core_tags = jsondecode(data.aws_ssm_parameter.core_tags.insecure_value)
  tags      = merge(local.core_tags, var.tags)

  # use account key as default for encrypting enviornment variables if user does not suppy key arn
  kms_key_arn = var.kms_key_arn == null ? data.aws_kms_alias.account_kms_key.target_key_arn : var.kms_key_arn

  # Service mapping lookup
  service_mapping = {
    sqs      = "sqs"
    dynamodb = "dynamodb"
    kinesis  = "kinesis"
    kafka    = "kafka"
    rds      = "docdb"
  }

  # Extract service type from event source ARN for each mapping
  event_source_services = {
    for k, v in var.event_source_mappings : k => lookup(
      local.service_mapping,
      element(split(":", v.event_source_arn), 2),
      "unknown"
    )
  }

  # Services that support stream-specific parameters
  stream_services = ["kinesis", "dynamodb"]

  org_id_mapping = {
    "PEORG" = "o-7v5wi6qj44"
    "FEDLZ" = "o-9pmnckhvqe"
  }
}
