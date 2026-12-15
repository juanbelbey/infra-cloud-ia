variable "project_id" {
  description = "GCP project id. No default on purpose: never hardcode it."
  type        = string
}

variable "region" {
  description = "GCP region. The course uses us-central1 (Iowa) everywhere."
  type        = string
  default     = "us-central1"
}

variable "zone" {
  description = "GCP zone inside the region."
  type        = string
  default     = "us-central1-a"
}

variable "servicio_patron_image" {
  description = "Image the VM runs, e.g. <region>-docker.pkg.dev/PROJECT_ID/infra-cloud-template/app:v1 (class 3 onward). Empty = class 2: the VM serves nginx on port 80."
  type        = string
  default     = ""
}

variable "app_port" {
  type    = number
  default = 8080
}

variable "app_source_ranges" {
  description = "Source ranges allowed on app_port (firewall rule allow-app). Narrow it, e.g. [\"<your-ip>/32\"], for anything like an Anvil RPC."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "enable_artifact_registry" {
  description = "Create the Artifact Registry repository infra-cloud-template. ONE env per project creates it (dev by default); a second one would fail with 409 already exists."
  type        = bool
  default     = true
}

variable "enable_vm" {
  description = "Create the VM + data disk of classes 1-2."
  type        = bool
  default     = true
}

variable "enable_gke" {
  description = "Create the GKE cluster (class 5 onward). It costs money while it exists: turn it off after class (enable_gke = false + apply)."
  type        = bool
  default     = false
}

variable "spot" {
  description = "Run the VM as Spot (much cheaper, GCP may stop it). Default: on in dev."
  type        = bool
  default     = true
}

variable "nginx_title" {
  description = "Class 2: title of the nginx page (only used while servicio_patron_image is empty)."
  type        = string
  default     = "Probando nginx para servir un sitio web"
}

variable "enable_tep_bucket" {
  description = "Trabajo final: crear el bucket <project_id>-tep-data para datos y versiones del modelo. Apagado por defecto para que el deploy del lab 8 siga igual; deploy.yml lo prende con el input tep_bucket. Requiere que la cuenta de deploy tenga roles/storage.admin."
  type        = bool
  default     = false
}
