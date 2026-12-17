#!/usr/bin/env bash
# Trabajo final (TEP): matriz de carga réplicas x concurrencia y prueba de HPA.
#
# Contra el cluster al que apunta kubectl (GKE después de deploy.yml):
#   1. Apaga el HPA del release tep-api y fija 1, 3 y 5 réplicas (helm upgrade
#      --reuse-values), esperando el rollout en cada caso.
#   2. Para cada cantidad de réplicas corre k6 DENTRO del cluster como Job con
#      concurrencia 1, 2, 5 y 10 (12 combinaciones) y guarda el resumen JSON de
#      cada corrida, los logs y el consumo de los pods en loadtest/tep/results/.
#   3. Vuelve a prender el HPA (también si algo falla a mitad de camino) y hace
#      una prueba de escalado con carga alta, anotando qué decide el HPA.
#
# Uso (desde la raíz del repo):
#   loadtest/tep/run-matrix.sh --dry-run          # solo imprime los comandos
#   loadtest/tep/run-matrix.sh                    # matriz completa + HPA (~40 min)
#   loadtest/tep/run-matrix.sh --replicas 1 --vus 5 --skip-hpa   # una combinación
#
# Opciones (entre paréntesis, el valor por defecto):
#   --release NOMBRE     release de helm de la API (tep-api)
#   --namespace NS       namespace del release (default)
#   --chart RUTA         chart con el que se hace el upgrade (helm/charts/tep-api)
#   --port N             puerto del Service de la API (8000)
#   --target-url URL     a dónde le pega k6 (http://<Service de la API>:<port>)
#   --replicas "LISTA"   réplicas de la matriz ("1 3 5")
#   --vus "LISTA"        concurrencias de la matriz ("1 2 5 10")
#   --duration D         medición por combinación (1m)
#   --warmup D           calentamiento antes de medir (15s)
#   --settle S           segundos de espera después de cada rollout (20)
#   --format F           cuerpo del pedido: simulator | contrato (simulator)
#   --hpa-vus N          concurrencia de la prueba de HPA (20)
#   --hpa-duration D     duración de la prueba de HPA (5m)
#   --hpa-cooldown S     segundos que se sigue mirando el HPA al terminar (420)
#   --skip-matrix        solo la prueba de HPA
#   --skip-hpa           solo la matriz
#   --out DIR            carpeta de resultados (loadtest/tep/results/<fecha>)
#   --dry-run            imprime los comandos sin ejecutar nada ni crear archivos
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

RELEASE=tep-api
NS=default
CHART="$REPO_ROOT/helm/charts/tep-api"
PORT=8000
TARGET_URL=""
REPLICAS="1 3 5"
VUS_LIST="1 2 5 10"
DURATION=1m
WARMUP=15s
SETTLE=20
FORMAT=simulator
HPA_VUS=20
HPA_DURATION=5m
HPA_COOLDOWN=420
SKIP_MATRIX=0
SKIP_HPA=0
OUT=""
DRY_RUN=0

usage() { sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; }

need_arg() { [ $# -ge 2 ] && [ -n "$2" ] || { echo "falta el valor de $1" >&2; exit 2; }; }

while [ $# -gt 0 ]; do
  case "$1" in
    --release) need_arg "$@"; RELEASE=$2; shift 2 ;;
    --namespace) need_arg "$@"; NS=$2; shift 2 ;;
    --chart) need_arg "$@"; CHART=$2; shift 2 ;;
    --port) need_arg "$@"; PORT=$2; shift 2 ;;
    --target-url) need_arg "$@"; TARGET_URL=$2; shift 2 ;;
    --replicas) need_arg "$@"; REPLICAS=$2; shift 2 ;;
    --vus) need_arg "$@"; VUS_LIST=$2; shift 2 ;;
    --duration) need_arg "$@"; DURATION=$2; shift 2 ;;
    --warmup) need_arg "$@"; WARMUP=$2; shift 2 ;;
    --settle) need_arg "$@"; SETTLE=$2; shift 2 ;;
    --format) need_arg "$@"; FORMAT=$2; shift 2 ;;
    --hpa-vus) need_arg "$@"; HPA_VUS=$2; shift 2 ;;
    --hpa-duration) need_arg "$@"; HPA_DURATION=$2; shift 2 ;;
    --hpa-cooldown) need_arg "$@"; HPA_COOLDOWN=$2; shift 2 ;;
    --skip-matrix) SKIP_MATRIX=1; shift ;;
    --skip-hpa) SKIP_HPA=1; shift ;;
    --out) need_arg "$@"; OUT=$2; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "opción desconocida: $1 (ver --help)" >&2; exit 2 ;;
  esac
