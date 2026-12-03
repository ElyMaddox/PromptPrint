"""Turns model names and token counts into energy estimates.

The rates, PUE and their sources (Li et al., 2025; Luccioni et al., 2024) are documented in
config.py. Size classes below are an ASSUMPTION: providers don't publish model sizes, so names
are matched to the closest class measured in those papers (Small <= 11B, Medium ~70B, Large ~180B+).
"""
import re

import config

_SMALL = re.compile(r"mini|nano|haiku|flash|lite|small|gpt-3\.5|instant|-copilot\b|copilot-codex", re.I)
_LARGE = re.compile(r"opus|gpt-[5-9]|gpt-4\.5|\bo1\b|\bo3\b|-pro\b|ultra|large", re.I)


def size_for(model, tool):
    """Map a model name to Small / Medium / Large."""
    if model:
        if _SMALL.search(model):
            return "Small"
        if _LARGE.search(model):
            return "Large"
        return "Medium"
    return config.DEFAULT_SIZE.get(tool, "Medium")


def tokens_from_chars(chars):
    """Rough token count for English text and code (about 4 characters per token)."""
    return max(1, round(chars / 4)) if chars else 0


def energy_wh(size, tokens_in, tokens_out, context=None, fresh=None):
    """Facility energy in Wh for one request (see config.py for where each factor comes from).

    tokens_in  effective input tokens (fresh tokens + cached tokens at CACHE_READ_WEIGHT)
    context    total prompt length the model attends to while generating (fresh + cached)
    fresh      prompt tokens processed from scratch (not served from a prompt cache)
    When context/fresh are unknown (older rows, web chat), tokens_in is used for both.
    """
    rate_in, rate_out = config.RATES[size]
    context = tokens_in if context is None else context
    fresh = tokens_in if fresh is None else fresh
    output = rate_out / 1000 * tokens_out * (1 + config.CONTEXT_DECODE_SLOPE * context)
    prompt = rate_in / 1000 * tokens_in + rate_out / 1000 * config.PREFILL_QUADRATIC * fresh ** 2
    return output + prompt


def recompute_all(con):
    """Re-estimate every stored prompt with the current config (run when ESTIMATE_VERSION changes).
    Token counts are kept as captured; only size class and energy are recalculated."""
    rows = con.execute("SELECT id, model, tool, tin, tout, ctx, fresh FROM prompts").fetchall()
    for r in rows:
        size = size_for(r["model"], r["tool"])
        con.execute("UPDATE prompts SET size = ?, wh = ? WHERE id = ?",
                    (size, energy_wh(size, r["tin"] or 0, r["tout"] or 0, r["ctx"], r["fresh"]), r["id"]))
    return len(rows)
