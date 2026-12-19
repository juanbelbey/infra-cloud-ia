# Informe — Infraestructura del servicio de detección de fallas TEP

> **Borrador de las secciones de infraestructura** (Juan Belbey) para el
> informe grupal del trabajo final del Curso 2. Los huecos marcados
> **[COMPLETAR ...]** se llenan con los resultados reales de la sesión en GKE
> (`loadtest/tep/summarize.py`) y con lo que confirme el grupo. Antes de
> pasarlo al PDF, borrar este recuadro y todos los marcadores.

---

## 1. Arquitectura desplegada

El servicio corre en Google Cloud Platform (GCP), sobre un cluster de Google
Kubernetes Engine (GKE) definido como código (módulos compatibles con
Terraform y OpenTofu) y desplegado con Helm desde GitHub Actions. La
infraestructura reutiliza la plantilla construida durante los
laboratorios del curso (red, cluster, registro de imágenes, CI/CD y
observabilidad) y suma las piezas propias del trabajo: un bucket para datos y
modelos, una base PostgreSQL con almacenamiento persistente, la API de
detección, un simulador de plantas y la batería de pruebas de carga.

### 1.1 Configuración de GCP

| Elemento | Valor | Definido en |
|---|---|---|
| Proyecto | `diploia-511219` | Variable `GCP_PROJECT_ID` del repositorio |
| Región / zona | `us-central1` / `us-central1-a` | `terraform/envs/dev/variables.tf` |
| Red | VPC `infra-cloud-dev-vpc` con una subred y reglas de firewall mínimas | `terraform/modules/network` |
| Cluster | `infra-cloud-dev-gke`, **zonal**, canal de versiones `REGULAR` | `terraform/modules/gke` |
| Nodos | Un node pool propio, `e2-standard-2` (2 vCPU, 8 GB), disco `pd-standard` de 30 GB, **autoescalado de 1 a 2 nodos**, auto-reparación y auto-actualización | `terraform/envs/dev/main.tf` (tipo y máximo), `terraform/modules/gke/main.tf` (resto) |
| Registro de imágenes | Artifact Registry, repositorio Docker `infra-cloud-template` | `terraform/modules/artifact-registry` |
| Datos y modelos | Bucket `diploia-511219-tep-data` | `terraform/envs/tep-data` |
| Estado de la infraestructura | Bucket `diploia-511219-tfstate`, un prefijo por raíz (`infra-cloud-template/dev`, `infra-cloud-template/tep-data`) | `backend "gcs"` |
| Autenticación de CI/CD | Workload Identity Federation (OIDC de GitHub), sin claves JSON | `.github/workflows/ci.yml`, `deploy.yml` |

### 1.2 Servicios desplegados en el cluster

