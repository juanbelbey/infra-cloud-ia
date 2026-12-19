# Repaso del bloque 4 — Resumen de resultados, informe y defensa

Este bloque no agrega infraestructura nueva: deja listo lo que falta para
**entregar**. La práctica de este bloque es el fin de semana en sí:
`docs/tep/CHECKLIST_ENTREGA.md`, de arriba abajo.

---

## 1. Qué se hizo, de alto nivel

```
 run-matrix.sh ──► results/<fecha>/ r1-c1.json … r5-c10.json, hpa-c20.json, entorno.txt, hpa-watch.txt
                           │
 summarize.py ────────────►├─ resumen.csv       (una fila por corrida)
                           ├─ resumen.md        (tabla completa + tablas réplicas × VUs)
                           ├─ latencia_p95.png  (p95 vs. VUs, una línea por réplicas)
                           └─ throughput.png    (pedidos/s vs. VUs)
                                    │
 INFORME_infra.md ◄─────────────────┘  huecos [COMPLETAR con summarize.py]
```

| Archivo | Para qué |
|---|---|
| `loadtest/tep/summarize.py` | Junta los resúmenes de k6 en tabla y gráficos |
| `loadtest/tep/tests/` | 17 tests con un resumen de k6 de ejemplo (inventado, marcado como tal) |
| `loadtest/tep/requirements.txt`, `pytest.ini` | matplotlib para los gráficos; los tests corren en `ci.yml` |
| `docs/tep/INFORME_infra.md` | Borrador de tus secciones del informe |
| `docs/tep/CHECKLIST_ENTREGA.md` | Qué hacer el sábado y el domingo, en orden, con comandos |
| `docs/tep/DEPLOY.md` §7 | Suma cómo correr `summarize.py` |
| `.github/workflows/ci.yml` | Suma `loadtest/tep` a la matriz de tests (no a build ni publish) |

## 2. Conceptos de este bloque

### De dónde sale cada número de la tabla

| Columna | Métrica de k6 | Por qué esa |
|---|---|---|
| p50, p95, p99, máx | `http_req_duration{scenario:measure}` → `med`, `p(95)`, … | La submétrica `{scenario:measure}` excluye el calentamiento |
| Pedidos | `http_reqs{scenario:measure}.count` | Pedidos completados durante la medición |
| Pedidos/s | `medicion.pedidos_por_s` (lo agrega `run-matrix.sh`) o `count ÷ duración` | El `rate` de k6 divide por la duración **total**, con calentamiento: daría menos |
| Errores (%) | `http_req_failed{scenario:measure}.value × 100` | `value` es la fracción de pedidos fallidos |

Si un JSON no trae las submétricas, el script usa las generales y lo escribe
en la columna "nota": no lo esconde. Si un JSON está vacío o roto, la fila
queda vacía (y en las tablas réplicas × VUs aparece `—`).

### Por qué la tabla réplicas × VUs

Es la forma de leer la matriz de un vistazo: una fila por cantidad de
réplicas, una columna por concurrencia. Leyendo **una columna** (misma carga)
ves el efecto de agregar réplicas; leyendo **una fila** (mismas réplicas) ves
cuándo se satura.

### Los gráficos

Una línea por cantidad de réplicas, con colores y marcadores distintos (si dos
líneas se pisan, por ejemplo con 1 VU, se siguen distinguiendo). Eje Y desde
cero para no exagerar diferencias. Un solo eje por gráfico: latencia y
throughput tienen unidades distintas y van en dos gráficos separados.

## 3. Comandos que tenés que poder explicar

`python3 loadtest/tep/summarize.py [CARPETA] [--out DIR] [--no-plots]` ·
`python3 -m pytest -q` · `jq '.metrics["http_req_duration{scenario:measure}"]' rN-cM.json` ·
`grep -n COMPLETAR docs/tep/INFORME_infra.md` · `git merge --squash` ·
`git checkout <rama> -- <rutas>`

