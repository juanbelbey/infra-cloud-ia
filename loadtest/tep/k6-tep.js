// Trabajo final (TEP): prueba de carga de POST /predict con el pedido real
// de la API, una ventana de 10 lecturas x 52 variables por pedido.
//
// Concurrencia = VUS: cada usuario virtual manda un pedido, espera la
// respuesta y manda el siguiente (sin pausa si SLEEP=0). Así "concurrencia 5"
// significa 5 pedidos en vuelo todo el tiempo, que es lo que pide la consigna.
//
// En el cluster lo corre loadtest/tep/run-matrix.sh como Job (no por
// port-forward: así la carga pasa por el Service y se reparte entre réplicas).
// A mano, contra una API local:
//   k6 run -e TARGET_URL=http://localhost:8000 -e VUS=2 -e DURATION=30s loadtest/tep/k6-tep.js
//
// Variables (todas opcionales):
//   TARGET_URL   base de la API (default http://tep-api:8000, el Service del chart)
//   VUS          usuarios virtuales = pedidos concurrentes (default 1)
//   DURATION     duración de la medición (default 1m)
//   WARMUP       calentamiento previo con los mismos VUS, fuera de la medición
//                (default 15s; "0s" lo saltea)
//   SLEEP        segundos de pausa entre pedidos de cada VU (default 0)
//   FAULT_SHARE  fracción de ventanas con falla, 0 a 1 (default 0.2)
//   FORMAT       "simulator" (default): {"plant_id", "window"}, el del simulador
//                y la API de prueba; "contrato": {"plant_id", "run_id",
//                "sample_index", "sample_timestamp", "readings"}, el propuesto
//                en docs/tf/contrato-integracion.md del upstream. Se usa el que
//                termine implementando la API de Santi.
import http from "k6/http";
import { check, sleep } from "k6";

const ROWS = JSON.parse(open("./tep-rows.json"));
const WINDOW = 10;

const TARGET_URL = (__ENV.TARGET_URL || "http://tep-api:8000").replace(/\/$/, "");
const VUS = Number(__ENV.VUS || 1);
const DURATION = __ENV.DURATION || "1m";
const WARMUP = __ENV.WARMUP || "15s";
const SLEEP = Number(__ENV.SLEEP || 0);
const FAULT_SHARE = Number(__ENV.FAULT_SHARE || 0.2);
const FORMAT = __ENV.FORMAT || "simulator";
// Identifica la corrida (en el Job, el UID del pod): con el formato
// "contrato" la clave idempotente es (plant_id, run_id, sample_index) y no
// queremos que la API deduplique pedidos de una corrida anterior.
const TEST_ID = __ENV.TEST_ID || `${Date.now()}`;

const hasWarmup = !/^0+[a-z]*$/.test(WARMUP);

const scenarios = {
  // La medición: VUS constantes durante DURATION.
  measure: {
    executor: "constant-vus",
    vus: VUS,
    duration: DURATION,
    startTime: hasWarmup ? WARMUP : "0s",
  },
};
if (hasWarmup) {
  // El calentamiento llena conexiones y cachés de la API; sus números no
  // entran en las métricas {scenario:measure} del resumen.
  // gracefulStop 0s: los pedidos del calentamiento no se solapan con la medición.
  scenarios.warmup = { executor: "constant-vus", vus: VUS, duration: WARMUP, gracefulStop: "0s" };
}

export const options = {
  scenarios,
  // Una conexión nueva por pedido: kube-proxy reparte por conexión, así que
  // con keep-alive las réplicas que agrega el HPA no recibirían carga de los
  // VUs que ya estaban conectados. La latencia incluye abrir la conexión
  // (dentro del cluster, menos de un milisegundo).
  noVUConnectionReuse: true,
  // p50 = la mediana, p95 = el 95 % de los pedidos tardó menos que esto.
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
  // Los umbrales sobre {scenario:measure} hacen que el resumen JSON traiga
  // esas submétricas: son los números que van al informe.
  thresholds: {
    "http_req_duration{scenario:measure}": ["p(95)<2000"],
    "http_req_failed{scenario:measure}": ["rate<0.05"],
    "http_reqs{scenario:measure}": ["count>0"],
    "checks{scenario:measure}": ["rate>0.95"],
  },
};

// Ventana deslizante: cada VU recorre las filas como una planta distinta.
// Solo ventanas completas dentro del fragmento (inicio 0 .. filas - WINDOW):
// si diera la vuelta, uniría la última fila con las primeras y la ventana no
// sería de lecturas consecutivas (el contrato pide lecturas sin huecos).
function windowAt(rows, start) {
  const starts = rows.length - WINDOW + 1;
  if (starts < 1) throw new Error(`hacen falta al menos ${WINDOW} filas y hay ${rows.length}`);
  return rows.slice(start % starts, (start % starts) + WINDOW);
}

export default function () {
  const fault = Math.random() < FAULT_SHARE;
  const rows = fault ? ROWS.fault : ROWS.normal;
  const sample = __ITER + WINDOW - 1; // índice de la última lectura de la ventana
  const plantId = `k6-plant-${__VU}`;
  const window = windowAt(rows, __ITER + __VU);

  let body;
  if (FORMAT === "contrato") {
    body = {
      plant_id: plantId,
      run_id: `k6-${TEST_ID}-vu${__VU}`,
      sample_index: sample,
      sample_timestamp: new Date().toISOString(),
      readings: window,
    };
  } else {
    body = { plant_id: plantId, window };
  }

  const res = http.post(`${TARGET_URL}/predict`, JSON.stringify(body), {
    headers: { "Content-Type": "application/json" },
    tags: { name: "predict" }, // una sola serie aunque cambie el cuerpo
  });
  check(res, { "predict 200": (r) => r.status === 200 });

  if (SLEEP > 0) sleep(SLEEP);
}
