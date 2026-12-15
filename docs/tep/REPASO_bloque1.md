# Repaso del bloque 1 — Bucket, Postgres y chart de la API

Sesión sugerida: **martes 15/12, 19 h, 90 min.**
Orden: leer (15 min) → practicar en tu máquina (50 min) → OpenTofu (15 min) → preguntas (10 min).

---

## 1. Qué se hizo, de alto nivel

El sistema necesita tres cosas nuevas para funcionar, además de lo que ya teníamos del lab 8:

1. **Un lugar donde guardar archivos grandes** (datos de Rieth y versiones del modelo): un **bucket** de Google Cloud Storage, creado con OpenTofu.
2. **Una base de datos** que no pierda lo guardado si se reinicia: **Postgres** en Kubernetes, con un disco propio.
3. **La receta para correr la API de Santi** en Kubernetes, con autoescalado: el **chart `tep-api`**.

```
            ┌────────────── cluster GKE ──────────────┐
pedido ───► │  tep-api (Deployment, 1 a 5 pods, HPA)   │
            │      │ lee la clave del Secret           │
            │      ▼                                   │
            │  postgres (StatefulSet, 1 pod) ── disco (PVC)
            └──────┬───────────────────────────────────┘
                   ▼
           bucket <proyecto>-tep-data  (modelos y datos)
```

---

## 2. Un nivel más abajo: los conceptos

### OpenTofu (Terraform)

- **Qué es:** describís la infraestructura en archivos `.tf` y OpenTofu la crea, la cambia o la borra para que quede igual a lo escrito.
- **Módulo:** un pedazo reutilizable. Hicimos `modules/bucket` y lo "llamamos" desde `envs/dev/main.tf`, igual que ya se llamaba a `modules/gke`.
- **State:** un archivo donde OpenTofu anota qué creó. Vive en el bucket `<proyecto>-tfstate` para que todos (y GitHub Actions) vean el mismo.
- **plan y apply:** `plan` muestra qué haría, sin tocar nada. `apply` lo hace. Siempre se lee el plan antes.
- **Root aparte:** el bucket vive en `terraform/envs/tep-data`, con **su propio state**, no en `envs/dev`. ¿Por qué? `deploy.yml` aplica `envs/dev` en cada despliegue; si el bucket estuviera ahí, un cambio de configuración podía borrarlo con todos los modelos adentro. Separar el state por "ritmo de cambio" (lo que se toca seguido vs. lo que se crea una vez) es una práctica común. Además tiene `force_destroy = false`: `destroy` falla si el bucket tiene archivos.

### Permisos (IAM)

- Los nodos de GKE corren con la **cuenta de servicio por defecto de Compute Engine**. Le dimos `storage.objectAdmin` **solo sobre este bucket**: los pods pueden leer y escribir archivos ahí sin claves.
- En producción se usaría **Workload Identity** (una cuenta por servicio). Para el trabajo alcanza con esto; va a la reflexión del informe.

### Kubernetes y Helm

- **Chart de Helm:** una receta con huecos. `values.yaml` tiene los valores que se pueden cambiar; `templates/` tiene los YAML con huecos (`{{ .Values.image.tag }}`). `helm install` completa los huecos y se lo manda a Kubernetes.
- **Deployment** (la API): pods iguales e intercambiables. Si se muere uno, se crea otro con otro nombre. Sirve para cosas **sin estado**.
- **StatefulSet** (Postgres): cada pod tiene **nombre fijo** (`postgres-0`) y **su propio disco**. Si se muere, vuelve con el mismo nombre y el mismo disco.
- **PVC (PersistentVolumeClaim):** un pedido de disco ("quiero 2 GB"). Kubernetes consigue el disco y lo deja **Bound** (enganchado). Sobrevive a que el pod se borre, e incluso a `helm uninstall`.
- **Service:** una dirección fija dentro del cluster. La API se conecta a `postgres:5432` sin saber en qué pod está.
- **Secret:** donde se guarda la clave de Postgres. La API la recibe como variable de entorno (`PGPASSWORD`), sin que esté escrita en el repo.
- **Probes:** *readiness* = "¿le mando tráfico?"; *liveness* = "¿está viva o la reinicio?".
- **HPA:** mira la CPU promedio de los pods y suma o saca réplicas. El 60 % es **del `requests.cpu`** de cada pod (100m), por eso `resources` importa. Para las pruebas de 1, 3 y 5 réplicas se apaga (`autoscaling.enabled=false`) y se fija `replicaCount`.

---

