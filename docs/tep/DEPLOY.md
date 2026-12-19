# Despliegue del servicio TEP en GKE — de punta a punta

Guía reproducible para levantar el servicio de detección de fallas en GKE,
medirlo y **apagarlo** sin dejar nada gastando créditos. Está escrita para
correrla en orden, de arriba abajo.

```
 una sola vez ─► tofu apply terraform/envs/tep-data ──► gs://<proyecto>-tep-data (datos y modelos)
                                                          ▲ (state propio: ningún deploy lo toca)
 git push main ─► ci.yml: test ─► build ─► publish ──► Artifact Registry: simulator, tep-api, trainer :<sha>
                                                          │
 Run workflow ──► deploy.yml: terraform envs/dev (red + GKE) ─► helm: postgres ─► tep-api ─► simulator
                                                          │
 desde tu máquina ─► kube-prometheus-stack + ServiceMonitors ─► curl ─► run-matrix.sh (k6 como Job)
                                                          │
 al terminar ─────► helm uninstall ─► borrar PVC/Secret ─► apagar GKE (el bucket queda)
```

Proyecto de los labs: `diploia-511219`. Región `us-central1`, zona `us-central1-a`.

> **Coordinar antes de aplicar** (CONTRIBUTING.md §9): el state de `envs/dev`
> es compartido. Avisá en el grupo antes de correr `deploy.yml` o `tofu apply`
> y otra vez al apagar, para que nadie aplique al mismo tiempo.

---

## 1. Prerrequisitos

### 1.1 En tu máquina (WSL)

```bash
make doctor                       # docker, kubectl, helm, tofu, gcloud (k6 no hace falta: corre en el cluster)
sudo apt install -y jq            # para armar el pedido de prueba y ver los resúmenes
gcloud auth login                 # tu usuario
gcloud auth application-default login   # para tofu
gcloud config set project diploia-511219
```

### 1.2 En GCP (ya hecho en los labs; verificalo)

| Qué | Cómo verificarlo | Si falta |
|---|---|---|
| Bucket del state `gs://diploia-511219-tfstate` | `gcloud storage ls gs://diploia-511219-tfstate` | `docs/clase-08.md` |
| Workload Identity Pool + provider de GitHub con condición `assertion.repository=='Rodzilla92/infra-cloud-ia'` | `gcloud iam workload-identity-pools providers list --location=global --workload-identity-pool=<pool>` | `docs/clase-04.md` |
| Cuenta de deploy con `compute.admin`, `container.admin`, `artifactregistry.admin`, `iam.serviceAccountUser`, `storage.objectAdmin` sobre el bucket del state | `gcloud projects get-iam-policy diploia-511219 --flatten=bindings --format='table(bindings.role,bindings.members)' \| grep deploy` | `docs/clase-08.md` |
| Repositorio `infra-cloud-template` en Artifact Registry | `gcloud artifacts repositories list --location=us-central1` | `docs/clase-03.md` |
| Alerta de presupuesto | Consola → Facturación → Presupuestos y alertas | Crearla una vez |

### 1.3 En el repo del grupo (`Rodzilla92/infra-cloud-ia`)

**Por qué el repo del grupo y no tu fork:** el provider de Workload Identity
solo acepta tokens de `Rodzilla92/infra-cloud-ia`. Desde el fork, `publish` y
`deploy` no pueden autenticarse. Por eso los charts tienen que estar en el
repo del grupo (PR mergeado a `main`, o una rama empujada ahí) antes de
correr `deploy.yml` desde **Actions** del repo del grupo.

Settings → Secrets and variables → Actions:

| Nombre | Tipo | Valor |
|---|---|---|
| `GCP_PROJECT_ID` | Variable | `diploia-511219` |
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | Variable | `projects/<número>/locations/global/workloadIdentityPools/<pool>/providers/<provider>` |
| `GCP_SERVICE_ACCOUNT` | Variable | la de `ci.yml` (`ci-artifact-writer@...`) |
| `GCP_DEPLOY_SERVICE_ACCOUNT` | Variable | la de deploy (si no está, usa la de arriba, que no alcanza) |
| `GCP_REGION`, `GCP_ZONE`, `AR_REPOSITORY` | Variables (opcionales) | `us-central1`, `us-central1-a`, `infra-cloud-template` |
| **`POSTGRES_PASSWORD`** | **Secret** | una clave larga (`openssl rand -base64 24`). Sin esto, el paso `postgres` de `deploy.yml` corta con error |

Y Settings → Environments: `dev` (y `prod`).

### 1.4 Precaución con el state de `envs/dev` (una vez)

