"""Reads the Claude app's conversation stream and turns finished assistant replies into prompt records.

The Claude apps (claude.ai and the desktop app) receive conversations over
    POST https://claude.ai/claudeai-rpc/anthropic.bard.api.v1alpha.ConversationService/StreamTimeline
as Connect-RPC frames: 1 flag byte (bit 0 = gzip) + 4-byte length + a protobuf message.
The desktop app gets the frames as raw bytes; browsers get them as Server-Sent Events,
one base64-encoded frame per "data:" line. Both are handled.
There is no published schema, so this decodes protobuf generically. Field numbers were
worked out from captured traffic (December 2026) and may change:

    event.1.2  conversation   1 id, 6.2 model name
    event.1.3  message        1 id, 2 conversation id, 3 role (1 user, 2 assistant),
                              6 and 7 set to 1 when the message is finished, 11 parent message id
    event.1.4  display group  1 group id, 2 message id
    event.1.5  content block  1 block id, 2 group id, 5 label ("Thought for 18s", "Ran a command"),
                              9 text (sent again in full as it grows; for tools: the result),
                              16 tool input (search query, command, URL)

The app does not report token counts, so tokens are estimated from the visible text
(see config.CLAUDE_* for the assumptions).
"""
import base64
import binascii
import gzip
import re
import time

import config


# ---------- generic protobuf decoding ----------

def _varint(b, i):
    result = shift = 0
    while True:
        c = b[i]
        i += 1
        result |= (c & 0x7F) << shift
        shift += 7
        if c < 0x80:
            return result, i


def _looks_like_text(v):
    try:
        s = v.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return bool(s) and sum(ch.isprintable() or ch in "\n\t\r" for ch in s) / len(s) > 0.9


def decode(b, depth=0):
    """Decode protobuf bytes into a list of (field, value) without a schema, or None if invalid.
    Length-delimited values become nested lists when they parse as messages and aren't text."""
    out, i = [], 0
    try:
        while i < len(b):
            key, i = _varint(b, i)
            field, wire = key >> 3, key & 7
            if field == 0:
                return None
            if wire == 0:
                value, i = _varint(b, i)
            elif wire == 1:
                value, i = b[i:i + 8], i + 8
            elif wire == 5:
                value, i = b[i:i + 4], i + 4
            elif wire == 2:
                n, i = _varint(b, i)
                value, i = b[i:i + n], i + n
                if i > len(b):
                    return None
                if depth < 12 and value and not _looks_like_text(value):
                    sub = decode(value, depth + 1)
                    if sub is not None:
                        value = sub
            else:
                return None
            out.append((field, value))
    except IndexError:
        return None
    return out


def _fields(msg):
    """First value of each field, as a dict; text fields decoded to str."""
    d = {}
    for f, v in msg:
        if f in d:
            continue
        if isinstance(v, bytes):
            try:
                v = v.decode("utf-8")
            except UnicodeDecodeError:
                pass
        d[f] = v
    return d


def _text(v):
    """Field value as text, whether it was decoded as text or (mis)parsed as a message."""
    if isinstance(v, str):
        return v
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return ""


def _find(msg, path, want, out):
    for f, v in msg:
        p = path + (f,)
        if isinstance(v, bytes) and any(w[:len(p)] == p for w in want):
            # A record made mostly of printable bytes (ids, short text) looks like a string;
            # at a known record position, decode it as a message anyway.
            v = decode(v) or v
        if isinstance(v, list):
            if p in want:
                out.append((want[p], v))
            elif len(p) < len(max(want, key=len)):
                _find(v, p, want, out)
    return out


_WANT = {(1, 1, 2): "conversation", (1, 1, 3): "message", (1, 1, 4): "group", (1, 1, 5): "block"}
_THOUGHT = re.compile(r"Thought for (?:(\d+)m\s*)?(\d+)s")