## 3. Bien concreto: qué archivos cambiaron

| Archivo | Qué hace |
|---|---|
| `terraform/modules/bucket/*` | Módulo nuevo: bucket privado, con versionado y permiso para quien se indique |
| `terraform/envs/tep-data/*` | Root nuevo, con state propio: crea `<proyecto>-tep-data` y le da permiso a los nodos |
| `helm/charts/postgres/*` | Chart nuevo: Secret, dos Services, StatefulSet con PVC |
| `helm/charts/tep-api/*` | Chart nuevo, copiado del `model` del lab 8: Deployment, Service, HPA, variables para Postgres y el bucket |
| `observability/servicemonitors.yaml` | Prometheus empieza a leer `/metrics` de `tep-api` |
| `.github/workflows/deploy.yml` | Sabe desplegar `postgres` (con la clave del secret, siempre primero) y `tep-api` (apuntando al bucket) |
| `Makefile` | `make tf-validate` también valida el módulo nuevo |

---

## 4. Práctica a mano (50 min, en WSL)

Primero, traé la rama:

```bash
cd ~/diplo/infra-cloud-ia
git fetch origin
git switch infra/bloque-1
make doctor   # tienen que estar k3d, kubectl y helm
```

### 4.1 Validar sin cluster (5 min)

```bash
helm lint helm/charts/postgres -f helm/charts/postgres/values-k3s.yaml
helm lint helm/charts/tep-api -f helm/charts/tep-api/values-k3s.yaml
helm template postgres helm/charts/postgres -f helm/charts/postgres/values-k3s.yaml | less
```

En la salida de `helm template`, buscá y marcá: el **Secret**, los **dos Services** (uno con `clusterIP: None`), el **StatefulSet** y su `volumeClaimTemplates`.

### 4.2 Postgres en k3d: probar que el disco sobrevive (20 min)

```bash
make k3d-up
helm install postgres helm/charts/postgres \
  -f helm/charts/postgres/values-k3s.yaml --set auth.password=dev-local
kubectl get pods -w              # esperá postgres-0 Running y 1/1 (Ctrl+C para salir)
kubectl get svc,pvc              # la PVC data-postgres-0 tiene que estar Bound
```

Guardá un dato:

```bash
kubectl exec -it postgres-0 -- psql -U tep -d tep \
  -c "CREATE TABLE prueba (x int); INSERT INTO prueba VALUES (42);"
```

Ahora **borrá el pod** y mirá qué pasa:

```bash
kubectl delete pod postgres-0
kubectl get pods -w              # vuelve a aparecer postgres-0
kubectl exec -it postgres-0 -- psql -U tep -d tep -c "SELECT * FROM prueba;"
```

Salida esperada: el `42` sigue ahí. **Eso es un StatefulSet con PVC.**

### 4.3 La API con una imagen de prueba (15 min)

Hasta que esté la imagen de Santi, usamos el modelo Iris del lab 8, que escucha en el 8081:

```bash
make build-model                                   # imagen model:local
k3d image import model:local -c infra-cloud
helm install tep-api helm/charts/tep-api -f helm/charts/tep-api/values-k3s.yaml \
  --set image.repository=model --set service.port=8081
kubectl get pods
kubectl exec deploy/tep-api -- env | grep -E "PG|MODEL"   # mirá de dónde salen las variables
kubectl port-forward svc/tep-api 8081:8081 &
curl localhost:8081/healthz
curl -X POST localhost:8081/predict -H 'Content-Type: application/json' -d '{"features":[5.1,3.5,1.4,0.2]}'
```

Probá cambiar las réplicas a mano (así vamos a hacer las pruebas de 1, 3 y 5):

```bash
helm upgrade tep-api helm/charts/tep-api -f helm/charts/tep-api/values-k3s.yaml \
  --set image.repository=model --set service.port=8081 --set replicaCount=3
kubectl get pods                 # tres pods tep-api
```

### 4.4 Limpieza (5 min)

```bash
kill %1                          # corta el port-forward
helm uninstall tep-api postgres
kubectl get pvc,secret           # ¡la PVC y el Secret siguen! (a propósito, para no perder datos ni la clave)
kubectl delete pvc data-postgres-0
kubectl delete secret postgres
make k3d-down
```

---

## 5. OpenTofu: crear el bucket (15 min)

El bucket tiene su propio state (`infra-cloud-template/tep-data`), separado del de Rodri, así que lo podés aplicar sin tocar nada del lab 8.

Primero, revisá si quedó un cluster prendido (gasta créditos):

