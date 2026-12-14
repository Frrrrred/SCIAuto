"""Common HTTP framing for the standalone science, typesetting and paper services."""
import hmac
from http.server import BaseHTTPRequestHandler
import json
from time import monotonic


class RpcHandler(BaseHTTPRequestHandler):
    timeout = 30
    limits: dict[str, int]
    secret: str

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, status, body=None):
        raw = b"" if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def reject(self, status, error):
        self._send_json(status, {"ok": False, "error": error})

    def do_GET(self):
        if self.path != "/healthz":
            return self.reject(404, "not_found")
        self._send_json(200, self.health())

    def _body_size(self):
        lengths = self.headers.get_all("Content-Length", [])
        if "Transfer-Encoding" in self.headers or len(lengths) != 1 or not lengths[0].isdecimal():
            return 0
        try:
            return int(lengths[0])
        except ValueError:
            return 0

    def _reject_unread(self, status, error):
        # A late body can reset the response on Windows. Reply first, then give
        # small, unambiguous frames one short deadline across all fragments.
        self.close_connection = True
        self.reject(status, error)
        left = self._body_size()
        if not 0 < left <= 65536:
            return
        original = self.connection.gettimeout()
        deadline = monotonic() + .025
        try:
            while left:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    break
                self.connection.settimeout(remaining)
                chunk = self.rfile.read1(left)
                if not chunk:
                    break
                left -= len(chunk)
        except OSError:
            pass
        finally:
            self.connection.settimeout(original)

    def do_POST(self):
        provided = self.headers.get("X-SCIAuto-Internal-Secret", "").strip()
        if self.secret and not hmac.compare_digest(provided.encode(), self.secret.encode()):
            return self._reject_unread(403, "forbidden")
        if self.path not in self.limits:
            return self._reject_unread(404, "not_found")
        length = self._body_size()
        if not 0 < length <= self.limits[self.path]:
            return self.reject(400, "invalid_content_length")
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                return self.reject(400, "incomplete_body")
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            return self.reject(400, "invalid_json")
        self.dispatch(payload)
