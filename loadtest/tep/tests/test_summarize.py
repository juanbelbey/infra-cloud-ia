"""Tests de summarize.py con resúmenes de k6 de ejemplo (inventados, sin cluster)."""

from __future__ import annotations

import copy
import csv
import json
from pathlib import Path

import pytest

import summarize

FIXTURE = Path(__file__).parent / "fixtures" / "k6-summary-ejemplo.json"


@pytest.fixture
def ejemplo() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def write_matrix(folder: Path, base: dict, replicas=(1, 3, 5), vus=(1, 2, 5, 10)) -> None:
    """12 JSON con valores distintos por combinación (p95 = 10·VUs/réplicas)."""
    for r in replicas:
        for v in vus:
            data = copy.deepcopy(base)
            m = data["metrics"]["http_req_duration{scenario:measure}"]
            m["med"], m["p(95)"] = 5.0 * v / r, 10.0 * v / r
            data["metrics"]["http_reqs{scenario:measure}"]["count"] = 600 * v
            data["medicion"] = {"duracion_s": 60, "pedidos": 600 * v, "pedidos_por_s": 10.0 * v}
            (folder / f"r{r}-c{v}.json").write_text(json.dumps(data), encoding="utf-8")


# --- lectura de un resumen ----------------------------------------------------------


def test_parse_uses_measure_submetrics(ejemplo):
    row = summarize.parse_summary(ejemplo, "matriz", 1, 5, 60)
    assert row.p50_ms == 10.0  # med de {scenario:measure}, no el general (18)
    assert row.p95_ms == 25.0
    assert row.p99_ms == 60.0
    assert row.max_ms == 120.0
    assert row.pedidos == 3000
    assert row.pedidos_por_s == 50.0  # medicion.pedidos_por_s, no el rate de k6 (40)
    assert row.errores_pct == pytest.approx(1.0)
    assert row.nota == ""


def test_throughput_without_medicion_uses_count_over_duration(ejemplo):
    del ejemplo["medicion"]
    row = summarize.parse_summary(ejemplo, "matriz", 1, 5, 60)
    assert row.pedidos_por_s == pytest.approx(3000 / 60)
    assert "60 s" in row.nota


def test_falls_back_to_general_metrics_with_note(ejemplo):
    metrics = ejemplo["metrics"]
    for key in [k for k in metrics if "{scenario:measure}" in k]:
        del metrics[key]
    del ejemplo["medicion"]
    row = summarize.parse_summary(ejemplo, "matriz", 3, 2, 60)
    assert row.p95_ms == 40.0
    assert row.errores_pct == 0.0
    assert row.pedidos_por_s is None  # el conteo general incluye el calentamiento
    assert "calentamiento" in row.nota


def test_error_rate_from_passes_and_fails_when_value_missing():
    assert summarize.error_rate({"passes": 5, "fails": 95}) == pytest.approx(0.05)
    assert summarize.error_rate(None) is None
    assert summarize.error_rate({}) is None


def test_empty_summary_gives_empty_row():
    row = summarize.parse_summary({}, "matriz", 1, 1, 60)
    assert row.p95_ms is None and row.pedidos_por_s is None
    assert "sin métricas" in row.nota


def test_to_seconds():
    assert summarize.to_seconds("1m") == 60
    assert summarize.to_seconds("15s") == 15
    assert summarize.to_seconds("1h") == 3600
    assert summarize.to_seconds("90") is None


# --- carpeta completa ---------------------------------------------------------------


def test_collect_sorts_matrix_and_puts_hpa_last(tmp_path, ejemplo):
    write_matrix(tmp_path, ejemplo)
    (tmp_path / "hpa-c20.json").write_text(json.dumps(ejemplo), encoding="utf-8")
    (tmp_path / "otro.json").write_text("{}", encoding="utf-8")  # se ignora
    rows = summarize.collect(tmp_path)
    assert len(rows) == 13
    assert [(r.replicas, r.vus) for r in rows[:4]] == [(1, 1), (1, 2), (1, 5), (1, 10)]
    assert rows[-1].prueba == "hpa" and rows[-1].replicas is None and rows[-1].vus == 20


def test_durations_from_entorno(tmp_path, ejemplo):
    (tmp_path / "entorno.txt").write_text(
        "fecha: x\nparámetros: replicas='1' vus='5' duration=2m warmup=15s format=simulator "
        "hpa_vus=20 hpa_duration=4m target=http://tep-api:8000\n", encoding="utf-8")
    assert summarize.read_durations(tmp_path) == (120, 240)
    del ejemplo["medicion"]
    (tmp_path / "r1-c5.json").write_text(json.dumps(ejemplo), encoding="utf-8")
    (row,) = summarize.collect(tmp_path)
    assert row.pedidos_por_s == pytest.approx(3000 / 120)