class TimelineReader:
    """Feed it raw (already HTTP-decoded) stream bytes; it calls on_reply(record) once per
    assistant reply that it watched finish."""

    def __init__(self, on_reply, on_note=None):
        self.on_reply = on_reply
        self.on_note = on_note or (lambda text: None)   # content-free diagnostics
        self.stats = {"frames": 0, "undecodable": 0, "gzip_errors": 0, "trailers": 0}
        self._noted_first = False
        self.buf = bytearray()
        self.conversations = {}   # id -> {"model", "agent"}
        self.messages = {}        # id -> {"role", "conv", "parent", "done", "seen_open", "reported"}
        self.groups = {}          # group id -> message id
        self.blocks = {}          # block id -> {"group", "label", "text", "input"}

    # ---- framing ----
    def feed(self, data):
        if not hasattr(self, "_sse"):
            head = bytes(data[:16]).lstrip()
            self._sse = head.startswith((b"data:", b"event:", b"id:", b":"))
            self._sse_buf = bytearray()
            if self._sse:
                self.on_note("stream is Server-Sent Events with base64 frames (browser)")
        if self._sse:
            self._feed_sse(data)
        else:
            self._feed_frames(data)

    def _feed_sse(self, data):
        """Browser format: each SSE event's data is one base64-encoded Connect frame."""
        self._sse_buf.extend(data)
        while True:
            m = re.search(rb"\r?\n\r?\n", self._sse_buf)
            if not m:
                break
            block = bytes(self._sse_buf[:m.start()])
            del self._sse_buf[:m.end()]
            payload = b"".join(line[5:].strip() for line in block.splitlines() if line.startswith(b"data:"))
            if not payload:
                continue
            try:
                frame = base64.b64decode(payload + b"=" * (-len(payload) % 4), altchars=b"-_" if b"-" in payload or b"_" in payload else None)
            except (binascii.Error, ValueError):
                self.stats["undecodable"] += 1
                continue
            self._feed_frames(frame)

    def _feed_frames(self, data):
        self.buf.extend(data)
        while len(self.buf) >= 5:
            flag = self.buf[0]
            n = int.from_bytes(self.buf[1:5], "big")
            if len(self.buf) < 5 + n:
                break
            payload = bytes(self.buf[5:5 + n])
            del self.buf[:5 + n]
            self.stats["frames"] += 1
            if flag & 0x02:      # end-of-stream trailer (JSON), nothing to read
                self.stats["trailers"] += 1
                continue
            if flag & 0x01:
                try:
                    payload = gzip.decompress(payload)
                except OSError:
                    self.stats["gzip_errors"] += 1
                    continue
            msg = decode(payload)
            if msg:
                self._apply(msg)
            else:
                self.stats["undecodable"] += 1
            if not self._noted_first:
                self._noted_first = True
                self.on_note(f"first frame: flag={flag} len={n} decoded={'yes' if msg else 'no'}")
        if len(self.buf) > 5 and self.stats["frames"] == 0 and len(self.buf) > 64:
            # Data that doesn't start with a sane frame header: wrong framing or still compressed
            if int.from_bytes(self.buf[1:5], "big") > 50_000_000 and not getattr(self, "_noted_bad", False):
                self._noted_bad = True
                self.on_note(f"stream doesn't look like Connect frames (first bytes {bytes(self.buf[:8]).hex()})")

    # ---- state ----
    def _apply(self, msg):
        for kind, item in _find(msg, (), _WANT, []):
            d = _fields(item)
            if kind == "conversation":
                conv = self.conversations.setdefault(_text(d.get(1)), {"model": None, "agent": False})
                model = d.get(6)
                if isinstance(model, list):
                    conv["model"] = _text(_fields(model).get(2)) or conv["model"]
            elif kind == "message":
                mid = _text(d.get(1))
                m = self.messages.setdefault(mid, {"role": None, "conv": None, "parent": None,
                                                   "done": False, "seen_open": False, "reported": False})
                m["role"] = d.get(3, m["role"])
                m["conv"] = _text(d.get(2)) or m["conv"]
                m["parent"] = _text(d.get(11)) or m["parent"]
                done = d.get(6) == 1 and (d.get(7) == 1 or m["role"] == 1)
                if not done and not m["seen_open"]:
                    m["seen_open"] = True
                    self.on_note(f"message {mid[:8]} role={m['role']} open (fields {sorted(d)})")
                if done and not m["done"] and m["seen_open"]:
                    self.on_note(f"message {mid[:8]} role={m['role']} finished (fields {sorted(d)})")
                m["done"] = m["done"] or done
            elif kind == "group":
                if d.get(2):
                    self.groups[_text(d.get(1))] = _text(d.get(2))
            elif kind == "block":
                b = self.blocks.setdefault(_text(d.get(1)), {"group": None, "label": "", "text": "", "input": ""})
                b["group"] = _text(d.get(2)) or b["group"]
                b["label"] = _text(d.get(5)) or b["label"]
                text = _text(d.get(9))
                if len(text) > len(b["text"]):        # text is re-sent in full as it grows
                    b["text"] = text
                tool_input = _text(d.get(16))
                if len(tool_input) > len(b["input"]):
                    b["input"] = tool_input
        self._report_finished()

    def _blocks_of(self, message_id):
        return [b for b in self.blocks.values() if self.groups.get(b["group"]) == message_id]

    def _report_finished(self):
        for mid, m in self.messages.items():
            # Only replies watched while still being written: the stream replays old,
            # finished messages whenever it reconnects, and those must not be counted again.
            if m["role"] != 2 or not m["done"] or not m["seen_open"] or m["reported"]:
                continue
            m["reported"] = True
            try:
                self.on_reply(self._record(mid, m))
            except Exception as e:  # never break the stream over one bad record
                print(f"[promptprint] could not record Claude reply: {e!r}")

    def _record(self, mid, m):
        conv = self.conversations.get(m["conv"], {"model": None, "agent": False})
        user_text = " ".join(b["text"] for b in self._blocks_of(m["parent"]) if b["text"])
        reply_chars = tool_input_chars = tool_output_chars = think_seconds = steps = largest_result = 0
        for b in self._blocks_of(mid):
            thought = _THOUGHT.search(b["label"])
            if thought:
                think_seconds += int(thought.group(1) or 0) * 60 + int(thought.group(2))
            elif b["input"]:                        # a tool call: input it was given, result it got
                steps += 1
                tool_input_chars += len(b["input"])
                tool_output_chars += len(b["text"])
                largest_result = max(largest_result, len(b["text"]))
            else:
                reply_chars += len(b["text"])
        # Every conversation in the current Claude app has a workspace attached, so that isn't a
        # sign of an agent session. A conversation counts as an agent once it uses tools.
        if steps > 0:
            conv["agent"] = True
            if m["conv"] in self.conversations:
                self.conversations[m["conv"]]["agent"] = True
        agent = conv["agent"]
        return {
            "message_id": mid, "conv": m["conv"], "model": conv["model"], "agent": agent,
            "user_chars": len(user_text), "preview": user_text,
            "reply_chars": reply_chars, "tool_input_chars": tool_input_chars,
            "tool_output_chars": tool_output_chars, "largest_chunk_chars": max(len(user_text), largest_result),
            "think_seconds": think_seconds, "steps": steps,
            "finished_at": time.time(),
        }


