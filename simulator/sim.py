"""Simulador de plantas del Tennessee Eastman Process (TEP).

Cada "planta" reproduce una corrida de prueba del dataset de Braatz
(dXX_te.dat: 960 lecturas x 52 variables, una lectura cada 3 minutos; en las
corridas con falla, la falla empieza en la fila 160). En cada paso arma la
ventana de las últimas WINDOW lecturas y la manda a la API:

    POST $API_URL/predict   {"plant_id": "plant-1", "window": [[52 floats] x 10]}

El tiempo va acelerado: una lectura cada 180 s / SPEED (SPEED=60 -> cada 3 s),
así una corrida de 48 h simuladas dura 48 min y podemos generar carga sin
esperar días. Se puede inyectar una falla en una planta a los X segundos
(la planta pasa a leer la corrida con falla).

Toda la configuración va por variables de entorno (ver README.md).
Expone /healthz y /metrics (formato Prometheus) en PORT y loguea en JSON.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
import signal
import sys
import threading
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

N_VARS = 52  # 41 mediciones + 11 variables manipuladas
SECONDS_PER_READING = 180  # el TEP registra una lectura cada 3 minutos
DEFAULT_DATA_URL = "https://raw.githubusercontent.com/camaramm/tennessee-eastman-profBraatz/master"
# Solo nombres del dataset (d00 ... d21, con o sin _te): evita rutas raras
# al armar el nombre de archivo o la URL de descarga.
RUN_NAME = re.compile(r"^d\d{2}(_te)?$")
LATENCY_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)


def log(event: str, **fields: object) -> None:
    """Una línea JSON por evento: Loki/kubectl logs la pueden filtrar."""
    record = {"ts": round(time.time(), 3), "event": event, **fields}
    print(json.dumps(record, ensure_ascii=False), flush=True)


# --- configuración ------------------------------------------------------------


def _bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "si", "sí"}


def plant_id(n: int) -> str:
    return f"plant-{n}"


@dataclass(frozen=True)
class Config:
    api_url: str = "http://tep-api:8000"
    plants: int = 3
    speed: float = 60.0
    window: int = 10
    data_source: str = "braatz"  # braatz | synthetic
    data_dir: Path = Path("/data")
    data_url: str = DEFAULT_DATA_URL
    plant_runs: tuple[str, ...] = ("d00_te",)
    fault_plant: str = ""  # "" = sin falla inyectada
    fault_run: str = "d01_te"
    fault_after_s: float = 120.0
    fault_start_row: int = 160
    loop: bool = True
    duration_s: float = 0.0  # 0 = sin límite
    timeout_s: float = 5.0
    log_every: int = 1
    keep_alive: bool = False  # al terminar, seguir vivo (Deployment) en vez de salir
    port: int = 8090

    @property
    def interval_s(self) -> float:
        return SECONDS_PER_READING / self.speed

    @property
    def needed_runs(self) -> list[str]:
        runs = list(dict.fromkeys(self.plant_runs))
        if self.fault_plant and self.fault_run not in runs:
            runs.append(self.fault_run)
        return runs

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Config:
        env = os.environ if env is None else env
        d = cls()

        def get(name: str, default: object) -> str:
            value = env.get(name, "")
            return value.strip() if value.strip() else str(default)

        try:
            cfg = cls(
                api_url=get("API_URL", d.api_url).rstrip("/"),
                plants=int(get("PLANTS", d.plants)),
                speed=float(get("SPEED", d.speed)),
                window=int(get("WINDOW", d.window)),
                data_source=get("DATA_SOURCE", d.data_source).lower(),
                data_dir=Path(get("DATA_DIR", d.data_dir)),
                data_url=get("DATA_URL", d.data_url).rstrip("/"),
                plant_runs=tuple(
                    r.strip()
                    for r in get("PLANT_RUNS", ",".join(d.plant_runs)).split(",")
                    if r.strip()
                ),
                fault_plant=_normalize_plant(env.get("FAULT_PLANT", "")),
                fault_run=get("FAULT_RUN", d.fault_run),
                fault_after_s=float(get("FAULT_AFTER_S", d.fault_after_s)),
                fault_start_row=int(get("FAULT_START_ROW", d.fault_start_row)),
                loop=_bool(get("LOOP", "true")),
                duration_s=float(get("DURATION_S", d.duration_s)),
                timeout_s=float(get("REQUEST_TIMEOUT_S", d.timeout_s)),
                log_every=int(get("LOG_EVERY", d.log_every)),
                keep_alive=_bool(get("KEEP_ALIVE", "false")),
                port=int(get("PORT", d.port)),
            )
        except ValueError as exc:
            raise ValueError(f"variable de entorno inválida: {exc}") from exc
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if self.plants < 1:
            raise ValueError("PLANTS tiene que ser >= 1")
        if self.speed <= 0:
            raise ValueError("SPEED tiene que ser > 0")
        if self.window < 1:
            raise ValueError("WINDOW tiene que ser >= 1")
        if self.data_source not in {"braatz", "synthetic"}:
            raise ValueError("DATA_SOURCE tiene que ser braatz o synthetic")
        if not self.plant_runs:
            raise ValueError("PLANT_RUNS no puede quedar vacío")
        for run in (*self.plant_runs, self.fault_run):
            if not RUN_NAME.match(run):
                raise ValueError(f"corrida inválida: {run!r} (ej. d00_te, d04_te)")
        if self.fault_plant:
            valid = {plant_id(i + 1) for i in range(self.plants)}
            if self.fault_plant not in valid:
                raise ValueError(
                    f"FAULT_PLANT={self.fault_plant} no existe con PLANTS={self.plants}"
                )
        if self.fault_start_row < 0 or self.fault_after_s < 0:
            raise ValueError("FAULT_START_ROW y FAULT_AFTER_S no pueden ser negativos")
        if self.log_every < 1:
            raise ValueError("LOG_EVERY tiene que ser >= 1")


def _normalize_plant(value: str) -> str:
    """Acepta "2" o "plant-2"; vacío = sin falla."""
    value = value.strip()
    if not value:
        return ""
    return plant_id(int(value)) if value.isdigit() else value


# --- datos --------------------------------------------------------------------

Rows = list[list[float]]


def parse_dat(text: str) -> Rows:
    """Lee un .dat de Braatz: números separados por espacios, una lectura por fila."""
    rows = [[float(x) for x in line.split()] for line in text.splitlines() if line.strip()]
    # d00.dat (entrenamiento normal) viene transpuesto: 52 filas x 500 columnas.
    if len(rows) == N_VARS and rows and len(rows[0]) != N_VARS:
        rows = [list(col) for col in zip(*rows, strict=True)]
    if not rows or any(len(r) != N_VARS for r in rows):
        raise ValueError(f"se esperaban filas de {N_VARS} variables")
    return rows


def synthetic_run(name: str, n_rows: int = 960, fault_row: int = 160) -> Rows:
    """Corrida inventada con la misma forma que las reales (para tests y pruebas
    sin internet). d00* es normal; el resto corre 5 variables desde fault_row."""
    rng = random.Random(name)  # misma corrida en cada ejecución
    base = [10.0 * (i + 1) for i in range(N_VARS)]
    faulty = not name.startswith("d00")
    rows = []
    for r in range(n_rows):
        shift = 1.2 if faulty and r >= fault_row else 1.0
        rows.append(
            [(b * shift if i < 5 else b) + rng.gauss(0.0, 0.01 * b) for i, b in enumerate(base)]
        )
    return rows


def load_run(name: str, cfg: Config, client: httpx.Client | None = None) -> Rows:
    if cfg.data_source == "synthetic":
        return synthetic_run(name)
    path = cfg.data_dir / f"{name}.dat"
    if not path.exists():
        url = f"{cfg.data_url}/{name}.dat"
        log("download", run=name, url=url)
        own = client is None
        client = client or httpx.Client(timeout=60.0, follow_redirects=True)
        try:
            resp = client.get(url)
            resp.raise_for_status()
        finally:
            if own:
                client.close()
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")  # se renombra al final: nunca queda a medias
        tmp.write_text(resp.text)
        tmp.replace(path)
    rows = parse_dat(path.read_text())
    log("run_loaded", run=name, rows=len(rows))
    return rows


def load_runs(cfg: Config, client: httpx.Client | None = None) -> dict[str, Rows]:
    runs = {name: load_run(name, cfg, client) for name in cfg.needed_runs}
    for name, rows in runs.items():
        if len(rows) < cfg.window:
            raise ValueError(f"{name} tiene {len(rows)} filas, menos que WINDOW")
    if cfg.fault_plant and cfg.fault_start_row >= len(runs[cfg.fault_run]):
        raise ValueError("FAULT_START_ROW está fuera de la corrida con falla")
    return runs


# --- plantas ------------------------------------------------------------------


class Plant:
    """Una planta que recorre una corrida fila por fila y recuerda la ventana."""

    def __init__(self, pid: str, run: str, rows: Rows, window: int, loop: bool = True):
        self.plant_id = pid
        self.run = run
        self.rows = rows
        self.loop = loop
        self.loop_start = 0
        self.faulted = False
        self.sent = 0
        # Arranca con la ventana llena (primeras `window` lecturas).
        self.buffer: deque[list[float]] = deque(rows[:window], maxlen=window)
        self.row = window  # próxima fila a leer

    def window(self) -> Rows:
        return [list(r) for r in self.buffer]

    def advance(self) -> bool:
        """Suma la próxima lectura a la ventana. False si terminó la corrida."""
        if self.row >= len(self.rows):
            if not self.loop:
                return False
            self.row = self.loop_start
        self.buffer.append(self.rows[self.row])
        self.row += 1
        return True

    def inject_fault(self, run: str, rows: Rows, start_row: int) -> None:
        """Pasa a la corrida con falla, desde la fila donde la falla ya está activa.
        La ventana se va llenando de lecturas con falla de a una, como en la planta real."""
        self.run, self.rows, self.row = run, rows, start_row
        self.loop_start = start_row  # si vuelve a empezar, sigue con falla
        self.faulted = True


# --- métricas y /healthz --------------------------------------------------------


class Metrics:
    """Contadores en memoria, expuestos en formato de texto de Prometheus."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.requests: dict[tuple[str, str], int] = {}
        self.buckets = [0] * (len(LATENCY_BUCKETS) + 1)
        self.latency_sum = 0.0
        self.latency_count = 0
        self.faults: dict[str, int] = {}
        self.skipped: dict[str, int] = {}

    def observe(self, plant: str, status: str, seconds: float) -> None:
        with self._lock:
            key = (plant, status)
            self.requests[key] = self.requests.get(key, 0) + 1
            for i, upper in enumerate(LATENCY_BUCKETS):
                if seconds <= upper:
                    self.buckets[i] += 1
            self.buckets[-1] += 1
            self.latency_sum += seconds
            self.latency_count += 1

    def fault_injected(self, plant: str) -> None:
        with self._lock:
            self.faults[plant] = self.faults.get(plant, 0) + 1

    def ticks_skipped(self, plant: str, n: int) -> None:
        with self._lock:
            self.skipped[plant] = self.skipped.get(plant, 0) + n

    def render(self) -> str:
        with self._lock:
            out = [
                "# HELP sim_requests_total Pedidos a /predict por planta y código HTTP (error = sin respuesta)",
                "# TYPE sim_requests_total counter",
            ]
            for (plant, status), n in sorted(self.requests.items()):
                out.append(f'sim_requests_total{{plant="{plant}",status="{status}"}} {n}')
            out += [
                "# HELP sim_request_seconds Latencia de /predict vista desde el simulador",
                "# TYPE sim_request_seconds histogram",
            ]
            for upper, n in zip(LATENCY_BUCKETS, self.buckets, strict=False):
                out.append(f'sim_request_seconds_bucket{{le="{upper}"}} {n}')
            out.append(f'sim_request_seconds_bucket{{le="+Inf"}} {self.buckets[-1]}')
            out.append(f"sim_request_seconds_sum {self.latency_sum}")
            out.append(f"sim_request_seconds_count {self.latency_count}")
            out += [
                "# HELP sim_faults_injected_total Fallas inyectadas por planta",
                "# TYPE sim_faults_injected_total counter",
            ]
            for plant, n in sorted(self.faults.items()):
                out.append(f'sim_faults_injected_total{{plant="{plant}"}} {n}')
            out += [
                "# HELP sim_ticks_skipped_total Pedidos no enviados porque la API tardó más que el intervalo",
                "# TYPE sim_ticks_skipped_total counter",
            ]
            for plant, n in sorted(self.skipped.items()):
                out.append(f'sim_ticks_skipped_total{{plant="{plant}"}} {n}')
        return "\n".join(out) + "\n"


