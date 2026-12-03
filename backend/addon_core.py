"""Capture logic: watches AI traffic and stores one row per prompt. Loaded by capture_addon.py.

Run through run_capture.py, which only lets mitmproxy decrypt the hosts in
config.HOSTS. All other traffic is passed through without being read.
"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mitmproxy import http  # noqa: E402

import config  # noqa: E402
import db  # noqa: E402
import estimator  # noqa: E402
import parsers  # noqa: E402
import claude_timeline  # noqa: E402

HOST_RULES = [(re.compile(rf"^{pat}$", re.I), tool) for pat, tool in config.HOSTS]


def _decompressor(encoding):
    """Incremental decoder for a compressed stream, so markers can be spotted as chunks arrive."""
    enc = (encoding or "").strip().lower()
    if enc in ("", "identity"):
        return None
    if enc in ("gzip", "deflate", "x-gzip"):
        import zlib
        d = zlib.decompressobj(zlib.MAX_WBITS | 32)  # auto-detect gzip/zlib headers
        return d.decompress
    if enc == "br":
        import brotli
        return brotli.Decompressor().process
    if enc == "zstd":
        try:
            from compression import zstd  # Python 3.14+
            return zstd.ZstdDecompressor().decompress
        except ImportError:
            try:
                import zstandard
                return zstandard.ZstdDecompressor().decompressobj().decompress
            except ImportError:
                return None
    return None


def _debugging():
    return getattr(config, "DEBUG_DUMP", False) and config.DUMP_DIR.is_dir()


UA_RULES = [(re.compile(pat, re.I), app) for pat, app in config.USER_AGENT_APPS]


def app_for(flow):
    """Which program sent this: from the proxy port it used, else from its User-Agent."""
    try:
        port = flow.client_conn.proxy_mode.listen_port()
    except Exception:
        port = None
    if port in config.APP_PORTS:
        return config.APP_PORTS[port]
    ua = flow.request.headers.get("user-agent", "")
    for rx, app in UA_RULES:
        if rx.search(ua):
            return app
    return None


def tool_category(flow):
    """IDE assistant / Chat / API / agent, refined by path where one host serves several."""
    tool = tool_for(flow.request.pretty_host)
    if tool == "Chat" and "/backend-api/codex/" in flow.request.path:
        return "API / agent"  # Codex CLI signed in with a ChatGPT account
    return tool


def tool_for(host):
    for rx, tool in HOST_RULES:
        if rx.match(host or ""):
            return tool
    return None


class PromptPrint:
    def __init__(self):
        db.init()
        self.open_streams = {}
        self.seen_hosts = {}

    def request(self, flow: http.HTTPFlow):
        """Diagnostics: note every POST to an AI host, even ones we can't parse."""
        host = flow.request.pretty_host
        if tool_for(host) and flow.request.method != "POST" and _debugging():
            self._event("request", host, f"{flow.request.method} {flow.request.path.split('?')[0]}")  # debug only
        if flow.request.method == "POST" and tool_for(host):
            print(f"[promptprint] saw POST {host}{flow.request.path.split('?')[0][:70]}")
            try:
                db.log_event("request", host, flow.request.path.split("?")[0])
            except Exception as e:  # diagnostics must never break capture
                print(f"[promptprint] could not log event: {e!r}")

    def tls_failed_client(self, data):
        """An app refused the proxy's certificate: either it isn't trusted yet, or the app pins certificates."""
        host = data.context.client.sni or ""
        if tool_for(host):
            err = str(data.conn.error or "")
            try:
                db.log_event("tls_fail", host, err)
            except Exception:
                pass
            print(f"[promptprint] WARNING: an app rejected the proxy certificate for {host} ({err}). "
                  f"Run scripts\\trust-cert.ps1 and restart the app. If it still fails, that app pins its certificates.")

    # ---- WebSockets (some chat sites stream answers this way) ----
    def websocket_start(self, flow: http.HTTPFlow):
        host = flow.request.pretty_host
        if tool_for(host):
            self._event("websocket", host, f"opened {flow.request.path.split('?')[0]}")
            flow.metadata["pp_ws"] = {"n": 0, "bytes": 0}

    def websocket_message(self, flow: http.HTTPFlow):
        stats = flow.metadata.get("pp_ws")
        if stats is None:
            return
        msg = flow.websocket.messages[-1]
        stats["n"] += 1
        stats["bytes"] += len(msg.content)
        if _debugging():
            try:
                name = f"ws_{flow.id[:8]}_{flow.request.pretty_host}.txt"
                with open(config.DUMP_DIR / name, "ab") as f:
                    f.write(f"\n--- {time.strftime('%H:%M:%S')} {'app->server' if msg.from_client else 'server->app'} "
                            f"{'text' if msg.is_text else 'binary'} {len(msg.content)} B\n".encode())
                    f.write(msg.content[:200_000])
            except Exception as e:
                print(f"[promptprint] websocket dump failed: {e!r}")

    def websocket_end(self, flow: http.HTTPFlow):
        stats = flow.metadata.get("pp_ws")
        if stats is not None:
            self._event("websocket", flow.request.pretty_host,
                        f"closed {flow.request.path.split('?')[0]}: {stats['n']} messages, {stats['bytes']} B")

    # ---- Streamed answers ----
    # Some sites (ChatGPT) keep the answer stream open after the answer is done, so
    # mitmproxy's "response" event may never fire. Streams are therefore processed
    # 1.5 s after an end-of-answer marker, or, as a last resort, after STREAM_IDLE_SECONDS
    # of complete silence. That fallback is long so slow agent calls (e.g. a grading run
    # that thinks quietly) are never cut off early.
    DONE_MARKERS = (b"[DONE]", b"message_stream_complete", b'"message_stop"', b"response.completed",
                    b'"is_complete": true', b'"is_complete":true')
    STREAM_IDLE_SECONDS = 180

    def responseheaders(self, flow: http.HTTPFlow):
        """Pass streamed answers straight through to the app, keeping a decoded copy to parse."""
        if not tool_for(flow.request.pretty_host):
            return
        ctype = flow.response.headers.get("content-type", "")
        if not any(k in ctype for k in ("event-stream", "ndjson", "connect+proto", "grpc")):
            return
        enc = flow.response.headers.get("content-encoding", "") or "none"
        self._event("stream_start", flow.request.pretty_host,
                    f"{flow.request.method} {flow.request.path.split('?')[0]} -> {flow.response.status_code} {ctype} "
                    f"(encoding {enc}, http {flow.response.http_version})")
        buf = bytearray()
        flow.metadata["pp_buf"] = buf
        flow.metadata["pp_last"] = time.time()
        dec = _decompressor(flow.response.headers.get("content-encoding", ""))
        if dec is None and enc not in ("none", "identity"):
            self._event("stream_start", flow.request.pretty_host, f"cannot decode content-encoding {enc!r}")
        self.open_streams[flow.id] = flow
        # The Claude apps stream whole conversations here; replies are recorded as they finish.
        timeline = None
        if flow.request.path.split("?")[0].endswith("ConversationService/StreamTimeline"):
            host = flow.request.pretty_host
            timeline = claude_timeline.TimelineReader(lambda rec: self._save_claude_reply(rec, flow),
                                                      lambda note: self._event("timeline", host, note))
            flow.metadata["pp_timeline"] = True

        live_dump = None
        if _debugging() and re.search(config.DUMP_PATHS, flow.request.path.split("?")[0]):
            name = f"stream_{time.strftime('%H%M%S')}_{flow.request.pretty_host}_{flow.request.path.split('?')[0].rstrip('/').split('/')[-1]}"[:120]
            live_dump = config.DUMP_DIR / f"{name}.txt"
            try:
                live_dump.write_bytes(f"{flow.request.method} https://{flow.request.pretty_host}{flow.request.path}\n"
                                      .encode() + (flow.request.content or b"") + b"\n=== response stream ===\n")
            except Exception:
                live_dump = None

        def tap(chunk: bytes) -> bytes:
            try:
                data = dec(chunk) if dec else chunk
                if live_dump:
                    with open(live_dump, "ab") as fh:
                        fh.write(data)
                if timeline is not None:
                    timeline.feed(data)
                    flow.metadata["pp_last"] = time.time()
                    return chunk  # long-lived conversation stream: don't buffer it
                tail = bytes(buf[-64:]) + data
                buf.extend(data)
                flow.metadata["pp_last"] = time.time()
                if "pp_marker" not in flow.metadata and any(m in tail for m in self.DONE_MARKERS):
                    flow.metadata["pp_marker"] = time.time()  # finish shortly, once the last event is complete
            except Exception as e:
                print(f"[promptprint] stream tap error: {e!r}")
            return chunk

        flow.response.stream = tap

    def _save_claude_reply(self, rec, flow):
        if not db.claim_claude_reply(rec["message_id"]):
            return
        key = f"claude:{rec['conv']}"
        tin, tout, ctx, fresh = claude_timeline.estimate_tokens(rec, db.conversation_chars(key))
        db.add_conversation_chars(key, rec["user_chars"] + rec["reply_chars"] + rec["tool_input_chars"]
                                  + rec["tool_output_chars"])
        size = estimator.size_for(rec["model"], "Chat")
        prompt = " ".join(rec["preview"].split())
        row = {
            "ts": db.now_iso(), "tool": "Chat", "host": flow.request.pretty_host,
            "path": flow.request.path.split("?")[0][:300], "model": rec["model"], "size": size,
            "tin": tin, "tout": tout, "est": 1, "wh": estimator.energy_wh(size, tin, tout, ctx, fresh),
            "preview": prompt[:config.PREVIEW_CHARS] if config.STORE_PREVIEW else None,
            "conv": key, "latency_ms": None, "app": "Claude (agent)" if rec["agent"] else "Claude",
            "ctx": ctx, "fresh": fresh,
        }
        db.insert_prompt(row)
        print(f"[promptprint] {row['app']:13} {rec['model'] or '?':28} in={tin:>7} out={tout:>6} "
              f"{row['wh']:.3f} Wh (estimated; {rec['steps']} tool steps)")

    def sweep(self):
        """Called often by the loader: finish streams that went quiet without closing."""
        now = time.time()
        for fid, flow in list(self.open_streams.items()):
            if flow.metadata.get("pp_done"):
                self.open_streams.pop(fid, None)
            elif "pp_marker" in flow.metadata and now - flow.metadata["pp_last"] > 1.5:
                self._finalize(flow, "end marker")
            elif now - flow.metadata.get("pp_last", now) > self.STREAM_IDLE_SECONDS:
                self._finalize(flow, f"idle {self.STREAM_IDLE_SECONDS}s")

    @staticmethod
    def _event(kind, host, detail):
        try:
            db.log_event(kind, host, detail)
        except Exception as e:  # diagnostics must never break capture
            print(f"[promptprint] could not log event: {e!r}")

    def response(self, flow: http.HTTPFlow):
        if tool_for(flow.request.pretty_host) and not flow.metadata.get("pp_done"):
            self._finalize(flow, "closed")

    def _finalize(self, flow, how):
        """Process one finished exchange exactly once."""
        flow.metadata["pp_done"] = True
        self.open_streams.pop(flow.id, None)
        if flow.metadata.get("pp_timeline"):
            return  # Claude conversation stream: replies were recorded as they finished
        host = flow.request.pretty_host
        tool = tool_category(flow)
        path = flow.request.path.split("?")[0]
        status = flow.response.status_code
        ctype = flow.response.headers.get("content-type", "").split(";")[0]
        raw = self._body(flow)
        if flow.request.method != "POST":
            # Streamed GETs (live updates), and while debugging, GETs that may carry chat replies
            interesting = "pp_buf" in flow.metadata or (
                _debugging() and re.search(r"/sessions?/|/events|/messages|/conversation|/chat", path))
            if interesting:
                self._event("response", host, f"{flow.request.method} {path} -> {status} {ctype} {len(raw)} B ({how})")
                self._dump(flow, host, path, raw, force=True)
            return
        if status >= 400:
            outcome = "skipped (error status)"
        else:
            try:
                outcome = "saved as prompt" if self._handle(flow, host, tool, raw) else "not recognized"
            except Exception as e:  # never break the user's traffic because of a parsing bug
                outcome = f"parser error: {e!r}"
                print(f"[promptprint] error parsing {host}{path}: {e!r}")
        self._event("response", host, f"{path} -> {status} {ctype} {len(raw)} B ({how}): {outcome}")
        self._dump(flow, host, path, raw)

    @staticmethod
    def _body(flow):
        if "pp_buf" in flow.metadata:
            return bytes(flow.metadata["pp_buf"])  # already decompressed by the tap
        try:
            return flow.response.content or b""
        except Exception:
            return flow.response.raw_content or b""

    # ---- Diagnostics: which AI-related servers is the browser talking to? ----
    AI_LIKE = re.compile(r"anthropic|claude|openai|chatgpt|oaistatic|oaiusercontent|copilot", re.I)

    def server_connect(self, data):
        host = (data.server.address or ("",))[0] if data.server.address else ""
        host = data.server.sni or host
        if not host or tool_for(host) or not self.AI_LIKE.search(host):
            return
        now = time.time()
        if now - self.seen_hosts.get(host, 0) > 300:  # at most once per 5 minutes per host
            self.seen_hosts[host] = now
            self._event("other_host", host, "AI-related server that is NOT decrypted (not in config.HOSTS)")

    @staticmethod
    def _dump(flow, host, path, raw, force=False):
        """Opt-in debugging: if the data/debug folder exists, save full chat requests/responses there."""
        if not _debugging() or not (force or re.search(config.DUMP_PATHS, path)):
            return
        try:
            stamp = time.strftime("%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
            name = f"{stamp}_{host}_{path.rstrip('/').split('/')[-1]}"[:120]
            (config.DUMP_DIR / f"{name}.request.txt").write_bytes(
                f"{flow.request.method} https://{host}{flow.request.path}\n".encode() + (flow.request.content or b""))
            (config.DUMP_DIR / f"{name}.response.txt").write_bytes(
                f"{flow.response.status_code} {flow.response.headers.get('content-type', '')}\n".encode() + raw)
            print(f"[promptprint] debug dump saved: {name}")
        except Exception as e:
            print(f"[promptprint] debug dump failed: {e!r}")

    def _handle(self, flow, host, tool, raw):
        """Returns True if the exchange was saved as a prompt."""
        resp_text = raw.decode("utf-8", "replace")
        req_raw = flow.request.content or b""

        result = parsers.parse(flow.request.path, req_raw, resp_text)
        if result is None:
            if config.LOG_UNMATCHED and parsers.looks_like_prompt(req_raw):
                db.log_unmatched(host, flow.request.method, flow.request.path, flow.response.status_code,
                                 flow.response.headers.get("content-type", ""), len(req_raw), len(raw))
            return False

        tin, tout, est = result["tin"], result["tout"], False
        if tin is None or tout is None:
            est = True
            in_chars = result["in_chars"]
            if result.get("chat"):
                # The model also re-reads the earlier conversation and a hidden system prompt.
                prev = db.conversation_chars(result["conv"]) if result.get("conv") else 0
                in_chars += prev
            tin = estimator.tokens_from_chars(in_chars)
            if result.get("chat"):
                tin += config.CHAT_SYSTEM_TOKENS
            tout = estimator.tokens_from_chars(result["out_chars"])

        if result.get("chat") and result.get("conv"):
            db.add_conversation_chars(result["conv"], len(result.get("prompt") or "") + result["out_chars"])

        ctx = result.get("ctx") if not est else None
        fresh = result.get("fresh") if not est else None
        size = estimator.size_for(result["model"], tool)
        prompt = " ".join((result.get("prompt") or "").split())
        started = flow.request.timestamp_start or time.time()
        ended = flow.response.timestamp_end or time.time()
        row = {
            "ts": db.now_iso(), "tool": tool, "host": host, "path": flow.request.path.split("?")[0][:300],
            "model": result["model"], "size": size, "tin": tin, "tout": tout, "est": int(est),
            "wh": estimator.energy_wh(size, tin, tout, ctx, fresh), "ctx": ctx, "fresh": fresh,
            "preview": prompt[:config.PREVIEW_CHARS] if config.STORE_PREVIEW else None,
            "conv": result.get("conv"), "latency_ms": int((ended - started) * 1000),
            "app": app_for(flow),
        }
        db.insert_prompt(row)
        print(f"[promptprint] {row['app'] or tool:13} {result['model'] or '?':28} in={tin:>7} out={tout:>6} "
              f"{row['wh']:.3f} Wh{' (estimated)' if est else ''}")
        return True