| Componente | Recurso de Kubernetes | Configuración principal |
|---|---|---|
| **API de detección** (`tep-api`) | Deployment + Service `ClusterIP` (puerto 8000) + HorizontalPodAutoscaler | 1 a 5 réplicas, objetivo 60 % de CPU; requests 100m CPU / 256 MiB, límites 500m / 512 MiB. Expone `POST /predict`, `/healthz` y `/metrics`. Lee el modelo del bucket (`MODEL_BUCKET`, `MODEL_VERSION`) y la base por las variables estándar `PG*` |
| **Base de datos** (`postgres`) | StatefulSet + PVC + Services `postgres` y `postgres-headless` + Secret | PostgreSQL 16.6 (imagen oficial), volumen de 2 GiB (`standard-rwo`, disco persistente balanceado). La clave llega desde un secret del repositorio y el Secret se conserva al desinstalar el chart |
| **Simulador de plantas** (`simulator`) | Deployment de 1 réplica + Service (puerto 8090) | Reproduce corridas del dataset de Braatz para N plantas en paralelo (3 por defecto) y envía a la API la ventana de las últimas 10 lecturas; permite inyectar una falla en una planta a un tiempo dado |
| **Reentrenamiento** (`trainer`) | CronJob **suspendido** dentro del chart de la API (desactivado por defecto) | Molde para lanzar Jobs con `kubectl create job --from=cronjob/...`; 1 reintento, corte a la hora, limpieza a las 6 h |
| **Pruebas de carga** | Job de k6 (`grafana/k6:2.3.0`) creado por `loadtest/tep/run-matrix.sh` | Corre dentro del cluster y le pega al Service de la API |
| **Observabilidad** | kube-prometheus-stack (Prometheus y Grafana; Alertmanager desactivado: las reglas de alerta viven en Grafana) en el namespace `observability` + ServiceMonitors | Prometheus lee `/metrics` de la API y del simulador cada 15 s; tablero y alerta TEP a cargo de Rodrigo (`observability/tep/`, en su rama, PR #4 del repositorio del grupo) |

**[COMPLETAR: imagen de la API efectivamente desplegada — la de Santiago
(`tep-api:<sha>`) o la API de prueba `tep-api:fake-v1`. Sale de
`loadtest/tep/results/<fecha>/entorno.txt`, línea `imagen:`.]**

### 1.3 Flujo de imágenes y despliegue

1. Cada push a `main` del repositorio del grupo ejecuta `ci.yml`: tests,
   construcción de cada imagen con prueba de humo de `/healthz` y publicación
   en Artifact Registry. Todas las imágenes de un commit se etiquetan con su
   SHA; no se usa la etiqueta móvil `latest`.
   **[COMPLETAR: imágenes que publicó efectivamente CI — hoy solo `simulator`;
   `tep-api` y `trainer` se suman al descomentarlas en `ci.yml` cuando estén
   sus carpetas.]**
2. `deploy.yml` (ejecución manual) aplica `terraform/envs/dev` (red y GKE) con
   Terraform y
   luego instala los charts con `helm upgrade --install --wait`, siempre en el
   orden `postgres` → `tep-api` → `simulator`: la API necesita el Secret de la
   base al arrancar y el simulador empieza a enviar pedidos apenas inicia.
3. El bucket de datos se crea **una sola vez y a mano**, con OpenTofu, desde
   una raíz separada (`terraform/envs/tep-data`) con su propio estado. Los
   mismos módulos sirven para las dos herramientas: en CI se usa Terraform y
   desde la máquina local OpenTofu (creación del bucket y apagado), sobre el
   mismo bucket de estado.

---

## 2. Diagrama de arquitectura

```mermaid
flowchart LR
  subgraph GH["GitHub — Rodzilla92/infra-cloud-ia"]
    CI["ci.yml<br/>test → build → publish"]
    DEP["deploy.yml<br/>Terraform + Helm"]
  end

  subgraph GCP["GCP — proyecto diploia-511219 · us-central1"]
    AR[("Artifact Registry<br/>infra-cloud-template<br/>imágenes etiquetadas con el SHA")]
    BKT[("Bucket diploia-511219-tep-data<br/>datos y versiones del modelo")]
    TFS[("Bucket diploia-511219-tfstate<br/>estado de la infraestructura")]

    subgraph GKE["GKE infra-cloud-dev-gke · zona us-central1-a · e2-standard-2 × 1–2"]
      SIM["simulator<br/>Deployment ×1"]
      K6["Job k6<br/>(pruebas de carga)"]
      SVC{{"Service tep-api :8000"}}
      API["tep-api<br/>Deployment ×1–5"]
      HPA["HPA<br/>CPU 60 %"]
      PG[("postgres<br/>StatefulSet + PVC 2 GiB")]
      TR["trainer<br/>CronJob suspendido → Job"]
      subgraph OBS["namespace observability"]
        PROM["Prometheus"]
        GRAF["Grafana"]
      end
    end
  end

  CI -- "OIDC (sin claves)" --> AR
  DEP -- "OIDC" --> TFS
  DEP -- "crea red y cluster; helm install" --> GKE
  AR -. "pull de imágenes" .-> GKE

  SIM -- "POST /predict<br/>ventana 10 × 52" --> SVC
  K6 -- "POST /predict" --> SVC
  SVC --> API
  HPA -. "escala" .-> API
  API -- "PG*" --> PG
  API -- "lee el modelo<br/>(cuenta de los nodos)" --> BKT
  TR -- "escribe versión nueva" --> BKT
  TR --> PG
  PROM -- "scrape /metrics" --> API
  PROM -- "scrape /metrics" --> SIM
  GRAF --> PROM
```

---

## 3. Decisiones de diseño

### 3.1 API como Deployment sin estado; Postgres como StatefulSet

La API no guarda nada propio entre pedidos: cada `POST /predict` trae **la
ventana completa** de las últimas 10 lecturas de la planta (10 × 52 variables).
Por eso cualquier réplica puede atender cualquier pedido, las réplicas son
intercambiables y un **Deployment** es el recurso adecuado: Kubernetes puede
crear, mover o borrar pods sin perder información, y el HPA puede variar su
cantidad libremente. Si la ventana se acumulara en memoria de cada pod, los
pedidos de una misma planta tendrían que llegar siempre al mismo pod (afinidad
de sesión), el escalado redistribuiría plantas y perdería ventanas, y un
reinicio borraría el historial.

El estado que sí debe persistir vive en **PostgreSQL**
(**[COMPLETAR/confirmar con Santiago: qué guarda la API — predicciones,
estado de alarma por planta]**), desplegado como **StatefulSet**: da a su pod una
identidad estable (`postgres-0`) y le asocia un **PersistentVolumeClaim** que
sobrevive a reinicios y reprogramaciones. Un Deployment no garantiza que el
pod nuevo vuelva a montar el mismo disco ni evita que dos pods intenten usarlo
a la vez. Se usa una sola réplica: replicar Postgres exige configurar
replicación, algo fuera del alcance del trabajo (ver §6).

### 3.2 Autoescalado horizontal por CPU

El HPA ajusta la API entre 1 y 5 réplicas con un objetivo de 60 % de CPU
**relativo al request** del contenedor (100m), es decir, unos 60 milicores por
pod. Se eligió CPU porque la inferencia de un modelo sobre una ventana es una
carga limitada por cómputo y porque es la métrica que provee metrics-server sin
componentes adicionales. El límite de 5 réplicas acota el gasto y es coherente
con la capacidad del node pool (hasta 2 nodos de 2 vCPU, compartidos con
Postgres, el simulador y la observabilidad). Las limitaciones de este criterio
(reacción en decenas de segundos y una ventana de estabilización de 5 minutos
para bajar) se discuten en §5 y §6.

### 3.3 CI/CD con OIDC, sin claves de cuentas de servicio

GitHub Actions se autentica en GCP con **Workload Identity Federation**: el
workflow obtiene un token OIDC de GitHub y GCP lo intercambia por credenciales
de corta duración de una cuenta de servicio, solo si el token proviene del
repositorio `Rodzilla92/infra-cloud-ia`. No existe ninguna clave JSON que
pueda filtrarse, rotarse o quedar olvidada en un secret. La contracara es que
los workflows solo pueden publicar y desplegar desde el repositorio del grupo,
no desde los forks personales.

### 3.4 Bucket con permisos de los nodos (y su limitación frente a Workload Identity)

Los pods acceden al bucket de datos y modelos **sin claves**, usando la cuenta
de servicio por defecto de Compute Engine con la que corren los nodos de GKE.
OpenTofu le otorga a esa cuenta `roles/storage.objectAdmin` **solo sobre este
bucket**. El bucket tiene acceso uniforme (sin ACL por objeto), prevención de
acceso público, versionado de objetos con borrado de versiones viejas a los 30
días y `force_destroy = false`, de modo que no puede eliminarse por accidente
con datos adentro. Vive en una raíz de OpenTofu separada para que ningún
despliegue ni apagado del cluster pueda tocarlo.

La limitación es que el permiso es **por nodo, no por servicio**: cualquier pod
del cluster (incluidos el simulador o el Job de k6) puede leer y escribir el
bucket. Con **Workload Identity para GKE** cada Kubernetes ServiceAccount se
asocia a una cuenta de servicio de GCP distinta, y podría darse lectura a la
API y escritura solo al Job de reentrenamiento (mínimo privilegio). No se
implementó para no agregar configuración de IAM y del cluster en el tiempo del
trabajo; queda como el primer cambio para un entorno productivo.

### 3.5 Simulador con tiempo acelerado

El proceso Tennessee Eastman registra una lectura cada 3 minutos; una corrida
de prueba de 48 h tiene 960 lecturas. A ritmo real, observar una falla y su
detección llevaría horas. El simulador aplica un factor `SPEED` (60 por
defecto): envía una lectura cada 180 / 60 = **3 segundos** por planta, de modo
que una corrida completa dura 48 minutos y la falla, que en el dataset empieza
en la hora 8, aparece a los 8 minutos (o cuando se la inyecta). La carga total
es aproximadamente `PLANTAS × SPEED / 180` pedidos por segundo, lo que permite
graduar la presión sobre la API sin modificar el código. Si la API tarda más
que el intervalo, el simulador **omite** esos pedidos pero avanza igual las
lecturas, para no generar ráfagas ni desfasar el reloj simulado.

Esta aceleración tiene una consecuencia para la evaluación: las demoras de
detección deben medirse en **minutos de proceso** (índice de muestra × 3), no
en segundos de reloj, y una regla de alerta temporal de Prometheus (`for:`)
no equivale a "N lecturas consecutivas" cuando el tiempo está comprimido.

### 3.6 Pruebas de carga desde adentro del cluster

k6 corre como **Job de Kubernetes** y apunta al nombre DNS del Service de la
API, el mismo camino que usan el simulador y las plantas. Medir con
`kubectl port-forward` habría enviado toda la carga a un único pod y sumado la
latencia de internet y del túnel. Además, cada usuario virtual abre una
**conexión nueva por pedido**, porque el Service reparte por conexión: con
conexiones persistentes las réplicas agregadas por el HPA no recibirían
tráfico de los usuarios ya conectados.

---

## 4. Instrucciones de despliegue (resumen)

La guía completa y reproducible está en `docs/tep/DEPLOY.md`. En orden:

1. **Prerrequisitos:** `gcloud`, `kubectl`, `helm`, `tofu` y `jq` en la máquina
   local; en el repositorio del grupo, las variables de GCP y el secret
   `POSTGRES_PASSWORD`; antes del primer despliegue, un `tofu plan` de
   `envs/dev` que no destruya nada.
2. **Bucket (una sola vez):** `tofu apply` en `terraform/envs/tep-data`.
3. **Imágenes:** un push a `main` publica todas las imágenes con el SHA del
   commit (`ci.yml`).
4. **Despliegue:** Actions → `deploy` con `env=dev`, el SHA y
   `charts=postgres tep-api simulator`. La primera vez crea el cluster (unos
   15 minutos).
5. **Observabilidad:** `helm install` de kube-prometheus-stack y
   `kubectl apply -f observability/servicemonitors.yaml`.
6. **Verificación:** `/healthz` desde un pod del cluster y un `POST /predict`
   con una ventana del dataset.
7. **Pruebas de carga:** `loadtest/tep/run-matrix.sh` (12 combinaciones con
   HPA apagado y una prueba con HPA) y `loadtest/tep/summarize.py`.
8. **Apagado:** respaldo opcional de Postgres al bucket con `pg_dump`,
   desinstalación de los charts, borrado de PVC y Secret, y eliminación del
   cluster con un `tofu plan`/`apply` que solo destruye GKE. El bucket y las
   imágenes se conservan.

---

## 5. Resultados de las pruebas de carga

### 5.1 Metodología

- **Herramienta y ubicación:** k6 como Job dentro del cluster, contra
  `http://tep-api:8000/predict`, con ventanas reales del dataset de Braatz
  (40 lecturas normales y 40 con la falla 1).
- **Matriz:** 1, 3 y 5 réplicas fijas × 1, 2, 5 y 10 usuarios virtuales
  concurrentes (12 combinaciones), con el **HPA apagado** para que la cantidad
  de réplicas no cambie durante la medición.
- **Cada combinación:** 15 s de calentamiento (descartados) y 1 minuto de
  medición. Cada usuario virtual envía un pedido, espera la respuesta y envía
  el siguiente, sin pausa.
- **Métricas:** latencia p50 y p95 (`http_req_duration`), throughput como
  pedidos medidos ÷ duración de la medición, y porcentaje de errores
  (`http_req_failed`). Se informan percentiles y no promedios porque unos pocos
  pedidos lentos distorsionan la media y ocultan la cola.
- **Prueba de autoescalado:** HPA prendido, arranque con 1 réplica, 20
  usuarios virtuales durante 5 minutos y 7 minutos de observación posterior;
  la cantidad de réplicas se registra cada 15 s (`hpa-watch.txt`).
- **Entorno:** **[COMPLETAR desde `entorno.txt`: fecha, cantidad de nodos,
  imagen de la API]**. El simulador se detuvo durante las mediciones para no
  mezclar su carga.

### 5.2 Resultados de la matriz

**[COMPLETAR con summarize.py]** — pegar las tablas de
`loadtest/tep/results/<fecha>/resumen.md`.

| Réplicas | VUs | p50 (ms) | p95 (ms) | Pedidos/s | Errores (%) |
|---:|---:|---:|---:|---:|---:|
| 1 | 1 | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] |
| 1 | 2 | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] |
| 1 | 5 | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] |
| 1 | 10 | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] |
| 3 | 1 | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] |
| 3 | 2 | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] |
| 3 | 5 | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] |
| 3 | 10 | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] |
| 5 | 1 | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] |
| 5 | 2 | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] |
| 5 | 5 | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] |
| 5 | 10 | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] | [COMPLETAR] |

