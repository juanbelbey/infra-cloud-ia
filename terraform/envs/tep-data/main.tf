# Trabajo final (TEP): bucket para los datos de entrenamiento y las versiones
# del modelo (vAAAAMMDD_HHMMSS/model.joblib + metadata.json).
#
# Por qué un root aparte y no dentro de envs/dev:
# - deploy.yml aplica envs/dev en cada despliegue. Si el bucket viviera ahí,
#   un cambio de interruptor podía borrarlo con todos los modelos adentro.
# - Lo aplica a mano alguien con permisos de administrador del proyecto, una
#   sola vez; la cuenta de deploy no necesita poder crear buckets.
#
# Uso (desde esta carpeta):
#   tofu init -backend-config="bucket=$PROJECT_ID-tfstate"
#   tofu plan  -var project_id=$PROJECT_ID
#   tofu apply -var project_id=$PROJECT_ID

terraform {
  required_version = ">= 1.6"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

# Los nodos de GKE corren con la cuenta de servicio por defecto de Compute
# Engine (scope cloud-platform, ver modules/gke). Le damos objectAdmin SOLO
# sobre este bucket, así los pods (API, Job de reentrenamiento, simulador)
# leen y escriben sin claves JSON. En producción se usaría Workload Identity,
# con una cuenta por servicio.
data "google_compute_default_service_account" "default" {}

module "tep_bucket" {
  source = "../../modules/bucket"

  name     = "${var.project_id}-tep-data"
  location = var.region

  # El bucket guarda datos y modelos: destroy falla si tiene objetos.
  # Para borrarlo de verdad, vaciarlo primero (gcloud storage rm -r gs://...).
  force_destroy = false

  object_admin_members = [
    "serviceAccount:${data.google_compute_default_service_account.default.email}",
  ]

  labels = {
    managed_by = "opentofu"
    proyecto   = "tep"
  }
}