class State:
    def __init__(self) -> None:
        self.ready = False  # True cuando los datos cargaron y las plantas corren
        self.metrics = Metrics()


def make_handler(state: State) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # nombre que exige http.server
            if self.path == "/healthz":
                code = 200 if state.ready else 503
                body = json.dumps({"status": "ok" if state.ready else "loading"})
                self._send(code, body, "application/json")
            elif self.path == "/metrics":
                self._send(200, state.metrics.render(), "text/plain; version=0.0.4")
            else:
                self._send(404, '{"error":"not found"}', "application/json")

        def _send(self, code: int, body: str, ctype: str) -> None:
            data = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: object) -> None:  # sin ruido de cada probe
            pass

    return Handler


def start_http(port: int, state: State) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(state))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# --- simulación ---------------------------------------------------------------


async def send_window(
    client: httpx.AsyncClient, cfg: Config, plant: Plant, metrics: Metrics
) -> str:
    body = {"plant_id": plant.plant_id, "window": plant.window()}
    start = time.perf_counter()
    try:
        resp = await client.post(f"{cfg.api_url}/predict", json=body, timeout=cfg.timeout_s)
        status, detail = str(resp.status_code), resp.text[:300]
    except httpx.HTTPError as exc:
        status, detail = "error", f"{type(exc).__name__}: {exc}"[:300]
    elapsed = time.perf_counter() - start
    metrics.observe(plant.plant_id, status, elapsed)
    plant.sent += 1
    # Los errores se loguean siempre; los OK, uno de cada LOG_EVERY.
    if status != "200" or plant.sent % cfg.log_every == 0:
        log(
            "predict",
            plant_id=plant.plant_id,
            run=plant.run,
            row=plant.row,
            status=status,
            latency_ms=round(elapsed * 1000, 1),
            response=detail,
        )
    return status


