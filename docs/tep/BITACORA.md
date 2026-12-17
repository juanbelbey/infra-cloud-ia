# Bitácora de Juan — avance real del rol de infraestructura

Registro de lo que Juan hizo en cada sesión, para que los bloques nocturnos
ajusten el plan a su avance real (no al previsto).

| Fecha | Sesión | Qué hizo | Qué quedó pendiente |
|---|---|---|---|
| Lun 14/12 | — | Creó el fork, le dio acceso a Claude y lo clonó en `~/diplo/infra-cloud-ia` (WSL). | — |
| Mar 15/12 | Cortada (cansancio) | `make doctor`: falló solo Docker (Docker Desktop apagado). | Toda la práctica del bloque 1. |
| Mié 16/12 | Lectura | Leyó `REPASO_bloque1.md` completo. `make doctor` todo OK con Docker Desktop prendido. No corrió la práctica. | Práctica del bloque 1 (4.2 Postgres en k3d, 5 bucket). No revisó el bloque 2. |

## Estado del grupo (upstream, 16/12)

- Todavía no hay carpeta `tep-api` (API de Santi) en `Rodzilla92/infra-cloud-ia`: seguir probando con la imagen `model` del lab 8.
- Se mergeó el PR #3 del upstream (guía de contribución).

## Plan ajustado

- Próxima sesión de Juan: práctica corta del bloque 1 (Postgres en k3d + crear el bucket) y abrir el PR del bloque 1 al upstream.
- Sábado 19/12: doble jornada (despliegue en GKE, simulador, pruebas de carga).
- Domingo 20/12: informe, entrega y apagado.
