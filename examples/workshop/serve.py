"""Serve the local workshop: python examples/workshop/serve.py."""
from __future__ import annotations

import argparse
import json
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from paradigm.workshop import Workshop  # noqa: E402

workshop = Workshop()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(Path(__file__).parent / "web"), **kwargs)

    def end_headers(self):
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; "
                         "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
                         "frame-ancestors 'none'; form-action 'self'")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_json(self, value, status=200):
        payload = json.dumps(value, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if urlsplit(self.path).path == "/api/status":
            self.send_json(workshop.status())
        elif urlsplit(self.path).path == "/api/provider":
            self.send_json(workshop.provider.public())
        else:
            super().do_GET()

    def do_POST(self):
        # Local JSON API. Reject cross-origin writes, including from arbitrary websites.
        host, origin = self.headers.get("Host", ""), self.headers.get("Origin")
        if origin and origin != f"http://{host}":
            return self.send_json({"error": "invalid_origin"}, 403)
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self.send_json({"error": "invalid_content_type"}, 415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 100_000:
                raise ValueError("invalid_body")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("invalid_body")
            route = urlsplit(self.path).path
            if route == "/api/train":
                result = workshop.train(data.get("scenes", 120))
            elif route == "/api/decide":
                result = workshop.decide(data)
            elif route == "/api/reset":
                result = workshop.reset()
            elif route == "/api/benchmark":
                result = workshop.benchmark(data.get("count", 24))
            elif route == "/api/provider":
                result = workshop.provider.configure(data)
            else:
                return self.send_json({"error": "not_found"}, 404)
            self.send_json(result)
        except (ValueError, TypeError, KeyError) as exc:
            self.send_json({"error": str(exc)}, 400)
        except Exception:
            self.send_json({"error": "server_error"}, 500)
            import traceback
            traceback.print_exc()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"http://127.0.0.1:{args.port}", flush=True)
    if args.open:
        import webbrowser
        webbrowser.open(f"http://127.0.0.1:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