def estimate_tokens(rec, prior_conversation_chars):
    """Token estimate for one reply. Returns (effective_in, out, context, largest_fresh_chunk).

    ASSUMPTIONS (the app reports no token counts): ~4 characters per token; thinking at
    config.CLAUDE_THINK_TOKENS_PER_SECOND; a hidden system prompt of config.CLAUDE_SYSTEM_TOKENS
    (much larger for agent sessions); every tool call is a separate model call that re-reads the
    (cached) conversation, and its result is new input for the next call."""
    system = config.CLAUDE_SYSTEM_TOKENS["agent" if rec["agent"] else "chat"]
    out = round((rec["reply_chars"] + rec["tool_input_chars"]) / 4
                + rec["think_seconds"] * config.CLAUDE_THINK_TOKENS_PER_SECOND)
    fresh = round((rec["user_chars"] + rec["tool_output_chars"]) / 4)
    history = round(prior_conversation_chars / 4)
    # Average context over the reply: history + system + this turn's new input, half of the tool results.
    context = system + history + round(rec["user_chars"] / 4) + round(rec["tool_output_chars"] / 8)
    calls = rec["steps"] + 1
    effective_in = fresh + round(calls * context * config.CACHE_READ_WEIGHT)
    # Fresh input arrives in separate chunks (your message, then each tool result), and the
    # quadratic attention cost applies per chunk, so the largest chunk is passed as "fresh".
    largest_chunk = round(rec["largest_chunk_chars"] / 4)
    return effective_in, max(out, 1), context, largest_chunk