*Figura 1.* Latencia p95 según réplicas y concurrencia —
**[COMPLETAR con summarize.py: `latencia_p95.png`]**

*Figura 2.* Throughput según réplicas y concurrencia —
**[COMPLETAR con summarize.py: `throughput.png`]**

### 5.3 Prueba de autoescalado

**[COMPLETAR con summarize.py y `hpa-watch.txt`]**: réplicas máximas
alcanzadas, tiempo desde el inicio de la carga hasta la primera réplica nueva
lista, tiempo hasta volver a 1 réplica, p95 y errores de la corrida
(`hpa-c20` en `resumen.md`).

### 5.4 Análisis

Guía para redactar el análisis con los números reales (reemplazar cada punto
por lo observado; si algo no se cumple, decirlo y explicar por qué):

- **Piso de latencia (1 VU):** con un solo pedido en vuelo, más réplicas no
  deberían cambiar la latencia: es lo que tarda una inferencia más la red
  interna. **[COMPLETAR: p50 con 1 VU para 1, 3 y 5 réplicas]**
- **Saturación con 1 réplica:** al subir la concurrencia, el throughput crece
  hasta que la CPU del pod se satura; desde ahí se aplana y crece la latencia
  (los pedidos hacen cola). El p95 sube antes que el p50.
  **[COMPLETAR: a partir de cuántos VUs se aplana y CPU en `r1-c10.top.txt`]**
