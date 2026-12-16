# Repaso del bloque 2 — CI/CD con imágenes nuevas y simulador de plantas

Sesión sugerida: **miércoles 16/12, 19 h, 90 min.**
Orden: leer (15 min) → simulador en tu máquina (20 min) → k3d con postgres + API de prueba + simulador (30 min) → PR del bloque 1 al upstream (15 min) → preguntas (10 min).

---

## 1. Qué se hizo, de alto nivel

Con el bloque 1 el cluster ya sabía **dónde guardar** (bucket, Postgres) y **cómo correr la API**. Faltaban dos cosas:

1. **Alguien que le hable a la API como lo harían las plantas reales**: el **simulador**. Toma corridas del dataset TEP y, para cada planta, manda cada pocos segundos la ventana de las últimas 10 lecturas a `/predict`. Se puede inyectar una falla en una planta y ver si la API la detecta.
2. **Que las imágenes nuevas se construyan y publiquen solas**: `ci.yml` ahora prueba, construye y publica `simulator` (y deja listas, comentadas, las líneas de `tep-api` y `trainer` de Santi). `deploy.yml` sabe desplegar el simulador **después** de la API.

```
 git push a main ──► ci.yml: test ─► build + smoke ─► publish (OIDC) ──► Artifact Registry
                                                                         simulator:<sha>
                                                                         tep-api:<sha> (cuando esté)
 Run workflow ─────► deploy.yml: terraform ─► helm: postgres ─► tep-api ─► simulator
                                                         ▲               │
                         ┌───────────── cluster ─────────┼───────────────┘
                         │  simulator (1 pod)  ── POST /predict cada 180/SPEED s, por planta
                         │    plant-1 ─┐                 │
                         │    plant-2 ─┼──► tep-api (1–5 pods, HPA) ──► postgres
                         │    plant-3 ─┘
                         └─────────────────────────────────────────────
```

---

## 2. Un nivel más abajo: los conceptos

### CI/CD con OIDC y Workload Identity Federation (lo más nuevo para vos)

**El problema.** El job `publish` corre en una máquina de GitHub y tiene que subir imágenes a Artifact Registry, que es de Google. Google tiene que saber **quién** es y **qué** puede hacer.

**La forma vieja (la que NO usamos): clave JSON.** Se crea una clave de una cuenta de servicio, se guarda como secret de GitHub y el workflow la usa. Problemas: la clave **no vence** (si se filtra, sirve hasta que alguien la borre), hay que rotarla a mano y cualquiera con acceso a los secrets la puede copiar.

**La forma nueva: OIDC + Workload Identity Federation (WIF).** No hay nada guardado:

1. GitHub, en cada job que lo pida, firma un **token OIDC** (un JWT) que dice "soy el workflow `ci` del repo `Rodzilla92/infra-cloud-ia`, rama `main`, commit tal". Vence en minutos.
2. En GCP hay un **Workload Identity Pool** con un **provider** que confía en el emisor de GitHub (`token.actions.githubusercontent.com`). Al crearlo se le pone una **condición** (`--attribute-condition`, ver `docs/clase-04.md`) para que solo acepte tokens de ese repo; sin ella, cualquier repo de GitHub podría usarlo.
3. Google cambia el token de GitHub por uno propio de corta duración (servicio STS) y con él **se hace pasar** (*impersonate*) por la cuenta de servicio `ci-artifact-writer`, que solo tiene `artifactregistry.writer`.
4. Resultado: credenciales que viven ~1 hora, atadas a ese repo, y que no se pueden copiar a otro lado porque se generan en cada corrida.

**Qué hace `google-github-actions/auth@v2`.** Pide el token OIDC a GitHub (paso 1) y escribe un **archivo de credenciales de tipo `external_account`**: no tiene ninguna clave, solo dice "para autenticarte, tomá este token de GitHub, cambialo en STS y hacete pasar por tal cuenta de servicio". Exporta la variable que apunta a ese archivo, y `gcloud` (y lo que usa `docker` a través de `gcloud auth configure-docker`) hace los pasos 3 y 4 cuando lo necesita.

