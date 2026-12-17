variable "project_id" {
  description = "ID del proyecto de GCP."
  type        = string
}

variable "region" {
  description = "Región del bucket; la misma que el cluster (us-central1)."
  type        = string
  default     = "us-central1"
}
