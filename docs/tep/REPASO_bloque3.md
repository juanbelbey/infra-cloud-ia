# Repaso del bloque 3 — Pruebas de carga, Job de reentrenamiento y guía de despliegue

Sesión sugerida: **sábado 19/12, jornada larga (~4 h 30 con pausas)**, como
pediste en el PR #2: todo en orden y sin repetir lo del bloque 1.
Orden: leer (30 min) → práctica sin cluster (30 min) → PR al upstream (20 min)
→ GKE de punta a punta con una combinación de la matriz (2 h 30) → apagar
(20 min) → preguntas (10 min).

> Si el jueves o el viernes tenés 20 minutos, adelantá **solo la sección 5**
> (PR al upstream): necesita la aprobación de otro integrante antes de poder
> desplegar, y eso no depende de vos.

---

## 1. Qué se hizo, de alto nivel

Con los bloques 1 y 2 el cluster sabía guardar datos (bucket, Postgres), correr
la API y generarle tráfico realista (simulador). Faltaba lo que pide la
consigna para el informe y para la entrega:

1. **Medir**: cuánto tarda la API y cuántos pedidos por segundo aguanta con 1, 3
   y 5 réplicas y 1, 2, 5 y 10 pedidos concurrentes (12 combinaciones), y cómo
   reacciona el HPA ante carga alta. Lo hace un solo script, `run-matrix.sh`.
2. **Reentrenar**: dejar listo el molde del Job que corre la imagen `trainer`
   de Santi, apagado hasta que exista.
3. **Que cualquiera del grupo pueda levantar y apagar todo**: `DEPLOY.md`.

```
 tu máquina                                   cluster GKE
 ──────────                                   ───────────────────────────────────────────
 run-matrix.sh ─ helm upgrade (HPA off, R=1)─► Deployment tep-api: 1 réplica
              ─ kubectl apply Job k6 ─────────► Job k6 (VUS=1,2,5,10) ── POST /predict ──┐
              ◄─ kubectl logs (resumen JSON) ─┘                                          │
                                               Service tep-api ◄────────────────────────┘
                 ... repite con R=3 y R=5        reparte entre las réplicas
              ─ helm upgrade (HPA on) ────────► HPA decide 1..5 réplicas
              ─ Job k6 con 20 VUS, 5 min ─────► se ve subir y bajar en hpa-watch.txt
 loadtest/tep/results/<fecha>/  r1-c1.json … r5-c10.json, hpa-c20.json, entorno.txt
```

---

## 2. Un nivel más abajo: los conceptos

### Qué mide una prueba de carga (lo más nuevo para vos)

Una prueba de carga responde: **con esta configuración, ¿cuánto tarda cada
pedido y cuántos por segundo puedo atender sin errores?** Tres números:

- **Latencia**: cuánto tarda un pedido desde que sale hasta que vuelve la
  respuesta. k6 la llama `http_req_duration`.
- **Throughput**: pedidos completados por segundo. Ojo: el `rate` de k6 divide
  por la duración **total**, calentamiento incluido. El de la medición es
  `count ÷ DURATION`; `run-matrix.sh` lo guarda en el JSON como
  `medicion.pedidos_por_s`.
- **Errores**: fracción de pedidos que fallaron (`http_req_failed` → `value`;
  0,02 = 2 %). Un sistema que contesta rápido pero con 30 % de errores no
  aguanta esa carga.

**Concurrencia = usuarios virtuales (VUS).** En `k6-tep.js` cada VU manda un
pedido, espera la respuesta y manda el siguiente (sin pausa). "Concurrencia 5"
es: siempre hay 5 pedidos en vuelo. Por eso los tres números están atados:

> throughput ≈ concurrencia ÷ latencia (ley de Little)
> 5 VUs con 50 ms de latencia → 5 ÷ 0,05 = **100 pedidos/s**.

Qué esperar en la matriz, y qué vas a escribir en el informe:
- Con **1 réplica**, subir de 1 a 10 VUs sube el throughput hasta que la CPU
  del pod se satura; desde ahí el throughput se aplana y **la latencia sube**
  (los pedidos hacen cola).
- Con **3 o 5 réplicas** la saturación llega más tarde: con 10 VUs la latencia
  debería ser menor que con 1 réplica.
