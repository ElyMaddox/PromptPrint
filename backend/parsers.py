"""Pull model + token counts out of AI requests and responses.

Every parser returns a dict, or None if it doesn't recognize the request:
    model      model name, or None
    tin, tout  input / output tokens (from the provider when it reports them)
    in_chars, out_chars   text length, used when tokens aren't reported
    prompt     the user's newest message (for the preview)
    conv       conversation id (web chat only)
    chat       True for web chat, where earlier turns add hidden input tokens

Provider formats change. If something stops being picked up, look at the
"unmatched" list on the dashboard and adjust the matching parser here.
"""
import json
import re

import config

SKIP_KEYS = {"image_url", "image", "data", "source", "file", "inline_data", "inlineData", "audio", "signature"}


# ---------- helpers ----------

def _json(raw):
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def events(text):
    """Yield JSON objects from a Server-Sent-Events stream, NDJSON, a JSON array or one JSON body."""
    found = False
    for block in re.split(r"\r?\n\r?\n", text):
        data = [ln[5:].lstrip() for ln in block.splitlines() if ln.startswith("data:")]
        if not data:
            continue
        payload = "\n".join(data).strip()
        if payload == "[DONE]":
            continue
        obj = _json(payload)
        if obj is not None:
            found = True
            if isinstance(obj, dict):  # skip bare values like ChatGPT's leading "v1"
                yield obj
    if found:
        return
    whole = _json(text)
    if isinstance(whole, list):
        yield from (x for x in whole if isinstance(x, dict))
    elif isinstance(whole, dict):
        yield whole
    else:  # newline-delimited JSON
        for ln in text.splitlines():
            obj = _json(ln)
            if isinstance(obj, dict):
                yield obj


def text_of(obj):
    """All human text inside a messages / content structure, joined."""
    out = []

    def walk(x):
        if isinstance(x, str):
            out.append(x)
        elif isinstance(x, list):
            for i in x:
                walk(i)
        elif isinstance(x, dict):
            for k, v in x.items():
                if k in SKIP_KEYS:
                    continue
                if k in ("role", "type", "id", "name", "model", "author", "content_type", "cache_control", "tool_use_id", "mimeType"):
                    continue
                walk(v)

    walk(obj)
    return "\n".join(out)


def _human_text(content):
    """Text a person typed, leaving out tool results that agents send back as 'user' turns."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [b for b in content if not (isinstance(b, dict) and b.get("type") in ("tool_result", "function_call_output"))
                 and not (isinstance(b, dict) and str(b.get("text", "")).lstrip().startswith("<system-reminder>"))]
        return text_of(parts)
    return text_of(content)


def last_user_text(messages):
    """The newest message a person wrote, from an OpenAI/Anthropic-style list.

    In agent loops (Claude Code, Codex) most 'user' turns only carry tool results; those are
    skipped so the preview shows the task, e.g. the grader's instructions."""
    if isinstance(messages, str):
        return messages
    if not isinstance(messages, list):
        return ""
    users = [m for m in messages if isinstance(m, dict) and
             (m.get("role") == "user" or (m.get("author") or {}).get("role") == "user")]
    for m in reversed(users):
        text = _human_text(m.get("content", m)).strip()
        if text and not text.startswith("<system-reminder>"):
            return text
    return text_of(users[-1].get("content", "")) if users else (text_of(messages[-1]) if messages else "")