```bash
PROJECT_ID=diploia-511219        # el proyecto compartido de los labs
gcloud container clusters list --project $PROJECT_ID
```

Después:

```bash
make tf-validate                                  # valida todo, sin conectarse a GCP
gcloud auth application-default login             # una vez, abre el navegador
cd terraform/envs/tep-data
tofu init -backend-config="bucket=${PROJECT_ID}-tfstate"
tofu plan -var project_id=$PROJECT_ID
```

Qué tiene que decir el plan: **`Plan: 2 to add, 0 to change, 0 to destroy`**
- `module.tep_bucket.google_storage_bucket.this` will be created
- `module.tep_bucket.google_storage_bucket_iam_member.object_admins[...]` will be created

Si dice eso y nada más, aplicalo:

```bash
tofu apply -var project_id=$PROJECT_ID           # escribí "yes" cuando pregunte
gcloud storage ls                                 # tiene que aparecer gs://<proyecto>-tep-data/
```

Si aparece cualquier **destroy** o **change**, no apliques y pegá la salida en el PR.

---

## 6. Preguntas de active recall

Contestá en voz alta o por escrito **antes** de abrir la respuesta.

<details><summary>1. ¿Por qué Postgres es un StatefulSet y la API un Deployment?</summary>
Postgres guarda datos: necesita nombre fijo y su propio disco, que vuelvan iguales si el pod se reinicia. La API no guarda nada propio (cada pedido trae su ventana y el historial va a Postgres), así que sus pods son intercambiables.
</details>

<details><summary>2. Borraste postgres-0 y el dato seguía. ¿Por qué?</summary>
El dato está en la PVC, no en el pod. El StatefulSet recreó postgres-0 y le volvió a montar la misma PVC.
</details>

<details><summary>3. ¿Por qué la clave de Postgres no está en values.yaml?</summary>
Porque el repo lo ve cualquiera con acceso. La clave va en un Secret de Kubernetes; en GKE la pasa deploy.yml desde un secret de GitHub.
</details>

<details><summary>4. El HPA tiene objetivo 60 % de CPU. ¿60 % de qué?</summary>
Del requests.cpu de cada pod (100m). Si el promedio supera 60m por pod, suma réplicas, hasta 5.
</details>

<details><summary>5. ¿Por qué el bucket tiene su propio root y su propio state?</summary>
Porque deploy.yml aplica envs/dev en cada despliegue. Si el bucket estuviera ahí, un cambio de configuración podía borrarlo con los datos y modelos. Con su propio state solo cambia cuando alguien aplica ese root a mano.
</details>

<details><summary>6. ¿Qué diferencia hay entre tofu plan y tofu apply?</summary>
plan muestra qué cambiaría comparando los archivos con el state, sin tocar nada. apply ejecuta esos cambios.
</details>

<details><summary>7. ¿Cómo hacen los pods para leer el bucket sin una clave JSON?</summary>
Corren en nodos con la cuenta de servicio por defecto de Compute Engine, y esa cuenta tiene storage.objectAdmin sobre el bucket. En producción se usaría Workload Identity.
</details>

<details><summary>8. ¿Para qué sirve el Service "postgres-headless"?</summary>
Le da al pod del StatefulSet un nombre DNS estable (postgres-0.postgres-headless). Los clientes normales usan el Service "postgres".
</details>

---

## 7. Comandos que tenés que poder explicar

`helm template` · `helm install` / `upgrade` / `uninstall` · `kubectl get pods,svc,pvc` · `kubectl exec` · `kubectl delete pod` · `kubectl port-forward` · `tofu init` · `tofu plan` · `tofu apply` · `gcloud container clusters list`

---

## 8. Pendientes que no puedo hacer yo

1. **Crear el bucket** (sección 5): lo aplicás vos, con tus credenciales. La cuenta de deploy no necesita permisos nuevos.
2. **Secret `POSTGRES_PASSWORD`** en el repo del grupo: Settings → Secrets and variables → Actions → New repository secret. Como el repo es de Rodri, probablemente tenga que crearlo él. Conviene una clave solo con letras y números, y definirla **antes** del primer deploy: Postgres toma la clave solo al crear la base, y si después cambia hay que hacer `ALTER USER` o borrar la PVC.
3. **Alerta de presupuesto** en Facturación, si todavía no está.

## 9. Para comentar en el PR

Dejá en el PR tus dudas o lo que no funcionó (con el mensaje de error). El bloque 2 de mañana a la noche arranca leyendo esos comentarios.