- Con **1 VU**, más réplicas no ayudan: hay un solo pedido a la vez y siempre
  lo atiende un pod. Si la latencia es igual con 1 y 5 réplicas a 1 VU, está
  bien: es el piso (lo que tarda el modelo).

### Latencia p50 y p95 (percentiles)

- **p50 (mediana)**: la mitad de los pedidos tardó menos que esto. Es "el
  pedido típico".
- **p95**: el 95 % tardó menos; el 5 % más lento tardó más. Es lo que siente el
  peor de cada 20 pedidos.
- **¿Por qué no el promedio?** Porque unos pocos pedidos muy lentos lo
  arrastran y esconden lo que pasa. Con 99 pedidos de 10 ms y 1 de 2 s, el
  promedio es ~30 ms (nadie tardó eso) y el p95 es 10 ms; el **máximo** (2 s)
  es el que avisa del problema.
- Cuando el sistema se satura, **el p95 sube mucho antes que el p50**: es la
  primera señal de cola.

El script le pide a k6 `med`, `p(90)`, `p(95)`, `p(99)` y `max`
(`summaryTrendStats`). El umbral `p(95)<2000` no es una meta del negocio: si
no se cumple, k6 termina con código 99 y el Job queda `Failed`, pero el
resumen se guarda igual (justamente para ver cuánto se pasó).

**Calentamiento (`WARMUP`, 15 s):** los primeros segundos de un pod son más
lentos (conexiones nuevas, cachés vacías, carga perezosa del modelo). k6 corre
un escenario `warmup` antes del `measure` y el resumen trae las métricas con
`{scenario:measure}`: los números del informe no incluyen el arranque.

### Por qué k6 corre DENTRO del cluster y no por port-forward

`kubectl port-forward svc/tep-api` **no pasa por el Service**: elige **un**
pod al arrancar y abre un túnel tu máquina → API server de GKE → kubelet →
ese pod. Consecuencias:

1. Toda la carga va a un solo pod: con 5 réplicas medís lo mismo que con 1.
2. La latencia incluye internet y el túnel: medís tu conexión, no la API.
3. Si el HPA borra ese pod, el port-forward se corta (`lost connection to pod`).

El **Job** de k6 es un pod más del cluster: le pega a `http://tep-api:8000`, el
DNS del Service, y kube-proxy reparte las conexiones entre todas las réplicas
listas. Es el mismo camino que usan el simulador y las plantas.

Detalle fino: kube-proxy reparte **por conexión**, no por pedido. Si k6
reusara conexiones (keep-alive, lo normal), cada VU quedaría pegado al pod que
le tocó al principio y las réplicas que agrega el HPA no recibirían nada. Por
eso `k6-tep.js` usa `noVUConnectionReuse: true`: una conexión nueva por pedido,
que el Service reparte entre todas las réplicas listas. Cuesta abrir la
conexión (dentro del cluster, menos de un milisegundo) y entra en la latencia
medida.

### Por qué la matriz apaga el HPA

La consigna compara 1, 3 y 5 réplicas **fijas**. Con el HPA prendido, la
cantidad de réplicas cambiaría en medio de la medición y no sabrías qué
configuración midió cada número. Por eso `run-matrix.sh` hace:

```bash
helm upgrade tep-api helm/charts/tep-api --reuse-values \
  --set autoscaling.enabled=false --set replicaCount=3 --wait
```

- `autoscaling.enabled=false` → el chart no crea el HPA y el Deployment lleva
  `replicas: 3` (ver `templates/deployment.yaml`).
- `--reuse-values` → conserva todo lo que puso `deploy.yml` (imagen, tag,
  bucket) y solo cambia esas dos cosas.
- Un `trap ... EXIT` en bash vuelve a prender el HPA aunque el script falle o
  lo cortes con Ctrl+C.

### Cómo decide el HPA y por qué tarda

Cada **15 s** el HPA pregunta a metrics-server la CPU de los pods y calcula:

> réplicas deseadas = ⌈ réplicas actuales × (CPU actual ÷ CPU objetivo) ⌉

La CPU es **relativa a lo que pidió cada pod** (`resources.requests.cpu:
100m`). Objetivo 60 % = 60m por pod. Ejemplo: 1 réplica usando 180m (180 %) →
⌈1 × 180 ÷ 60⌉ = **3 réplicas**.

Por qué no es instantáneo (vas a verlo en `hpa-watch.txt`):

