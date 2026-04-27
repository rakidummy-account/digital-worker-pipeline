output "lambda_function" {
  description = "Attributes of the lambda function"
  value       = aws_lambda_function.lambda_function
}

output "lambda_aliases" {
  description = "Attributes of the lambda aliases"
  value       = aws_lambda_alias.lambda_alias
}
