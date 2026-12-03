# PromptPrint (local prototype)

Captures the AI prompts **you** send from this computer, estimates the energy, water and CO₂ behind each one, and shows them on the dashboard. Everything stays on this machine in `data\promptprint.db` (SQLite).

## How it works

```
your browser / VS Code / CLI tools
        │  (system proxy 127.0.0.1:8080)
        ▼
mitmproxy + backend\capture_addon.py ──► data\promptprint.db ──► backend\server.py ──► http://127.0.0.1:8787
```

* The proxy **decrypts only the AI hosts listed in `backend\config.py`**: ChatGPT, Claude, GitHub Copilot, and the OpenAI, Anthropic, Gemini and Azure OpenAI APIs. All other traffic (banking, email, etc.) is passed through encrypted and never read.
* For each prompt it stores the time, tool, model, input/output tokens, estimated Wh, and the first 120 characters of your message. Set `STORE_PREVIEW = False` in `config.py` to keep no text at all.
* APIs, Claude Code and Copilot report real token counts. The ChatGPT and Claude apps don't, so those are estimated from the text they show (marked ≈ in the dashboard).

## How the estimates work

Energy is estimated per token for batched, production-style serving. Output tokens cost about 181× as much as input tokens. Long contexts make output tokens more expensive, and fresh (uncached) prompts add a quadratic attention cost. Water factors come from Li et al. (2025), the output/input ratio from Luccioni et al. (2024), and the monthly goal from Delmas et al. (2013). Every number and how it was derived is in `backend\config.py`, and the dashboard's **How we estimate** page summarizes them.

If you change a factor, bump `ESTIMATE_VERSION` in `config.py`. The proxy then re-estimates every stored prompt the next time it loads. Token counts are kept as captured.

## Quick start (Windows)

You need Python 3.12 or newer. From this folder, in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\up.ps1      # start
powershell -ExecutionPolicy Bypass -File .\down.ps1    # stop
```

**`up.ps1`** does everything in one window, and is safe to run again. It:
1. creates the Python environment (first run only);
2. creates the proxy's certificate and trusts it for your user (Windows asks you to confirm once);
3. starts the capture proxy and the dashboard as hidden background processes;
4. waits until both are listening, then points Windows at the proxy;
5. opens the dashboard at http://127.0.0.1:8787.

After starting, reload open AI apps once: refresh ChatGPT and Claude tabs, and press Ctrl+R in the Claude desktop app. Connections they opened before the proxy was on can stay open for many minutes and bypass it. For Claude, that means replies aren't recorded. Options: `-NoSystemProxy` (don't change Windows settings; only tools you point at the proxy are captured), `-NoBrowser`, and `-Force` (on PCs with a proxy auto-config script).

**`down.ps1`** restores your Windows proxy settings first, then stops the background processes. Your data stays in `data\promptprint.db`. Add `-RemoveCert` when you're finished with PromptPrint, to remove the certificate and delete its private key.

> Always stop with `down.ps1` rather than just shutting down. If Windows still points at the proxy while it isn't running, browsers can't reach the internet. Running `down.ps1` (or `up.ps1`) fixes that.

You can also ask Claude Code to do this for you. `CLAUDE.md` tells it how.

## Claude Code and the AI grader

**Claude Code in a terminal:** run `. .\scripts\agent-env.ps1` in that terminal, then `claude`. Requests are labelled **Claude Code**. Claude Code reports exact token counts, including cached input, so these numbers are measured, not estimated.

**Software AI Grader:** start PromptPrint (`start.ps1`), then launch the grader with

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\grader.ps1
```

instead of its own `start.cmd`. Everything the grader's Claude Code or Codex runs send goes through port 8081 and is labelled **AI grader**. The dashboard's **By app** card shows its requests, runs (one per grading session), tokens, energy, and energy per run. The grader passes `HTTPS_PROXY`/`NO_PROXY`/`NODE_EXTRA_CA_CERTS` to its agent CLI (added 2026-12-03; see its handoff). Without these variables set, the grader works exactly as before.

Only AI traffic is decrypted. The grader's Canvas requests go through the proxy as an encrypted tunnel and are never read.