1. **metrics-server** mide la CPU como promedio de una ventana (~30–60 s): el
   pico tarda en aparecer.
2. El HPA actúa cada 15 s y, al subir, como mucho duplica (o suma 4 pods) por
   paso.
3. El pod nuevo tiene que bajar la imagen, arrancar y pasar la **readiness**
   antes de recibir tráfico.
4. **Para bajar** espera una **ventana de estabilización de 5 minutos**: usa
   la recomendación más alta de esos 5 min, para no sacar pods y tener que
   volver a ponerlos si la carga vuelve. Por eso el script sigue mirando 7 min
   después de la carga y el `describe hpa` del final muestra los eventos.

Resultado típico: 30 s a 2 min para subir, más de 5 min para bajar. Para el
informe: el HPA protege contra carga **sostenida**, no contra picos de
segundos.

Detalle: k6 también usa CPU. Si cae en el mismo nodo que un pod de la API, le
compite. Por eso el Job pide `250m` y tiene límite de 1 CPU; `entorno.txt`
guarda los nodos para poder explicarlo.

### Jobs de Kubernetes

Un **Deployment** mantiene pods corriendo para siempre (si uno termina, lo
reemplaza). Un **Job** corre pods **hasta que terminan bien** y se queda
quieto. Sirve para tareas: una prueba de carga, un entrenamiento, una
migración.

| Campo | Qué hace | Valor que usamos |
|---|---|---|
| `restartPolicy: Never` | Si el contenedor falla, no se reinicia en el mismo pod | Siempre en nuestros Jobs |
| `backoffLimit` | Cuántos pods nuevos crea si fallan | k6: 0 (medir, no reintentar); trainer: 1 |
| `ttlSecondsAfterFinished` | Borra el Job (y su pod, con los logs) X s después de terminar | k6: 1 h; trainer: 6 h |
| `activeDeadlineSeconds` | Mata el Job si tarda más | trainer: 1 h (un entrenamiento colgado no gasta créditos toda la noche) |

- Un Job es **inmutable**: no se puede "volver a correr" ni editar. Se borra y
  se crea otro (por eso el script hace `delete job` antes de cada `apply`).
- Para sacar el resumen de k6 de un pod que ya terminó no sirve `kubectl cp`
  (el contenedor no está corriendo). El Job imprime el JSON en el log entre dos
  marcas (`===K6_SUMMARY_BEGIN===`) y el script lo recorta con `sed`.
- El script y los datos llegan al pod por un **ConfigMap** montado como
  volumen en `/scripts`: así se cambia el script sin construir otra imagen.

**El Job de reentrenamiento es un CronJob suspendido.** Si pusiéramos un Job
en el chart, correría apenas se instala y cada `helm upgrade` (incluidos los de
`run-matrix.sh`) intentaría modificarlo o relanzarlo. Un **CronJob con
`suspend: true`** no corre nunca solo: es el molde. Cada reentrenamiento es:

```bash
kubectl create job tep-train-$(date +%Y%m%d-%H%M) --from=cronjob/tep-api-trainer
```

`--from=cronjob/...` copia el `jobTemplate` (imagen, variables, límites) en un
Job nuevo con ese nombre. Si algún día se quiere periódico, `--set
trainer.suspend=false`. Está apagado por defecto (`trainer.enabled=false`) y
la imagen se deduce de la de la API (`.../tep-api` → `.../trainer`, mismo tag).

### Una trampa de `helm upgrade --reuse-values`

Con `--reuse-values`, Helm usa los valores **del release anterior** y no lee
los valores por defecto nuevos del chart. Si el release se instaló con el
chart del bloque 2 (sin `trainer:`) y hacés upgrade con el del bloque 3,
`.Values.trainer` no existe. Una plantilla que hiciera `.Values.trainer.enabled`
fallaría con `nil pointer`. Por eso `trainer-cronjob.yaml` lee todo con
`default dict` y `dig`. (Helm 3.14+ tiene `--reset-then-reuse-values`, que sí
mezcla los nuevos por defecto.)

---

## 3. Bien concreto: qué archivos cambiaron

