import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .router import MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES, Router, _error

PORT = int(os.environ.get("PORT", "8080"))
# The exact public base URL you will submit to the grader, e.g.
# https://your-service.onrender.com/a2a
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", f"http://localhost:{PORT}/a2a")

router = Router(public_base_url=PUBLIC_BASE_URL)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} - {fmt % args}")

    def _read_body(self) -> str:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_REQUEST_BYTES:
            raise ValueError("Request body too large.")
        if length == 0:
            return ""
        return self.rfile.read(length).decode("utf-8")

    def _respond(self, status: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        if len(body) > MAX_RESPONSE_BYTES:
            status = 500
            body = json.dumps(_error("RESPONSE_TOO_LARGE", "Response exceeded 512 KiB.")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/a2a+json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _dispatch(self, method: str):
        try:
            status, payload = router.handle(method, self.path, self.headers, self._read_body)
        except ValueError as e:
            status, payload = 400, _error("INVALID_ARGUMENT", str(e))
        self._respond(status, payload)

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")


def main():
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"A2A invoice agent listening on port {PORT}")
    print(f"Public base URL (must match exactly what you submit): {PUBLIC_BASE_URL}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