Past grader runs can't be measured after the fact, because the proxy only sees traffic while it's running.

## Covering each tool

| Tool | How it's captured | Notes |
|---|---|---|
| Claude website / desktop app chats | system proxy | Working (estimated; the apps don't report tokens). Replies are read from the app's conversation stream as they finish. Agent sessions count tool steps and thinking time. |
| ChatGPT website | system proxy | Working. Also handles ChatGPT keeping the answer stream open after the answer ends. |
| Browsers in general | system proxy | Edge and Chrome use the Windows certificate store. Firefox needs `security.enterprise_roots.enabled = true` in `about:config`. |
| GitHub Copilot in VS Code | system proxy | If nothing shows up, set `"http.proxy": "http://127.0.0.1:8080"` in VS Code settings and restart it. |
| Visual Studio Copilot | system proxy | Uses Windows settings and certificates. |
| Claude Code CLI | `agent-env.ps1` | Exact token counts. Labelled "Claude Code". |
| Software AI Grader | `scripts\grader.ps1` (port 8081) | Claude Code or Codex runs, labelled "AI grader". |
| Other CLI tools and scripts | `agent-env.ps1` | Node tools use `NODE_EXTRA_CA_CERTS`. Python tools need a CA bundle that includes the mitmproxy certificate. |
| Microsoft Copilot / Gemini websites | not yet | These use WebSocket or private formats. Their requests show up under **How we estimate → Capture log**. |

## When something isn't picked up

Open **How we estimate** on the dashboard. **Capture log** lists requests to AI sites that looked like prompts but didn't match a parser, and **Proxy activity** shows every recent request and response on AI sites, with whether it was recognized. The proxy also writes `data\proxy.log` and `data\proxy-status.json`.

AI websites change their internal formats often. To see a raw exchange, set `DEBUG_DUMP = True` in `backend\config.py` and create the folder `data\debug`. Full requests and responses for chat endpoints are then saved there, including message text. Turn it off and delete the folder when you're done.

Edits to anything in `backend\` are picked up automatically, with no restart needed. If an edit has an error, the proxy keeps using the last working version and says so in its window.

## Work networks

If your PC uses a corporate proxy or PAC script, `proxy-on.ps1` stops and warns you, because overriding it can cut off your internet. Also, intercepting traffic on a company laptop may break IT policy, so ask before doing it. For the team version, an LLM gateway that your team opts into is the better design.

## Tests

```powershell
.\.venv\Scripts\python.exe tests\test_capture.py     # parsers, with realistic fake traffic
.\.venv\Scripts\python.exe tests\test_proxy_e2e.py   # runs the real proxy against a local fake AI server
```

## Files

| Path | What it is |
|---|---|
| `up.ps1`, `down.ps1` | Start and stop everything |
| `CLAUDE.md` | Instructions for Claude Code to set up, run and troubleshoot PromptPrint |
| `index.html`, `app.js` | Dashboard. Shows demo data when opened directly as a file. |
| `backend\config.py` | Ports, hosts to decrypt, preview setting, and every estimation factor with its source |
| `backend\run_capture.py` | Starts mitmproxy on ports 8080 and 8081 and writes `data\proxy.log` |
| `backend\capture_addon.py` | Small loader that reloads the capture code when it changes and writes `data\proxy-status.json` |
| `backend\addon_core.py` | Capture logic: streams, apps, diagnostics |
| `backend\parsers.py` | One parser per provider format (OpenAI, Anthropic, Gemini, Copilot, ChatGPT web) |
| `backend\claude_timeline.py` | Reads the Claude apps' conversation stream |
| `backend\estimator.py` | Model size classes and tokens → Wh |
| `backend\db.py` | SQLite schema, queries and re-estimation |
| `backend\server.py` | Serves the dashboard and `/api/prompts`, `/api/status`, `/api/events`, `/api/unmatched` |
| `scripts\` | Lower-level helpers: proxy on/off, certificate trust, `agent-env.ps1` (CLI tools), `grader.ps1` |
| `tests\` | `test_capture.py` (parsers and estimates) and `test_proxy_e2e.py` (real proxy) |