`deploy.yml` aplica `envs/dev` con `enable_vm=false` y
`enable_artifact_registry=false`. Si alguna vez alguien aplicó `envs/dev` a
mano con los valores por defecto, el registry o la VM de la clase 2 (con su
disco de datos) podrían estar en ese state y el deploy **los borraría**. Antes
del primer deploy, corré el mismo plan que va a correr `deploy.yml` (no aplica
nada):

```bash
cd terraform/envs/dev
tofu init -backend-config="bucket=diploia-511219-tfstate"
tofu plan -var project_id=diploia-511219 \
  -var enable_gke=true -var enable_vm=false -var enable_artifact_registry=false \
  -var servicio_patron_image=us-central1-docker.pkg.dev/diploia-511219/infra-cloud-template/app:$SHA
#   Tiene que terminar en "... 0 to destroy". (Si el cluster no existe: "N to add".)
tofu state list            # NO tiene que aparecer module.artifact_registry ni module.vm
cd -
```

(`$SHA` es el tag de la sección 3.) Si el plan tiene **cualquier destroy**, o
aparece `module.artifact_registry[0]` o `module.vm[0]`, no corras el deploy y
avisá en el grupo (se resuelve con `tofu state rm`, que saca el recurso del
state sin borrarlo).

---

## 2. El bucket de datos (una sola vez)

Root aparte con state propio (`infra-cloud-template/tep-data`): `deploy.yml`
**no lo toca**, así que ningún deploy ni apagado lo puede borrar. Detalle y
salida esperada en el repaso del bloque 1 (`docs/tep/REPASO_bloque1.md` §5, en el fork
de Juan).

```bash
cd terraform/envs/tep-data
tofu init -backend-config="bucket=diploia-511219-tfstate"
tofu plan  -var project_id=diploia-511219    # Plan: 2 to add, 0 to change, 0 to destroy
tofu apply -var project_id=diploia-511219
gcloud storage ls | grep tep-data           # gs://diploia-511219-tep-data/
cd -
```

Si el bucket ya existe, `tofu plan` dice `No changes`. Si dice **destroy** o
**change**, no apliques.

---

## 3. Imágenes (`ci.yml`)

Cada push a `main` del repo del grupo corre `test → build → publish` y sube
todas las imágenes con el **mismo tag**: el sha del commit.

1. Cuando Santi suba `tep-api/` y `trainer/`, descomentar sus líneas en las
   tres matrices de `ci.yml` (test, build, publish).
2. Después del merge, en Actions → `ci` → job `publish`, copiá el sha
   (`pushed .../simulator:<sha>`), o `git rev-parse origin/main`.
3. Verificá que estén:

```bash
AR=us-central1-docker.pkg.dev/diploia-511219/infra-cloud-template
SHA=<sha completo>
gcloud artifacts docker images list $AR --include-tags --filter="tags:$SHA"
```

### Mientras no exista la imagen de Santi: API de prueba

`simulator/dev/` es una API mínima con el mismo contrato (`POST /predict` con
la ventana 10 × 52, `/healthz`, `/metrics`). Sirve para probar todo el camino
(deploy, simulador, matriz de carga). **Sus latencias no son las del modelo
real**: no hace inferencia.

```bash
gcloud auth configure-docker us-central1-docker.pkg.dev
docker build -t $AR/tep-api:fake-v1 simulator/dev
docker push $AR/tep-api:fake-v1
```

El tag `fake-v1` deja claro que no es código de ningún commit de `main`.

---

## 4. Deploy (`deploy.yml`)

Actions → `deploy` → **Run workflow**:

| Input | Con la imagen de Santi | Con la API de prueba |
|---|---|---|
| `env` | `dev` | `dev` |
| `image_tag` | `<SHA>` | `<SHA>` (el del simulador) |
| `charts` | `postgres tep-api simulator` | `postgres` (tep-api y simulator van a mano, abajo) |

Qué hace: el job `terraform` crea la red y GKE (`e2-standard-2`, 1 a 2 nodos;
**la primera vez tarda ~15 min**); el job `helm` instala `postgres` primero
(clave desde `POSTGRES_PASSWORD`), después `tep-api` (con
`model.bucket=diploia-511219-tep-data`) y `simulator` último, todos con
`--wait`. Al final imprime `kubectl get pods,svc,hpa,pvc`.

Conectate al cluster:

```bash
gcloud container clusters get-credentials infra-cloud-dev-gke --zone us-central1-a
kubectl get pods,svc,hpa,pvc
```

**Solo con la API de prueba**, completá a mano lo que `deploy.yml` no pudo:

```bash
helm upgrade --install tep-api helm/charts/tep-api \
  --set image.repository=$AR/tep-api --set image.tag=fake-v1 \
  --set model.bucket=diploia-511219-tep-data --wait
helm upgrade --install simulator helm/charts/simulator \
  --set image.repository=$AR/simulator --set image.tag=$SHA --wait
```