def read_usage(u):
    """Normalize any provider's usage block to (effective_in, out, context, fresh), or Nones.

    fresh    prompt tokens processed from scratch
    cached   prompt tokens served from the provider's prompt cache
    context  fresh + cached (what the model attends to while generating)
    effective_in = fresh + cached * CACHE_READ_WEIGHT
    """
    if not isinstance(u, dict):
        return None, None, None, None
    out = u.get("completion_tokens", u.get("output_tokens", u.get("candidatesTokenCount")))
    if "cache_read_input_tokens" in u or "cache_creation_input_tokens" in u or (
            "input_tokens" in u and "input_tokens_details" not in u and "prompt_tokens" not in u):
        # Anthropic: input_tokens excludes cache reads/writes
        fresh = (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
        cached = u.get("cache_read_input_tokens") or 0
    else:
        # OpenAI / Gemini: the prompt total includes cached tokens
        total = u.get("prompt_tokens", u.get("input_tokens", u.get("promptTokenCount")))
        if total is None and out is None:
            return None, None, None, None
        details = u.get("prompt_tokens_details") or u.get("input_tokens_details") or {}
        cached = details.get("cached_tokens") or u.get("cachedContentTokenCount") or 0
        fresh = max(0, (total or 0) - cached)
    if out is None and not fresh and not cached:
        return None, None, None, None
    out = (out or 0) + (u.get("thoughtsTokenCount") or 0)
    effective = fresh + round(cached * config.CACHE_READ_WEIGHT)
    return effective, out, fresh + cached, fresh


# ---------- OpenAI-compatible (OpenAI, Azure OpenAI, GitHub Copilot) ----------

def parse_openai(path, req, resp_text):
    if not re.search(r"/(chat/completions|completions|responses)$", path):
        return None
    req = req or {}
    model, tin, tout, out_chars, ctx, fresh = req.get("model"), None, None, 0, None, None
    engine = re.search(r"/(?:engines|deployments)/([^/]+)/", path)  # Copilot completions, Azure deployments
    model = model or (engine and engine.group(1))
    for ev in events(resp_text):
        body = ev.get("response") if isinstance(ev.get("response"), dict) else ev
        model = body.get("model") or model
        a, b, c, f = read_usage(body.get("usage"))
        if a is not None:
            tin, tout, ctx, fresh = a, b, c, f
        for ch in ev.get("choices") or []:
            out_chars += len(text_of((ch.get("delta") or {}).get("content") or "")) + len(ch.get("text") or "")
            out_chars += len(text_of((ch.get("message") or {}).get("content") or ""))
        if ev.get("type") == "response.output_text.delta":
            out_chars += len(ev.get("delta") or "")
        if ev.get("object") == "response" and not out_chars:
            out_chars = len(text_of(ev.get("output") or []))
    source = req.get("messages") or req.get("input") or req.get("prompt") or ""
    in_chars = len(text_of(source)) + len(req.get("suffix") or "") + len(text_of(req.get("instructions") or ""))
    prompt = last_user_text(source) if not isinstance(source, str) else source
    return {"model": model, "tin": tin, "tout": tout, "in_chars": in_chars, "out_chars": out_chars, "prompt": prompt,
            "ctx": ctx, "fresh": fresh}


# ---------- Anthropic Messages API ----------

def parse_anthropic(path, req, resp_text):
    if not re.search(r"/v1/messages$", path):
        return None
    req = req or {}
    model, tin, tout, out_chars, ctx, fresh = req.get("model"), None, None, 0, None, None
    for ev in events(resp_text):
        msg = ev.get("message") if ev.get("type") == "message_start" else ev
        if isinstance(msg, dict) and ev.get("type") != "message_delta":
            model = msg.get("model") or model
            a, b, c, f = read_usage(msg.get("usage"))
            if a:
                tin, ctx, fresh = a, c, f
            if b is not None:
                tout = b
        if ev.get("type") == "message_delta":
            u = ev.get("usage") or {}
            tout = u.get("output_tokens", tout)
            if u.get("input_tokens") or u.get("cache_read_input_tokens"):
                tin, _, ctx, fresh = read_usage(u)
        d = ev.get("delta") or {}
        out_chars += len(d.get("text") or d.get("thinking") or d.get("partial_json") or "")
        if ev.get("type") == "message":
            out_chars += len(text_of(ev.get("content") or []))
    in_chars = len(text_of(req.get("messages") or [])) + len(text_of(req.get("system") or ""))
    # Claude Code puts its session id in metadata.user_id; it groups one run's many requests.
    session = re.search(r"session_([0-9a-fA-F-]{8,})", str((req.get("metadata") or {}).get("user_id") or ""))
    return {"model": model, "tin": tin, "tout": tout, "in_chars": in_chars, "out_chars": out_chars,
            "prompt": last_user_text(req.get("messages")),
            "conv": session and f"claude-code:{session.group(1)}", "ctx": ctx, "fresh": fresh}


# ---------- Google Gemini API ----------

def parse_gemini(path, req, resp_text):
    m = re.search(r"/models/([^/:]+):(stream)?[gG]enerateContent", path)
    if not m:
        return None
    req = req or {}
    tin = tout = ctx = fresh = None
    out_chars = 0
    for ev in events(resp_text):
        a, b, c, f = read_usage(ev.get("usageMetadata"))
        if a is not None:
            tin, tout, ctx, fresh = a, b, c, f
        for c in ev.get("candidates") or []:
            out_chars += len(text_of((c.get("content") or {}).get("parts") or []))
    contents = req.get("contents") or []
    prompt = text_of(contents[-1]) if contents else ""
    in_chars = len(text_of(contents)) + len(text_of(req.get("systemInstruction") or ""))
    return {"model": m.group(1), "tin": tin, "tout": tout, "in_chars": in_chars, "out_chars": out_chars, "prompt": prompt,
            "ctx": ctx, "fresh": fresh}


# ---------- ChatGPT web app ----------

def parse_chatgpt_web(path, req, resp_text):
    if not re.search(r"/backend-api/(f/)?conversation$", path):
        return None
    req = req or {}
    prompt = ""
    for m in req.get("messages") or []:
        if (m.get("author") or {}).get("role") == "user":
            prompt = text_of((m.get("content") or {}).get("parts") or [])
    model = req.get("model")
    conv = req.get("conversation_id")
    full_len = 0      # older format: each event repeats the whole answer so far
    appended = 0      # newer format: events append small pieces

    def walk(ev):
        nonlocal appended
        if isinstance(ev, list):
            for x in ev:
                walk(x)
        elif isinstance(ev, dict):
            v = ev.get("v")
            # Appended text: the visible answer and the model's reasoning ("thoughts").
            # Both are generated tokens, so both count as output.
            if isinstance(v, str) and ev.get("o", "append") == "append" and set(ev) <= {"v", "p", "o", "c"}:
                appended += len(v)
            elif isinstance(v, list):
                walk(v)

    for ev in events(resp_text):
        conv = ev.get("conversation_id") or conv
        inner = ev.get("v") if isinstance(ev.get("v"), dict) else ev
        conv = inner.get("conversation_id") or conv
        msg = inner.get("message")
        if isinstance(msg, dict) and (msg.get("author") or {}).get("role") == "assistant":
            model = (msg.get("metadata") or {}).get("model_slug") or model
            parts = (msg.get("content") or {}).get("parts") or []
            full_len = max(full_len, len("".join(p for p in parts if isinstance(p, str))))
        walk(ev)
    if model == "auto":
        model = None
    return {"model": model, "tin": None, "tout": None, "in_chars": len(prompt), "out_chars": max(full_len, appended),
            "prompt": prompt, "conv": conv and f"chatgpt:{conv}", "chat": True}


# ---------- Claude web app ----------

def parse_claude_web(path, req, resp_text):
    m = re.search(r"/chat_conversations/([^/]+)/(retry_)?completion$", path)
    if not m:
        return None
    req = req or {}
    model, out_chars = req.get("model"), 0
    for ev in events(resp_text):
        if ev.get("type") == "completion":
            out_chars += len(ev.get("completion") or "")
        if ev.get("type") == "message_start":
            model = (ev.get("message") or {}).get("model") or model
        d = ev.get("delta") or {}
        if d.get("type") in ("text_delta", "thinking_delta"):
            out_chars += len(d.get("text") or d.get("thinking") or "")
    prompt = req.get("prompt") or ""
    return {"model": model, "tin": None, "tout": None, "in_chars": len(prompt), "out_chars": out_chars,
            "prompt": prompt, "conv": f"claude:{m.group(1)}", "chat": True}


PARSERS = [parse_chatgpt_web, parse_claude_web, parse_anthropic, parse_gemini, parse_openai]


def parse(path, req_raw, resp_text):
    path = path.split("?")[0].rstrip("/")
    req = _json(req_raw) if req_raw else None
    for p in PARSERS:
        result = p(path, req if isinstance(req, dict) else None, resp_text)
        if result is not None:
            return result
    return None


def looks_like_prompt(req_raw):
    """For the unmatched log: does this request body look like it carries a prompt?"""
    req = _json(req_raw) if req_raw else None
    return isinstance(req, dict) and any(k in req for k in ("messages", "prompt", "input", "contents"))
