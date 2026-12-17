variable "name" {
  description = "Nombre global del bucket (único en todo GCS), por ejemplo <project_id>-tep-data."
  type        = string
}

variable "location" {
  description = "Región del bucket. Conviene la misma que el cluster para no pagar tráfico entre regiones."
  type        = string
}

# false por defecto: borrar datos tiene que ser una decisión explícita.
variable "force_destroy" {
  description = "Si es true, destroy borra el bucket aunque tenga objetos."
  type        = bool
  default     = false
}

variable "object_admin_members" {
  description = "Miembros IAM con roles/storage.objectAdmin, por ejemplo serviceAccount:<email>."
  type        = list(string)
  default     = []
}

variable "labels" {
  description = "Etiquetas del bucket."
  type        = map(string)
  default     = {}
}
