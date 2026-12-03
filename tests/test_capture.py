"""Feeds realistic fake AI traffic through the capture addon and checks what lands in SQLite.

    python -m pytest tests -q        (or: python tests/test_capture.py)
"""
import gzip
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ["PROMPTPRINT_DB"] = str(Path(tempfile.mkdtemp()) / "test.db")
sys.path.insert(0, str(ROOT / "backend"))

from mitmproxy import http  # noqa: E402
from mitmproxy.test import tflow  # noqa: E402

import addon_core  # noqa: E402
import db  # noqa: E402

ADDON = addon_core.PromptPrint()


def sse(*objs, done=False):
    out = "".join(f"data: {json.dumps(o)}\n\n" for o in objs)
    return (out + ("data: [DONE]\n\n" if done else "")).encode()


def run(url, req, resp, ctype="application/json", stream=False, encoding=None, ua="", port=None):
    f = tflow.tflow()
    f.request = http.Request.make("POST", url, json.dumps(req).encode(), {"content-type": "application/json", "user-agent": ua})
    if port:
        from mitmproxy.proxy.mode_specs import ProxyMode
        f.client_conn.proxy_mode = ProxyMode.parse(f"regular@{port}")
    headers = {"content-type": ctype}
    body = resp
    if encoding == "gzip":
        body = gzip.compress(resp)
        headers["content-encoding"] = "gzip"
    f.response = http.Response.make(200, body if not stream else b"", headers)
    ADDON.responseheaders(f)
    if stream:
        assert callable(f.response.stream), "expected streaming tap"
        for i in range(0, len(body), 37):  # arrive in small chunks like a real stream
            f.response.stream(body[i:i + 37])
        f.response.raw_content = None
    ADDON.response(f)
    return db.recent_prompts(1)[0]


def count():
    return db.status()["prompts"]


def test_openai_chat_with_usage():
    row = run("https://api.openai.com/v1/chat/completions",
              {"model": "gpt-4.1", "messages": [{"role": "system", "content": "Be brief."},
                                                {"role": "user", "content": "Explain IAsyncEnumerable"}]},
              json.dumps({"model": "gpt-4.1-2025-04-14", "choices": [{"message": {"content": "It streams..."}}],
                          "usage": {"prompt_tokens": 412, "completion_tokens": 233}}).encode())
    assert (row["tin"], row["tout"], row["est"], row["size"], row["tool"]) == (412, 233, 0, "Medium", "API / agent")
    assert row["preview"] == "Explain IAsyncEnumerable"