---

## 4. Defensa de la parte de infraestructura

### Resumen de 90 segundos

> "Mi parte fue la infraestructura, el simulador y las pruebas de carga. Todo
> corre en GCP, en la región us-central1: un cluster de GKE zonal con nodos
> e2-standard-2 que escala de 1 a 2, definido como código y desplegado con
> Terraform y Helm desde GitHub Actions, que se autentica por OIDC sin ninguna clave guardada.
>
> Adentro hay tres servicios. La API es un Deployment sin estado: cada pedido
> trae la ventana completa de 10 lecturas, así que cualquier réplica lo puede
> atender y un HPA por CPU la escala de 1 a 5. Lo que tiene que persistir va a
> PostgreSQL, que es un StatefulSet con un disco persistente. Y un simulador
> reproduce corridas reales del Tennessee Eastman para varias plantas, con el
> tiempo acelerado 60 veces y la posibilidad de inyectar una falla.
>
> Los datos y los modelos viven en un bucket aparte, con su propio estado de
> OpenTofu, para que ningún despliegue ni apagado lo pueda borrar. Los pods
> acceden con la cuenta de los nodos, que es la limitación principal: en
> producción usaría Workload Identity con una cuenta por servicio.
>
> Para medir, corrí k6 adentro del cluster con 1, 3 y 5 réplicas y 1 a 10
> usuarios concurrentes, con el HPA apagado, y después una prueba con el HPA
> prendido. [COMPLETAR: el resultado principal en una frase, por ejemplo
> cómo cambia el p95 con 10 usuarios entre 1 y 5 réplicas.] Al terminar cada
> sesión se apaga todo con un procedimiento que deja solo el bucket."

### Preguntas probables

<details><summary>1. ¿Por qué la API es un Deployment y Postgres un StatefulSet?</summary>

La API no guarda estado entre pedidos (la ventana viene en el pedido), así que
sus pods son intercambiables: un Deployment los crea, borra y mueve libremente
y el HPA puede cambiar la cantidad. Postgres guarda datos: el StatefulSet le da
una identidad estable (`postgres-0`) y le asocia siempre el mismo
PersistentVolumeClaim, que sobrevive a reinicios. Un Deployment no garantiza
que el pod nuevo monte el mismo disco.
</details>

<details><summary>2. ¿Por qué la ventana viaja en el pedido y no se guarda en la API?</summary>

Si cada pod acumulara la ventana de cada planta, los pedidos de una planta
tendrían que llegar siempre al mismo pod (afinidad de sesión), el HPA no podría
agregar o sacar pods sin perder ventanas y un reinicio borraría el historial.
Con la ventana en el pedido, cualquier réplica responde igual. Lo que sí es
estado va a Postgres, compartido por todas las réplicas (qué guarda
exactamente lo decide la API de Santi: confirmalo con él antes de la defensa).
</details>

<details><summary>3. ¿Cómo decide el HPA cuántas réplicas poner?</summary>

Cada 15 s mira la CPU promedio de los pods (de metrics-server) **relativa al
request** (100m) y calcula ⌈réplicas × CPU actual ÷ 60 %⌉, entre 1 y 5. Sube en
decenas de segundos a un par de minutos (medición, ciclo y arranque del pod) y
para bajar espera una ventana de estabilización de 5 minutos. Sirve para carga
sostenida, no para picos de segundos.
</details>

<details><summary>4. ¿Por qué apagaron el HPA en la matriz?</summary>

Porque la consigna compara 1, 3 y 5 réplicas fijas. Con el HPA prendido la
cantidad de réplicas cambiaría durante la medición y no se sabría qué
configuración midió cada número. El script lo apaga con
`helm upgrade --reuse-values --set autoscaling.enabled=false --set replicaCount=N`
y un `trap` lo vuelve a prender aunque falle.
</details>

