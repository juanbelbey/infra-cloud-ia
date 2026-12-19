"""API de prueba con el contrato provisorio de /predict (solo para practicar en k3d).

No es la API real (la escribe Santi): valida la forma del pedido, contesta
"fault": false y loguea cada pedido, así se ve que el simulador llega.
Sin dependencias: solo la biblioteca estándar.
"""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "8000"))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # nombre que exige http.server
        if self.path == "/healthz":
            # Muestra si recibió la conexión a Postgres del chart (sin la clave).
            self._send(
                200,
                {
                    "status": "ok",
                    "pghost": os.environ.get("PGHOST"),
                    "pgpassword_set": bool(os.environ.get("PGPASSWORD")),
                },
            )
        elif self.path == "/metrics":
            self._send(200, "# API de prueba: sin métricas\n", "text/plain")
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # nombre que exige http.server
        if self.path != "/predict":
            return self._send(404, {"error": "not found"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            window = body["window"]
            ok = len(window) == 10 and all(len(row) == 52 for row in window)
        except (ValueError, KeyError, TypeError):
            ok = False
        if not ok:
            return self._send(422, {"error": "se espera plant_id y window de 10 x 52"})
        print(
            json.dumps(
                {
                    "event": "predict",
                    "plant_id": body.get("plant_id"),
                    "last_xmeas_1": window[-1][0],
                }
            ),
            flush=True,
        )
        self._send(200, {"plant_id": body.get("plant_id"), "fault": False, "model": "fake"})

    def _send(self, code: int, payload: object, ctype: str = "application/json") -> None:
        data = (payload if isinstance(payload, str) else json.dumps(payload)).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