def test_anthropic_stream_with_cache_and_gzip():
    body = sse(
        {"type": "message_start", "message": {"model": "claude-opus-4-5", "usage": {
            "input_tokens": 1200, "cache_creation_input_tokens": 3000, "cache_read_input_tokens": 50000, "output_tokens": 1}}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Here are the tests"}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2140}},
        {"type": "message_stop"},
    )
    row = run("https://api.anthropic.com/v1/messages",
              {"model": "claude-opus-4-5", "stream": True, "messages": [{"role": "user", "content": [{"type": "text", "text": "Add unit tests"}]}]},
              body, ctype="text/event-stream", stream=True, encoding="gzip")
    assert row["tin"] == 1200 + 3000 + 5000 and row["tout"] == 2140 and row["size"] == "Large"
    assert row["ctx"] == 1200 + 3000 + 50000 and row["fresh"] == 1200 + 3000


def test_copilot_completion_stream_estimated():
    body = sse({"choices": [{"text": "    return weight * factor;\n"}]},
               {"choices": [{"text": "}\n"}]}, done=True)
    row = run("https://proxy.individual.githubcopilot.com/v1/engines/gpt-4o-copilot/completions",
              {"prompt": "public double Convert(double weight) {\n" * 20, "suffix": "}\n", "stream": True},
              body, ctype="text/event-stream", stream=True)
    assert row["tool"] == "IDE assistant" and row["est"] == 1 and row["size"] == "Small" and row["tout"] > 0


def test_copilot_chat_openai_format():
    body = sse({"model": "claude-sonnet-4", "choices": [{"delta": {"content": "Use "}}]},
               {"choices": [{"delta": {"content": "a nullable check."}}]},
               {"choices": [], "usage": {"prompt_tokens": 5300, "completion_tokens": 88}}, done=True)
    row = run("https://api.individual.githubcopilot.com/chat/completions",
              {"model": "claude-sonnet-4", "messages": [{"role": "user", "content": "Fix CS8602"}], "stream": True},
              body, ctype="text/event-stream", stream=True)
    assert (row["tin"], row["tout"], row["model"]) == (5300, 88, "claude-sonnet-4")


def test_openai_responses_api_stream():
    body = sse({"type": "response.output_text.delta", "delta": "Hello"},
               {"type": "response.completed", "response": {"model": "gpt-5", "usage": {"input_tokens": 900, "output_tokens": 300}}})
    row = run("https://api.openai.com/v1/responses", {"model": "gpt-5", "input": "Summarize this"},
              body, ctype="text/event-stream", stream=True)
    assert (row["tin"], row["tout"], row["size"]) == (900, 300, "Large")


def test_gemini():
    row = run("https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",
              {"contents": [{"role": "user", "parts": [{"text": "Regex for ISO dates"}]}]},
              json.dumps({"candidates": [{"content": {"parts": [{"text": "^\\d{4}-"}]}}],
                          "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 40, "thoughtsTokenCount": 100}}).encode())
    assert (row["model"], row["tin"], row["tout"], row["size"]) == ("gemini-2.5-flash", 12, 140, "Small")


def test_chatgpt_web_delta_format_and_conversation_context():
    req = {"action": "next", "model": "auto", "conversation_id": None,
           "messages": [{"author": {"role": "user"}, "content": {"content_type": "text", "parts": ["Why does change detection fire twice?"]}}]}
    answer = "Because dev mode runs a second check. " * 20
    body = sse({"v": {"message": {"author": {"role": "assistant"}, "content": {"parts": [""]}, "metadata": {"model_slug": "gpt-5"}},
                      "conversation_id": "abc-123"}, "c": 0},
               {"p": "/message/content/parts/0", "o": "append", "v": answer[:100]},
               {"v": answer[100:]},
               {"type": "message_stream_complete", "conversation_id": "abc-123"}, done=True)
    first = run("https://chatgpt.com/backend-api/f/conversation", req, body, ctype="text/event-stream", stream=True)
    assert first["tool"] == "Chat" and first["est"] == 1 and first["model"] == "gpt-5"
    assert first["tout"] == round(len(answer) / 4)
    req["conversation_id"] = "abc-123"
    second = run("https://chatgpt.com/backend-api/f/conversation", req, body, ctype="text/event-stream", stream=True)
    assert second["tin"] > first["tin"] + 100, "follow-up should include earlier turns as input"


def test_claude_web():
    body = sse({"type": "message_start", "message": {"model": "claude-sonnet-4-5"}},
               {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "x" * 800}})
    row = run("https://claude.ai/api/organizations/org1/chat_conversations/conv9/completion",
              {"prompt": "Review this SQL migration", "timezone": "America/New_York"},
              body, ctype="text/event-stream", stream=True)
    assert row["model"] == "claude-sonnet-4-5" and row["tout"] == 200 and row["conv"] == "claude:conv9"


def test_unmatched_and_ignored():
    before = count()
    f = tflow.tflow()
    f.request = http.Request.make("POST", "https://chatgpt.com/backend-api/some/new/endpoint",
                                  json.dumps({"messages": ["hi"]}).encode())
    f.response = http.Response.make(200, b"{}", {"content-type": "application/json"})
    ADDON.response(f)
    g = tflow.tflow()  # non-AI host: nothing recorded
    g.request = http.Request.make("POST", "https://example.com/v1/chat/completions", b"{}")
    g.response = http.Response.make(200, b"{}")
    ADDON.response(g)
    assert count() == before and db.status()["unmatched"] >= 1


def test_diagnostics_events():
    from types import SimpleNamespace
    f = tflow.tflow()
    f.request = http.Request.make("POST", "https://chatgpt.com/backend-api/f/conversation", b"{}")
    ADDON.request(f)
    bad = SimpleNamespace(context=SimpleNamespace(client=SimpleNamespace(sni="claude.ai")),
                          conn=SimpleNamespace(error="client does not trust the certificate"))
    ADDON.tls_failed_client(bad)
    other = SimpleNamespace(context=SimpleNamespace(client=SimpleNamespace(sni="mybank.com")), conn=SimpleNamespace(error="x"))
    ADDON.tls_failed_client(other)  # non-AI hosts are ignored
    st = db.status()
    assert st["requests_last_hour"] >= 1 and st["tls_failures_last_hour"] == 1, st


def test_debug_dump_and_response_events():
    import config
    config.DEBUG_DUMP = True
    config.DUMP_DIR.mkdir(parents=True, exist_ok=True)
    run("https://chatgpt.com/backend-api/f/conversation",
        {"messages": [{"author": {"role": "user"}, "content": {"parts": ["hi"]}}]},
        sse({"v": "Hello there"}), ctype="text/event-stream", stream=True)
    dumped = sorted(p.name for p in config.DUMP_DIR.iterdir())
    assert any(n.endswith("conversation.request.txt") for n in dumped), dumped
    kinds = [e["kind"] for e in db.recent_events()]
    assert "response" in kinds and "stream_start" in kinds, kinds
    assert "saved as prompt" in [e for e in db.recent_events() if e["kind"] == "response"][0]["detail"]
    config.DEBUG_DUMP = False


def test_stream_that_never_closes_is_finished_by_sweep():
    import time as _t
    before = count()
    f = tflow.tflow()
    f.request = http.Request.make("POST", "https://chatgpt.com/backend-api/f/conversation", json.dumps(
        {"model": "auto", "messages": [{"author": {"role": "user"}, "content": {"parts": ["what's 2+2"]}}]}).encode())
    f.response = http.Response.make(200, b"", {"content-type": "text/event-stream; charset=utf-8", "content-encoding": "gzip"})
    ADDON.responseheaders(f)
    body = gzip.compress(sse({"v": {"message": {"author": {"role": "assistant"}, "content": {"parts": [""]}}}},
                             {"p": "/message/content/parts/0", "o": "append", "v": "2 + 2 = 4"},
                             {"type": "message_stream_complete", "conversation_id": "c1"}))
    for i in range(0, len(body), 20):
        f.response.stream(body[i:i + 20])
    ADDON.sweep()
    assert count() == before, "should wait briefly after the end marker"
    f.metadata["pp_last"] -= 2  # pretend 2 s passed; the connection is still open (no response() call)
    ADDON.sweep()
    assert count() == before + 1
    ADDON.response(f)  # if it does close later, it must not be counted twice
    assert count() == before + 1


def claude_code_stream(inp, out, text="Reviewed.", model="claude-sonnet-5-5"):
    return sse({"type": "message_start", "message": {"model": model, "usage": {
                    "input_tokens": inp, "cache_read_input_tokens": 40000, "output_tokens": 1}}},
               {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}},
               {"type": "message_delta", "usage": {"output_tokens": out}})


def test_slow_stream_without_marker_is_not_cut_off():
    before = count()
    f = tflow.tflow()
    f.request = http.Request.make("POST", "https://api.anthropic.com/v1/messages", json.dumps(
        {"model": "claude-opus-5-5", "messages": [{"role": "user", "content": "grade"}]}).encode())
    f.response = http.Response.make(200, b"", {"content-type": "text/event-stream"})
    ADDON.responseheaders(f)
    f.response.stream(sse({"type": "message_start", "message": {"model": "claude-opus-5-5", "usage": {"input_tokens": 50000}}},
                          {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "hmm"}}))
    f.metadata["pp_last"] -= 60  # a minute of quiet thinking
    ADDON.sweep()
    assert count() == before, "a quiet minute must not finish the stream"
    f.response.stream(sse({"type": "message_delta", "usage": {"output_tokens": 9000}}, {"type": "message_stop"}))
    ADDON.response(f)
    row = db.recent_prompts(1)[0]
    assert count() == before + 1 and (row["tin"], row["tout"]) == (50000, 9000)


def test_claude_code_cli_through_grader_port():
    req = {"model": "claude-sonnet-5-5", "stream": True,
           "metadata": {"user_id": "user_abc_account_def_session_1b2c3d4e-0000-4000-8000-123456789abc"},
           "messages": [{"role": "user", "content": [{"type": "text", "text": "<system-reminder>\nAs you answer...\n</system-reminder>"},
                                                     {"type": "text", "text": "Grade these submissions using the rubric."}]},
                        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "Read", "input": {}}]},
                        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "public class A {}"}]}]}
    row = run("https://api.anthropic.com/v1/messages?beta=true", req, claude_code_stream(5200, 1800),
              ctype="text/event-stream", stream=True, ua="claude-cli/2.3.1 (external, sdk-cli)", port=8081)
    assert row["app"] == "AI grader" and row["tool"] == "API / agent"
    assert row["preview"] == "Grade these submissions using the rubric.", row["preview"]
    assert row["conv"] == "claude-code:1b2c3d4e-0000-4000-8000-123456789abc"
    assert (row["tin"], row["tout"]) == (5200 + 4000, 1800)