- **Efecto de las réplicas:** con 10 VUs, 3 y 5 réplicas deberían bajar la
  latencia y sostener más pedidos por segundo que 1 réplica.
  **[COMPLETAR: comparación r1-c10 / r3-c10 / r5-c10]**
- **Consistencia con la ley de Little:** throughput ≈ concurrencia ÷ latencia
  media. **[COMPLETAR: verificar en dos o tres combinaciones]**
- **Errores:** **[COMPLETAR: % por combinación; si hubo, en cuáles y por qué]**
- **HPA:** el autoescalado responde a carga sostenida en el orden de decenas
  de segundos a minutos y baja recién tras la ventana de estabilización de 5
  minutos. **[COMPLETAR con lo observado]**

> **Si las mediciones se hicieron con la API de prueba (`fake-v1`):**
> declararlo explícitamente. Esa API no ejecuta el modelo, por lo que las
> latencias reflejan el costo de la red, la serialización y el servidor HTTP,
> no el de la inferencia. Los resultados validan la infraestructura (reparto
> entre réplicas, autoescalado, camino de punta a punta), no el rendimiento
> del modelo.

---

## 6. Reflexión crítica sobre la infraestructura

### 6.1 Alcance logrado

- Infraestructura declarativa y reproducible: red, cluster, registro y bucket
  como código (Terraform en CI, OpenTofu en local); servicios con charts de
  Helm parametrizados; despliegue desde
  GitHub Actions sin credenciales de larga duración.
