"""Local dashboard server: serves index.html and a small JSON API from the SQLite file.

    http://127.0.0.1:8787
"""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402
import db  # noqa: E402

STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/index.html": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8")}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj):
        self._send(200, json.dumps(obj), "application/json")

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path in STATIC:
            name, ctype = STATIC[url.path]
            self._send(200, (config.ROOT / name).read_bytes(), ctype)
        elif url.path == "/api/prompts":
            days = min(int(q.get("days", ["90"])[0]), 366)
            self._json({"prompts": db.recent_prompts(days), "factors": db.factors()})
        elif url.path == "/api/status":
            self._json(db.status())
        elif url.path == "/api/events":
            self._json({"events": db.recent_events()})
        elif url.path == "/api/unmatched":
            self._json({"requests": db.recent_unmatched()})
        else:
            self._send(404, "Not found", "text/plain")

    def log_message(self, fmt, *args):  # keep the console quiet
        pass


def main():
    db.init()
    server = ThreadingHTTPServer(("127.0.0.1", config.SERVER_PORT), Handler)
    print(f"PromptPrint dashboard: http://127.0.0.1:{config.SERVER_PORT}")
    print(f"Database: {config.DB_PATH}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
