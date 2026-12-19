#!/usr/bin/env python3
"""Junta los resúmenes de k6 de run-matrix.sh en una tabla y dos gráficos.

Lee los JSON de una carpeta de resultados (loadtest/tep/results/<fecha>/):
  rN-cM.json   una combinación de la matriz (N réplicas fijas, M VUs)
  hpa-cM.json  la prueba con el HPA prendido (se informa aparte)
y escribe en la misma carpeta (o en --out):
  resumen.csv          una fila por corrida: réplicas, VUs, pedidos, p50, p95,
                       p99, máximo, throughput y % de errores
  resumen.md           la misma tabla en Markdown, más las tablas p95 y
                       throughput réplicas x concurrencia (para el informe)
  latencia_p95.png     p95 vs. concurrencia, una línea por cantidad de réplicas
  throughput.png       pedidos/s vs. concurrencia, ídem

Uso (desde la raíz del repo):
  python3 loadtest/tep/summarize.py                         # la carpeta más nueva de results/
  python3 loadtest/tep/summarize.py loadtest/tep/results/20261219-153000
  python3 loadtest/tep/summarize.py DIR --out /tmp/resumen --no-plots

De dónde sale cada número (resumen de k6, --summary-export):
  p50 / p95 / p99 / máx  http_req_duration{scenario:measure}: med, p(95), p(99), max
  pedidos                http_reqs{scenario:measure}.count
  throughput             medicion.pedidos_por_s (lo agrega run-matrix.sh); si
                         falta, pedidos ÷ duración de la medición. NO se usa el
                         "rate" de k6: divide por la duración total, con el
                         calentamiento incluido.
  % errores              http_req_failed{scenario:measure}.value × 100
Si el JSON no trae las submétricas {scenario:measure}, se usan las métricas
generales (incluyen el calentamiento) y la fila lo dice en la columna "nota".
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

RESULTS_DIR = Path(__file__).resolve().parent / "results"
MATRIX_RE = re.compile(r"^r(\d+)-c(\d+)\.json$")
HPA_RE = re.compile(r"^hpa-c(\d+)\.json$")
DURATION_RE = re.compile(r"^(\d+)([smh])$")

# Duraciones por defecto de run-matrix.sh (se usan solo si el JSON no trae
# "medicion" y entorno.txt no dice otra cosa).
DEFAULT_DURATION_S = 60
DEFAULT_HPA_DURATION_S = 300

CSV_COLUMNS = [
    "prueba", "replicas", "vus", "pedidos", "p50_ms", "p95_ms", "p99_ms",
    "max_ms", "pedidos_por_s", "errores_pct", "nota",
]


@dataclass
class Row:
    prueba: str  # "matriz" o "hpa"
    replicas: int | None  # None en la prueba de HPA (las decide el HPA)
    vus: int
    pedidos: int | None
    p50_ms: float | None
    p95_ms: float | None
    p99_ms: float | None
    max_ms: float | None
    pedidos_por_s: float | None
    errores_pct: float | None
    notas: list[str] = field(default_factory=list)

    @property
    def nota(self) -> str:
        return "; ".join(self.notas)


def to_seconds(text: str) -> int | None:
    """'1m' -> 60, '15s' -> 15, '1h' -> 3600 (el formato de run-matrix.sh)."""
    m = DURATION_RE.match(text.strip())
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2)
    return n * {"s": 1, "m": 60, "h": 3600}[unit]


def read_durations(folder: Path) -> tuple[int, int]:
    """Duración de la matriz y de la prueba de HPA según entorno.txt."""
    duration, hpa_duration = DEFAULT_DURATION_S, DEFAULT_HPA_DURATION_S
    env = folder / "entorno.txt"
    if env.is_file():
        for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("parámetros:"):
                for key, value in re.findall(r"(\w+)=(\S+)", line):
                    secs = to_seconds(value)
                    if key == "duration" and secs:
                        duration = secs
                    elif key == "hpa_duration" and secs:
                        hpa_duration = secs
    return duration, hpa_duration


def _metric(metrics: dict, name: str, notas: list[str]) -> dict | None:
    """La submétrica de la medición; si falta, la general (con aviso)."""
    scoped = metrics.get(f"{name}{{scenario:measure}}")
    if scoped is not None:
        return scoped
    general = metrics.get(name)
    if general is not None:
        aviso = "sin submétricas {scenario:measure}: incluye el calentamiento"
        if aviso not in notas:
            notas.append(aviso)
    return general


def _num(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def error_rate(metric: dict | None) -> float | None:
    """Fracción de pedidos fallidos de una métrica Rate de k6."""
    if not metric:
        return None
    value = _num(metric.get("value"))
    if value is not None:
        return value
    # En http_req_failed, "passes" cuenta los pedidos que fallaron (valor true).
    passes, fails = _num(metric.get("passes")), _num(metric.get("fails"))
    if passes is not None and fails is not None and passes + fails > 0:
        return passes / (passes + fails)
    return None


def parse_summary(data: dict, prueba: str, replicas: int | None, vus: int,
                  duration_s: int) -> Row:
    """Arma una fila a partir del resumen JSON de una corrida de k6."""
    notas: list[str] = []
    metrics = data.get("metrics") or {}
    dur = _metric(metrics, "http_req_duration", notas) or {}
    reqs = _metric(metrics, "http_reqs", notas) or {}
    failed = _metric(metrics, "http_req_failed", notas)

    count = _num(reqs.get("count"))
    medicion = data.get("medicion") or {}
    # run-matrix.sh escribe pedidos_por_s = 0 si faltan las submétricas
    # (pedidos = null): en ese caso se recalcula con el conteo general.
    rps = _num(medicion.get("pedidos_por_s")) if medicion.get("pedidos") is not None else None
    measured = "http_reqs{scenario:measure}" in metrics
    if rps is None and count is not None and duration_s > 0:
        if measured:
            rps = count / duration_s
            notas.append(f"throughput = pedidos ÷ {duration_s} s")
        else:
            # El conteo general incluye el calentamiento: dividirlo por la
            # duración de la medición inflaría el throughput. Sin dato.
            notas.append("throughput sin dato: no se puede separar el calentamiento")

    err = error_rate(failed)
    if count == 0:
        err = None  # sin pedidos, el 0 % de errores de k6 no significa nada
        notas.append("0 pedidos medidos")
    if not metrics:
        notas.append("JSON sin métricas (ver el .log de la corrida)")

    return Row(
        prueba=prueba,
        replicas=replicas,
        vus=vus,
        pedidos=int(count) if count is not None else None,
        p50_ms=_num(dur.get("med")),
        p95_ms=_num(dur.get("p(95)")),
        p99_ms=_num(dur.get("p(99)")),
        max_ms=_num(dur.get("max")),
        pedidos_por_s=rps,
        errores_pct=err * 100 if err is not None else None,
        notas=notas,
    )


def collect(folder: Path) -> list[Row]:
    """Lee todos los rN-cM.json y hpa-cM.json de la carpeta."""
    duration_s, hpa_duration_s = read_durations(folder)
    rows: list[Row] = []
    for path in sorted(folder.glob("*.json")):
        matrix, hpa = MATRIX_RE.match(path.name), HPA_RE.match(path.name)
        if not (matrix or hpa):
            continue
        if matrix:
            prueba, replicas, vus, dur = "matriz", int(matrix.group(1)), int(matrix.group(2)), duration_s
        else:
            prueba, replicas, vus, dur = "hpa", None, int(hpa.group(1)), hpa_duration_s
        try:
            text = path.read_text(encoding="utf-8")
            data = json.loads(text) if text.strip() else {}
        except (OSError, json.JSONDecodeError) as exc:
            print(f"AVISO: {path.name} no se pudo leer ({exc}); queda la fila vacía", file=sys.stderr)
            data = {}
        rows.append(parse_summary(data, prueba, replicas, vus, dur))
    # Matriz ordenada por réplicas y VUs; la prueba de HPA al final.
    rows.sort(key=lambda r: (r.prueba != "matriz", r.replicas or 0, r.vus))
    return rows


def hpa_max_replicas(folder: Path) -> int | None:
    """Máximo de réplicas listas que registró hpa-watch.txt (líneas del Deployment)."""
    watch = folder / "hpa-watch.txt"
    if not watch.is_file():
        return None
    best = None
    for line in watch.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split()
        # Línea de `kubectl get deploy --no-headers`: NOMBRE LISTOS(3/5) ...
        if len(parts) >= 2 and re.fullmatch(r"\d+/\d+", parts[1]):
            ready = int(parts[1].split("/")[0])
            best = ready if best is None else max(best, ready)
    return best


def latest_results_dir(base: Path = RESULTS_DIR) -> Path | None:
    """La subcarpeta más nueva de results/ (los nombres son AAAAMMDD-HHMMSS)."""
    if not base.is_dir():
        return None
    dirs = sorted(d for d in base.iterdir() if d.is_dir() and any(d.glob("*.json")))
    return dirs[-1] if dirs else None


# --- salidas ---------------------------------------------------------------------


def _fmt(value: float | int | None, decimals: int = 1) -> str:
    if value is None:
        return ""
    if isinstance(value, int):
        return str(value)
    return f"{value:.{decimals}f}"


def write_csv(rows: list[Row], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(CSV_COLUMNS)
        for r in rows:
            writer.writerow([
                r.prueba, _fmt(r.replicas), r.vus, _fmt(r.pedidos),
                _fmt(r.p50_ms, 2), _fmt(r.p95_ms, 2), _fmt(r.p99_ms, 2), _fmt(r.max_ms, 2),
                _fmt(r.pedidos_por_s, 2), _fmt(r.errores_pct, 2), r.nota,
            ])


def _pivot(rows: list[Row], attr: str, decimals: int) -> list[str]:
    """Tabla Markdown réplicas (filas) x concurrencia (columnas) de un valor."""
    matrix = [r for r in rows if r.prueba == "matriz"]
    reps = sorted({r.replicas for r in matrix})
    vus = sorted({r.vus for r in matrix})
    cell = {(r.replicas, r.vus): getattr(r, attr) for r in matrix}
    out = ["| Réplicas \\ VUs | " + " | ".join(str(v) for v in vus) + " |",
           "|---|" + "---:|" * len(vus)]
    for rep in reps:
        values = [_fmt(cell.get((rep, v)), decimals) or "—" for v in vus]
        out.append(f"| {rep} | " + " | ".join(values) + " |")
    return out


def render_markdown(rows: list[Row], folder: Path, max_hpa: int | None) -> str:
    matrix = [r for r in rows if r.prueba == "matriz"]
    hpa = [r for r in rows if r.prueba == "hpa"]
    lines = [
        "# Resumen de las pruebas de carga",
        "",
        f"Fuente: `{folder.name}/` (generado por `loadtest/tep/summarize.py`).",
        "Latencias en milisegundos; throughput = pedidos medidos ÷ duración de la",
        "medición (sin el calentamiento).",
        "",
    ]
    if matrix:
        lines += [
            "## Matriz réplicas × concurrencia (HPA apagado)",
            "",
            "| Réplicas | VUs | Pedidos | p50 (ms) | p95 (ms) | p99 (ms) | Máx (ms) | Pedidos/s | Errores (%) | Nota |",
            "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
        ]
        for r in matrix:
            lines.append(
                f"| {r.replicas} | {r.vus} | {_fmt(r.pedidos)} | {_fmt(r.p50_ms)} | {_fmt(r.p95_ms)} "
                f"| {_fmt(r.p99_ms)} | {_fmt(r.max_ms)} | {_fmt(r.pedidos_por_s)} "
                f"| {_fmt(r.errores_pct, 2)} | {r.nota} |"
            )
        lines += ["", "### Latencia p95 (ms)", "", *_pivot(rows, "p95_ms", 1),
                  "", "### Throughput (pedidos/s)", "", *_pivot(rows, "pedidos_por_s", 1),
                  "", "### Errores (%)", "", *_pivot(rows, "errores_pct", 2), ""]
    if hpa:
        lines += [
            "## Prueba con HPA prendido",
            "",
            "| VUs | Pedidos | p50 (ms) | p95 (ms) | p99 (ms) | Máx (ms) | Pedidos/s | Errores (%) | Nota |",
            "|---:|---:|---:|---:|---:|---:|---:|---:|---|",
        ]
        for r in hpa:
            lines.append(
                f"| {r.vus} | {_fmt(r.pedidos)} | {_fmt(r.p50_ms)} | {_fmt(r.p95_ms)} | {_fmt(r.p99_ms)} "
                f"| {_fmt(r.max_ms)} | {_fmt(r.pedidos_por_s)} | {_fmt(r.errores_pct, 2)} | {r.nota} |"
            )
        if max_hpa is not None:
            lines += ["", f"Máximo de réplicas listas registrado en `hpa-watch.txt`: **{max_hpa}**."]
        lines.append("")
    if not rows:
        lines += ["No se encontraron resúmenes `rN-cM.json` ni `hpa-cM.json`.", ""]
    return "\n".join(lines)


# Paleta categórica validada para daltonismo (tres primeras posiciones, fondo
# blanco): azul, naranja, aguamarina, siempre en este orden por réplicas.
SERIES_COLORS = ["#257de0", "#f47230", "#00b894"]
# Marcador distinto por serie: si dos líneas se superponen (con 1 VU las
# réplicas no cambian nada), se siguen distinguiendo.
SERIES_MARKERS = ["o", "s", "^"]
TEXT_PRIMARY, TEXT_SECONDARY, GRID = "#191919", "#666666", "#e5e5e5"


def plot(rows: list[Row], attr: str, ylabel: str, title: str, path: Path) -> bool:
    """Una línea por cantidad de réplicas; x = concurrencia. False si no hay matplotlib."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("AVISO: falta matplotlib (pip install -r loadtest/tep/requirements.txt); "
              "no se generan los gráficos", file=sys.stderr)
        return False

    matrix = [r for r in rows if r.prueba == "matriz" and getattr(r, attr) is not None]
    reps = sorted({r.replicas for r in matrix})
    fig, ax = plt.subplots(figsize=(7, 4.2), dpi=150)
    ends: list[tuple[float, float, str]] = []
    for i, rep in enumerate(reps):
        pts = sorted((r.vus, getattr(r, attr)) for r in matrix if r.replicas == rep)
        xs, ys = zip(*pts)
        color = SERIES_COLORS[i % len(SERIES_COLORS)]
        label = f"{rep} réplica" + ("" if rep == 1 else "s")
        ax.plot(xs, ys, color=color, linewidth=2, marker=SERIES_MARKERS[i % len(SERIES_MARKERS)],
                markersize=7, markeredgecolor="white", markeredgewidth=1.5, label=label)
        ends.append((xs[-1], ys[-1], label))
    # Rótulo directo al final de cada línea (además de la leyenda), solo si los
    # finales están separados: si se pisan, queda la leyenda sola.
    top = max((y for _, y, _ in ends), default=0) or 1
    end_ys = sorted(y for _, y, _ in ends)
    if all(b - a >= 0.06 * top for a, b in zip(end_ys, end_ys[1:])):
        for x, y, label in ends:
            ax.annotate(label, (x, y), xytext=(6, 0), textcoords="offset points",
                        va="center", fontsize=8, color=TEXT_PRIMARY)
    vus = sorted({r.vus for r in matrix})
    if vus:
        ax.set_xticks(vus)
        ax.set_xlim(min(vus) - 0.5, max(vus) + 2)
    ax.set_ylim(bottom=0)
    ax.set_xlabel("Concurrencia (VUs)", color=TEXT_SECONDARY)
    ax.set_ylabel(ylabel, color=TEXT_SECONDARY)
    ax.set_title(title, color=TEXT_PRIMARY, fontsize=11, loc="left")
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=TEXT_SECONDARY, labelsize=8)
    if len(reps) >= 2:
        ax.legend(frameon=False, fontsize=8, labelcolor=TEXT_PRIMARY, loc="upper left")
    if not matrix:
        ax.text(0.5, 0.5, "sin datos de la matriz", transform=ax.transAxes,
                ha="center", color=TEXT_SECONDARY)
    fig.tight_layout()
    fig.savefig(path, facecolor="white")
    plt.close(fig)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", nargs="?", type=Path,
                        help="carpeta de resultados (por defecto, la más nueva de loadtest/tep/results/)")
    parser.add_argument("--out", type=Path, help="dónde escribir el resumen (por defecto, la misma carpeta)")
    parser.add_argument("--no-plots", action="store_true", help="no generar los PNG")
    args = parser.parse_args(argv)

    folder = args.folder or latest_results_dir()
    if folder is None or not folder.is_dir():
        print("No hay carpeta de resultados: corré primero loadtest/tep/run-matrix.sh "
              "o pasá la carpeta como argumento.", file=sys.stderr)
        return 1
    out = args.out or folder
    out.mkdir(parents=True, exist_ok=True)

    rows = collect(folder)
    if not rows:
        print(f"No hay rN-cM.json ni hpa-cM.json en {folder}", file=sys.stderr)
        return 1

    write_csv(rows, out / "resumen.csv")
    (out / "resumen.md").write_text(render_markdown(rows, folder, hpa_max_replicas(folder)), encoding="utf-8")
    written = ["resumen.csv", "resumen.md"]
    if not args.no_plots and any(r.prueba == "matriz" for r in rows):
        if plot(rows, "p95_ms", "Latencia p95 (ms)", "Latencia p95 según réplicas y concurrencia",
                out / "latencia_p95.png"):
            written.append("latencia_p95.png")
        if plot(rows, "pedidos_por_s", "Pedidos por segundo", "Throughput según réplicas y concurrencia",
                out / "throughput.png"):
            written.append("throughput.png")

    matrix_n = sum(r.prueba == "matriz" for r in rows)
    print(f"{matrix_n} combinaciones de la matriz y {len(rows) - matrix_n} prueba(s) de HPA en {folder}")
    if matrix_n and matrix_n != 12:
        print(f"AVISO: la consigna pide 12 combinaciones y hay {matrix_n}", file=sys.stderr)
    for name in written:
        print(f"  {out / name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
