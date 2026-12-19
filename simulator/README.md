# Simulador de plantas TEP

Genera carga realista para la API de detección de fallas: simula **N plantas en
paralelo**, cada una reproduciendo una corrida del Tennessee Eastman Process
(dataset de Braatz), y manda en cada paso la ventana de las últimas 10 lecturas
a `POST $API_URL/predict`.

## Contrato del pedido (PROVISORIO)

> **Provisorio hasta que Santi confirme el formato de su API.** Si cambia, se
> toca solo `send_window()` en `sim.py` y este README.

```http
POST /predict
Content-Type: application/json

{
  "plant_id": "plant-1",
  "window": [
    [52 números],   // lectura t-9 (la más vieja)
    ...
    [52 números]    // lectura t (la más nueva)
  ]
}
```

- `window`: 10 filas (configurable con `WINDOW`), cada una con las **52 variables**
  del TEP en el orden del dataset (XMEAS 1–41 y XMV 1–11), sin columna de tiempo.
- La respuesta no se interpreta: se registra el código HTTP, la latencia y los
  primeros 300 caracteres del cuerpo.

## Datos

- Corridas de prueba `dXX_te.dat` de <https://github.com/camaramm/tennessee-eastman-profBraatz>:
  960 lecturas × 52 variables, una cada 3 min (48 h). En `d01_te` … `d21_te`
  la falla empieza en la **fila 160** (hora 8). `d00_te` es operación normal.
- `d00.dat` (entrenamiento) viene **transpuesto** (52 × 500): el lector lo detecta y lo da vuelta.
- Al arrancar se descargan solo las corridas que se usan a `DATA_DIR` (en el chart, un
  `emptyDir`); si ya están, no se bajan de nuevo.
- `DATA_SOURCE=synthetic` usa corridas inventadas con la misma forma (sin internet:
  tests, smoke test del CI, pruebas rápidas).

## Tiempo acelerado

La planta real da una lectura cada 180 s. Con `SPEED=60` el simulador manda una
cada **180 / 60 = 3 s** por planta: una corrida de 48 h dura 48 min. Pedidos por
segundo aproximados = `PLANTS × SPEED / 180` (10 plantas a SPEED 60 ≈ 3,3 pedidos/s).

## Configuración (variables de entorno)

| Variable | Por defecto | Qué hace |
|---|---|---|
| `API_URL` | `http://tep-api:8000` | Base de la API; se le agrega `/predict` |
| `PLANTS` | `3` | Cantidad de plantas en paralelo (`plant-1` … `plant-N`) |
| `SPEED` | `60` | Aceleración: una lectura cada `180/SPEED` s |
| `WINDOW` | `10` | Lecturas por ventana |
| `PLANT_RUNS` | `d00_te` | Corridas, separadas por coma, repartidas en ronda entre las plantas (ej. `d00_te,d04_te`) |
| `FAULT_PLANT` | vacío | Planta donde se inyecta la falla (`2` o `plant-2`); vacío = sin inyección |
| `FAULT_RUN` | `d01_te` | Corrida con falla a la que pasa esa planta |
| `FAULT_AFTER_S` | `120` | Segundos reales desde que empieza la simulación (ya con los datos cargados) hasta inyectar la falla |
| `FAULT_START_ROW` | `160` | Fila de `FAULT_RUN` desde la que se sigue (la falla ya está activa) |
| `LOOP` | `true` | Al terminar la corrida, vuelve a empezar (si no, la planta se detiene) |
| `DURATION_S` | `0` | Deja de mandar pedidos a los N segundos (0 = sin límite) |
| `KEEP_ALIVE` | `false` | Al terminar (`DURATION_S` o `LOOP=false`), seguir vivo con `/metrics` en vez de salir. El chart lo pone en `true`: en un Deployment, salir haría que Kubernetes reinicie el pod y las plantas vuelvan a empezar |
| `REQUEST_TIMEOUT_S` | `5` | Timeout de cada POST |
| `LOG_EVERY` | `1` | Loguea 1 de cada N respuestas OK por planta (los errores siempre) |
| `DATA_SOURCE` | `braatz` | `braatz` o `synthetic` |
| `DATA_DIR` | `/data` | Dónde se guardan las corridas |
| `DATA_URL` | raw de GitHub del dataset | De dónde se bajan |
| `PORT` | `8090` | Puerto de `/healthz` y `/metrics` |

## Endpoints propios

- `GET /healthz`: 503 mientras carga los datos, 200 cuando las plantas ya corren.
  Si los datos no cargan, el proceso termina con error (en Kubernetes se ve como `CrashLoopBackOff`).
- `GET /metrics`: `sim_requests_total{plant,status}` (`status="error"` = la API no respondió),
  `sim_request_seconds` (histograma de latencia vista desde el cliente), `sim_faults_injected_total{plant}` y
  `sim_ticks_skipped_total{plant}` (pedidos no enviados porque la API tardó más que el intervalo: no se
  recuperan después todos juntos, para no generar ráfagas; las lecturas igual avanzan, así el dataset
  sigue al ritmo de `SPEED`).

Logs: una línea JSON por evento (`start`, `download`, `predict`, `fault_injected`, `stop`, errores).

## Uso local

```bash
cd simulator
uv run --python 3.12 --with-requirements requirements.txt --with pytest --with httpx pytest -q

# Contra una API en localhost:8000, 3 plantas, falla en la 2 a los 30 s:
API_URL=http://localhost:8000 PLANTS=3 SPEED=600 FAULT_PLANT=2 FAULT_AFTER_S=30 \
  DATA_DIR=/tmp/tep uv run --python 3.12 --with-requirements requirements.txt python sim.py
```

En Kubernetes se instala con el chart `helm/charts/simulator`.

## API de prueba (`dev/`)

`dev/fake_api.py` respeta el contrato de arriba y contesta siempre `"fault": false`.
Sirve para practicar en k3d con el chart `tep-api` real hasta que exista la imagen
de Santi (`docker build -t tep-api:local simulator/dev`). No se publica ni se despliega en GKE.
