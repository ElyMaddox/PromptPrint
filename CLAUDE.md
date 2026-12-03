# PromptPrint: notes for Claude

PromptPrint is a local Windows tool that captures the user's own AI prompts through a local
mitmproxy instance, estimates their energy, water and CO₂, and shows them on a dashboard at
http://127.0.0.1:8787. Read `README.md` for what it does.

## Start, stop, status

Run these from the repository root in PowerShell on the user's Windows machine:

```powershell
powershell -ExecutionPolicy Bypass -File .\up.ps1      # set up (first run) and start everything
powershell -ExecutionPolicy Bypass -File .\down.ps1    # restore proxy settings, then stop
```

- `up.ps1` is idempotent. It creates `.venv` (it needs Python 3.12 or newer), creates and trusts the
  mitmproxy certificate, starts the proxy and dashboard as hidden background processes, waits for
  ports 8080, 8081 and 8787, then points the Windows proxy at 127.0.0.1:8080.
  Useful flags: `-NoSystemProxy` (change nothing system-wide), `-NoBrowser`, `-Force`.
- The first run shows a Windows security dialog to trust the "mitmproxy" certificate. **Only the
  user can click Yes.** Tell them it's coming and why, and never try to suppress or automate it.
- After `up.ps1`, the user should reload open AI apps (Ctrl+R in the Claude desktop app). Long-lived
  connections opened while the proxy was off bypass it. Symptom: Claude messages (`PerformAction`)
  appear under Proxy activity but no `StreamTimeline` stream does, so no Claude replies are recorded.
- Status: `data\proxy-status.json` (`core_loaded`, `last_error`), `data\proxy.log`, the dashboard,
  or `/api/status` and `/api/events` on port 8787.
- `down.ps1 -RemoveCert` also removes the certificate and deletes its private key. Suggest it when
  the user is done with PromptPrint.

## Rules

- Never leave the Windows proxy pointing at 127.0.0.1:8080 while the proxy isn't running: the
  user's browsers lose internet access. If the proxy fails to start, run `down.ps1`.
- To restart, run `down.ps1` and then `up.ps1`. Edits to `backend\*.py` are picked up live by
  `capture_addon.py`, so most code changes need no restart. Changing ports or `run_capture.py` does
  need one.
- Only hosts in `config.HOSTS` are decrypted. Don't add non-AI hosts, and never add
  `bridge.claudeusercontent.com` or other hosts used for remote control of the computer.
- The certificate's private key is in `%USERPROFILE%\.mitmproxy`. Never copy, print or commit it.
- `data\` holds the user's prompts (previews and the SQLite database) and is git-ignored. Never commit
  it, and don't quote prompt previews back unless the user asks.
- `DEBUG_DUMP` in `backend\config.py` saves full message text. Only turn it on when the user agrees,
  and turn it off and delete `data\debug` afterwards.
- If an estimation factor in `backend\config.py` changes, bump `ESTIMATE_VERSION` so stored prompts
  are re-estimated.

## Measuring specific tools

- Claude Code or other CLI tools: `. .\scripts\agent-env.ps1` in a terminal, then run the tool there.
- Software AI Grader: `powershell -ExecutionPolicy Bypass -File .\scripts\grader.ps1` (proxy port 8081, labelled "AI grader").

## Tests

```powershell
.\.venv\Scripts\python.exe tests\test_capture.py
.\.venv\Scripts\python.exe tests\test_proxy_e2e.py
```
