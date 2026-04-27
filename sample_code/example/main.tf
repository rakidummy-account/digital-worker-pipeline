## The below example deploys a lambda function, along with an alias. It also integrates services like
## SQS, EventBridge and S3 with the function. For SQS integration we use the event_source_mappings variable
## (which uses the aws_lambda_event_source_mapping resource under the hood).
## For EventBridge and S3, we apply resource policy (using lambda_permissions variable) to the lambda function that allows
## EventBridge and S3 service principals to invoke the function and the function (or function alias) ARN is passed as target
## to the respective service's resources.

## Demo lambda function
module "lambda" {
  source  = "localterraform.com/SSC/lambda/aws"
  version = "0.1.1"
  # source = "../../"

  providers = {
    aws.target_region = aws.region1
  }

  #required
  function_name = "test-function-01"
  lambda_role   = module.lambda_role.arn
  image_uri     = "715841342533.dkr.ecr.us-east-1.amazonaws.com/e605110/lambda:latest"

  vpc_config = {
    subnet_ids         = ["subnet-04b082ea0ac3b6ec5", "subnet-0da3f915d7d687c4f"]
    security_group_ids = [module.lambda_security_group.security_group_outputs_id]
  }

  #optional
  memory_size = 512
  timeout     = 60

  environment_variables = {
    ENV_NAME = "DEV"
  }

  logging_config = {
    log_format            = "JSON"
    application_log_level = "INFO"
    system_log_level      = "INFO"
  }

  # Aliases
  lambda_aliases = {
    "main" = {
      name        = "main"
      description = "main alias of the lambda function. points to latest published version"
      #function_version = "5" #if not provided, will point to latest published version
    }
  }

  # SQS event source mapping
  event_source_mappings = {
    "sqs-event-source" = {
      event_source_arn = module.lambda_sqs_event_source.sqs_arn
      qualifier        = "main" #points to alias. if not provided will point to latest published version

      batch_size                         = 1
      maximum_batching_window_in_seconds = 0
      maximum_concurreny                 = 5

      enable_metrics = true

      filter_patterns = {
        "requst-code" = {
          "body" = {
            "RequestCode" = ["BBBB"]
          }
        }
      }
    }
  }

  ## Allow eventbridge service principal to invoke lambda (resource policy)
  lambda_permissions = {
    "eventbridge-service" = {
      action     = "lambda:InvokeFunction"
      principal  = "events.amazonaws.com"
      source_arn = aws_cloudwatch_event_rule.lambda_trigger.arn # ARN of EventBridge rule
      qualifier  = "main" #points to alias. if not provided will point to latest published version
    }
    "s3-serivce" = {
      action     = "lambda:InvokeFunction"
      principal  = "s3.amazonaws.com"
      source_arn = "arn:aws:s3:::stt-demo-1211" # ARN of S3 bucket
      qualifier  = "main"
    }
  }

  # destination configuration (for asynchronous event invocations)
  event_invoke_config = {
    "main" = {
      on_failure_destination_arn = module.lambda_sqs_dead_letter_queue.sqs_arn

      maximum_retry_attempts = 1

      qualifier = "main" #points to alias. if not provided will point to latest published version
    }
  }

  # lambda recursion configuration
  # Allow or Terminate recursive loops. Defaults to Terminate.
  # recursion_config = "Allow"
}

## Supporting resources
# SQS queue event source
module "lambda_sqs_event_source" {
  source  = "localterraform.com/SSC/standard-sqs/aws"
  version = "1.0.0"

  queue_name                 = "test-function-01-event-source-queue"
  visibility_timeout_seconds = 120
  kms_master_key_id          = data.aws_kms_alias.account_kms_key.target_key_arn

  providers = {
    aws.target_region = aws.region1
  }
}

# SQS dead letter queue
module "lambda_sqs_dead_letter_queue" {
  source  = "localterraform.com/SSC/standard-sqs/aws"
  version = "1.0.0"

  queue_name        = "test-function-01-dead-letter-queue"
  kms_master_key_id = data.aws_kms_alias.account_kms_key.target_key_arn

  providers = {
    aws.target_region = aws.region1
  }
}

# Eventbridge scheduled event rule and target
resource "aws_cloudwatch_event_rule" "lambda_trigger" {
  provider = aws.region1

  name        = "test-function-01-scheduled-trigger"
  description = "Scheduled event trigger for test-function-01 lambda"

  schedule_expression = "rate(1 day)"

  tags = local.core_tags
}