async def run_plant(
    plant: Plant,
    cfg: Config,
    runs: dict[str, Rows],
    client: httpx.AsyncClient,
    metrics: Metrics,
    stop: asyncio.Event,
    started: float,
    delay: float,
) -> None:
    loop = asyncio.get_running_loop()
    if delay and await _wait(stop, delay):
        return
    next_tick = loop.time()
    while not stop.is_set():
        if (
            plant.plant_id == cfg.fault_plant
            and not plant.faulted
            and loop.time() - started >= cfg.fault_after_s
        ):
            plant.inject_fault(cfg.fault_run, runs[cfg.fault_run], cfg.fault_start_row)
            metrics.fault_injected(plant.plant_id)
            log("fault_injected", plant_id=plant.plant_id, run=cfg.fault_run, row=plant.row)
        await send_window(client, cfg, plant, metrics)
        if not plant.advance():
            log("run_finished", plant_id=plant.plant_id, run=plant.run)
            return
        # Ritmo fijo: si un pedido tardó, la próxima lectura no se corre.
        # Si tardó más que el intervalo, los pedidos perdidos NO se mandan
        # después todos juntos (sería una ráfaga): se saltean y se cuentan.
        # La planta igual "produce" esas lecturas: el dataset avanza al ritmo
        # de SPEED aunque la API esté lenta, como en una planta real.
        next_tick += cfg.interval_s
        now = loop.time()
        if next_tick < now:
            skipped = int((now - next_tick) // cfg.interval_s) + 1
            metrics.ticks_skipped(plant.plant_id, skipped)
            next_tick += skipped * cfg.interval_s
            for _ in range(skipped):
                if not plant.advance():
                    log("run_finished", plant_id=plant.plant_id, run=plant.run)
                    return
        if await _wait(stop, max(0.0, next_tick - loop.time())):
            return


async def _wait(stop: asyncio.Event, seconds: float) -> bool:
    """Espera `seconds` o hasta que pidan parar. True si hay que parar."""
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
        return True
    except TimeoutError:
        return False


def build_plants(cfg: Config, runs: dict[str, Rows]) -> list[Plant]:
    plants = []
    for i in range(cfg.plants):
        run = cfg.plant_runs[i % len(cfg.plant_runs)]  # corridas en ronda
        plants.append(Plant(plant_id(i + 1), run, runs[run], cfg.window, cfg.loop))
    return plants


async def simulate(
    cfg: Config,
    runs: dict[str, Rows],
    metrics: Metrics,
    transport: httpx.AsyncBaseTransport | None = None,
    stop: asyncio.Event | None = None,
) -> list[Plant]:
    stop = stop or asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):  # kubectl delete pod -> SIGTERM
        try:
            loop.add_signal_handler(sig, _stop_all, stop)
        except (NotImplementedError, RuntimeError, ValueError):
            pass  # fuera del hilo principal (tests)
    if cfg.duration_s > 0:
        loop.call_later(cfg.duration_s, stop.set)

    plants = build_plants(cfg, runs)
    log(
        "start",
        plants=cfg.plants,
        speed=cfg.speed,
        interval_s=round(cfg.interval_s, 3),
        api_url=cfg.api_url,
        runs=[p.run for p in plants],
        fault_plant=cfg.fault_plant or None,
        fault_after_s=cfg.fault_after_s if cfg.fault_plant else None,
    )
    limits = httpx.Limits(max_connections=cfg.plants)
    async with httpx.AsyncClient(limits=limits, transport=transport) as client:
        started = loop.time()
        # Arranques escalonados: los pedidos se reparten en el intervalo en
        # vez de llegar todos juntos.
        await asyncio.gather(
            *(
                run_plant(
                    p, cfg, runs, client, metrics, stop, started, cfg.interval_s * i / cfg.plants
                )
                for i, p in enumerate(plants)
            )
        )
    log("stop", requests=metrics.latency_count)
    return plants


