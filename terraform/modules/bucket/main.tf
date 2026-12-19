# Trabajo final (TEP): bucket para los datos de entrenamiento y las versiones
# del modelo. El Job de reentrenamiento escribe acá cada versión
# (vAAAAMMDD_HHMMSS/model.joblib + metadata.json) y la API lee la activa.
#
# Acceso uniforme a nivel bucket (sin ACL por objeto): los permisos se dan
# solo con IAM, como en el resto del curso.

resource "google_storage_bucket" "this" {
  name     = var.name
  location = var.location

  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  # En false (el valor por defecto), `tofu destroy` falla si el bucket
  # tiene objetos: para borrarlo hay que vaciarlo antes, a propósito.
  force_destroy = var.force_destroy

  # Conserva versiones anteriores de un objeto que se pisa por error
  # (por ejemplo, un model.joblib subido dos veces con el mismo nombre).
  versioning {
    enabled = true
  }

  # Las versiones viejas de objetos pisados se borran a los 30 días.
  lifecycle_rule {
    condition {
      days_since_noncurrent_time = 30
    }
    action {
      type = "Delete"
    }
  }

  labels = var.labels
}

# Quién puede leer y escribir objetos del bucket (no administrarlo).
resource "google_storage_bucket_iam_member" "object_admins" {
  for_each = toset(var.object_admin_members)

  bucket = google_storage_bucket.this.name
  role   = "roles/storage.objectAdmin"
  member = each.value
}
