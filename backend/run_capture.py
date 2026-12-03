"""Start the capture proxy on 127.0.0.1:8080 (see config.py).

Only hosts listed in config.HOSTS are decrypted; everything else is tunneled
through without mitmproxy reading it.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402
from mitmproxy.tools.main import mitmdump  # noqa: E402


class Tee:
    """Send console output to the window and to data/proxy.log (so it can be read later)."""
    def __init__(self, stream, log):
        self.stream, self.log = stream, log

    def write(self, text):
        try:
            self.stream.write(text)
        except Exception:
            pass
        try:
            self.log.write(text)
            self.log.flush()
        except Exception:
            pass
        return len(text)

    def flush(self):
        for s in (self.stream, self.log):
            try:
                s.flush()
            except Exception:
                pass

    def isatty(self):
        return False

    def __getattr__(self, name):
        return getattr(self.stream, name)


def start_log():
    log_path = config.ROOT / "data" / "proxy.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if log_path.exists() and log_path.stat().st_size > 5_000_000:
        log_path.replace(log_path.with_suffix(".old.log"))
    log = open(log_path, "a", encoding="utf-8", errors="replace")
    log.write(f"\n===== proxy started {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
    sys.stdout = Tee(sys.stdout, log)
    sys.stderr = Tee(sys.stderr, log)


def main():
    start_log()
    addon = os.path.join(os.path.dirname(os.path.abspath(__file__)), "capture_addon.py")
    args = [
        "-s", addon,
        "--listen-host", "127.0.0.1",
        "--mode", f"regular@{config.PROXY_PORT}",
        *[a for port in config.APP_PORTS for a in ("--mode", f"regular@{port}")],
        "--set", "flow_detail=0",        # don't print every request
        "--set", "termlog_verbosity=warn",
    ]
    for pattern, _tool in config.HOSTS:
        args += ["--allow-hosts", rf"^{pattern}(:\d+)?$"]
    print(f"PromptPrint capture proxy on 127.0.0.1:{config.PROXY_PORT}")
    for port, app in config.APP_PORTS.items():
        print(f"  and 127.0.0.1:{port} (everything sent here is labelled '{app}')")
    print("Decrypting only: " + ", ".join(p for p, _ in config.HOSTS))
    print("Press Ctrl+C to stop. Run proxy-off.ps1 afterwards if you turned the system proxy on.\n")
    mitmdump(args)


if __name__ == "__main__":
    main()