**Detalles que importan del archivo:**
- `permissions: id-token: write` está **solo** en `publish`: es el permiso para pedir el token OIDC. `test` y `build` no lo necesitan (mínimo privilegio).
- `publish` corre solo en `push` (nunca en un pull request: el código de un PR todavía no fue revisado y no debe poder publicar) y solo si existe la variable `GCP_PROJECT_ID`. **En tu fork no está, así que `publish` sale gris (skipped), y está bien.**
- Las variables (`GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_SERVICE_ACCOUNT`) son **identificadores, no secretos**: sin un token firmado por GitHub para ese repo no sirven de nada.

### Matrices de GitHub Actions

- Una **matriz** escribe un job una vez y GitHub lo corre **una vez por cada valor**, en paralelo. `service: [app, model, agentic-rag, simulator]` = 4 jobs de test.
- Con `include` cada entrada trae sus propios campos: en `build`, `port` dice dónde hacer el smoke test; el simulador agrega `smoke_env: DATA_SOURCE=synthetic` para que el smoke test no dependa de bajar el dataset de GitHub.
- `tep-api` y `trainer` están **comentados**: si se agregan antes de que exista la carpeta, el job falla (`working-directory` o `docker build ./tep-api` no encuentran nada). Cuando Santi suba sus carpetas, se descomentan las tres matrices (test, build, publish). `trainer` lleva `skip_smoke: true` porque es un Job que corre y termina, sin `/healthz`.
- Detalle sutil: si una entrada no tiene `skip_smoke`, `matrix.skip_smoke` vale `null`. `!null` es `true`, así que con `if: ${{ !matrix.skip_smoke }}` el smoke test corre en todos los servicios menos en el que dice `skip_smoke: true`. (Ojo: en las expresiones de Actions `null == false` da verdadero, por eso no conviene comparar contra `false`.)

### Tags de imagen por sha

- Cada push a `main` publica `simulator:<sha del commit>` (y `:v1.2.3` si es un tag). **No hay `:latest`**: un tag que se mueve no dice qué código corre.
- Con el sha, desde un pod podés volver al commit exacto (`git show <sha>`). Si algo se rompe, el rollback es desplegar el sha anterior.
- `deploy.yml` recibe **un solo** `image_tag` para todos los charts. Funciona porque `ci.yml` publica **todas** las imágenes en cada push: cualquier sha de `main` tiene `simulator`, `tep-api`, etc. con ese mismo tag.

### El simulador: cómo genera carga

- Cada planta es una **tarea asíncrona** con su propio reloj. Recorre una corrida (`d00_te` = normal, `d01_te` … `d21_te` = con falla desde la fila 160) y en cada paso: arma la ventana de 10 lecturas × 52 variables → `POST /predict` → suma la siguiente lectura.
- **Tiempo acelerado**: la planta real da una lectura cada 3 min. Con `SPEED=60`, una cada 3 s. Una corrida de 48 h dura 48 min. Sin acelerar, probar una falla llevaría horas y no generaríamos carga suficiente para ver el HPA.
- **Carga** ≈ `PLANTS × SPEED / 180` pedidos/s (3 plantas, SPEED 60 → 1 pedido/s; 10 plantas, SPEED 600 → 33/s). Son las dos perillas.
- **Arranque escalonado** (las plantas empiezan repartidas en el intervalo) y **ritmo fijo** (si un pedido tarda, el siguiente no se corre): la carga es pareja, no a ráfagas. Si la API tarda **más** que el intervalo, los pedidos perdidos no se mandan después todos juntos: se saltean y se cuentan en `sim_ticks_skipped_total` (las lecturas igual avanzan: el tiempo de la planta no se frena porque la API esté lenta). Si ese contador sube, la API no da abasto con esa carga.
- **Falla inyectada**: a los `FAULT_AFTER_S` segundos de empezar la simulación (ya con los datos cargados), la planta elegida pasa a `FAULT_RUN` desde la fila 160. La ventana se llena de lecturas con falla **de a una**: la API recién ve 10 de 10 lecturas con falla 10 pasos después. Eso es el *retardo de detección*, algo para el informe.
- **Simulador vs k6 (bloque 3)**: el simulador es tráfico **realista y constante** (escenario de falla, varias plantas); k6 es para **medir el máximo** (latencia y throughput con 1, 3 y 5 réplicas).
- Si la API no responde, el simulador **no se cae**: cuenta `status="error"` y sigue. Si no puede cargar los datos, **sí termina** con error, para que se vea (`CrashLoopBackOff`).