| Archivo | Qué hace |
|---|---|
| `loadtest/tep/k6-tep.js` | Script de k6: `POST /predict` con ventana 10 × 52, escenario `constant-vus` (VUS, DURATION) con calentamiento; formato `simulator` (por defecto) o `contrato` (el que propone Rodri) |
| `loadtest/tep/tep-rows.json` | 40 lecturas normales (`d00_te`) y 40 con falla (`d01_te`, filas 200–239) del dataset de Braatz; k6 arma las ventanas deslizando sobre ellas |
| `loadtest/tep/k6-tep-job.yaml` | Plantilla del Job de k6 (patrón de `loadtest/k6-job.yaml`); imprime el resumen JSON en el log |
| `loadtest/tep/run-matrix.sh` | Matriz 3 × 4 con HPA apagado, prueba de HPA, resultados en `results/<fecha>/`, `--dry-run`, `trap` que restaura el HPA |
| `loadtest/tep/results/` | Donde quedan los resultados (se commitean: son evidencia) |
| `helm/charts/tep-api/templates/trainer-cronjob.yaml` | Molde del Job de reentrenamiento (CronJob suspendido, apagado por defecto) |
| `helm/charts/tep-api/templates/_helpers.tpl` | `tep-api.pgEnv`: las variables `PG*` compartidas por la API y el trainer |
| `helm/charts/tep-api/templates/deployment.yaml` | Usa `tep-api.pgEnv` (el resultado renderizado es idéntico al del bloque 2) |
| `helm/charts/tep-api/values.yaml` | Sección `trainer:` |
| `docs/tep/DEPLOY.md` | Guía de despliegue y apagado de punta a punta |
| `terraform/modules/bucket/` | `force_destroy` pasa a `false` por defecto (tep-data ya lo ponía en `false`: el plan no cambia). Borrar datos tiene que ser explícito |

---

## 4. Práctica sin cluster (30 min, en WSL)

```bash
cd ~/diplo/infra-cloud-ia
git fetch origin
git switch infra/bloque-3
make doctor
```

### 4.1 Validar (10 min)

```bash
bash -n loadtest/tep/run-matrix.sh && echo OK
loadtest/tep/run-matrix.sh --dry-run | less       # leelo entero: es lo que va a pasar en GKE
helm lint helm/charts/tep-api
helm template tep-api helm/charts/tep-api | grep -c CronJob              # 0: apagado
helm template tep-api helm/charts/tep-api --set trainer.enabled=true \
  --set image.repository=us-central1-docker.pkg.dev/diploia-511219/infra-cloud-template/tep-api \
  --set image.tag=abc123 | grep -E "kind: CronJob|suspend:|image:"
```

En el último: `suspend: true` y la imagen `.../trainer:abc123` (deducida de la
de la API).

### 4.2 k6 contra la API de prueba, en Docker (20 min)

```bash
docker build -t tep-api:local simulator/dev
docker run -d --name api -p 8000:8000 tep-api:local
mkdir -p /tmp/k6out && chmod 777 /tmp/k6out     # el contenedor de k6 no corre como root
docker run --rm --network host -v "$PWD/loadtest/tep:/scripts:ro" -v /tmp/k6out:/out \
  grafana/k6:2.3.0 run -e TARGET_URL=http://localhost:8000 -e VUS=5 -e DURATION=20s -e WARMUP=5s \
  --summary-export=/out/local.json /scripts/k6-tep.js
jq '.metrics["http_req_duration{scenario:measure}"], .metrics["http_reqs{scenario:measure}"].count' /tmp/k6out/local.json
docker logs api | head -3        # pedidos de k6-plant-1..5 con last_xmeas_1
docker rm -f api
```

Mirá: `http_req_duration{scenario:measure}` (med, p(95)), la cantidad de
pedidos medidos (`count`; throughput = count ÷ 20 s, no el `rate`, que incluye
los 5 s de calentamiento) y, en el resumen de texto, `checks`. Repetí con
`VUS=1` y compará con la ley de Little: ¿throughput ≈ VUS ÷ latencia?

---

## 5. PR al upstream (20 min) — hacelo primero

`deploy.yml` solo se puede correr desde el repo del grupo (el provider de
Workload Identity solo acepta tokens de `Rodzilla92/infra-cloud-ia`), así que
los charts tienen que estar ahí. Como el bloque 3 ya contiene al 1 y al 2, va
**un solo PR** con todo. El método es el de `REPASO_bloque2.md` §5 (rama
limpia desde `upstream/main` + `merge --squash`), con `infra/bloque-3`:

```bash
git remote add upstream https://github.com/Rodzilla92/infra-cloud-ia.git   # si no lo agregaste
git fetch upstream
git switch -c infra/tep-gke upstream/main
git merge --squash infra/bloque-3
git restore --staged docs/tep/AGENTS.md docs/tep/BITACORA.md docs/tep/CHECKLIST.md docs/tep/PLAN_INFRA.md docs/tep/REPASO_bloque*.md
rm docs/tep/AGENTS.md docs/tep/BITACORA.md docs/tep/CHECKLIST.md docs/tep/PLAN_INFRA.md docs/tep/REPASO_bloque*.md
git status                       # entra la infra + docs/tep/DEPLOY.md; no tus notas
git commit -m "Infra TEP: bucket, Postgres, API, simulador, pruebas de carga y guía de despliegue"
git push -u origin infra/tep-gke
```

Ahora ya se puede leer `CONTRIBUTING.md` del grupo. Lo que pide para el PR:
rama con prefijo (`infra/...` está bien), descripción con **qué problema
resuelve, qué se modificó, cómo se probó y qué queda pendiente**, revisión de
**otro integrante** y CI en verde. Pedile la revisión a Rodri o a Santi y
avisá que lo necesitás mergeado para desplegar el sábado. En "Cómo se probó"
poné solo lo que corriste vos (4.1 y 4.2).

---

## 6. GKE de punta a punta con una combinación de la matriz (2 h 30)

Todo está en `docs/tep/DEPLOY.md`. Seguilo en este orden; acá solo lo que
tenés que mirar en cada paso. **Avisá en el grupo antes de empezar y al
apagar** (el state de `envs/dev` es compartido).

| # | Paso (DEPLOY.md) | Qué tenés que ver | Min |
|---|---|---|---|
| 1 | §1.3: secret `POSTGRES_PASSWORD` y variables en el repo del grupo | Settings → Secrets: `POSTGRES_PASSWORD` | 10 |
| 2 | §1.4: `tofu plan` con los mismos `-var` que `deploy.yml` y `tofu state list` en `envs/dev` | `0 to destroy`; sin `module.artifact_registry` ni `module.vm` | 10 |
| 3 | §2: bucket con `tofu apply` en `envs/tep-data` (es la sección 5 del bloque 1: no la repitas si ya lo creaste) | `Plan: 2 to add` o `No changes` | 15 |
| 4 | §3: sha de `main` y, si no está la API de Santi, `docker push` de la API de prueba `fake-v1` | `gcloud artifacts docker images list ... --filter=tags:$SHA` | 15 |
| 5 | §4: `deploy.yml` (`charts=postgres` con la API de prueba; `postgres tep-api simulator` con la de Santi) y, si hace falta, los dos `helm upgrade --install` a mano | `kubectl get pods,svc,hpa,pvc`: todo `Running`, PVC `Bound` | 30 |
| 6 | §5: kube-prometheus-stack + ServiceMonitors | `/targets`: `tep-api` y `simulator` en UP | 15 |
| 7 | §6: curl `/healthz` desde adentro y un `POST /predict` | `200` y el log del simulador con `"status": "200"` | 10 |
| 8 | §7: **una combinación**: `kubectl scale deploy/simulator --replicas=0` y `loadtest/tep/run-matrix.sh --replicas 1 --vus 5 --skip-hpa` | Abajo | 15 |
| 9 | Si sobra tiempo: la matriz completa (`run-matrix.sh`, ~40 min) mirando Grafana en paralelo | 13 `.json` en `results/<fecha>/` | 40 |
| 10 | §9: apagar todo | `gcloud container clusters list` vacío | 20 |

Para el paso 8, mientras corre, en otra terminal:

```bash
kubectl get pods -w                  # aparece el pod k6-tep-r1-c5-xxxxx, Running → Completed
kubectl get hpa                      # "No resources found": el HPA está apagado durante la matriz
```

Al terminar el script vuelve a prender el HPA (`kubectl get hpa` lo muestra de
nuevo). Mirá el resultado:

```bash
ls loadtest/tep/results/*/
jq '.metrics["http_req_duration{scenario:measure}"], .medicion' loadtest/tep/results/*/r1-c5.json
cat loadtest/tep/results/*/r1-c5.top.txt    # CPU del pod de la API al final de la corrida
```