- Separación entre lo efímero (cluster, pods, base) y lo que se conserva
  (bucket de datos y modelos, imágenes), con un procedimiento de apagado que
  no puede borrar los datos por accidente.
- Un generador de tráfico realista (plantas simuladas con fallas inyectables)
  y una batería de carga automatizada que deja la evidencia versionada junto
  con el entorno en que se midió.
- Métricas de la API y del simulador integradas en Prometheus.

### 6.2 Limitaciones

- **Un solo punto de falla en la base:** Postgres corre con una réplica, sin
  replicación ni respaldos automáticos (el respaldo es un `pg_dump` manual).
  Si el disco o el pod fallan, la API no puede registrar predicciones ni
  estado de alarma.
- **Cluster zonal y chico:** una sola zona y como máximo 2 nodos
  `e2-standard-2`. Una caída de la zona deja el servicio fuera de línea, y con
  5 réplicas de la API más Postgres, el simulador y la observabilidad, la
  capacidad del node pool puede ser el verdadero límite de las pruebas.
  **[COMPLETAR: si en la matriz hubo réplicas pendientes por falta de CPU]**
- **Permisos amplios en el bucket:** todos los pods comparten la identidad de
  los nodos (§3.4).
- **Sin exposición externa ni autenticación:** la API solo es accesible
  dentro del cluster; Grafana y Prometheus se consultan por `port-forward`. No
  hay Ingress, TLS ni control de acceso a `/predict`.
