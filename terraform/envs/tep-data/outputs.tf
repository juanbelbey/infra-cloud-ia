output "tep_bucket" {
  description = "Bucket de datos y versiones del modelo (gs://...)."
  value       = module.tep_bucket.url
}
