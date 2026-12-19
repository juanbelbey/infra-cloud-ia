# Checklist de entrega — sábado 19 y domingo 20/12

Todo en orden, de arriba abajo. Cada paso dice el comando y qué tenés que ver.
El detalle de cada paso de GKE está en `docs/tep/DEPLOY.md` (citado como §N).

**Lo que más riesgo tiene es el paso 1** (el PR al upstream necesita la
revisión de otro integrante antes de poder desplegar): hacelo apenas empieces
el sábado y avisá en el grupo.

Estado de partida (al viernes 18/12 a la noche):
- Upstream `Rodzilla92/infra-cloud-ia`: no tiene todavía nada de la infra TEP
  ni la carpeta `tep-api/` de Santi. Rodri tiene su rama
  `feat/tep-evaluacion-observabilidad` (PR #4) sin cambios desde el 13/12.
- Fork: `infra/bloque-4` contiene los bloques 1 a 4 (PR #4 del fork).
- Nada creado en GCP para el trabajo (ni bucket ni cluster), salvo lo de los labs.

---

## Sábado 19/12

### 1. PR de la infra al upstream (20 min) — lo primero

Un solo PR con los bloques 1 a 4, sin tus notas personales ni el borrador del
informe (ese va el domingo con los números). Es el método de
`REPASO_bloque3.md` §5, ahora desde `infra/bloque-4`:

```bash
cd ~/diplo/infra-cloud-ia
git fetch origin && git fetch upstream          # si falta: git remote add upstream https://github.com/Rodzilla92/infra-cloud-ia.git
git switch -c infra/tep-gke upstream/main
git merge --squash origin/infra/bloque-4
NOTAS="docs/tep/AGENTS.md docs/tep/BITACORA.md docs/tep/CHECKLIST.md docs/tep/CHECKLIST_ENTREGA.md docs/tep/PLAN_INFRA.md docs/tep/INFORME_infra.md docs/tep/REPASO_bloque*.md"
git restore --staged $NOTAS && rm $NOTAS
git status          # entra: terraform/, helm/charts/{postgres,tep-api,simulator}, simulator/, loadtest/tep/, workflows, observability, docs/tep/DEPLOY.md
git commit -m "Infra TEP: bucket, Postgres, API, simulador, pruebas de carga y guía de despliegue"
git push -u origin infra/tep-gke
```

En GitHub: PR de `juanbelbey:infra/tep-gke` → `Rodzilla92:main`, con las
secciones que pide `CONTRIBUTING.md` (qué problema resuelve, qué se modificó,
cómo se probó — solo lo que corriste vos —, qué queda pendiente). Pedile la
revisión a Rodri o a Santi por el grupo: "lo necesito mergeado hoy para
desplegar en GKE".

- [ ] PR abierto y revisión pedida.
- [ ] CI en verde (incluye ahora los tests de `loadtest/tep`).

> **Si a las ~13 h no hay revisión:** pedí permiso en el grupo y, si están de
> acuerdo, empujá vos la misma rama al upstream (no a `main`) y corré el
> deploy desde ahí: Actions → `deploy` → *Use workflow
> from* → `infra/tep-gke`. Workload Identity acepta cualquier rama del repo
> del grupo. Como `ci.yml` solo publica desde `main`, en ese caso construí y
> subí a mano también el simulador, después de los pasos 3 y 4:
>
> ```bash
> AR=us-central1-docker.pkg.dev/diploia-511219/infra-cloud-template
> gcloud auth configure-docker us-central1-docker.pkg.dev
> docker build -t $AR/simulator:manual-v1 simulator && docker push $AR/simulator:manual-v1
> ```
>
> En el paso 6 corré el
> deploy con `charts=postgres` e instalá `simulator` a mano con
> `image.tag=manual-v1`. Avisá en el grupo y dejá el PR abierto para la
> revisión.

### 2. Práctica sin cluster mientras esperás (30 min)

```bash
git switch infra/bloque-4 && git pull
make doctor
helm lint helm/charts/tep-api helm/charts/postgres helm/charts/simulator     # 0 chart(s) failed
loadtest/tep/run-matrix.sh --dry-run | less
(cd loadtest/tep && uv run --with-requirements requirements.txt --with pytest pytest -q)   # 17 passed (el mismo comando que CI; sin uv: pip install uv)
(cd terraform/envs/tep-data && tofu init -backend=false && tofu validate)     # Success!
```

- [ ] Todo OK. Si algo falla, anotalo en el PR #4 del fork.

### 3. Prerrequisitos de GCP y del repo del grupo (20 min) — DEPLOY.md §1

```bash
gcloud auth login && gcloud auth application-default login
gcloud config set project diploia-511219
```

- [ ] Secret `POSTGRES_PASSWORD` en el repo del grupo (`openssl rand -base64 24`).
- [ ] Variables `GCP_*` presentes (tabla de §1.3).
- [ ] Alerta de presupuesto creada (Facturación → Presupuestos y alertas).
- [ ] Avisaste en el grupo que vas a aplicar `envs/dev`.
- [ ] §1.4: `tofu plan` de `envs/dev` → `0 to destroy`; `tofu state list` sin
      `module.artifact_registry` ni `module.vm`.

### 4. Bucket (10 min) — DEPLOY.md §2

```bash
cd terraform/envs/tep-data
tofu init -backend-config="bucket=diploia-511219-tfstate"
tofu plan  -var project_id=diploia-511219      # Plan: 2 to add, 0 to change, 0 to destroy
tofu apply -var project_id=diploia-511219
gcloud storage ls | grep tep-data              # gs://diploia-511219-tep-data/
cd -
```

### 5. Imágenes (15 min) — DEPLOY.md §3

Con el PR mergeado, el push a `main` publica `simulator:<sha>`. `tep-api` y
`trainer` se publican solo si alguien descomentó sus líneas en las tres
matrices de `ci.yml` (test, build, publish) cuando Santi subió sus carpetas:
si no aparecen en el listado de abajo, usá la API de prueba.

```bash
AR=us-central1-docker.pkg.dev/diploia-511219/infra-cloud-template
SHA=$(git ls-remote upstream refs/heads/main | cut -f1)
gcloud artifacts docker images list $AR --include-tags --filter="tags:$SHA"
# Si todavía no está la API de Santi: la API de prueba
gcloud auth configure-docker us-central1-docker.pkg.dev
docker build -t $AR/tep-api:fake-v1 simulator/dev && docker push $AR/tep-api:fake-v1
```

- [ ] Anotá qué imagen de la API vas a usar (real o `fake-v1`): va al informe.
      Usá `charts=postgres tep-api simulator` en el paso 6 **solo** si
      `tep-api:$SHA` apareció en el listado; si no, el deploy queda en
      `ImagePullBackOff` y `--wait` corta a los 5 minutos.

### 6. Deploy (30 min, ~15 son de creación del cluster) — DEPLOY.md §4

Actions → `deploy` → Run workflow: `env=dev`, `image_tag=$SHA`,
`charts=postgres` (con la API de prueba) o `postgres tep-api simulator` (con
la de Santi). Con la API de prueba, después:

```bash
gcloud container clusters get-credentials infra-cloud-dev-gke --zone us-central1-a
helm upgrade --install tep-api helm/charts/tep-api \
  --set image.repository=$AR/tep-api --set image.tag=fake-v1 \
  --set model.bucket=diploia-511219-tep-data --wait
helm upgrade --install simulator helm/charts/simulator \
  --set image.repository=$AR/simulator --set image.tag=$SHA --wait
kubectl get pods,svc,hpa,pvc
```

- [ ] `postgres-0`, `tep-api-…`, `simulator-…` en `Running 1/1`; PVC `Bound`;
      HPA con `cpu: x%/60%`.

### 7. Observabilidad y verificación (25 min) — DEPLOY.md §5 y §6

- [ ] kube-prometheus-stack instalado y `/targets` con `tep-api` y
      `simulator` en UP.
- [ ] `curl /healthz` desde adentro → 200; un `POST /predict` → respuesta.
- [ ] **Capturas para el informe:** `kubectl get pods,svc,hpa,pvc -o wide`,
      `/targets` de Prometheus y el tablero de Grafana con el simulador
      corriendo (guardalas en `docs/img/tep/`).

### 8. Matriz de carga (~45 min) — DEPLOY.md §7

```bash
kubectl scale deploy/simulator --replicas=0
loadtest/tep/run-matrix.sh --replicas 1 --vus 5 --skip-hpa --out /tmp/k6-prueba   # prueba corta (3 min), fuera de results/
tail -20 /tmp/k6-prueba/r1-c5.log                             # que haya resumen
loadtest/tep/run-matrix.sh                                    # matriz completa + HPA
kubectl scale deploy/simulator --replicas=1
```

Mientras corre la prueba de HPA, mirá Grafana y `kubectl get hpa -w` en otra
terminal (captura para el informe).

- [ ] 12 `rN-cM.json` + `hpa-c20.json` + `hpa-watch.txt` + `entorno.txt` en
      `loadtest/tep/results/<fecha>/`.

### 9. Resumen con summarize.py (10 min)

```bash
uv run --with matplotlib python3 loadtest/tep/summarize.py    # toma la carpeta más nueva de results/
#   12 combinaciones de la matriz y 1 prueba(s) de HPA en .../results/<fecha>
cat loadtest/tep/results/*/resumen.md
git add loadtest/tep/results docs/img/tep         # sin capturas: solo loadtest/tep/results
git commit -m "Resultados de la matriz de carga en GKE"
git push
```

- [ ] Si dice `AVISO: la consigna pide 12 combinaciones`, revisá qué `.json`
      falta o está vacío (su `.log`) y corré solo esa:
      `loadtest/tep/run-matrix.sh --replicas R --vus C --skip-hpa --out loadtest/tep/results/<fecha>`.

### 10. Apagar (20 min) — DEPLOY.md §9

```bash
# Respaldo de Postgres solo si hay algo que importe (comando completo en §9)
# Después: Jobs → charts → PVC/Secret → cluster con tofu plan/apply (solo destroy de module.gke[0])
gcloud container clusters list                    # vacío
gcloud compute disks list                         # sin pvc-… huérfanos
```

- [ ] Avisaste en el grupo que apagaste.
- [ ] Anotá en `docs/tep/BITACORA.md` qué hiciste y qué quedó.

---

## Domingo 20/12

### 11. Completar el informe (2–3 h)

`docs/tep/INFORME_infra.md` tiene todo redactado salvo los huecos
**[COMPLETAR ...]**:

```bash
grep -n "COMPLETAR" docs/tep/INFORME_infra.md     # la lista de huecos
```

1. §1.2 y §5.1: imagen, fecha y nodos desde `entorno.txt`.
2. §5.2: pegar las tablas de `resumen.md`; las figuras son
   `latencia_p95.png` y `throughput.png` de la misma carpeta.
3. §5.3: réplicas máximas (lo dice `resumen.md`) y tiempos de `hpa-watch.txt`.
4. §5.4: reemplazar cada punto de la guía por lo que observaste. Si usaste
   la API de prueba, dejá el recuadro que lo aclara.
5. §6: costos reales (Facturación → Informes) y cómo quedaron la integración
   y la alerta de presupuesto.
6. Diagrama: pegar el bloque `mermaid` en <https://mermaid.live> y exportar
   PNG (o `npx -p @mermaid-js/mermaid-cli mmdc -i diagrama.mmd -o diagrama.png`).
7. Borrar el recuadro inicial y todos los marcadores.

- [ ] `grep -c COMPLETAR docs/tep/INFORME_infra.md` → `0`.
- [ ] Commit y push del informe completo, en `infra/bloque-4`:

```bash
git add docs/tep/INFORME_infra.md docs/img/tep    # sin capturas: solo el informe
git commit -m "Informe de infraestructura con los resultados reales"
git push
```

- [ ] Tus secciones pegadas en el documento del grupo, con las de Santi y Rodri.

### 12. Segundo PR al upstream: resultados (20 min)

```bash
git status                                        # limpio: todo commiteado en el paso 11
git fetch origin && git fetch upstream
git switch -c infra/tep-resultados upstream/main
git checkout origin/infra/bloque-4 -- loadtest/tep/results docs/img/tep docs/tep/INFORME_infra.md
git commit -m "Resultados de carga en GKE y sección de infraestructura del informe"
git push -u origin infra/tep-resultados
```

(Si no sacaste capturas, quitá `docs/img/tep` del `checkout`: si la carpeta
no existe, el comando falla.) PR → `Rodzilla92:main`, revisión de un
compañero, mergear.
(`docs/tep/INFORME_infra.md` va solo si el grupo quiere el informe también en
el repo; si no, sacalo del `checkout`.)

- [ ] PR 1 (infra) y PR 2 (resultados) mergeados en `Rodzilla92/infra-cloud-ia`.

### 13. Entrega

- [ ] PDF del informe grupal exportado y revisado (tablas y figuras se ven).
- [ ] Link del repo: `https://github.com/Rodzilla92/infra-cloud-ia` (con `main`
      ya mergeado; si piden un punto fijo, un tag semver como `v1.0.0`, que
      `ci.yml` acepta para publicar las imágenes, empujado al upstream por
      quien tenga permiso).
- [ ] Subido en el campus antes de las 23:59.

### 14. Verificar que no quede nada gastando

```bash
gcloud container clusters list                    # vacío
gcloud compute disks list                         # sin pvc-…
gcloud compute instances list                     # vacío (o solo lo que sepas que es de otro lab)
gcloud storage ls                                 # tfstate y tep-data: se quedan a propósito
```

- [ ] Todo apagado. El bucket y las imágenes se conservan (centavos por mes).