Anotá p50, p95 y req/s. Con la API de prueba vas a ver latencias de pocos
milisegundos: es una API que no hace nada, sirve para probar el camino, no
para el informe.

Commiteá los resultados en `infra/bloque-3` (`git add loadtest/tep/results &&
git commit -m "Resultados de carga: r1-c5 con API de prueba"`) y anotá en
`BITACORA.md` qué hiciste y qué quedó.

> Si el Job queda `Failed`: `cat loadtest/tep/results/*/r1-c5.log`. Lo más
> probable es `connection refused` (la API no está lista o el nombre del
> Service no es `tep-api`: `kubectl get svc`). Si no hay JSON entre las
> marcas, la versión de k6 no generó `--summary-export`: avisá en el PR.

---

## 7. Preguntas de active recall

<details><summary>1. ¿Qué tres números describen el resultado de una prueba de carga?</summary>
Latencia (cuánto tarda cada pedido, en percentiles), throughput (pedidos completados por segundo) y tasa de errores. Los tres juntos: rápido pero con muchos errores no sirve.
</details>

<details><summary>2. 10 VUs y una latencia de 200 ms. ¿Cuántos pedidos por segundo esperás?</summary>
Por la ley de Little, 10 ÷ 0,2 = 50 pedidos/s (cada VU completa 5 por segundo).
</details>

<details><summary>3. ¿Qué es el p95 y por qué se informa en vez del promedio?</summary>
El valor por debajo del cual está el 95 % de las latencias: lo que siente el peor de cada 20 pedidos. El promedio se distorsiona con pocos valores extremos y esconde la cola; el p95 sube primero cuando el sistema se satura.
</details>

<details><summary>4. ¿Por qué no se mide con kubectl port-forward?</summary>
Porque el port-forward elige un solo pod y no pasa por el Service: toda la carga va a una réplica. Además suma la latencia de internet y del túnel, y se corta si el HPA borra ese pod. El Job de k6 corre adentro y le pega al Service, que reparte entre réplicas.
</details>

<details><summary>5. ¿Por qué la matriz apaga el HPA y cómo lo hace?</summary>
Porque compara 1, 3 y 5 réplicas fijas; con HPA las réplicas cambiarían durante la medición. Lo hace con helm upgrade --reuse-values --set autoscaling.enabled=false --set replicaCount=R: el chart no crea el HPA y fija replicas en el Deployment.
</details>

<details><summary>6. Una réplica usa 240m de CPU con requests de 100m y objetivo 60 %. ¿Cuántas réplicas pide el HPA?</summary>
240m es 240 % del request. ⌈1 × 240 ÷ 60⌉ = 4 réplicas.
</details>

<details><summary>7. ¿Por qué el HPA tarda más en bajar que en subir?</summary>
Por la ventana de estabilización de bajada (5 min por defecto): usa la recomendación más alta de los últimos 5 minutos para no sacar pods que habría que volver a poner. Subir no tiene esa espera (solo la medición de metrics-server, el ciclo de 15 s y el arranque del pod).
</details>

<details><summary>8. ¿Qué diferencia hay entre un Deployment y un Job?</summary>
El Deployment mantiene pods corriendo siempre y reemplaza los que terminan. El Job corre pods hasta que terminan bien y después queda quieto; si fallan, crea otros hasta backoffLimit.
</details>

<details><summary>9. ¿Para qué sirven backoffLimit, ttlSecondsAfterFinished y activeDeadlineSeconds?</summary>
backoffLimit: cuántos reintentos (pods nuevos) si falla. ttlSecondsAfterFinished: borra el Job y su pod un tiempo después de terminar (no se acumulan). activeDeadlineSeconds: mata el Job si tarda demasiado (no queda gastando).
</details>

<details><summary>10. ¿Por qué el reentrenamiento es un CronJob suspendido y no un Job en el chart?</summary>
Un Job corre apenas se crea y es inmutable: cada helm upgrade intentaría modificarlo o relanzarlo. El CronJob suspendido nunca corre solo; se usa como molde con kubectl create job NOMBRE --from=cronjob/tep-api-trainer.
</details>

<details><summary>11. ¿Cómo saca run-matrix.sh el resumen JSON de un pod que ya terminó?</summary>
El contenedor imprime el archivo de --summary-export en su log entre dos marcas; el script hace kubectl logs job/... y recorta lo que está entre las marcas con sed. kubectl cp no sirve con un contenedor terminado.
</details>

