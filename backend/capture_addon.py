"""mitmproxy entry point. Deliberately tiny so it never needs to change.

It loads the real logic from addon_core.py (and parsers.py, db.py, ...),
reloads it automatically when any of those files change, and if a reload
fails it keeps running the last version that worked. It also writes
data/proxy-status.json so problems can be diagnosed without watching the console.
"""
import importlib
import json
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

MODULES = ["config", "db", "estimator", "parsers", "claude_timeline", "addon_core"]
FILES = [os.path.join(HERE, m + ".py") for m in MODULES]


class Loader:
    def __init__(self):
        self.core = None
        self.stamp = None
        self.last_check = 0.0
        self.last_error = None
        self.started = time.time()
        self.hooks_seen = 0
        self.last_hook = None
        self._load()

    def _stamp(self):
        return tuple(os.path.getmtime(f) if os.path.exists(f) else 0 for f in FILES)

    def _load(self):
        stamp = self._stamp()
        try:
            mods = [importlib.import_module(m) for m in MODULES]
            for m in mods:
                importlib.reload(m)
            core = sys.modules["addon_core"].PromptPrint()
            if self.core is not None:  # keep tracking streams that were open during the reload
                core.open_streams.update(getattr(self.core, "open_streams", {}))
                core.seen_hosts.update(getattr(self.core, "seen_hosts", {}))
            self.core, self.stamp, self.last_error = core, stamp, None
            print(f"[promptprint] capture code loaded ({time.strftime('%H:%M:%S')})")
        except Exception:
            self.last_error = traceback.format_exc()
            self.stamp = stamp  # don't retry the same broken files on every request
            print("[promptprint] RELOAD FAILED, still using the previous version:\n" + self.last_error)
        self._write_status()

    def _maybe_reload(self):
        now = time.time()
        if now - self.last_check < 2:
            return
        self.last_check = now
        if self._stamp() != self.stamp:
            time.sleep(0.5)  # let a file copy finish before reading it
            self._load()
        elif now - getattr(self, "_status_at", 0) > 30:
            self._write_status()

    def _write_status(self):
        self._status_at = time.time()
        try:
            data_dir = os.path.join(os.path.dirname(HERE), "data")
            os.makedirs(data_dir, exist_ok=True)
            with open(os.path.join(data_dir, "proxy-status.json"), "w") as f:
                json.dump({
                    "pid": os.getpid(), "python": sys.version.split()[0],
                    "started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.started)),
                    "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "core_loaded": self.core is not None, "hooks_seen": self.hooks_seen,
                    "last_hook": self.last_hook, "last_error": self.last_error,
                }, f, indent=2)
        except Exception:
            pass

    def _housekeeping(self):
        self._maybe_reload()
        if self.core and hasattr(self.core, "sweep"):
            try:
                self.core.sweep()
            except Exception:
                self.last_error = traceback.format_exc()

    def _call(self, name, *args):
        self._housekeeping()
        self.hooks_seen += 1
        self.last_hook = f"{time.strftime('%H:%M:%S')} {name}"
        fn = getattr(self.core, name, None) if self.core else None
        if fn:
            try:
                fn(*args)
            except Exception:
                self.last_error = traceback.format_exc()
                print(f"[promptprint] error in {name}:\n{self.last_error}")

    # mitmproxy hooks, forwarded to addon_core.PromptPrint
    def request(self, flow): self._call("request", flow)
    def responseheaders(self, flow): self._call("responseheaders", flow)
    def response(self, flow): self._call("response", flow)
    def tls_failed_client(self, data): self._call("tls_failed_client", data)
    def websocket_start(self, flow): self._call("websocket_start", flow)
    def websocket_message(self, flow): self._call("websocket_message", flow)
    def websocket_end(self, flow): self._call("websocket_end", flow)
    def server_connect(self, data): self._call("server_connect", data)

    async def running(self):
        """Background timer so quiet streams get finished even when no other traffic arrives."""
        import asyncio

        async def tick():
            while True:
                await asyncio.sleep(3)
                self._housekeeping()

        asyncio.ensure_future(tick())


addons = [Loader()]
