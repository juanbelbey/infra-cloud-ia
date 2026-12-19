# Plan de infraestructura — Trabajo final Curso 2 (rol de Juan)

Rol: **infraestructura, simulador y pruebas de carga**.
Repo del grupo: `Rodzilla92/infra-cloud-ia` (upstream). Se trabaja en el fork
`juanbelbey/infra-cloud-ia` (origin) y se abre el PR al upstream después de la
revisión de Juan. Entrega: **domingo 20/12/2026**.

## Qué reutilizamos del lab 8 y qué es nuevo

| Pieza | Ya estaba (lab 8) | Nuevo para el trabajo |
|---|---|---|
| OpenTofu | Módulos network, gke, artifact-registry; env `dev` | Módulo `bucket` y root aparte `envs/tep-data` (bucket `<project>-tep-data`, permisos para los nodos) |
| Helm | Chart `model` (Deployment + HPA), patrón StatefulSet en `servicio-patron` | Charts `postgres` (StatefulSet + PVC) y `tep-api` (Deployment + HPA) |
| CI/CD | `ci.yml` (test, build, publish con OIDC), `deploy.yml` (tofu + helm) | Sumar imágenes `tep-api`, `trainer`, `simulator`; deploy de `postgres` con secret |
| Observabilidad | kube-prometheus-stack, Loki, ServiceMonitors | ServiceMonitor de `tep-api` (la alerta y el tablero son de Rodri) |
| Carga | `loadtest/k6-script.js`, `k6-job.yaml`, HPA probado | Pedido con ventana TEP y las 12 combinaciones de la consigna |
| Simulador | — | Todo nuevo |

## Bloques

| Bloque | Cuándo | Contenido | Estado |
|---|---|---|---|
| 1 | Lun 14/12 | Bucket (OpenTofu, root propio), chart `postgres`, chart `tep-api`, ServiceMonitor, deploy.yml | En revisión (PR #1 del fork); PR al upstream el mié 16/12 |
| 2 | Mar 15/12 noche | CI/CD con imágenes nuevas; simulador (varias plantas, tiempo acelerado, falla inyectable) + chart | En revisión (rama `infra/bloque-2`); repaso el mié 16/12 |
| 3 | Mié 16/12 noche | k6 con ventana TEP y matriz réplicas × concurrencia; plantilla del Job de reentrenamiento; guía de despliegue y apagado | Pendiente |
| 4 | Vie 18/12 noche | Script para juntar resultados; borrador de la sección "arquitectura real" del informe | Pendiente |

## Contratos con el resto del grupo

- **Santi (API + entrenamiento):** imagen `tep-api` que escucha en `PORT` (8000 por defecto) y expone `/predict`, `/healthz`, `/metrics`. Lee Postgres de `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD` y el modelo de `MODEL_BUCKET` / `MODEL_VERSION`.
- **Simulador → API (provisorio, falta que Santi lo confirme):** `POST /predict` con `{"plant_id": str, "window": [[52 floats] x 10]}`. Detalle en `simulator/README.md`.
- **Rodri (datos + observabilidad):** sube los datos al bucket `<project>-tep-data`; la API y el simulador ya tienen ServiceMonitor para que Prometheus los lea.

## Orden de despliegue

1. Una sola vez, a mano: `tofu apply` en `terraform/envs/tep-data` (crea el bucket). Tiene su propio state: ningún deploy lo toca.
2. `ci.yml` publica las imágenes `simulator` (ya está en las matrices) y `tep-api` / `trainer` (descomentar sus líneas cuando existan las carpetas de Santi).
3. `deploy.yml` con `charts=postgres tep-api simulator`: postgres siempre primero y simulator siempre último, en cualquier orden que se escriban.

## Pasos manuales (solo Juan, con sus credenciales)

1. Crear el bucket con `tofu apply` en `terraform/envs/tep-data`, con tus credenciales (administrador del proyecto).
2. Crear el secret `POSTGRES_PASSWORD` en el repo del grupo.
3. Alerta de presupuesto en Facturación (una sola vez).