done

# El chart tep-api llama al Deployment y al Service igual que al release si
# el nombre contiene "tep-api" (ver _helpers.tpl); si no, <release>-tep-api.
case "$RELEASE" in *tep-api*) DEPLOY=$RELEASE ;; *) DEPLOY=$RELEASE-tep-api ;; esac
TARGET_URL=${TARGET_URL:-http://$DEPLOY:$PORT}
OUT=${OUT:-$SCRIPT_DIR/results/$(date +%Y%m%d-%H%M%S)}
JOB_TPL="$SCRIPT_DIR/k6-tep-job.yaml"

# Validaciones baratas antes de tocar el cluster.
to_seconds() {
  case "$1" in
    *h) echo $(( ${1%h} * 3600 )) ;;
    *m) echo $(( ${1%m} * 60 )) ;;
    *s) echo "${1%s}" ;;
  esac
}
for d in "$DURATION" "$WARMUP" "$HPA_DURATION"; do
  # k6 exige la unidad: "90" a secas no es una duración válida.
  [[ "$d" =~ ^[0-9]+[smh]$ ]] || { echo "duración inválida: $d (usar 30s, 2m, 1h)" >&2; exit 2; }
done
for n in $REPLICAS $VUS_LIST $HPA_VUS $SETTLE $HPA_COOLDOWN $PORT; do
  [[ "$n" =~ ^[0-9]+$ ]] || { echo "número inválido: $n" >&2; exit 2; }
done
case "$FORMAT" in simulator|contrato) ;; *) echo "--format: simulator o contrato" >&2; exit 2 ;; esac
[[ "$TARGET_URL" != *"|"* ]] || { echo "--target-url no puede tener '|'" >&2; exit 2; }

say() { printf '+ %s\n' "$*"; }
run() { say "$(printf '%q ' "$@")"; [ "$DRY_RUN" = 1 ] || "$@"; }
log() { printf '\n== %s\n' "$*"; }

helm_set() {
  # --reuse-values: conserva imagen, bucket y todo lo que puso deploy.yml;
  # solo cambia lo que se pasa con --set.
  run helm upgrade "$RELEASE" "$CHART" -n "$NS" --reuse-values "$@" --wait --timeout 5m
}

HPA_OFF=0
WATCH_PID=""
restore_hpa() {
  if [ -n "$WATCH_PID" ]; then kill "$WATCH_PID" 2>/dev/null || true; WATCH_PID=""; fi
  if [ "$HPA_OFF" = 1 ]; then
    log "Vuelvo a prender el HPA del release $RELEASE"
    # replicaCount=1 deja prolijos los valores (con HPA no se usa).
    # Si falla, HPA_OFF sigue en 1 (el trap de salida lo reintenta) y se
    # devuelve error: no se sigue con la prueba de HPA con el HPA apagado.
    if helm_set --set autoscaling.enabled=true --set replicaCount=1; then
      HPA_OFF=0
    else
      echo "ATENCIÓN: no se pudo prender el HPA. Si 'helm status $RELEASE' dice pending-upgrade, primero 'helm rollback $RELEASE'; después: helm upgrade $RELEASE $CHART -n $NS --reuse-values --set autoscaling.enabled=true" >&2
      return 1
    fi
  fi
}
# Pase lo que pase (error, Ctrl+C), el HPA vuelve a quedar prendido.
trap restore_hpa EXIT
trap 'exit 130' INT TERM

set_replicas() {
  local r=$1
  log "Réplicas fijas: $r (HPA apagado)"
  HPA_OFF=1
  helm_set --set autoscaling.enabled=false --set replicaCount="$r"
  run kubectl -n "$NS" rollout status "deploy/$DEPLOY" --timeout=5m
  if [ "$DRY_RUN" = 0 ]; then
    local ready
    ready=$(kubectl -n "$NS" get deploy "$DEPLOY" -o jsonpath='{.status.readyReplicas}')
    [ "${ready:-0}" = "$r" ] || echo "ATENCIÓN: $r réplicas pedidas y ${ready:-0} listas (¿falta CPU en los nodos? kubectl get pods)" >&2
  fi
  # Deja que los pods nuevos terminen de arrancar antes de medir.
  run sleep "$SETTLE"
}