# Pedido de terminar (SIGTERM de Kubernetes o Ctrl+C). Como el proceso es el
# PID 1 del contenedor, sin un handler propio el kernel ignoraría SIGTERM y
# Kubernetes tendría que esperar 30 s para matarlo.
_terminate = threading.Event()


def _on_signal(*_: object) -> None:
    _terminate.set()


def _stop_all(stop: asyncio.Event) -> None:
    _terminate.set()
    stop.set()


def main() -> int:
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, _on_signal)
    try:
        cfg = Config.from_env()
    except ValueError as exc:
        log("config_error", error=str(exc))
        return 2
    state = State()
    server = start_http(cfg.port, state)
    try:
        runs = load_runs(cfg)
    except (httpx.HTTPError, OSError, ValueError) as exc:
        # Sin datos no hay simulación: salir con error para que se vea
        # (CrashLoopBackOff en Kubernetes) en vez de quedar "vivo" sin hacer nada.
        log("data_error", error=f"{type(exc).__name__}: {exc}")
        server.shutdown()
        return 1
    if _terminate.is_set():  # pidieron terminar mientras bajaba los datos
        server.shutdown()
        return 0
    state.ready = True
    try:
        asyncio.run(simulate(cfg, runs, state.metrics))
        for sig in (signal.SIGTERM, signal.SIGINT):  # asyncio deja los de antes
            signal.signal(sig, _on_signal)
        if cfg.keep_alive and not _terminate.is_set():
            # En un Deployment, salir haría que Kubernetes lo reinicie y las
            # plantas vuelvan a empezar. Queda vivo, sin mandar pedidos, con
            # /metrics disponible, hasta que lo borren.
            log("idle", reason="simulación terminada (DURATION_S o LOOP=false)")
            _terminate.wait()
    finally:
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