### El chart `simulator`

- **Deployment de 1 réplica, sin HPA**: dos réplicas mandarían las mismas plantas dos veces. Más carga = más `plants` o `speed`.
- `strategy: Recreate`: al hacer `helm upgrade`, primero muere el pod viejo y después arranca el nuevo (nunca dos a la vez).
- `KEEP_ALIVE=true`: si la simulación termina (por ejemplo con `DURATION_S=600` en `extraEnv`), el proceso **no sale**: queda vivo sin mandar pedidos. Si saliera, el Deployment lo reiniciaría y las plantas volverían a empezar (y la falla se inyectaría de nuevo).
- **`emptyDir`** en `/data`: disco temporal para las corridas descargadas (~800 KB cada una). Se pierde con el pod y se vuelven a bajar: no vale la pena una PVC.
- Seguridad: usuario no root (10001), sistema de archivos de solo lectura salvo `/data`.
- **Service** solo para que Prometheus lea `/metrics` (ServiceMonitor `simulator`). Nadie le manda pedidos al simulador.

---

## 3. Bien concreto: qué archivos cambiaron

| Archivo | Qué hace |
|---|---|
| `simulator/sim.py` | El simulador: configuración por entorno, lector del dataset (incluye `d00.dat` transpuesto), plantas, inyección de falla, `/healthz`, `/metrics`, logs JSON |
| `simulator/tests/test_sim.py` | 21 tests sin red: POST con `httpx.MockTransport`, datos sintéticos |
| `simulator/Dockerfile`, `requirements.txt` | `python:3.12-slim`, solo `httpx==0.27.2` (y sus dependencias, fijadas), usuario no root |
| `simulator/README.md` | Contrato del pedido (**provisorio** hasta que Santi lo confirme) y todas las variables |
| `simulator/dev/` | API de prueba (`tep-api:local`) para practicar en k3d; no se publica |
| `helm/charts/simulator/*` | Chart nuevo: Deployment 1 réplica, Service para métricas, `values-k3s.yaml` |
| `.github/workflows/ci.yml` | `simulator` en test, build (puerto 8090, smoke con datos sintéticos) y publish; `tep-api` y `trainer` comentados |
| `.github/workflows/deploy.yml` | `simulator` siempre después de `tep-api` |
| `observability/servicemonitors.yaml` | ServiceMonitor del simulador |
| `Makefile` | `make test-simulator`, `make build-simulator`; `k3d-images` incluye el simulador |

---

## 4. Práctica a mano (~65 min, en WSL)

```bash
cd ~/diplo/infra-cloud-ia
git fetch origin
git switch infra/bloque-2
make doctor
```

### 4.1 Tests y validación sin cluster (10 min)

```bash
make test-simulator                 # 21 passed
helm lint helm/charts/simulator
helm lint helm/charts/simulator -f helm/charts/simulator/values-k3s.yaml
helm template simulator helm/charts/simulator --set fault.enabled=true | less
```

En `helm template`, buscá: `replicas: 1`, `strategy: Recreate`, las variables `FAULT_*` (solo aparecen con `fault.enabled=true`) y el volumen `emptyDir`.
Abrí `simulator/tests/test_sim.py` y leé `test_simulate_posts_windows_and_injects_fault`: ¿cómo prueba los POST sin una API real?

### 4.2 La imagen en Docker (10 min)

