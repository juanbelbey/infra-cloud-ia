# Reglas para los bloques automáticos (rol de infraestructura de Juan)

Estas reglas las sigue el agente que construye cada bloque por la noche.

## Repos y ramas
- Trabajar SOLO en el fork `juanbelbey/infra-cloud-ia`. Nunca empujar al upstream `Rodzilla92/infra-cloud-ia`.
- Una rama por bloque: `infra/bloque-N`, creada desde el bloque anterior si todavía no se mergeó en `main`.
- Abrir un PR **dentro del fork** (`infra/bloque-N` → `main` del fork) para que Copilot lo revise. No mergear nunca.
- Commits a nombre de Juan Belbey. Nada que mencione agentes ni IA en código, commits o docs.

## Antes de escribir
- Leer `docs/tep/PLAN_INFRA.md`, este archivo, el último `docs/tep/REPASO_bloqueN.md` y los comentarios de Juan y de Copilot en los PR anteriores del fork. Aplicar primero lo que Juan pidió.

## Cómo construir
- Reutilizar lo del lab 8 antes de escribir algo nuevo (charts, workflows, módulos).
- Ningún secreto en el repo: claves por `--set` desde secrets de GitHub o Secrets de Kubernetes.
- Comentarios en castellano, cortos, que expliquen el porqué.
- Verificar lo verificable: `tofu fmt`, YAML válido, `bash -n`, tests de Python. Lo que no se pueda correr acá (helm lint, tofu validate, apply) va como paso en el repaso.

## Revisión
- Lanzar un revisor independiente con `docs/tep/CHECKLIST.md`; corregir todo lo bloqueante e importante.

## Para Juan
- Cada bloque deja `docs/tep/REPASO_bloqueN.md`: de alto nivel a específico, conceptos, preguntas de active recall con respuestas plegadas (`<details>`), práctica a mano de ~90 min y comandos que tiene que poder explicar. Priorizar lo que menos conoce: OpenTofu, Kubernetes (Helm, StatefulSet, PVC, HPA), OIDC.
- Avisar a Juan con un mensaje corto en castellano con el link al PR.
