# Bitácora de Juan — avance real del rol de infraestructura

Registro de lo que Juan hizo en cada sesión, para que los bloques nocturnos
ajusten el plan a su avance real (no al previsto).

| Fecha | Sesión | Qué hizo | Qué quedó pendiente |
|---|---|---|---|
| Lun 14/12 | — | Creó el fork, le dio acceso a Claude y lo clonó en `~/diplo/infra-cloud-ia` (WSL). | — |
| Mar 15/12 | Cortada (cansancio) | `make doctor`: falló solo Docker (Docker Desktop apagado). | Toda la práctica del bloque 1. |
| Mié 16/12 | Lectura | Leyó `REPASO_bloque1.md` completo. `make doctor` todo OK con Docker Desktop prendido. No corrió la práctica. | Práctica del bloque 1 (4.2 Postgres en k3d, 5 bucket). No revisó el bloque 2. |
| Sáb 19/12 | Sesión A (guiada) | Recreó el cluster k3d (borró el viejo de los labs). `helm lint`/`template` del chart postgres (identificó Secret, 2 Services, StatefulSet). Instaló Postgres en k3d, guardó un dato, borró el pod y comprobó que el dato sigue (PVC). Aprendió `kubectl rollout restart` vs `delete pod`. **Creó el bucket `gs://diploia-511219-tep-data`** con `tofu plan`/`apply` en `envs/tep-data` (2 added). No hay clusters GKE prendidos. | API de prueba (4.3) y limpieza de k3d. Revisar bloque 2 y PR #4 de Rodri. |

## Estado del grupo (upstream, 16/12)

- Todavía no hay carpeta `tep-api` (API de Santi) en `Rodzilla92/infra-cloud-ia`: seguir probando con la imagen `model` del lab 8.
- Se mergeó el PR #3 del upstream (guía de contribución).
- 19/12: Rodri tiene abierto el PR #4 (`feat/tep-evaluacion-observabilidad`): paquete `tep/tep_eval` que entrena y exporta el modelo, contrato de integración (`docs/tf/contrato-integracion.md`), dashboard, alertas y ServiceMonitor en `observability/tep/`. Santi sigue sin subir nada.

## Plan ajustado (19/12): el grupo pide prórroga, entrega objetivo mié 23/12

Prioridad: que Juan entienda cada pieza antes de llevarla al upstream. Sesiones guiadas de 1,5 h; sin más bloques automáticos grandes.

| Sesión | Cuándo | Contenido |
|---|---|---|
| A | Sáb 19 | Postgres en k3d + bucket (hecha) |
| B | Dom 20 | Simulador en local; leer y revisar el PR #4 de Rodri (contrato de la API, `tep_eval`) |
| C | Lun 21 | API mínima juntos (si el grupo acuerda cubrir a Santi) + primer despliegue en GKE |
| D | Mar 22 | Matriz de carga (12 combinaciones) y HPA en GKE |
| E | Mié 23 | Informe, PRs al upstream, entrega y apagado |

Pendientes de alineación con Rodri (PR #4 del upstream): el simulador debe usar su contrato (`readings` 10×52, `plant_id`, `run_id`, `sample_index`, `sample_timestamp`), la API va en el namespace `tep`, y queda un solo ServiceMonitor (el suyo).