resource "aws_cloudwatch_event_target" "exemption_reader" {
  provider = aws.region1

  rule      = aws_cloudwatch_event_rule.lambda_trigger.name
  arn       = module.lambda.lambda_aliases["main"].arn
  target_id = "test-function-01-target"
}

# S3 bucket with lambda as bucket notification target
module "s3_bucket" {
  source    = "localterraform.com/SSC/s3/aws"
  version   = "1.0.2"
  providers = {
    aws.target_region = aws.region1
  }

  bucket_name                 = "stt-demo-1211"
  bucket_policy               = "{}"
  kms_key_id                  = data.aws_kms_alias.account_kms_key.target_key_arn
  enable_bucket_notifications = true
  bucket_notification_config  = {
    eventbridge = false
    lambdas = [
      {
        function_arn = module.lambda.lambda_aliases["main"].arn
        id           = "lambda-notification-demo"
        events       = ["s3:ObjectCreated:*"]
      }
    ]
  }

  depends_on = [module.lambda]
}

# Lambda execution policy and role
data "aws_iam_policy_document" "lambda_role_policy" {
  statement {
    effect  = "Allow"
    actions = [
      "logs:CreateLogGroup",
      "logs:CreateLogStream",
      "logs:PutLogEvents"
    ]
    resources = ["arn:aws:logs:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:log-group:*"]
  }
  statement {
    effect  = "Allow"
    actions = [
      "ec2:DescribeNetworkInterfaces"
    ]
    resources = ["*"]
  }
  statement {
    effect  = "Allow"
    actions = [
      "ec2:CreateNetworkInterface",
      "ec2:DescribeNetworkInterfaces",
      "ec2:DescribeSubnets",
      "ec2:DeleteNetworkInterface",
      "ec2:AssignPrivateIpAddresses",
      "ec2:UnassignPrivateIpAddresses"
    ]
    resources = ["arn:aws:ec2:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:*"]
  }
  statement {
    effect  = "Allow"
    actions = [
      "xray:PutTraceSegments",
      "xray:PutTelemetryRecords"
    ]
    resources = ["*"]
  }
  statement {
    effect  = "Allow"
    actions = [
      "kms:GenerateDataKey",
      "kms:Decrypt"
    ]
    resources = [data.aws_kms_alias.account_kms_key.target_key_arn]
  }
  statement {
    effect  = "Allow"
    actions = [
      "sqs:ReceiveMessage",
      "sqs:DeleteMessage",
      "sqs:GetQueueAttributes"
    ]
    resources = [module.lambda_sqs_event_source.sqs_arn]
  }
  statement {
    effect  = "Allow"
    actions = [
      "sqs:SendMessage"
    ]
    resources = [module.lambda_sqs_dead_letter_queue.sqs_arn]
  }
}

module "lambda_role_policy" {
  source  = "localterraform.com/SSC/workload_iam_policy/aws"
  version = "1.0.1"

  policy_name        = "test-function-01-lambda-role-policy"
  policy_description = "IAM policy for lambda function execution role"

  policy_document = data.aws_iam_policy_document.lambda_role_policy.json

  providers = {
    aws.target_region = aws.region1
  }
}

module "lambda_role" {
  source  = "localterraform.com/SSC/workload_iam_role/aws"
  version = "1.0.2"

  role_name        = "test-function-01-lambda-role"
  role_description = "IAM role for lambda function"

  trusted_services = [
    "lambda.amazonaws.com"
  ]

  managed_policy_arns = [
    module.lambda_role_policy.arn
  ]

  providers = {
    aws.target_region = aws.region1
  }
}

# Lambda security group
module "lambda_security_group" {
  source  = "localterraform.com/SSC/security_group/aws"
  version = "1.0.2"

  providers = {
    aws.target_region = aws.region1
  }

  vpc_id                        = "vpc-030aad2e12cd8fdfc"
  application_short_name        = "test-function-01"
  aws_service_code              = "lambda"
  description                   = "Security group for test-function-01 lambda"
  current_account_org_type_code = "wkl"
  revoke_rules_on_delete        = true

  tags = {}

  ingress_rules = {}

  egress_rules = {
    "https_egress" = {
      description = "Allow outbound HTTPS traffic"
      from_port   = 443
      to_port     = 443
      ip_protocol = "tcp"
      egress_self = false
      cidr_ipv4   = ["0.0.0.0/0"]
    }
    "http_egress" = {
      description = "Allow outbound HTTP traffic"
      from_port   = 80
      to_port     = 80
      ip_protocol = "tcp"
      egress_self = false
      cidr_ipv4   = ["0.0.0.0/0"]
    }
  }
}