Esperado: `postgres-0`, `tep-api-...` y `simulator-...` en `Running 1/1`; HPA
`tep-api` con `TARGETS cpu: x%/60%`; PVC `data-postgres-0` en `Bound`.

---

## 5. Observabilidad

Mismos pasos que la clase 6 (`docs/clase-06.md` §1–4), ahora contra GKE:

```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts && helm repo update
export GRAFANA_PASS='elegí-una'          # no la commitees
helm upgrade --install kube-prom prometheus-community/kube-prometheus-stack \
  --version 91.9.0 -n observability --create-namespace \
  -f observability/kube-prometheus-stack-values.yaml \
  --set grafana.adminPassword="$GRAFANA_PASS" --wait --timeout 8m
kubectl apply -f observability/servicemonitors.yaml    # incluye tep-api y simulator
kubectl -n observability port-forward svc/kube-prom-kube-prometheus-prometheus 19090:9090
```

En `http://localhost:19090/targets`: `serviceMonitor/default/tep-api/0` y
`serviceMonitor/default/simulator/0` en `UP` (la API de prueba expone un `/metrics` vacío: UP
igual). El tablero y la alerta TEP son de Rodri (`observability/tep/` en su
rama): **su ServiceMonitor espera el namespace `tep`** y `deploy.yml` instala
en `default`; acordar uno antes de aplicarlos (los de
`observability/servicemonitors.yaml` funcionan en cualquier namespace).

---

## 6. Verificación con curl

Desde **adentro** del cluster (el mismo camino que usa el simulador):

```bash
kubectl run curl --rm -it --restart=Never --image=curlimages/curl:8.11.1 -- \
  curl -s http://tep-api:8000/healthz
```

Un pedido real con una ventana del dataset (port-forward alcanza para un
pedido suelto; para medir, nunca):

```bash
kubectl port-forward svc/tep-api 8000:8000 &
sleep 2                                     # que el túnel esté listo
jq -c '{plant_id: "manual-1", window: .normal[0:10]}' loadtest/tep/tep-rows.json > /tmp/ventana.json
curl -s -X POST localhost:8000/predict -H 'Content-Type: application/json' -d @/tmp/ventana.json
#   API de prueba: {"plant_id": "manual-1", "fault": false, "model": "fake"}
kill %1
kubectl logs deploy/simulator --tail=5      # "predict" con "status": "200"
```

---

## 7. Matriz de carga (`loadtest/tep/run-matrix.sh`)

Mide las 12 combinaciones de la consigna (réplicas 1, 3, 5 × concurrencia
1, 2, 5, 10) con el HPA **apagado**, y después una prueba aparte con el HPA
**prendido** y carga alta. k6 corre como Job adentro del cluster.

```bash
loadtest/tep/run-matrix.sh --dry-run | less     # primero mirá qué va a hacer
loadtest/tep/run-matrix.sh                      # ~40 min
```

Correlo desde **el mismo commit que se desplegó**: el script hace
`helm upgrade` con el chart de tu copia local, y un chart distinto cambiaría
el release.

Una sola combinación (para probar que todo anda):

```bash
loadtest/tep/run-matrix.sh --replicas 1 --vus 5 --skip-hpa
```

- Antes de medir, **bajá el simulador** para que su carga no se mezcle:
  `kubectl scale deploy/simulator --replicas=0` (y `--replicas=1` al terminar).
- Resultados en `loadtest/tep/results/<fecha>/`: `rN-cM.json` (resumen de k6),
  `rN-cM.log`, `rN-cM.top.txt` (CPU/memoria de los pods), `entorno.txt`
  (imagen, nodos, valores) y, de la prueba de HPA, `hpa-watch.txt`.
  **Commitealos**: son la evidencia del informe.
- Tabla y gráficos para el informe: `python3 loadtest/tep/summarize.py`
  (toma la carpeta más nueva de `results/`) escribe ahí `resumen.csv`,
  `resumen.md`, `latencia_p95.png` y `throughput.png`. Necesita matplotlib:
  `pip install -r loadtest/tep/requirements.txt`.
- Si algo falla a mitad de camino, el script vuelve a prender el HPA solo.
- Con la API real, si implementa el contrato de Rodri: `--format contrato`.

---

## 8. Reentrenamiento (Job)

El chart `tep-api` trae un CronJob **suspendido** que sirve de molde (nunca
corre solo). Cuando exista la imagen `trainer`:

```bash
helm upgrade tep-api helm/charts/tep-api --reuse-values --set trainer.enabled=true --wait
kubectl get cronjob tep-api-trainer                 # SUSPEND True
#   Con la API de prueba (tag fake-v1) sumá --set trainer.image.tag=$SHA:
#   si no, busca trainer:fake-v1, que no existe.
kubectl create job tep-train-$(date +%Y%m%d-%H%M) --from=cronjob/tep-api-trainer
kubectl logs -f job/tep-train-<fecha>
gcloud storage ls gs://diploia-511219-tep-data/      # la versión nueva del modelo
```

El Job usa la imagen `trainer` con el mismo tag que la API, recibe
`MODEL_BUCKET` y las variables `PG*`, reintenta una sola vez, se corta a la
hora y se borra solo a las 6 h de terminar. No lances dos a la vez: el
`concurrencyPolicy: Forbid` del CronJob solo frena lo que él programa, no los
`kubectl create job --from`.

---

## 9. Apagar todo (al terminar cada sesión)

GKE se cobra por hora y cada PVC es un disco. **Apagar = perder lo que hay
en Postgres**: el paso 4 borra el cluster (y con él el Secret), y una PVC que
quedara sería un disco huérfano que sigue cobrando y que el próximo deploy no
reusa. Si algo de la base importa (por ejemplo, las predicciones para el
informe), respaldalo al bucket **antes** del paso 2:

```bash
# Primero a un archivo local: si pg_dump falla, no se sube nada ni se sigue.
DUMP=/tmp/tep-$(date +%Y%m%d-%H%M).sql
kubectl exec postgres-0 -- sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$DUMP" \
  && [ -s "$DUMP" ] && tail -n 3 "$DUMP" | grep -q "PostgreSQL database dump complete" \
  && gcloud storage cp "$DUMP" gs://diploia-511219-tep-data/backups/ \
  && echo "RESPALDO OK: $DUMP" || echo "RESPALDO FALLÓ: no sigas con el apagado"
```

Seguí solo si dice `RESPALDO OK` (pg_dump escribe `PostgreSQL database dump
complete` al final cuando terminó bien).

Después, en este orden:

```bash
# 1. Pruebas de carga
kubectl delete job -l app=k6-tep --ignore-not-found
kubectl delete configmap k6-tep --ignore-not-found

# 2. Charts
helm uninstall simulator tep-api postgres --ignore-not-found
helm uninstall kube-prom -n observability --ignore-not-found
kubectl delete -f observability/servicemonitors.yaml --ignore-not-found

# 3. Lo que queda A PROPÓSITO después de helm uninstall: la PVC (los datos) y el
#    Secret (la clave que coincide con esos datos). Sirve para reinstalar en el
#    MISMO cluster; como el paso 4 lo borra, acá se borran siempre:
kubectl delete pvc data-postgres-0 --ignore-not-found
kubectl delete secret postgres --ignore-not-found
kubectl delete pvc --all -n observability
kubectl get pvc -A                          # vacío
```

**4. El cluster.** Desde tu máquina, con los mismos valores que usa
`deploy.yml` salvo `enable_gke=false` (así el plan solo saca GKE):

```bash
cd terraform/envs/dev
tofu init -backend-config="bucket=diploia-511219-tfstate"
tofu plan -out=tfplan -var project_id=diploia-511219 \
  -var enable_gke=false -var enable_vm=false -var enable_artifact_registry=false \
  -var servicio_patron_image=us-central1-docker.pkg.dev/diploia-511219/infra-cloud-template/app:$SHA
#   Tiene que decir solo destroy de module.gke[0]... (cluster y node pool).
#   Si aparece cualquier otra cosa, no apliques.
tofu apply tfplan
rm tfplan                                   # (tfplan está en .gitignore)
cd -
gcloud container clusters list              # vacío
gcloud compute disks list                   # sin discos pvc-... huérfanos
```

No uses `tofu destroy` acá: borra **todo** lo que haya en el state compartido
de `envs/dev`, sea cual sea el valor de los `enable_*`. El próximo
`deploy.yml` vuelve a crear el cluster.

**5. Lo que se conserva:**

- **El bucket `gs://diploia-511219-tep-data`** (datos y modelos): ningún paso
  de arriba lo toca. Cuesta centavos. Para borrarlo hay que hacerlo **a
  propósito** y de acuerdo con el grupo: vaciarlo incluidas las versiones viejas, porque tiene
  versionado (`gcloud storage rm -r --all-versions
  "gs://diploia-511219-tep-data/**"`) y después `tofu destroy -var
  project_id=diploia-511219` en `terraform/envs/tep-data` (con
  `force_destroy = false`, el destroy falla si el bucket todavía tiene objetos).
- Las imágenes de Artifact Registry (centavos; se borran con
  `gcloud artifacts docker images delete`).
