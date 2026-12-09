"""Hop benchmark: does a Hop handoff pack help the receiving agent finish interrupted work? OWNER: module H.

Public entry point: ``python -m bench`` (see bench/README.md). This package only uses Hop's public
API (``hop.pack``, ``hop.model``, ``hop.adapters.get_adapter``, ``hop.launch.bootstrap_prompt``).
"""

CONDITIONS = ("none", "summary", "log-tail", "hop")
# Which arms make sense when: "standard" = the agent that ran out of quota could still be asked for a
# summary; "summary-unavailable" = it could not (no LLM summary), so only raw log tail / Hop / nothing remain.
SCENARIOS = {
    "standard": ("none", "summary", "hop"),
    "summary-unavailable": ("none", "log-tail", "hop"),
}