```bash
make build-simulator                                    # simulator:local
docker run -d --name sim -p 8090:8090 -e DATA_SOURCE=synthetic -e SPEED=600 simulator:local
curl --retry 5 --retry-all-errors localhost:8090/healthz   # {"status": "ok"} (reintenta mientras arranca)
docker logs sim | head -3                               # "run_loaded", "start" y un "predict" con status "error"
curl -s localhost:8090/metrics | grep sim_requests      # contador con status="error"
docker exec sim id                                      # uid=10001: no corre como root
docker rm -f sim
```

Los errores son esperables: no hay ninguna API en `http://tep-api:8000`. Eso es lo que prueba el smoke test del CI (que el contenedor arranca), no la conexión.

### 4.3 k3d: postgres + API de prueba + simulador (30 min)

```bash
make k3d-up
docker build -t tep-api:local simulator/dev             # API de prueba con el contrato provisorio
k3d image import simulator:local tep-api:local -c infra-cloud

helm install postgres helm/charts/postgres -f helm/charts/postgres/values-k3s.yaml --set auth.password=dev-local
helm install tep-api helm/charts/tep-api -f helm/charts/tep-api/values-k3s.yaml --wait
helm install simulator helm/charts/simulator -f helm/charts/simulator/values-k3s.yaml \
  --set fault.enabled=true --set fault.afterSeconds=60
kubectl get pods -w                                     # simulator 1/1 cuando bajó las corridas
```

Mirá los dos lados (dos terminales):

```bash
kubectl logs -f deploy/simulator     # "download", "start", y un "predict" por pedido con status "200"
kubectl logs -f deploy/tep-api       # el mismo pedido visto desde la API
```

Qué tenés que ver:
- Un `predict` por planta cada ~3 s (`SPEED=60`), con `"status": "200"`.
- A los ~60 s: `{"event": "fault_injected", "plant_id": "plant-2", "run": "d01_te", "row": 160}` y desde ahí `plant-2` con `"run": "d01_te"`.
- En la API, `last_xmeas_1` de `plant-2` cambia después de la falla (d01 cambia la relación de alimentación A/C).

Comprobá que la API recibe la conexión a Postgres del chart (sin mostrar la clave):

```bash
kubectl port-forward svc/tep-api 8000:8000 &
curl localhost:8000/healthz          # "pghost": "postgres", "pgpassword_set": true
kill %1
```

Subí la carga y mirá las métricas del simulador:

```bash
helm upgrade simulator helm/charts/simulator -f helm/charts/simulator/values-k3s.yaml \
  --set plants=10 --set speed=600 --set logEvery=20
kubectl get pods -w                  # Recreate: muere el viejo y arranca el nuevo
kubectl port-forward svc/simulator 8090:8090 &
curl -s localhost:8090/metrics | grep -E "sim_requests_total|sim_request_seconds_count"
kill %1
```

Con 10 plantas a SPEED 600 deberían ser ~33 pedidos/s: repetí el `curl` a los 10 s y compará `sim_request_seconds_count`.

> Si `simulator` queda en `CrashLoopBackOff` y el log dice `data_error`, el cluster no tiene salida a GitHub: `helm upgrade ... --set data.source=synthetic`.

Limpieza:

```bash
helm uninstall simulator tep-api postgres
kubectl delete pvc data-postgres-0 && kubectl delete secret postgres
make k3d-down
```

---

## 5. Tu primer PR al upstream (bloque 1) (15 min)