def test_claude_code_interactive_recognized_by_user_agent():
    row = run("https://api.anthropic.com/v1/messages?beta=true",
              {"model": "claude-opus-5-5", "messages": [{"role": "user", "content": "fix the failing test"}]},
              claude_code_stream(3000, 400, model="claude-opus-5-5"), ctype="text/event-stream", stream=True, ua="claude-cli/2.3.1 (external, cli)")
    assert row["app"] == "Claude Code" and row["size"] == "Large"


def test_codex_cli_signed_in_with_chatgpt():
    body = sse({"type": "response.output_text.delta", "delta": "{\"results\": []}"},
               {"type": "response.completed", "response": {"model": "gpt-6.1-sol", "usage": {"input_tokens": 22000, "output_tokens": 3100}}})
    row = run("https://chatgpt.com/backend-api/codex/responses",
              {"model": "gpt-6.1-sol", "input": [{"role": "user", "content": [{"type": "input_text", "text": "Grade the batch"}]}]},
              body, ctype="text/event-stream", stream=True, ua="codex_cli_rs/0.161.0 (Windows 11; x86_64)")
    assert row["tool"] == "API / agent" and row["app"] == "Codex" and (row["tin"], row["tout"]) == (22000, 3100)


def test_openai_cached_tokens_split():
    row = run("https://api.openai.com/v1/chat/completions",
              {"model": "gpt-5", "messages": [{"role": "user", "content": "continue"}]},
              json.dumps({"model": "gpt-5", "choices": [{"message": {"content": "ok"}}],
                          "usage": {"prompt_tokens": 40000, "completion_tokens": 500,
                                    "prompt_tokens_details": {"cached_tokens": 36000}}}).encode())
    assert (row["fresh"], row["ctx"], row["tin"]) == (4000, 40000, 4000 + 3600)


