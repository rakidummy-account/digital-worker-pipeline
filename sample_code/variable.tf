################################## Lambda Function ##################################

variable "function_name" {
  description = "A unique name for your Lambda Function"
  type        = string
}

variable "description" {
  description = "Description of your Lambda Function (or Layer)"
  type        = string
  default     = null
}

variable "architecture" {
  description = "Instruction set architecture for your Lambda function. Valid values are x86_64 and arm_64. Default is x86_64"
  type        = string
  default     = null

  validation {
    condition     = var.architecture == null ? true : contains(["x86_64", "arm64"], var.architecture)
    error_message = "Valid values are x86_64 and arm_64"
  }
}

variable "lambda_role" {
  description = " IAM role ARN attached to the Lambda Function. This governs both who / what can invoke your Lambda Function, as well as what resources our Lambda Function has access to. See Lambda Permission Model fo"
  type        = string
}

variable "image_uri" {
  description = "The ECR image URI containing the function's deployment package."
  type        = string
}

variable "kms_key_arn" {
  description = "The ARN of KMS key to used to encrypt environment variables & filter criteria. By default the account KMS key is used."
  type        = string
  default     = null
}

variable "memory_size" {
  description = "Amount of memory in MB your Lambda Function can use at runtime. Valid value between 128 MB to 10,240 MB (10 GB), in 1 MB increments."
  type        = number
  default     = 128

  validation {
    condition     = var.memory_size >= 128 && var.memory_size <= 10240
    error_message = "Valid value between 128 MB to 10,240 MB (10 GB), in 1 MB increments."
  }
}

variable "reserved_concurrent_executions" {
  description = "The amount of reserved concurrent executions for this Lambda Function. A value of 0 disables Lambda Function from being triggered and -1 removes any concurrency limitations. Defaults to Unreserved Co"
  type        = number
  default     = -1
}

variable "skip_destroy" {
  description = "Set to true if you do not wish the function to be deleted at destroy time, and instead just remove the function from the Terraform state. Useful for Lambda@Edge functions attached to CloudFront distr"
  type        = bool
  default     = null
}

variable "tags" {
  description = "A map of tags to assign to resources."
  type        = map(string)
  default     = {}
}

variable "timeout" {
  description = "The amount of time your Lambda Function has to run in seconds. Valid value between 1 and 900 (15 minutes)"
  type        = number
  default     = 3

  validation {
    condition     = var.timeout >= 1 && var.timeout <= 900
    error_message = "Valid value between 1 and 900 (15 minutes)"
  }
}

variable "file_system_config" {
  description = "Connection settings for an EFS file system"
  type = object({
    arn              = string
    local_mount_path = string
  })
  default = null
}

variable "image_config" {
  description = "Container image configuration value that override the values in the container image Docker file"
  type = object({
    entry_point       = optional(list(string))
    command           = optional(list(string))
    working_directory = optional(string)
  })
  default = null
}

variable "ephemeral_storage_size" {
  description = "Amount of ephemeral storage (/tmp) in MB your Lambda Function can use at runtime. Valid value between 512 MB to 10,240 MB (10 GB)."
  type        = number
  default     = 512

  validation {
    condition     = var.ephemeral_storage_size >= 512 && var.ephemeral_storage_size <= 10240
    error_message = "Valid valud between 512 MB and 10240 MB (10 GB)"
  }
}

variable "environment_variables" {
  description = "A map that defines environment variables for the Lambda Function."
  type        = map(string)
  default     = {}
}

# variable "dead_letter_target_arn" {
#   description = "The ARN of an SNS topic or SQS queue to notify when an invocation fails."
#   type        = string
#   default     = null
# }

variable "vpc_config" {
  description = "Network settings for lambda function. Allows access to AWS resources in a VPC"
  type = object({
    security_group_ids = list(string)
    subnet_ids         = list(string)
  })

  validation {
    condition     = length(var.vpc_config.security_group_ids) > 0
    error_message = "Must provide at least one security group id"
  }

  validation {
    condition     = length(var.vpc_config.subnet_ids) > 0
    error_message = "Must provide at least one subnet id"
  }

}

variable "logging_config" {
  description = "Advanced logging settings"
  type = object({
    application_log_level = optional(string)
    log_format            = string
    log_group             = optional(string)
    system_log_level      = optional(string)
  })
  default = null

  validation {
    condition     = var.logging_config == null ? true : contains(["Text", "JSON"], var.logging_config.log_format)
    error_message = "Log format must be one of Text or JSON"
  }
}