El bloque 1 ya pasó la revisión en el fork (PR #1). Ahora va al repo del grupo.

> **Antes que nada:** abrí `CONTRIBUTING.md` en `Rodzilla92/infra-cloud-ia`. Al preparar esta guía no se pudo leer (no aparecía en `main` de forma pública). Si pide otro formato de título, rama o plantilla, **manda lo que diga ese archivo** sobre lo de abajo.

**1. Traer el upstream** (el remoto se agrega una sola vez):

```bash
git remote add upstream https://github.com/Rodzilla92/infra-cloud-ia.git
git fetch upstream
git log --oneline infra/bloque-1..upstream/main    # commits del grupo que tu rama no tiene (puede estar vacío)
```

**2. Armar una rama limpia para el upstream.** Los commits de `infra/bloque-1` tienen mensajes de trabajo que no hacen falta en el repo del grupo (revisá el final de cada uno con `git log infra/bloque-1 -3`) y la rama incluye `docs/tep/`, que son tus notas. En vez de mandar esa historia, armá una rama nueva desde `upstream/main` con **un solo commit** con todo el bloque 1 (*squash*):

```bash
git switch -c pr/bloque-1 upstream/main
git merge --squash infra/bloque-1     # trae los cambios, sin los commits
git rm -r --cached docs/tep && rm -rf docs/tep   # solo si el grupo no quiere tus notas en el repo
git status                            # revisá qué va a entrar
git commit -m "Infra TEP: bucket de datos, Postgres y chart de la API"
git log --format='%an <%ae>%n%B' -1   # el autor sos vos y el mensaje es solo esa línea
git push -u origin pr/bloque-1
```

Si `merge --squash` marca conflictos (el grupo tocó los mismos archivos), resolvelos, `git add` y seguí con el commit. Tu rama `infra/bloque-1` y el PR #1 del fork no cambian; `infra/bloque-2` tampoco.

> ¿Por qué `upstream/main` y no `main` de tu fork? Porque el grupo puede haber sumado commits desde que hiciste el fork: así tu PR se arma sobre lo último y no lleva cambios viejos.

**3. Abrir el PR** en GitHub: `Rodzilla92/infra-cloud-ia` → **Pull requests** → **New pull request** → **compare across forks** → base `Rodzilla92/infra-cloud-ia` · `main` ← head `juanbelbey/infra-cloud-ia` · `pr/bloque-1`.

Título sugerido: `Infra TEP: bucket de datos, Postgres y chart de la API`. Descripción (adaptala; en "Cómo lo probé" dejá solo lo que hayas corrido de verdad):

```markdown
## Qué incluye
- `terraform/envs/tep-data` + módulo `bucket`: bucket `<proyecto>-tep-data` con state propio (no lo toca deploy.yml).
- Chart `postgres` (StatefulSet + PVC + Secret que sobrevive a uninstall).
- Chart `tep-api` (Deployment + HPA, variables PG* y MODEL_*), ServiceMonitor.
- `deploy.yml`: despliega `postgres` (clave desde el secret POSTGRES_PASSWORD) antes que `tep-api`.

## Cómo lo probé
- helm lint y prueba en k3d (el dato de Postgres sobrevive a borrar el pod).
- tofu plan de tep-data: 2 to add.

## Qué necesita el grupo
- Secret `POSTGRES_PASSWORD` en el repo (Settings → Secrets and variables → Actions).
- Santi: la API tiene que escuchar en PORT=8000 y exponer /predict, /healthz, /metrics.
```

Asignale la revisión a Rodri. El CI del upstream va a correr `test` y `build`; `publish` no corre en PRs (está bien).

---

## 6. Preguntas de active recall

<details><summary>1. ¿Por qué no hay una clave JSON de cuenta de servicio en los secrets de GitHub?</summary>
Porque usamos OIDC + Workload Identity Federation: en cada corrida GitHub firma un token que dice qué repo y rama es, GCP lo verifica contra el provider (que solo acepta este repo) y entrega credenciales que duran ~1 hora. No hay nada guardado que se pueda filtrar ni rotar.
</details>

<details><summary>2. ¿Qué hace exactamente google-github-actions/auth?</summary>
Pide el token OIDC a GitHub (por eso el job necesita id-token: write) y escribe un archivo de credenciales external_account, sin claves, que dice cómo cambiar ese token en el STS de Google y de qué cuenta de servicio hacerse pasar. gcloud (y docker, vía gcloud auth configure-docker) hace ese canje cuando lo necesita.
</details>

<details><summary>3. ¿Por qué id-token: write está solo en el job publish?</summary>
Mínimo privilegio: test y build no hablan con GCP. Si un paso de test se viera comprometido, no podría pedir un token para publicar.
</details>

<details><summary>4. ¿Por qué publish no corre en pull requests ni en tu fork?</summary>
En un PR el código todavía no fue revisado y no debe poder publicar imágenes. En el fork no existe la variable GCP_PROJECT_ID, y el job tiene la condición vars.GCP_PROJECT_ID != '', así que sale skipped.
</details>

<details><summary>5. ¿Qué es una matriz y qué agrega include?</summary>
Un job escrito una vez que GitHub corre una vez por valor, en paralelo. Con include cada entrada trae sus propios campos (port, smoke_env, skip_smoke) que se usan como matrix.port, etc.
</details>

<details><summary>6. ¿Por qué tep-api y trainer están comentados en las matrices?</summary>
Porque sus carpetas todavía no existen: el job fallaría al no encontrar working-directory o el contexto de docker build. Se descomentan en las tres matrices cuando Santi las suba.
</details>

<details><summary>7. ¿Por qué tags por sha y no :latest?</summary>
El sha identifica el commit exacto: se puede rastrear qué código corre y volver atrás desplegando el sha anterior. latest se mueve y no dice nada; además Kubernetes podría no bajar la versión nueva si el tag no cambia.
</details>

<details><summary>8. ¿Cuántos pedidos por segundo generan 5 plantas con SPEED=360?</summary>
5 × 360 / 180 = 10 pedidos por segundo (cada planta manda uno cada 0,5 s).
</details>

<details><summary>9. Inyectaste la falla a los 60 s. ¿Por qué la API no ve una ventana "toda con falla" enseguida?</summary>
Porque la ventana tiene las últimas 10 lecturas y entra una lectura con falla por paso: recién después de 10 pasos (30 s con SPEED=60) las 10 son con falla. Es el retardo de detección.
</details>

<details><summary>10. ¿Por qué el simulador tiene 1 réplica y strategy Recreate?</summary>
Dos simuladores mandarían las mismas plantas (mismos plant_id) duplicadas. Recreate garantiza que en un upgrade nunca haya dos a la vez. Para más carga se suben plants o speed.
</details>

<details><summary>11. ¿Por qué deploy.yml despliega simulator último?</summary>
Porque empieza a mandar pedidos apenas arranca. Con --wait, tep-api ya está Ready cuando se instala el simulador, así los primeros pedidos no fallan.
</details>

<details><summary>12. ¿Por qué el smoke test del CI usa DATA_SOURCE=synthetic?</summary>
El smoke test prueba que el contenedor arranca y responde /healthz. Con datos sintéticos no depende de que GitHub esté disponible para bajar el dataset, así el CI no falla por algo externo.
</details>

---

## 7. Comandos que tenés que poder explicar

`uv run ... pytest -q` · `docker build -t` · `docker run -e ... -p` · `docker exec ... id` · `k3d image import` · `helm lint` / `template` · `helm install --set` / `helm upgrade --set` · `kubectl logs -f deploy/<nombre>` · `kubectl port-forward svc/<nombre>` · `kubectl get pods -w` · `git remote add upstream` · `git fetch upstream` · `git log A..B` · `git merge upstream/main`

---

## 8. Pendientes para correr a mano

1. **`helm lint` del chart `simulator`** (sección 4.1) y **construir la imagen** (4.2): no se pudieron correr al armar el bloque (sin `helm` ni acceso a Docker Hub). Sí pasaron los tests de Python, la validación del YAML de los workflows y `bash -n` de sus scripts.
2. **Confirmar con Santi el contrato** de `/predict` (`simulator/README.md`). Si cambia, se toca solo `send_window()`.
3. **PR del bloque 1 al upstream** (sección 5).
4. Siguen pendientes del bloque 1: secret `POSTGRES_PASSWORD` en el repo del grupo y crear el bucket con `tofu apply`.

## 9. Para comentar en el PR

Dejá en el PR del bloque 2 tus dudas o lo que no funcionó (con el mensaje de error). El bloque 3 de mañana a la noche arranca leyendo esos comentarios.
