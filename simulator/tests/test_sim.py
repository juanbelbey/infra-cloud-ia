"""Tests del simulador: sin red (POST con httpx.MockTransport, datos sintéticos)."""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request

import httpx
import pytest

import sim


def cfg(**overrides) -> sim.Config:
    base = {"data_source": "synthetic", "speed": 18000.0}  # una lectura cada 10 ms
    base.update(overrides)
    return sim.Config(**base)


# --- configuración ------------------------------------------------------------


def test_defaults_from_empty_env():
    c = sim.Config.from_env({})
    assert c.api_url == "http://tep-api:8000"
    assert c.plants == 3
    assert c.interval_s == pytest.approx(3.0)  # 180 s / SPEED 60
    assert c.fault_plant == ""
    assert c.keep_alive is False


def test_env_parsing_and_fault_plant_number():
    c = sim.Config.from_env(
        {
            "API_URL": "http://api:9000/",
            "PLANTS": "4",
            "SPEED": "180",
            "PLANT_RUNS": "d00_te, d04_te",
            "FAULT_PLANT": "2",
            "FAULT_RUN": "d06_te",
            "LOOP": "false",
        }
    )
    assert c.api_url == "http://api:9000"
    assert c.interval_s == pytest.approx(1.0)
    assert c.plant_runs == ("d00_te", "d04_te")
    assert c.fault_plant == "plant-2"
    assert c.loop is False
    assert c.needed_runs == ["d00_te", "d04_te", "d06_te"]


@pytest.mark.parametrize(
    "env",
    [
        {"PLANTS": "0"},
        {"SPEED": "0"},
        {"SPEED": "rápido"},
        {"DATA_SOURCE": "s3"},
        {"PLANT_RUNS": "../etc/passwd"},
        {"FAULT_PLANT": "plant-9"},
    ],
)
def test_invalid_env_is_rejected(env):
    with pytest.raises(ValueError):
        sim.Config.from_env(env)


# --- datos --------------------------------------------------------------------


def _dat(rows):
    return "\n".join("  ".join(f"{v:.7e}" for v in r) for r in rows) + "\n"


def test_parse_dat_test_run_shape():
    rows = [[float(i + j) for j in range(52)] for i in range(960)]
    parsed = sim.parse_dat(_dat(rows))
    assert len(parsed) == 960 and len(parsed[0]) == 52
    assert parsed[5][3] == pytest.approx(8.0)


def test_parse_dat_transposed_training_file():
    # d00.dat viene como 52 filas x 500 columnas.
    rows = [[float(v * 1000 + s) for s in range(500)] for v in range(52)]
    parsed = sim.parse_dat(_dat(rows))
    assert len(parsed) == 500 and len(parsed[0]) == 52
    assert parsed[7][2] == pytest.approx(2007.0)


def test_parse_dat_rejects_wrong_width():
    with pytest.raises(ValueError):
        sim.parse_dat("1 2 3\n4 5 6\n")


def test_synthetic_runs_have_dataset_shape_and_fault():
    normal = sim.synthetic_run("d00_te")
    faulty = sim.synthetic_run("d01_te")
    assert len(normal) == 960 and all(len(r) == 52 for r in normal)
    assert faulty[100][0] == pytest.approx(10.0, rel=0.1)  # antes de la fila 160
    assert faulty[500][0] == pytest.approx(12.0, rel=0.1)  # con falla
    assert sim.synthetic_run("d00_te") == normal  # determinística


def test_load_run_downloads_once_and_caches(tmp_path):
    calls = []
    body = _dat([[1.0] * 52 for _ in range(20)])

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, text=body)

    c = cfg(data_source="braatz", data_dir=tmp_path, data_url="https://datos.test")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert len(sim.load_run("d00_te", c, client)) == 20
        assert len(sim.load_run("d00_te", c, client)) == 20  # ya está en disco
    assert calls == ["https://datos.test/d00_te.dat"]
    assert (tmp_path / "d00_te.dat").exists()


def test_load_runs_rejects_fault_row_out_of_range():
    c = cfg(plants=1, fault_plant="plant-1", fault_start_row=5000)
    with pytest.raises(ValueError):
        sim.load_runs(c)


# --- plantas ------------------------------------------------------------------