############################# Lambda recursive config #######################################
variable "recursion_config" {
  description = "Lambda function recursion configuration. Valid values are Allow or Terminate. Defaults to Terminate."
  type        = string
  default     = "Terminate"

  validation {
    condition     = contains(["Allow","Terminate"], var.recursion_config)
    error_message = "Valid values are Allow or Terminate."
  }
}

############################# Lambda alias #######################################

variable "lambda_aliases" {
  description = "Map of lambda function alias configuration"
  type = map(object({
    name             = string
    description      = optional(string)
    function_version = optional(string)
    routing_config   = optional(map(number), {})
  }))
  default = {}
}

############################# Lambda permission #######################################

variable "lambda_permissions" {
  description = "Map of permissions granted to external source (like EventBridge Rule, SNS, or S3) to access the lambda function"
  type = map(object({
    action           = string
    principal        = string
    source_account   = optional(string)
    source_arn       = optional(string)
    principal_org_id = optional(string)
    qualifier        = optional(string)
  }))
  default = {}

  validation {
    condition     = alltrue([for k, v in var.lambda_permissions : v.principal_org_id == null ? true : contains(values(local.org_id_mapping), v.principal_org_id)])
    error_message = "Principal Org Id must belong to one of PEORG or FEDLZ"
  }
}

############################# Lambda event source mapping #######################################

variable "event_source_mappings" {
  description = "Map of event source mappings for the Lambda function"
  type = map(object({
    event_source_arn               = string
    qualifier                      = optional(string)
    enabled                        = optional(bool, true)
    batch_size                     = optional(number)
    bisect_batch_on_function_error = optional(bool, false)
    filter_patterns                = optional(map(any), {})
    maximum_batching_window_in_seconds = optional(number)
    maximum_retry_attempts         = optional(number, -1)
    maximum_record_age_in_seconds  = optional(number, -1)
    maximum_concurrency            = optional(number)
    enable_metrics                 = optional(bool)
    on_failure_destination_arn     = optional(string)
    parallelization_factor         = optional(number)
    starting_position              = optional(string)
    tumbling_window_in_seconds     = optional(number)
    document_db_event_source_config = optional(object({
      database_name   = string
      collection_name = optional(string)
      full_document   = optional(string, "Default")
    }))
  }))
  default = {}

  validation {
    condition     = alltrue([for k, v in var.event_source_mappings : v.document_db_event_source_config == null ? true : contains(["UpdateLookup", "Default"], v.document_db_event_source_config)])
    error_message = "Valid values for full_document: \"UpdateLookup\", \"Default\""
  }

  validation {
    condition     = alltrue([for k, v in var.event_source_mappings : v.maximum_record_age_in_seconds == -1 ? true : v.maximum_record_age_in_seconds >= 60 && v.maximum_record_age_in_seconds <= 604800])
    error_message = "Maximum record age in seconds must be between 60 and 604800"
  }

  validation {
    condition     = alltrue([for k, v in var.event_source_mappings : v.maximum_retry_attempts >= -1 && v.maximum_retry_attempts <= 10000])
    error_message = "Maximum retry attempts must be between -1 (forever) and 10000"
  }

  validation {
    condition     = alltrue([for k, v in var.event_source_mappings : v.tumbling_window_in_seconds == null ? true : v.tumbling_window_in_seconds >= 1 && v.tumbling_window_in_seconds <= 900])
    error_message = "Tumbling window in seconds must be between 1 and 900"
  }
}

############################# Lambda event invoke config #######################################

variable "event_invoke_config" {
  description = "Configure error handling and destinations for asynchornous Lambda function invocations"
  type = map(object({
    on_failure_destination_arn  = optional(string)
    on_success_destination_arn  = optional(string)
    maximum_event_age_in_seconds = optional(number)
    maximum_retry_attempts      = optional(number)
    qualifier                   = optional(string)
  }))
  default = {}

  validation {
    condition     = length(keys(var.event_invoke_config)) < 2 ? true : alltrue([for k, v in var.event_invoke_config : v.qualifier != null ])
    error_message = "If more than one object is provided in the map, qualifier must be specified"
  }

  validation {
    condition     = length(keys(var.event_invoke_config)) < 1 ? true : alltrue([for k, v in var.event_invoke_config : (v.maximum_event_age_in_seconds == null ? true : v.maximum_event_age_in_seconds >= 60 && v.maximum_event_age_in_seconds <= 21600)])
    error_message = "Maximum event age (in seconds) must be between 60 and 21600 (6 hours)"
  }

  validation {
    condition     = length(keys(var.event_invoke_config)) < 1 ? true : alltrue([for k, v in var.event_invoke_config : (v.maximum_retry_attempts == null ? true : v.maximum_retry_attempts >= 0 && v.maximum_retry_attempts <= 2)])
    error_message = "Maximum retry events must be between 0 and 2"
  }
}