def test_energy_model_shape():
    import config
    import estimator
    short = estimator.energy_wh("Large", 500, 300)
    assert 0.29 < short < 0.33, short  # typical chat request ~0.3 Wh
    long_ctx = estimator.energy_wh("Large", 10000, 300, context=128000, fresh=10000)
    assert long_ctx > 2.5 * short, "long context should make output tokens much more expensive"
    cached = estimator.energy_wh("Large", 9500, 1000, context=95000, fresh=0)
    uncached = estimator.energy_wh("Large", 95000, 1000, context=95000, fresh=95000)
    assert uncached > cached, "a cached prompt prefix should cost less than a fresh one"
    assert estimator.energy_wh("Small", 500, 300) < estimator.energy_wh("Medium", 500, 300) < short


# ---------- Claude app conversation stream (synthetic, same wire format) ----------

def _pb(fields):
    """Tiny protobuf encoder for tests: {field: int | str | bytes | dict | list}."""
    def varint(n):
        out = bytearray()
        while True:
            b = n & 0x7F
            n >>= 7
            out.append(b | (0x80 if n else 0))
            if not n:
                return bytes(out)
    out = bytearray()
    for f, v in fields.items():
        for item in (v if isinstance(v, list) else [v]):
            if isinstance(item, int):
                out += varint(f << 3) + varint(item)
            else:
                data = _pb(item) if isinstance(item, dict) else (item.encode() if isinstance(item, str) else item)
                out += varint(f << 3 | 2) + varint(len(data)) + data
    return bytes(out)


def _frame(kind, record, compress=False):
    payload = _pb({1: {1: {kind: record}}})
    if compress:
        payload = gzip.compress(payload)
    return bytes([1 if compress else 0]) + len(payload).to_bytes(4, "big") + payload


def _timeline_flow():
    f = tflow.tflow()
    f.request = http.Request.make("POST", "https://claude.ai/claudeai-rpc/anthropic.bard.api.v1alpha.ConversationService/StreamTimeline",
                                  b"\x00\x00\x00\x00\x00", {"content-type": "application/connect+proto"})
    f.response = http.Response.make(200, b"", {"content-type": "text/event-stream"})
    ADDON.responseheaders(f)
    return f


