################################## Lambda Function ##################################
resource "aws_lambda_function" "lambda_function" {
  provider = aws.target_region

  function_name                  = var.function_name
  description                    = var.description
  architectures                  = var.architecture == null ? null : [var.architecture]
  role                           = var.lambda_role
  image_uri                      = var.image_uri
  kms_key_arn                    = length(keys(var.environment_variables)) > 0 ? local.kms_key_arn : null #provide only if environment variables are set
  memory_size                    = var.memory_size
  package_type                   = "Image"
  publish                        = true
  reserved_concurrent_executions = var.reserved_concurrent_executions
  skip_destroy                   = var.skip_destroy
  tags                           = local.tags
  timeout                        = var.timeout

  dynamic "logging_config" {
    for_each = var.logging_config == null ? [] : ["this"]
    content {
      log_group             = try(var.logging_config.log_group, null)
      log_format            = var.logging_config.log_format
      application_log_level = var.logging_config.log_format == "Text" ? null : try(var.logging_config.application_log_level, null)
      system_log_level      = var.logging_config.log_format == "Text" ? null : try(var.logging_config.system_log_level, null)
    }
  }

  dynamic "file_system_config" {
    for_each = var.file_system_config == null ? [] : ["this"]

    content {
      arn              = var.file_system_config.arn
      local_mount_path = var.file_system_config.local_mount_path
    }
  }

  dynamic "image_config" {
    for_each = var.image_config == null ? [] : ["this"]

    content {
      entry_point       = try(var.image_config.entry_point, null)
      command           = try(var.image_config.command, null)
      working_directory = try(var.image_config.working_directory, null)
    }
  }

  ephemeral_storage {
    size = var.ephemeral_storage_size
  }

  dynamic "environment" {
    for_each = length(keys(var.environment_variables)) == 0 ? [] : ["true"]
    content {
      variables = var.environment_variables
    }
  }

  # dynamic "dead_letter_config" {
  #   for_each = var.dead_letter_target_arn == null ? [] : ["this"]
  #   content {
  #     target_arn = var.dead_letter_target_arn
  #   }
  # }

  # X-Ray tracing should be enabled for lambda (checkov finding)
  tracing_config {
    mode = "Active"
  }

  # Lambda must be created inside a VPC (checkov finding)
  vpc_config {
    security_group_ids = var.vpc_config.security_group_ids
    subnet_ids         = var.vpc_config.subnet_ids
  }
}

############################# Lambda alias #######################################

resource "aws_lambda_alias" "lambda_alias" {
  for_each = var.lambda_aliases

  name            = each.value.name
  function_name   = aws_lambda_function.lambda_function.function_name
  function_version = coalesce(each.value.function_version, aws_lambda_function.lambda_function.version)
  description     = each.value.description

  dynamic "routing_config" {
    for_each = length(keys(each.value.routing_config)) > 0 ? [1] : []
    content {
      additional_version_weights = routing_config.value
    }
  }
}

############################# Lambda permission #######################################

resource "aws_lambda_permission" "lambda_permissions" {
  for_each = var.lambda_permissions
  provider = aws.target_region

  function_name = aws_lambda_function.lambda_function.function_name
  qualifier     = coalesce(each.value.qualifier, aws_lambda_function.lambda_function.version)

  function_url_auth_type = each.value.action == "lambda:InvokeFunctionUrl" ? "IAM" : null
  action                 = each.value.action     // e.g., "lambda:InvokeFunction"
  principal              = each.value.principal  // e.g., "sns.amazonaws.com"
  principal_org_id       = each.value.principal_org_id
  source_account         = each.value.source_account // e.g., AWS account ID of the source owner
  source_arn             = each.value.source_arn

  statement_id = each.key

  lifecycle {
    create_before_destroy = true
  }
}

