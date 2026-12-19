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
| 1 | Lun 14/12 | Bucket (OpenTofu, root propio), chart `postgres`, chart `tep-api`, ServiceMonitor, deploy.yml | En revisión (PR #1 del fork); va al upstream en un solo PR junto con los bloques 2 y 3 (`REPASO_bloque3.md` §5) |
| 2 | Mar 15/12 noche | CI/CD con imágenes nuevas; simulador (varias plantas, tiempo acelerado, falla inyectable) + chart | En revisión (PR #2 del fork); sin practicar todavía |
| 3 | Mié 16/12 noche | k6 con ventana TEP y matriz réplicas × concurrencia (`loadtest/tep/`); plantilla del Job de reentrenamiento (CronJob suspendido en `tep-api`); guía de despliegue y apagado (`DEPLOY.md`) | En revisión (rama `infra/bloque-3`, PR #3 del fork); práctica en GKE el sáb 19/12 |
| 4 | Vie 18/12 noche | `loadtest/tep/summarize.py` (tabla CSV/Markdown y gráficos de la matriz); borrador de las secciones de infraestructura del informe (`INFORME_infra.md`); plan del fin de semana (`CHECKLIST_ENTREGA.md`) | En revisión (rama `infra/bloque-4`); se ejecuta el sáb 19 y dom 20/12 |

## Contratos con el resto del grupo

- **Santi (API + entrenamiento):** imagen `tep-api` que escucha en `PORT` (8000 por defecto) y expone `/predict`, `/healthz`, `/metrics`. Lee Postgres de `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD` y el modelo de `MODEL_BUCKET` / `MODEL_VERSION`.
- **Simulador → API (provisorio, falta que Santi lo confirme):** `POST /predict` con `{"plant_id": str, "window": [[52 floats] x 10]}`. Detalle en `simulator/README.md`.
- **Rodri (datos + observabilidad):** sube los datos al bucket `<project>-tep-data`; la API y el simulador ya tienen ServiceMonitor para que Prometheus los lea.
- **Contrato propuesto por Rodri** (`docs/tf/contrato-integracion.md`, rama `feat/tep-evaluacion-observabilidad` del upstream, PR #4): el cuerpo usa `readings` (10 × 52) más `run_id`, `sample_index` y `sample_timestamp`; namespace `tep`, Service con label `app.kubernetes.io/name=tep-api` y puerto `http`. k6 soporta los dos formatos (`--format simulator|contrato`); el simulador sigue con `window` hasta que Santi decida. Falta acordar el namespace (`deploy.yml` usa `default`).
- **Pruebas de carga:** `loadtest/tep/run-matrix.sh` (12 combinaciones con HPA apagado + prueba de HPA), k6 como Job adentro del cluster; resultados en `loadtest/tep/results/<fecha>/`.

## Orden de despliegue

1. Una sola vez, a mano: `tofu apply` en `terraform/envs/tep-data` (crea el bucket). Tiene su propio state: ningún deploy lo toca.
2. `ci.yml` publica las imágenes `simulator` (ya está en las matrices) y `tep-api` / `trainer` (descomentar sus líneas cuando existan las carpetas de Santi).
3. `deploy.yml` con `charts=postgres tep-api simulator`: postgres siempre primero y simulator siempre último, en cualquier orden que se escriban.
4. Observabilidad, verificación, matriz de carga y apagado: `docs/tep/DEPLOY.md`.

## Pasos manuales (solo Juan, con sus credenciales)

1. Crear el bucket con `tofu apply` en `terraform/envs/tep-data`, con tus credenciales (administrador del proyecto).
2. Crear el secret `POSTGRES_PASSWORD` en el repo del grupo.
3. Alerta de presupuesto en Facturación (una sola vez).
