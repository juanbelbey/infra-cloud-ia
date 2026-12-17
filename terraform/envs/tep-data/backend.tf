# Trabajo final (TEP): el bucket de datos tiene su PROPIO state, separado del
# de dev (cluster, red). Así ningún deploy del cluster puede borrarlo por
# accidente: este root solo se aplica a mano, cuando se decide.
terraform {
  backend "gcs" {
    # bucket = "<project-id>-tfstate"  # viene de backend.hcl (ver backend.hcl.example)
    prefix = "infra-cloud-template/tep-data"
  }
}