def test_claude_app_reply_recorded_once():
    before = count()
    conv, user, reply = "conv-1", "msg-user-1", "msg-asst-1"
    history = [  # replayed on connect: an old, finished exchange must not be recorded
        _frame(2, {1: conv, 6: {2: "claude-sonnet-5-5"}}),
        _frame(3, {1: "old-user", 2: conv, 3: 1, 6: 1}), _frame(3, {1: "old-asst", 2: conv, 3: 2, 6: 1, 7: 1, 11: "old-user"}),
    ]
    live = [
        _frame(3, {1: user, 2: conv, 3: 1, 6: 1}),
        _frame(4, {1: "grp-u", 2: user}), _frame(5, {1: "blk-u", 2: "grp-u", 9: "Explain how CSV parsing handles quoted commas"}),
        _frame(3, {1: reply, 2: conv, 3: 2, 11: user}),                       # reply starts (not finished)
        _frame(4, {1: "grp-a", 2: reply}),
        _frame(5, {1: "blk-t", 2: "grp-a", 5: "Thought for 6s", 8: 2}, compress=True),
        _frame(5, {1: "blk-a", 2: "grp-a", 9: "Quoted fields keep"}),
        _frame(5, {1: "blk-a", 2: "grp-a", 9: "Quoted fields keep their commas. " * 40}, compress=True),
        _frame(3, {1: reply, 2: conv, 3: 2, 6: 1, 7: 1, 11: user}),             # reply finished
    ]
    f = _timeline_flow()
    data = b"".join(history + live)
    for i in range(0, len(data), 50):
        f.response.stream(data[i:i + 50])
    assert count() == before + 1
    row = db.recent_prompts(1)[0]
    assert row["app"] == "Claude" and row["model"] == "claude-sonnet-5-5" and row["est"] == 1
    assert row["preview"] == "Explain how CSV parsing handles quoted commas"
    assert row["tout"] == round(len("Quoted fields keep their commas. " * 40) / 4 + 6 * 50)
    # The same reply arriving again on a second connection is not counted twice
    g = _timeline_flow()
    for fr in live:
        g.response.stream(fr)
    assert count() == before + 1


def test_claude_browser_stream_base64_sse():
    """Browsers receive the same frames as Server-Sent Events, base64-encoded."""
    import base64
    before = count()
    conv, user, reply = "conv-3", "u3", "a3"
    frames = [
        _frame(2, {1: conv, 6: {2: "claude-sonnet-5-5"}, 8: {1: "WorkspaceUpgradeState", 2: {3: "cse_0456"}}}),
        _frame(3, {1: user, 2: conv, 3: 1, 6: 1}), _frame(4, {1: "gu3", 2: user}),
        _frame(5, {1: "bu3", 2: "gu3", 9: "what's 2+2"}),
        _frame(3, {1: reply, 2: conv, 3: 2, 11: user}), _frame(4, {1: "ga3", 2: reply}),
        _frame(5, {1: "ba3", 2: "ga3", 9: "4"}, compress=True),
        _frame(3, {1: reply, 2: conv, 3: 2, 6: 1, 7: 1, 11: user}),
    ]
    sse_body = b"".join(b"data: " + base64.b64encode(fr) + b"\n\n" for fr in frames)
    f = _timeline_flow()
    for i in range(0, len(sse_body), 33):
        f.response.stream(sse_body[i:i + 33])
    assert count() == before + 1
    row = db.recent_prompts(1)[0]
    assert row["app"] == "Claude" and row["preview"] == "what's 2+2"


def test_claude_agent_reply_counts_tool_steps():
    before = count()
    conv, user, reply = "conv-2", "u2", "a2"
    frames = [
        _frame(2, {1: conv, 6: {2: "claude-opus-5-5"}, 8: {1: "WorkspaceUpgradeState", 2: {3: "cse_0123"}}}),  # every chat has one
        _frame(3, {1: user, 2: conv, 3: 1, 6: 1}), _frame(4, {1: "gu", 2: user}),
        _frame(5, {1: "bu", 2: "gu", 9: "Run the tests"}),
        _frame(3, {1: reply, 2: conv, 3: 2, 11: user}), _frame(4, {1: "ga", 2: reply}),
        _frame(5, {1: "tool1", 2: "ga", 5: "Ran a command", 8: 2, 16: "pytest -q", 9: "12 passed in 0.4s"}),
        _frame(5, {1: "tool2", 2: "ga", 5: "Read a file", 8: 2, 16: "src/app.py", 9: "x" * 4000}),
        _frame(5, {1: "txt", 2: "ga", 9: "All 12 tests pass."}),
        _frame(3, {1: reply, 2: conv, 3: 2, 6: 1, 7: 1, 11: user}),
    ]
    f = _timeline_flow()
    f.response.stream(b"".join(frames))
    row = db.recent_prompts(1)[0]
    assert count() == before + 1 and row["app"] == "Claude (agent)" and row["size"] == "Large"
    assert row["fresh"] == 1000 and row["ctx"] > 20000  # largest chunk = the 4,000-char file; agent system prompt


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok ", name)
    print("all passed; db at", os.environ["PROMPTPRINT_DB"])
