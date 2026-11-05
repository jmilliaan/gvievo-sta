"""Web page showing live IO. Run: python3.11 app.py [config.json]"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from engine import Engine, load_config

HERE = Path(__file__).resolve().parent


def make_handler(engine):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/":
                self._send((HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                self._send(json.dumps(engine.snapshot()).encode(), "application/json")
            else:
                self.send_error(404)

        def _send(self, body, content_type):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass  # the page polls several times a second

    return Handler


def main():
    config = load_config(sys.argv[1] if len(sys.argv) > 1 else HERE / "config.json")
    engine = Engine(config)
    engine.start()
    server = ThreadingHTTPServer((config["host"], config["port"]), make_handler(engine))
    print(f"http://{config['host']}:{config['port']}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