<details><summary>12. Si cortás run-matrix.sh con Ctrl+C a mitad de la matriz, ¿en qué estado queda el HPA?</summary>
Prendido: el trap de EXIT corre restore_hpa, que hace helm upgrade --reuse-values --set autoscaling.enabled=true.
</details>

<details><summary>13. Con 1 VU, ¿por qué la latencia es igual con 1 y con 5 réplicas?</summary>
Hay un solo pedido a la vez: aunque cada pedido pueda caer en un pod distinto, nunca hay dos juntos ni cola. Es el piso de latencia del modelo; las réplicas ayudan cuando hay concurrencia.
</details>

<details><summary>14. Al apagar, ¿por qué hay que borrar a mano la PVC y el Secret de postgres, y qué pasa con los datos?</summary>
Porque el chart los conserva a propósito al hacer helm uninstall (la PVC por los datos; el Secret por la clave que coincide con esos datos), para poder reinstalar en el mismo cluster. Pero el apagado borra el cluster: el Secret muere con él y una PVC que quedara sería un disco huérfano que se sigue cobrando y que el próximo deploy no reusa. O sea, apagar = perder Postgres; lo que importe se respalda antes con pg_dump al bucket. El bucket no se borra en el apagado: está en otro root de OpenTofu.
</details>

---

## 8. Comandos que tenés que poder explicar

`k6 run -e VUS=5 -e DURATION=1m --summary-export=...` · `helm upgrade --reuse-values --set autoscaling.enabled=false --set replicaCount=3 --wait` · `kubectl rollout status deploy/tep-api` · `kubectl create configmap ... --dry-run=client -o yaml | kubectl apply -f -` · `kubectl apply -f -` (YAML por la entrada estándar) · `kubectl logs job/<nombre>` · `kubectl get hpa -w` / `kubectl describe hpa` · `kubectl top pods` · `kubectl scale deploy/simulator --replicas=0` · `kubectl create job X --from=cronjob/Y` · `trap restore_hpa EXIT` · `tofu plan -out=... && tofu apply <plan>` · `git merge --squash`

---

## 9. Pendientes para correr a mano

1. **`helm lint` / `helm template` del chart `tep-api`** (4.1): al armar el
   bloque no había `helm` ni `k6` instalados. Sí se verificó: YAML válido,
   `bash -n`, el `--dry-run` y una corrida completa de `run-matrix.sh` con
   `kubectl`/`helm` simulados (incluido que el `trap` prenda el HPA si falla un
   rollout), la sintaxis de `k6-tep.js` y su cuerpo contra la API de prueba, y
   que el Deployment renderiza idéntico al del bloque 2.
2. **`make tf-fmt` y `make tf-validate`**: cambió un valor por defecto del
   módulo `bucket` y no había `tofu` para correrlos. En `envs/tep-data`,
   `tofu plan` tiene que seguir diciendo `No changes` (o `2 to add` si
   todavía no lo creaste).
3. **Primera corrida real de k6** (4.2): confirmar que `grafana/k6:2.3.0` genera
   `--summary-export` y que las métricas `{scenario:measure}` aparecen en el
   JSON.
4. **Confirmar el contrato de `/predict` con Santi**: el simulador y k6 usan
   `{"plant_id", "window"}`; Rodri propone `readings` + `run_id`,
   `sample_index`, `sample_timestamp` (`docs/tf/contrato-integracion.md` en
   su rama). k6 ya soporta los dos (`--format contrato`); el simulador
   cambiaría solo en `send_window()`.
5. **Namespace**: el ServiceMonitor de Rodri espera `tep`; `deploy.yml` instala
   en `default`. Acordarlo con él.
6. Siguen del bloque 1: crear el bucket y el secret `POSTGRES_PASSWORD` (pasos
   1 y 3 de la sección 6).

## 10. Para comentar en el PR

Dejá en el PR del bloque 3 qué pasos de la sección 6 llegaste a hacer y los
números de tu combinación (p50, p95, req/s). El bloque 4 (viernes) arma el
script que junta los 13 resúmenes en una tabla y el borrador de "arquitectura
real" del informe: le sirve saber si la matriz corrió y con qué imagen.
