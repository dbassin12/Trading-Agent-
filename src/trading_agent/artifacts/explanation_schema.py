"""Schemas for the post-debate Opus explanation layer.

Two artifact kinds live here:

- `explanation_input` — the packet assembled from debate outputs and handed to
  Claude Opus via `claude -p`. Pure context; never decides anything.
- `explanation` — the structured operator-facing explanation Opus writes back.
  On failure this still validates: the stub carries `status="failed"` and the
  Opus prose fields are absent.

Required-field sets are intentionally minimal so that both success and failure
payloads round-trip through `artifact_io.write_artifact()`.
"""

from __future__ import annotations

EXPLANATION_INPUT_REQUIRED_FIELDS = {
    "signal_id",
    "generated_at",
    "mode",
    "decision",
    "regime",
    "portfolio",
    "sizing_context",
    "debate",
    "artifacts",
}

EXPLANATION_REQUIRED_FIELDS = {
    "signal_id",
    "generated_at",
    "status",
}

EXPLANATION_OPUS_FIELDS = (
    "headline",
    "what_happened",
    "why_this_trade",
    "why_now",
    "why_not_bigger",
    "main_risks",
    "operator_take",
)
