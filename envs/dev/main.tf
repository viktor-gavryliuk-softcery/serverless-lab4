provider "aws" {
  region = "eu-central-1"
}

locals {
  # Прізвище-Імя-Варіант (варіант 2 — зберігання нотаток)
  prefix = "gavryliuk-viktor-02"
}

module "database" {
  source     = "../../modules/dynamodb"
  table_name = "${local.prefix}-notes-table"
}

module "logs_bucket" {
  source      = "../../modules/s3_logs"
  bucket_name = "${local.prefix}-operation-logs"
}

module "backend" {
  source              = "../../modules/lambda"
  function_name       = "${local.prefix}-notes-api"
  source_file         = "${path.root}/../../src/app.py"
  dynamodb_table_arn  = module.database.table_arn
  dynamodb_table_name = module.database.table_name
  log_bucket_arn      = module.logs_bucket.bucket_arn
  log_bucket_name     = module.logs_bucket.bucket_id
}

module "api" {
  source               = "../../modules/api_gateway"
  api_name             = "${local.prefix}-notes-http-api"
  lambda_invoke_arn    = module.backend.invoke_arn
  lambda_function_name = module.backend.function_name
}

output "api_url" {
  description = "Базовий URL HTTP API (додайте шлях /notes, /notes/{id})"
  value       = module.api.api_endpoint
}

output "dynamodb_table" {
  value = module.database.table_name
}

output "logs_bucket" {
  value = module.logs_bucket.bucket_id
}