def test_plant_window_slides():
    rows = [[float(i)] * 52 for i in range(30)]
    p = sim.Plant("plant-1", "d00_te", rows, window=10)
    w = p.window()
    assert len(w) == 10 and len(w[0]) == 52
    assert w[0][0] == 0.0 and w[-1][0] == 9.0
    assert p.advance()
    assert p.window()[0][0] == 1.0 and p.window()[-1][0] == 10.0


def test_plant_loops_or_stops_at_the_end():
    rows = [[float(i)] * 52 for i in range(12)]
    looping = sim.Plant("plant-1", "d00_te", rows, window=10, loop=True)
    once = sim.Plant("plant-2", "d00_te", rows, window=10, loop=False)
    for _ in range(2):
        assert looping.advance() and once.advance()
    assert not once.advance()
    assert looping.advance() and looping.window()[-1][0] == 0.0


def test_inject_fault_switches_run_from_start_row():
    normal = [[0.0] * 52 for _ in range(200)]
    faulty = [[float(i)] * 52 for i in range(200)]
    p = sim.Plant("plant-1", "d00_te", normal, window=10)
    p.inject_fault("d01_te", faulty, start_row=160)
    p.advance()
    assert p.run == "d01_te" and p.faulted
    assert p.window()[-1][0] == 160.0  # la primera lectura nueva ya tiene falla
    assert p.window()[0][0] == 0.0  # el resto de la ventana se va reemplazando


# --- simulación completa con la API simulada ------------------------------------


def test_simulate_posts_windows_and_injects_fault():
    received = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/predict"
        received.append(json.loads(request.content))
        return httpx.Response(200, json={"fault": 0, "proba": 0.01})

    c = cfg(
        plants=2,
        api_url="http://api.test",
        fault_plant="plant-2",
        fault_after_s=0.05,
        duration_s=0.3,
    )
    metrics = sim.Metrics()
    plants = asyncio.run(
        sim.simulate(c, sim.load_runs(c), metrics, transport=httpx.MockTransport(handler))
    )

    assert {r["plant_id"] for r in received} == {"plant-1", "plant-2"}
    for r in received:
        assert len(r["window"]) == 10
        assert all(len(row) == 52 for row in r["window"])
    by_id = {p.plant_id: p for p in plants}
    assert by_id["plant-2"].faulted and by_id["plant-2"].run == "d01_te"
    assert not by_id["plant-1"].faulted
    text = metrics.render()
    assert 'sim_requests_total{plant="plant-1",status="200"}' in text
    assert 'sim_faults_injected_total{plant="plant-2"} 1' in text


def test_api_down_is_counted_as_error_not_crash():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    c = cfg(plants=1, duration_s=0.1)
    metrics = sim.Metrics()
    asyncio.run(sim.simulate(c, sim.load_runs(c), metrics, transport=httpx.MockTransport(handler)))
    assert 'status="error"' in metrics.render()


def test_slow_api_skips_ticks_instead_of_bursting():
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.05)  # 5 veces el intervalo de 10 ms
        return httpx.Response(200, json={})

    c = cfg(plants=1, duration_s=0.3)
    metrics = sim.Metrics()
    plants = asyncio.run(
        sim.simulate(c, sim.load_runs(c), metrics, transport=httpx.MockTransport(slow))
    )
    # Sin saltear serían ~30 pedidos (uno cada 10 ms); con la API lenta, ~6.
    assert metrics.latency_count <= 8
    assert metrics.skipped["plant-1"] >= 10
    # Las lecturas salteadas igual avanzan: el dataset sigue al ritmo de SPEED.
    assert plants[0].row >= 10 + 20
    assert 'sim_ticks_skipped_total{plant="plant-1"}' in metrics.render()


# --- /healthz y /metrics --------------------------------------------------------


def _get(port: int, path: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_healthz_is_503_until_ready_then_200():
    state = sim.State()
    server = sim.start_http(0, state)  # puerto libre, local
    port = server.server_address[1]
    try:
        assert _get(port, "/healthz")[0] == 503
        state.ready = True
        assert _get(port, "/healthz") == (200, '{"status": "ok"}')
        code, body = _get(port, "/metrics")
        assert code == 200 and "sim_request_seconds_count 0" in body
        assert _get(port, "/nada")[0] == 404
    finally:
        server.shutdown()