def test_broken_json_keeps_an_empty_row(tmp_path, capsys):
    (tmp_path / "r1-c1.json").write_text("{no es json", encoding="utf-8")
    (row,) = summarize.collect(tmp_path)
    assert row.p95_ms is None
    assert "no se pudo leer" in capsys.readouterr().err


def test_hpa_max_replicas(tmp_path):
    (tmp_path / "hpa-watch.txt").write_text(
        "12:00:00\n"
        "tep-api   Deployment/tep-api   cpu: 250%/60%   1   5   1   10m\n"
        "tep-api   1/1   1   1   10m\n\n"
        "12:00:15\n"
        "tep-api   Deployment/tep-api   cpu: 180%/60%   1   5   4   10m\n"
        "tep-api   3/4   4   3   10m\n", encoding="utf-8")
    assert summarize.hpa_max_replicas(tmp_path) == 3
    assert summarize.hpa_max_replicas(tmp_path / "no-existe") is None


def test_latest_results_dir(tmp_path):
    for name in ("20261219-100000", "20261219-150000"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "r1-c1.json").write_text("{}", encoding="utf-8")
    (tmp_path / "20261220-090000").mkdir()  # vacía: se ignora
    assert summarize.latest_results_dir(tmp_path).name == "20261219-150000"
    assert summarize.latest_results_dir(tmp_path / "nada") is None


# --- salidas ------------------------------------------------------------------------


def test_main_writes_csv_and_markdown(tmp_path, ejemplo):
    write_matrix(tmp_path, ejemplo)
    (tmp_path / "hpa-c20.json").write_text(json.dumps(ejemplo), encoding="utf-8")
    out = tmp_path / "out"
    assert summarize.main([str(tmp_path), "--out", str(out), "--no-plots"]) == 0

    with (out / "resumen.csv").open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert list(rows[0].keys()) == summarize.CSV_COLUMNS
    assert len(rows) == 13
    r5c10 = next(r for r in rows if r["replicas"] == "5" and r["vus"] == "10")
    assert r5c10["p95_ms"] == "20.00" and r5c10["pedidos_por_s"] == "100.00"
    assert rows[-1]["prueba"] == "hpa" and rows[-1]["replicas"] == ""

    md = (out / "resumen.md").read_text(encoding="utf-8")
    assert "| Réplicas \\ VUs | 1 | 2 | 5 | 10 |" in md
    assert "| 5 | 2.0 | 4.0 | 10.0 | 20.0 |" in md  # fila p95 de 5 réplicas
    assert "## Prueba con HPA prendido" in md
    assert not (out / "latencia_p95.png").exists()


def test_pivot_marks_missing_combinations(tmp_path, ejemplo):
    write_matrix(tmp_path, ejemplo, replicas=(1, 3), vus=(1, 2))
    (tmp_path / "r3-c2.json").unlink()
    md = summarize.render_markdown(summarize.collect(tmp_path), tmp_path, None)
    assert "| 3 | 3.3 | — |" in md


def test_main_without_results_fails(tmp_path, capsys):
    assert summarize.main([str(tmp_path)]) == 1
    assert "No hay" in capsys.readouterr().err


def test_plots_are_written(tmp_path, ejemplo):
    pytest.importorskip("matplotlib")
    write_matrix(tmp_path, ejemplo)
    assert summarize.main([str(tmp_path)]) == 0
    for name in ("latencia_p95.png", "throughput.png"):
        png = tmp_path / name
        assert png.stat().st_size > 1000
        assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_medicion_with_null_pedidos_is_recomputed(ejemplo):
    # Así lo escribe run-matrix.sh cuando faltan las submétricas {scenario:measure}.
    ejemplo["medicion"] = {"duracion_s": 60, "pedidos": None, "pedidos_por_s": 0}
    del ejemplo["metrics"]["http_reqs{scenario:measure}"]
    row = summarize.parse_summary(ejemplo, "matriz", 1, 5, 60)
    assert row.pedidos_por_s is None  # ni el 0 de run-matrix.sh ni el conteo con calentamiento


def test_zero_requests_has_no_error_rate(ejemplo):
    ejemplo["metrics"]["http_reqs{scenario:measure}"]["count"] = 0
    ejemplo["metrics"]["http_req_failed{scenario:measure}"] = {"passes": 0, "fails": 0, "value": 0}
    row = summarize.parse_summary(ejemplo, "matriz", 1, 5, 60)
    assert row.errores_pct is None
    assert "0 pedidos" in row.nota