apply_job() {
  local job=$1 vus=$2 dur=$3
  local subst=(-e "s|__NAME__|$job|g" -e "s|__TARGET_URL__|$TARGET_URL|g"
    -e "s|__VUS__|$vus|g" -e "s|__DURATION__|$dur|g"
    -e "s|__WARMUP__|$WARMUP|g" -e "s|__FORMAT__|$FORMAT|g")
  run kubectl -n "$NS" delete job "$job" --ignore-not-found --wait=true
  say "sed $(printf '%q ' "${subst[@]}")$JOB_TPL | kubectl -n $NS apply -f -"
  [ "$DRY_RUN" = 1 ] || sed "${subst[@]}" "$JOB_TPL" | kubectl -n "$NS" apply -f -
}

wait_job() {
  local job=$1 timeout=$2 waited=0 ok fail
  say "esperar a que el Job $job termine (hasta ${timeout}s)"
  [ "$DRY_RUN" = 1 ] && return 0
  while [ "$waited" -lt "$timeout" ]; do
    ok=$(kubectl -n "$NS" get job "$job" -o jsonpath='{.status.succeeded}' 2>/dev/null || true)
    fail=$(kubectl -n "$NS" get job "$job" -o jsonpath='{.status.failed}' 2>/dev/null || true)
    [ "${ok:-0}" -ge 1 ] && return 0
    # k6 sale con 99 si no se cumple un umbral: el Job queda Failed pero el
    # resumen sirve igual (por ejemplo, para ver la latencia con 1 réplica).
    [ "${fail:-0}" -ge 1 ] && { echo "AVISO: el Job $job terminó con error (ver su .log)" >&2; return 0; }
    sleep 5; waited=$((waited + 5))
  done
  # Colgado: se guardan sus logs y se borra para seguir con la matriz.
  echo "ATENCIÓN: el Job $job no terminó en ${timeout}s; se guarda su log y se borra" >&2
  return 1
}

