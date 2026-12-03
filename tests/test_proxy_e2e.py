"""End-to-end check: start the real proxy, send a streamed fake Anthropic answer through it,
and confirm a row lands in the database. Uses a local fake server instead of a real AI host.

    python tests/test_proxy_e2e.py
"""
import json, os, subprocess, sys, tempfile, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
env = dict(os.environ, PROMPTPRINT_DB=str(Path(tempfile.mkdtemp()) / "e2e.db"),
           PROMPTPRINT_TEST_HOST=r"127\.0\.0\.1", PROMPTPRINT_PROXY_PORT="18080",
           PROMPTPRINT_GRADER_PORT="18081")


class FakeAnthropic(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for ev in [{"type": "message_start", "message": {"model": "claude-haiku-4-5", "usage": {"input_tokens": 321}}},
                   {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "streamed hello"}},
                   {"type": "message_delta", "usage": {"output_tokens": 45}}]:
            self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode()); self.wfile.flush(); time.sleep(0.05)

    def log_message(self, *a):
        pass


fake = ThreadingHTTPServer(("127.0.0.1", 19999), FakeAnthropic)
threading.Thread(target=fake.serve_forever, daemon=True).start()
proxy = subprocess.Popen([sys.executable, str(ROOT / "backend" / "run_capture.py")], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
try:
    time.sleep(4)
    for k in ("no_proxy", "NO_PROXY"):
        os.environ.pop(k, None)  # make sure 127.0.0.1 is not exempted from the proxy
    # Send through the grader port: the row should be labelled "AI grader"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": "http://127.0.0.1:18081"}))
    req = urllib.request.Request("http://127.0.0.1:19999/v1/messages", method="POST",
                                 data=json.dumps({"model": "claude-haiku-4-5", "stream": True,
                                                  "messages": [{"role": "user", "content": "say hello"}]}).encode(),
                                 headers={"Content-Type": "application/json"})
    body = opener.open(req, timeout=10).read().decode()
    assert "streamed hello" in body, "the app should still receive the full streamed answer"
    time.sleep(1)
    sys.path.insert(0, str(ROOT / "backend")); os.environ.update(env)
    import db
    rows = db.recent_prompts(1)
    assert rows and rows[0]["tin"] == 321 and rows[0]["tout"] == 45, rows
    assert rows[0]["app"] == "AI grader", rows[0]["app"]
    print("e2e ok:", {k: rows[0][k] for k in ("app", "tool", "model", "size", "tin", "tout", "wh", "preview")})
finally:
    proxy.terminate()
    print(proxy.communicate(timeout=5)[0][-800:])
    fake.shutdown()