############ Event Source Mapping ############
resource "aws_lambda_event_source_mapping" "this" {
  for_each = var.event_source_mappings
  provider = aws.target_region

  function_name = "${aws_lambda_function.lambda_function.arn}:${coalesce(each.value.qualifier, aws_lambda_function.lambda_function.version)}"
  enabled       = each.value.enabled

  event_source_arn                   = each.value.event_source_arn
  batch_size                         = contains(concat(local.stream_services, ["sqs"]), local.event_source_services[each.key]) ? coalesce(each.value.batch_size, local.event_source_services[each.key] == "sqs" ? 10 : 100) : null
  maximum_batching_window_in_seconds = contains(concat(local.stream_services, ["sqs"]), local.event_source_services[each.key]) ? each.value.maximum_batching_window_in_seconds : null

  maximum_retry_attempts       = contains(local.stream_services, local.event_source_services[each.key]) ? each.value.maximum_retry_attempts : null
  bisect_batch_on_function_error = contains(local.stream_services, local.event_source_services[each.key]) ? each.value.bisect_batch_on_function_error : null
  parallelization_factor       = contains(local.stream_services, local.event_source_services[each.key]) ? coalesce(each.value.parallelization_factor, 1) : null
  maximum_record_age_in_seconds = contains(local.stream_services, local.event_source_services[each.key]) ? each.value.maximum_record_age_in_seconds : null
  tumbling_window_in_seconds   = contains(local.stream_services, local.event_source_services[each.key]) ? each.value.tumbling_window_in_seconds : null

  # Only for stream-based sources and MSK
  starting_position = contains(concat(local.stream_services, ["kafka"]), local.event_source_services[each.key]) ? coalesce(each.value.starting_position, "LATEST") : null

  # Event filtering
  dynamic "filter_criteria" {
    for_each = length(keys(each.value.filter_patterns)) > 0 ? [1] : []
    content {
      dynamic "filter" {
        for_each = each.value.filter_patterns

        content {
          pattern = jsonencode(filter.value)
        }
      }
    }
  }

  kms_key_arn = length(keys(each.value.filter_patterns)) > 0 ? local.kms_key_arn : null

  # For stream failure destination (DynamoDB / Kinesis)
  dynamic "destination_config" {
    for_each = contains(local.stream_services, local.event_source_services[each.key]) && each.value.on_failure_destination_arn != null ? [1] : []
    content {
      on_failure {
        destination_arn = each.value.on_failure_destination_arn
      }
    }
  }

  # For SQS scaling config (only for SQS)
  dynamic "scaling_config" {
    for_each = local.event_source_services[each.key] == "sqs" && each.value.maximum_concurrency != null ? [1] : []
    content {
      maximum_concurrency = each.value.maximum_concurrency
    }
  }

  # For DocumentDB event source
  dynamic "document_db_event_source_config" {
    for_each = local.event_source_services[each.key] == "docdb" ? [1] : []
    content {
      collection_name = each.value.document_db_event_source_config.collection_name
      database_name   = each.value.document_db_event_source_config.database_name
      full_document   = each.value.document_db_event_source_config.full_document
    }
  }

  dynamic "metrics_config" {
    for_each = contains(concat(local.stream_services, ["sqs"]), local.event_source_services[each.key]) && each.value.enable_metrics != null ? (each.value.enable_metrics == true ? [1] : []) : []

    content {
      metrics = ["EventCount"]
    }
  }

  # ----------------------------
  # Tags
  # ----------------------------
  tags = local.tags
}

############ Lambda Function Invoke Config ############

#Configure error handling and destinations for asynchronous Lambda function invocations
resource "aws_lambda_function_event_invoke_config" "lambda_event_invoke_config" {
  for_each = var.event_invoke_config
  provider = aws.target_region

  function_name = aws_lambda_function.lambda_function.function_name

  dynamic "destination_config" {
    for_each = each.value.on_failure_destination_arn != null || each.value.on_success_destination_arn != null ? [1] : [0]

    content {
      dynamic "on_failure" {
        for_each = each.value.on_failure_destination_arn != null ? [1] : []

        content {
          destination = each.value.on_failure_destination_arn
        }
      }

      dynamic "on_success" {
        for_each = each.value.on_success_destination_arn != null ? [1] : []

        content {
          destination = each.value.on_failure_destination_arn
        }
      }
    }
  }

  maximum_event_age_in_seconds = each.value.maximum_event_age_in_seconds
  maximum_retry_attempts       = each.value.maximum_retry_attempts

  qualifier = coalesce(each.value.qualifier, aws_lambda_function.lambda_function.version)
}

############ Lambda Function Recursion Config ############
resource "aws_lambda_function_recursion_config" "lambda_recursion_config" {
  function_name  = aws_lambda_function.lambda_function.function_name
  recursive_loop = var.recursion_config
}
