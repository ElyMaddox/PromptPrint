"""PromptPrint settings. Edit this file to change ports, hosts or estimates."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("PROMPTPRINT_DB", ROOT / "data" / "promptprint.db"))

PROXY_PORT = int(os.environ.get("PROMPTPRINT_PROXY_PORT", 8080))

# Extra proxy ports that label everything sent through them as one app.
# scripts\grader.ps1 starts the AI grader pointed at 8081.
APP_PORTS = {int(os.environ.get("PROMPTPRINT_GRADER_PORT", 8081)): "AI grader"}

# Otherwise the app is recognized from the request's User-Agent (first match wins).
USER_AGENT_APPS = [
    (r"claude-cli|claude-code", "Claude Code"),
    (r"codex", "Codex"),
    (r"vscode|copilot", "VS Code / Copilot"),
    (r"anthropic/python|openai/python", "Python script"),
    (r"anthropic/js|openai/js|node", "Node script"),
    (r"mozilla|chrome|safari|firefox|edg/", "Browser"),
]
SERVER_PORT = int(os.environ.get("PROMPTPRINT_SERVER_PORT", 8787))

# Keep the first few characters of each prompt so the dashboard can show it.
# Set to False to store only counts (no prompt text at all).
STORE_PREVIEW = True
PREVIEW_CHARS = 120

# Record AI-host requests that look like prompts but no parser understood.
# Shown on the "How we estimate" page so you can see what the proxy saw.
LOG_UNMATCHED = True

# Debugging only: when DEBUG_DUMP is True and the folder data/debug exists, the full
# request and response of chat endpoints matching DUMP_PATHS are saved there
# (including message text). Leave False unless you're fixing a parser.
DEBUG_DUMP = False
DUMP_DIR = ROOT / "data" / "debug"
DUMP_PATHS = r"/backend-api/f/conversation$|/backend-api/conversation$|ConversationService/(PerformAction|PrepareSend|StreamTimeline)|/completion$"

# Only these hosts are decrypted. Everything else is tunneled through untouched.
# (regex for the host name, tool category shown in the dashboard)
HOSTS = [
    (r"(.+\.)?githubcopilot\.com", "IDE assistant"),
    (r"copilot-proxy\.githubusercontent\.com", "IDE assistant"),
    (r"chatgpt\.com", "Chat"),
    (r"chat\.openai\.com", "Chat"),
    (r"claude\.ai", "Chat"),
    (r"api\.openai\.com", "API / agent"),
    (r"api\.anthropic\.com", "API / agent"),
    (r"generativelanguage\.googleapis\.com", "API / agent"),
    (r".+\.openai\.azure\.com", "API / agent"),
]
if os.environ.get("PROMPTPRINT_TEST_HOST"):  # used by tests/test_proxy_e2e.py only
    HOSTS.append((os.environ["PROMPTPRINT_TEST_HOST"], "API / agent"))

# Model size used when a request doesn't name a model.
DEFAULT_SIZE = {"IDE assistant": "Small", "Chat": "Medium", "API / agent": "Medium"}

# Web chat sends only your newest message, but the model re-reads the whole
# conversation plus a hidden system prompt. ASSUMPTION (not in the bibliography): the hidden
# system prompt is ~800 tokens; tokens are estimated as characters / 4 (estimator.py).
CHAT_SYSTEM_TOKENS = 800

# =====================================================================================
# Energy, water and carbon model
#
# Numbers from the project bibliography are cited with these keys:
#
#   [Li]       Li, P., Yang, J., Islam, M. A., & Ren, S. (2025). Making AI less "thirsty":
#              Uncovering and addressing the secret water footprint of AI models.
#              Communications of the ACM, 68(7), 54-61. https://doi.org/10.1145/3724499
#   [Luccioni] Luccioni, S., Jernite, Y., & Strubell, E. (2024). Power hungry processing:
#              Watts driving the cost of AI deployment? In Proceedings of the 2024 ACM
#              Conference on Fairness, Accountability, and Transparency (pp. 85-99).
#              https://doi.org/10.1145/3630106.3658542
#   [Delmas]   Delmas, M. A., Fischlein, M., & Asensio, O. I. (2013). Information strategies
#              and energy conservation behavior: A meta-analysis of experimental studies from
#              1975 to 2012. Energy Policy, 61, 729-739. https://doi.org/10.1016/j.enpol.2013.05.109
#
# The per-token energy levels and context effects are calibrated to recent (2025-2026)
# measurements of batched, production-style serving; those are described below but not cited.
# Anything that is a judgment call is marked ASSUMPTION.
#
# Bump ESTIMATE_VERSION whenever a number here changes: on its next start the proxy
# recomputes every stored prompt with the new numbers (see db.init).
ESTIMATE_VERSION = "2026-12-03-production-v2"

# ---- 1. Output vs. input token cost ------------------------------------------------
# From [Luccioni] Tables 2 and 4: extractive QA (~124 input tokens, ~1-2 output) uses 0.003 kWh and
# summarization (~52 in, ~11 out) 0.049 kWh per 1,000 inferences. Solving
#   e_in * 123.56 = 0.003 Wh    and    e_in * 51.89 + e_out * 10.86 = 0.049 Wh
# gives an output token ~181x the energy of an input token: inputs are processed in parallel,
# outputs are generated one at a time. Recent measurements on H100/H200 GPUs find a similar
# ratio (~160x). Only the ratio is used here; [Luccioni]'s absolute levels came from unbatched,
# one-at-a-time inference and are far higher than how models are actually served.
_QA_IN_TOKENS = (113.12 + 134.00) / 2
_QA_WH = 0.003
_SUM_IN_TOKENS = (54.00 + 47.82 + 53.85) / 3
_SUM_OUT_TOKENS = (12.05 + 9.54 + 11.53 + 8.52 + 10.56 + 12.95) / 6
_SUM_WH = 0.049
_E_IN = _QA_WH / _QA_IN_TOKENS
_E_OUT = (_SUM_WH - _SUM_IN_TOKENS * _E_IN) / _SUM_OUT_TOKENS
OUTPUT_TO_INPUT_COST = _E_OUT / _E_IN                                      # ~181

# ---- 2. Energy per output token, by model size ----------------------------------------
# Facility energy (servers + cooling + power delivery + idle capacity) in Wh per 1,000 output
# tokens, for models served with continuous batching on current data-center GPUs.
#  Large  - frontier-scale (>200B, usually mixture-of-experts): modeled on 8-GPU H100 nodes with
#           continuous batching, a 500-input / 300-output chat request has a median of ~0.31 Wh
#           including data-center overhead, and a 5,000-token reasoning answer ~3.9 Wh. Published
#           per-prompt figures from large providers (0.24-0.34 Wh) agree. -> ~1.0 Wh per 1,000.
#  Medium - ~70B dense: measured ~0.04 Wh of GPU energy per ~360-token response on H100s.
#           Production measurements put whole-facility energy at ~2.4x accelerator-only energy
#           (host CPUs/memory, idle reserve capacity, cooling). -> 0.04 * 2.4 / 0.361 ~ 0.27.
#  Small  - few billion active parameters: measured ~3.6x less energy per token than a 32B
#           dense model. -> 0.27 / 3.56 ~ 0.075.
# ASSUMPTION: which class a commercial model belongs to (providers don't publish model sizes);
# see estimator.size_for.
_OUT_WH_PER_1K = {"Large": 1.0, "Medium": 0.04 * 2.4 / 0.361, "Small": 0.04 * 2.4 / 0.361 / 3.56}
RATES = {size: (out / OUTPUT_TO_INPUT_COST, out) for size, out in _OUT_WH_PER_1K.items()}
# -> Wh per 1,000 tokens (input, output): Large ~(0.0055, 1.0), Medium ~(0.0015, 0.27), Small ~(0.0004, 0.075)

# ---- 3. Long contexts -------------------------------------------------------------------
# Each new output token re-reads the whole context (the KV cache), so output tokens get more
# expensive as the context grows. A fitted energy model on H100/H200 GPUs gives the per-output-token
# cost as base * (1 + 1.515e-5 * context tokens): ~1.5x at 32k tokens, ~2.9x at 128k.
CONTEXT_DECODE_SLOPE = 8.59e-9 / 5.67e-4          # = 1.515e-5 per context token
# Processing a long prompt from scratch also has a quadratic attention cost. From the same fit,
# each fresh (uncached) prompt of n tokens adds 1.758e-7 * n^2 output-token-equivalents
# (~160 at 30k tokens, ~1,580 at 95k). Cached prompt prefixes skip this work.
PREFILL_QUADRATIC = 9.97e-11 / 5.67e-4            # output-token-equivalents per token^2

# ---- 4. Data-center overhead and water (bibliography) -----------------------------------
# [Li] Table 1, U.S. average: PUE 1.170, on-site WUE 0.550 L/kWh, off-site EWIF 3.142 L/kWh.
# Section 3.1: WUE is "the ratio of the on-site water consumption to server energy consumption";
# EWIF is multiplied by PUE in their formula W = e * (WUE + PUE * EWIF), i.e. it applies to
# facility energy. With facility energy E: server energy = E / PUE.
PUE = 1.170
WUE_ONSITE_L_PER_KWH = 0.550
EWIF_OFFSITE_L_PER_KWH = 3.142
WATER_ML_PER_WH = WUE_ONSITE_L_PER_KWH / PUE + EWIF_OFFSITE_L_PER_KWH   # mL per facility Wh, ~3.61

# ---- 5. Carbon ----------------------------------------------------------------------------
# U.S. average electricity generation in 2023: ~0.81 lb CO2 per kWh (= 367 g/kWh).
CO2_G_PER_WH = 0.81 * 453.592 / 1000

# ---- 6. Goal ------------------------------------------------------------------------------
# [Delmas]: across 156 field trials, information-based strategies cut electricity use by 7.4% on
# average. The dashboard's monthly goal is last month's AI energy minus that amount.
GOAL_REDUCTION = 0.074

# ---- 7. Claude app conversations (claude_timeline.py) ----------------------------------------
# The Claude apps don't report token counts, so tokens are estimated from the visible text.
# ASSUMPTIONS: hidden system prompt ~3,000 tokens for a plain chat and ~20,000 for an agent
# session (tool definitions and instructions); thinking ("Thought for 18s") at ~50 tokens/second.
CLAUDE_SYSTEM_TOKENS = {"chat": 3000, "agent": 20000}
CLAUDE_THINK_TOKENS_PER_SECOND = 50

# ---- 8. Cached input ------------------------------------------------------------------------
# ASSUMPTION: re-reading a cached prompt prefix costs 10% of processing a fresh input token.
CACHE_READ_WEIGHT = 0.1
