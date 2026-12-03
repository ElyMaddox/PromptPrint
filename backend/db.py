"""SQLite storage. One local file, no server needed."""
import sqlite3
from datetime import datetime, timedelta, timezone

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS prompts (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,            -- UTC ISO timestamp
    tool TEXT NOT NULL,          -- IDE assistant / Chat / API / agent
    host TEXT, path TEXT,
    model TEXT, size TEXT,
    tin INTEGER, tout INTEGER,   -- tokens in / out
    est INTEGER,                 -- 1 if tokens were estimated from text length
    wh REAL,                     -- estimated energy in watt-hours
    preview TEXT,                -- first few characters of the prompt (optional)
    conv TEXT,                   -- conversation id for web chat
    latency_ms INTEGER,
    app TEXT,                    -- which program sent it (AI grader, Claude Code, Browser, ...)
    ctx INTEGER,                 -- total prompt length incl. cached tokens (NULL if unknown)
    fresh INTEGER                -- prompt tokens not served from a prompt cache (NULL if unknown)
);
CREATE INDEX IF NOT EXISTS ix_prompts_ts ON prompts(ts);
CREATE TABLE IF NOT EXISTS conversations (conv TEXT PRIMARY KEY, chars INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS claude_replies (message_id TEXT PRIMARY KEY, ts TEXT);  -- already-recorded Claude app replies
CREATE TABLE IF NOT EXISTS events (       -- diagnostics: what the proxy saw
    id INTEGER PRIMARY KEY, ts TEXT, kind TEXT, host TEXT, detail TEXT
);
CREATE TABLE IF NOT EXISTS unmatched (
    id INTEGER PRIMARY KEY, ts TEXT, host TEXT, method TEXT, path TEXT,
    status INTEGER, ctype TEXT, req_bytes INTEGER, resp_bytes INTEGER
);
"""


def connect():
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


def init():
    with connect() as con:
        con.executescript(SCHEMA)
        cols = {r["name"] for r in con.execute("PRAGMA table_info(prompts)")}
        for col, kind in (("app", "TEXT"), ("ctx", "INTEGER"), ("fresh", "INTEGER")):
            if col not in cols:  # databases created before these columns existed
                con.execute(f"ALTER TABLE prompts ADD COLUMN {col} {kind}")
        con.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        row = con.execute("SELECT value FROM meta WHERE key = 'estimate_version'").fetchone()
        if not row or row["value"] != config.ESTIMATE_VERSION:
            import estimator  # late import: estimator depends on config only
            n = estimator.recompute_all(con)
            con.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('estimate_version', ?)",
                        (config.ESTIMATE_VERSION,))
            print(f"[promptprint] re-estimated {n} stored prompts with estimate version {config.ESTIMATE_VERSION}")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def insert_prompt(row):
    with connect() as con:
        con.execute(
            """INSERT INTO prompts (ts, tool, host, path, model, size, tin, tout, est, wh, preview, conv, latency_ms, app, ctx, fresh)
               VALUES (:ts, :tool, :host, :path, :model, :size, :tin, :tout, :est, :wh, :preview, :conv, :latency_ms, :app, :ctx, :fresh)""",
            row,
        )


def conversation_chars(conv):
    with connect() as con:
        r = con.execute("SELECT chars FROM conversations WHERE conv = ?", (conv,)).fetchone()
        return r["chars"] if r else 0


def add_conversation_chars(conv, chars):
    with connect() as con:
        con.execute(
            """INSERT INTO conversations (conv, chars) VALUES (?, ?)
               ON CONFLICT(conv) DO UPDATE SET chars = chars + excluded.chars""",
            (conv, chars),
        )


def claim_claude_reply(message_id):
    """True the first time a Claude app reply is seen (the app may stream it on several connections)."""
    with connect() as con:
        cur = con.execute("INSERT OR IGNORE INTO claude_replies (message_id, ts) VALUES (?, ?)", (message_id, now_iso()))
        return cur.rowcount == 1


def log_unmatched(host, method, path, status, ctype, req_bytes, resp_bytes):
    with connect() as con:
        con.execute(
            "INSERT INTO unmatched (ts, host, method, path, status, ctype, req_bytes, resp_bytes) VALUES (?,?,?,?,?,?,?,?)",
            (now_iso(), host, method, path[:300], status, ctype, req_bytes, resp_bytes),
        )
        con.execute("DELETE FROM unmatched WHERE id NOT IN (SELECT id FROM unmatched ORDER BY id DESC LIMIT 500)")


def log_event(kind, host, detail=""):
    """kind: 'request' (AI request seen) or 'tls_fail' (an app rejected the proxy certificate)."""
    with connect() as con:
        con.execute("INSERT INTO events (ts, kind, host, detail) VALUES (?,?,?,?)", (now_iso(), kind, host, detail[:300]))
        con.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 1000)")


def recent_events(limit=50):
    with connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))]


def recent_prompts(days):
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    with connect() as con:
        rows = con.execute("SELECT * FROM prompts WHERE ts >= ? ORDER BY ts DESC, id DESC", (since,)).fetchall()
        return [dict(r) for r in rows]


def recent_unmatched(limit=50):
    with connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM unmatched ORDER BY id DESC LIMIT ?", (limit,))]


def factors():
    """Conversion factors the dashboard needs, so its numbers always match the backend's."""
    return {"version": config.ESTIMATE_VERSION, "pue": config.PUE, "rates": config.RATES,
            "context_slope": config.CONTEXT_DECODE_SLOPE, "prefill_quadratic": config.PREFILL_QUADRATIC,
            "water_ml_per_wh": config.WATER_ML_PER_WH, "co2_g_per_wh": config.CO2_G_PER_WH,
            "goal_reduction": config.GOAL_REDUCTION, "output_to_input_cost": config.OUTPUT_TO_INPUT_COST}


def status():
    with connect() as con:
        p = con.execute("SELECT COUNT(*) n, MAX(ts) last FROM prompts").fetchone()
        u = con.execute("SELECT COUNT(*) n FROM unmatched").fetchone()
        hour = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")
        ev = {r["kind"]: r["n"] for r in con.execute(
            "SELECT kind, COUNT(*) n FROM events WHERE ts >= ? GROUP BY kind", (hour,))}
        last = con.execute("SELECT ts FROM events ORDER BY id DESC LIMIT 1").fetchone()
        return {"prompts": p["n"], "last_capture": p["last"], "unmatched": u["n"], "db_path": str(config.DB_PATH),
                "requests_last_hour": ev.get("request", 0), "tls_failures_last_hour": ev.get("tls_fail", 0),
                "last_proxy_activity": last["ts"] if last else None}