save_results() {
  local job=$1 name=$2 dur=$3
  say "kubectl -n $NS logs job/$job > $OUT/$name.log"
  say "extraer el JSON entre ===K6_SUMMARY_BEGIN/END=== > $OUT/$name.json"
  say "kubectl -n $NS top pods > $OUT/$name.top.txt"
  say "agregar \"medicion\" (pedidos ÷ $dur) al JSON"
  [ "$DRY_RUN" = 1 ] && return 0
  kubectl -n "$NS" logs "job/$job" > "$OUT/$name.log" || true
  sed -n '/^===K6_SUMMARY_BEGIN===$/,/^===K6_SUMMARY_END===$/p' "$OUT/$name.log" \
    | sed '1d;$d' > "$OUT/$name.json"
  [ -s "$OUT/$name.json" ] || echo "ATENCIÓN: $name sin resumen JSON (ver $name.log)" >&2
  # CPU y memoria al final de la corrida (metrics-server promedia ~1 min).
  kubectl -n "$NS" top pods > "$OUT/$name.top.txt" 2>&1 || true
  # El "rate" de k6 divide por la duración TOTAL (calentamiento incluido):
  # el throughput real de la medición es count ÷ DURATION. Se agrega al JSON
  # como "medicion" (si hay jq; si no, se calcula después con esa fórmula).
  if command -v jq >/dev/null 2>&1 && [ -s "$OUT/$name.json" ]; then
    local secs; secs=$(to_seconds "$dur")
    if jq --argjson s "$secs" '.medicion = {duracion_s: $s,
          pedidos: (.metrics["http_reqs{scenario:measure}"].count // null),
          pedidos_por_s: ((.metrics["http_reqs{scenario:measure}"].count // 0) / $s)}' \
        "$OUT/$name.json" > "$OUT/$name.json.tmp"; then
      mv "$OUT/$name.json.tmp" "$OUT/$name.json"
    else
      rm -f "$OUT/$name.json.tmp"
    fi
    jq -r --arg n "$name" '
      .metrics as $m
      | ($m["http_req_duration{scenario:measure}"] // {}) as $d
      | ($m["http_req_failed{scenario:measure}"] // {}) as $f
      | "\($n): p50=\($d.med // "?")ms p95=\($d["p(95)"] // "?")ms req/s=\(if .medicion.pedidos_por_s then (.medicion.pedidos_por_s * 10 | round / 10) else "?" end) errores=\($f.value // "?")"
    ' "$OUT/$name.json" || true
  fi
}

run_k6() {
  local name=$1 vus=$2 dur=$3
  local job="k6-tep-$name"
  local timeout=$(( $(to_seconds "$dur") + $(to_seconds "$WARMUP") + 240 ))
  log "k6 $name: $vus VUs durante $dur (+ $WARMUP de calentamiento) contra $TARGET_URL"
  apply_job "$job" "$vus" "$dur"
  if wait_job "$job" "$timeout"; then
    save_results "$job" "$name" "$dur"
  else
    save_results "$job" "$name" "$dur"
    run kubectl -n "$NS" delete job "$job" --ignore-not-found
  fi
}

# ---------------------------------------------------------------------------
if [ "$DRY_RUN" = 0 ]; then
  for t in kubectl helm; do
    command -v "$t" >/dev/null 2>&1 || { echo "falta $t" >&2; exit 1; }
  done
  helm status "$RELEASE" -n "$NS" >/dev/null || { echo "no existe el release $RELEASE en $NS (¿corriste deploy.yml?)" >&2; exit 1; }
else
  echo "MODO --dry-run: solo se imprimen los comandos, no se toca el cluster ni se crean archivos."
fi

log "Preparación: carpeta de resultados, ConfigMap con el script y datos del entorno"
run mkdir -p "$OUT"
say "kubectl -n $NS create configmap k6-tep --from-file=k6-tep.js --from-file=tep-rows.json --dry-run=client -o yaml | kubectl -n $NS apply -f -"
if [ "$DRY_RUN" = 0 ]; then
  kubectl -n "$NS" create configmap k6-tep \
    --from-file=k6-tep.js="$SCRIPT_DIR/k6-tep.js" \
    --from-file=tep-rows.json="$SCRIPT_DIR/tep-rows.json" \
    --dry-run=client -o yaml | kubectl -n "$NS" apply -f -
fi
# Lo que el informe necesita para que la medición sea reproducible.
say "guardar contexto, nodos, imagen y valores del release en $OUT/entorno.txt"
if [ "$DRY_RUN" = 0 ]; then
  {
    echo "fecha: $(date -Is)"
    echo "contexto: $(kubectl config current-context)"
    echo "parámetros: replicas='$REPLICAS' vus='$VUS_LIST' duration=$DURATION warmup=$WARMUP format=$FORMAT hpa_vus=$HPA_VUS hpa_duration=$HPA_DURATION target=$TARGET_URL"
    echo "imagen: $(kubectl -n "$NS" get deploy "$DEPLOY" -o jsonpath='{.spec.template.spec.containers[0].image}')"
    echo; echo "## nodos"; kubectl get nodes -o wide
    echo; echo "## valores del release"; helm get values "$RELEASE" -n "$NS" | grep -v -i password || true
  } > "$OUT/entorno.txt"
fi

if [ "$SKIP_MATRIX" = 0 ]; then
  for r in $REPLICAS; do
    set_replicas "$r"
    for v in $VUS_LIST; do
      run_k6 "r$r-c$v" "$v" "$DURATION"
    done
  done
fi

if [ "$SKIP_HPA" = 0 ]; then
  # Arranca de 1 réplica para ver cómo el HPA sube y después baja.
  set_replicas 1
  # Con HPA_OFF=1, restore_hpa lo prende aunque el release viniera sin HPA.
  restore_hpa
  run kubectl -n "$NS" rollout status "deploy/$DEPLOY" --timeout=5m
  log "Prueba de HPA: $HPA_VUS VUs durante $HPA_DURATION, el HPA decide las réplicas"
  say "cada 15 s: kubectl get hpa,deploy >> $OUT/hpa-watch.txt (en segundo plano)"
  if [ "$DRY_RUN" = 0 ]; then
    (
      while true; do
        # || true: un error pasajero de kubectl no corta el registro.
        { date +%T; kubectl -n "$NS" get hpa "$DEPLOY" --no-headers 2>&1 || true
          kubectl -n "$NS" get deploy "$DEPLOY" --no-headers 2>&1 || true; echo; } >> "$OUT/hpa-watch.txt"
        sleep 15
      done
    ) &
    WATCH_PID=$!
  fi
  run_k6 "hpa-c$HPA_VUS" "$HPA_VUS" "$HPA_DURATION"
  # El HPA baja réplicas recién después de ~5 min sin carga (ventana de
  # estabilización) más lo que tarda metrics-server en ver la CPU baja:
  # con 7 min de observación la bajada queda en hpa-watch.txt.
  run sleep "$HPA_COOLDOWN"
  if [ -n "$WATCH_PID" ]; then kill "$WATCH_PID" 2>/dev/null || true; WATCH_PID=""; fi
  run kubectl -n "$NS" describe hpa "$DEPLOY"
fi

log "Listo. Resultados en $OUT"
[ "$DRY_RUN" = 1 ] || ls -1 "$OUT"