<details><summary>5. ¿Por qué k6 corre adentro del cluster?</summary>

Para medir el mismo camino que usan las plantas: el Service de la API, que
reparte entre las réplicas. Con `port-forward` toda la carga va a un solo pod y
la latencia incluye internet y el túnel. Además cada usuario virtual abre una
conexión nueva por pedido, porque el Service reparte por conexión.
</details>

<details><summary>6. ¿Qué es el p95 y por qué no usaron el promedio?</summary>

El valor por debajo del cual está el 95 % de las latencias: lo que siente el
peor de cada 20 pedidos. El promedio se distorsiona con pocos valores extremos
y esconde la cola; el p95 sube primero cuando el sistema empieza a hacer cola.
</details>

<details><summary>7. ¿Cómo se autentica GitHub Actions en GCP?</summary>

Con Workload Identity Federation: el workflow pide un token OIDC a GitHub y GCP
lo cambia por credenciales temporales de una cuenta de servicio, solo si el
token viene del repo `Rodzilla92/infra-cloud-ia`. No hay clave JSON que se
pueda filtrar o haya que rotar. Por eso los deploys salen del repo del grupo y
no de los forks.
</details>

<details><summary>8. ¿Cómo accede la API al bucket y qué limitación tiene?</summary>

Con la cuenta de servicio de los nodos de GKE, a la que OpenTofu le da
`storage.objectAdmin` solo sobre ese bucket: no hay claves. La limitación es
que el permiso es de todos los pods del cluster, no solo de la API. Con
Workload Identity para GKE cada ServiceAccount de Kubernetes tendría su propia
cuenta de GCP: lectura para la API, escritura solo para el reentrenamiento.
</details>

<details><summary>9. ¿Por qué el simulador acelera el tiempo y qué consecuencia tiene?</summary>

El TEP da una lectura cada 3 min: a ritmo real, ver una falla y su detección
llevaría horas. Con SPEED 60 manda una lectura cada 3 s por planta (48 h de
proceso en 48 min) y la carga es PLANTAS × SPEED / 180 pedidos por segundo. La
consecuencia: la demora de detección se mide en minutos de proceso (muestra ×
3), no en segundos de reloj, y una regla `for:` de Prometheus no equivale a "N
lecturas seguidas".
</details>

<details><summary>10. ¿Cuánto cuesta y qué le falta para producción?</summary>

Lo que cuesta por hora son los nodos y los discos; por eso cluster zonal,
e2-standard-2, máximo 2 nodos y apagado completo al terminar cada sesión (el
bucket y las imágenes cuestan centavos). [COMPLETAR: costo real de
Facturación.] Para producción: Workload Identity por servicio, base
administrada con alta disponibilidad y respaldos, cluster regional, Ingress con
TLS y autenticación, secretos en Secret Manager, alertas de infraestructura y
entornos separados de desarrollo y producción.
</details>

<details><summary>Extra: ¿qué pasa con los datos de Postgres al apagar?</summary>

Se pierden: el apagado borra el cluster, y con él el Secret; una PVC que
quedara sería un disco huérfano que se sigue cobrando. Lo que importe se
respalda antes con `pg_dump` al bucket. El bucket no se toca: vive en otra raíz
de OpenTofu con `force_destroy = false`.
</details>

### Si te preguntan por los números

Tené abierto `resumen.md`. Tres cosas para decir con los datos reales:
1. **El piso** (1 VU): lo que tarda un pedido sin cola; igual con 1 y 5 réplicas.
2. **La saturación** (1 réplica): desde cuántos VUs el throughput deja de
   crecer y el p95 se dispara.
3. **El efecto de escalar** (10 VUs): cuánto baja el p95 y sube el throughput
   con 3 y 5 réplicas.

Si usaste la API de prueba, decilo de entrada: valida la infraestructura (el
reparto entre réplicas, el HPA, el camino completo), no la velocidad del
modelo.