- **Escalado reactivo:** el HPA por CPU no absorbe picos de segundos y puede
  no reflejar bien el costo real de cada pedido si la inferencia no es la
  parte dominante.
- **Integración pendiente con el resto del grupo:**
  **[COMPLETAR o borrar según cómo quedó]** el formato definitivo del pedido
  (`window` en el simulador y k6 frente a `readings` en la propuesta de
  contrato), el namespace (`default` en `deploy.yml` frente a `tep` en el
  ServiceMonitor del tablero, en la rama de Rodrigo) y la imagen de
  reentrenamiento.
- **Mediciones acotadas:** un minuto por combinación y una sola repetición;
  no se estimó la variabilidad entre corridas.

### 6.3 Costos

Los recursos que generan costo por hora son los nodos de GKE y los discos
persistentes; el bucket y las imágenes cuestan centavos por mes. Las
decisiones para contenerlos fueron: cluster zonal (un plano de control),
máquinas `e2-standard-2`, máximo 2 nodos, requests chicos, PVC de 2 GiB, y un
procedimiento de apagado completo al terminar cada sesión, verificado con
`gcloud container clusters list` y `gcloud compute disks list`.
**[COMPLETAR: confirmar que se creó la alerta de presupuesto en Facturación y con qué monto]**
**[COMPLETAR: costo real de las sesiones según Facturación → Informes,
filtrando por Kubernetes Engine y Compute Engine]**

### 6.4 Qué faltaría para producción

1. **Workload Identity para GKE** con una cuenta de servicio por componente
   (lectura del bucket para la API, escritura solo para el entrenamiento).
2. **Base administrada** (Cloud SQL con alta disponibilidad y respaldos
   automáticos) o, al menos, Postgres replicado con respaldos programados.
3. **Cluster regional** con nodos en varias zonas, `PodDisruptionBudget` para
   la API y reglas de anti-afinidad para repartir réplicas entre nodos.
4. **Exposición segura:** Ingress o Gateway con TLS, autenticación de las
   plantas y límite de pedidos por cliente.
5. **Secretos en Secret Manager** sincronizados con el cluster, en lugar de un
   secret del repositorio pasado por `helm --set`.
6. **Alertas operativas** de la infraestructura (pods reiniciándose, latencia
   p95, errores 5xx, disco de Postgres) además de la alerta de negocio.
7. **Entornos separados** (desarrollo y producción) con promoción de imágenes
   por versión y aprobación manual antes de desplegar en producción.
8. **Escalado por una métrica de negocio** (pedidos por segundo o latencia)
   además de la CPU, y pruebas de carga repetidas para estimar la variabilidad.
