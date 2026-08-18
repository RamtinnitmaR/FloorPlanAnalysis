"""Tunable constants for the whole pipeline.

Every threshold the spec names lives here rather than inline at the call site,
so the eval harness can sweep them without editing logic.
"""

from __future__ import annotations

import os
from pathlib import Path

# --- Models -----------------------------------------------------------------

# Defaults are all free-tier Gemini models, so a key from
# https://aistudio.google.com/apikey is enough to run the whole pipeline. Pro
# variants are paid-only; naming one here still works, it just stops being free.
#
# Gemini is one entry in `extract/providers.py` rather than the only option:
# with several free keys set the pipeline chains them, so a pass that runs out
# of quota on one lands on the next. The constants below are the *Gemini*
# settings — a different provider's models come from that registry, or from
# FPA_<PROVIDER>_<ROLE>_MODEL.

# The vision passes carry the accuracy of the whole product; they run on the
# strongest free model at high effort.
EXTRACTION_MODEL = os.environ.get("FPA_EXTRACTION_MODEL", "gemini-3.6-flash")
EXTRACTION_EFFORT = os.environ.get("FPA_EXTRACTION_EFFORT", "high")

# The pre-flight gate only has to answer "is this a labelled floor plan at all".
# It defaults to the same model so nothing is silently downgraded; set
# FPA_PREFLIGHT_MODEL=gemini-3.5-flash-lite to spend less of the daily quota on
# screening.
PREFLIGHT_MODEL = os.environ.get("FPA_PREFLIGHT_MODEL", EXTRACTION_MODEL)
PREFLIGHT_EFFORT = os.environ.get("FPA_PREFLIGHT_EFFORT", "low")

# The narrative model never sees the image, only JSON.
NARRATIVE_MODEL = os.environ.get("FPA_NARRATIVE_MODEL", "gemini-3.6-flash")
NARRATIVE_EFFORT = os.environ.get("FPA_NARRATIVE_EFFORT", "medium")

# The four effort levels the API accepts. They are passed through as
# `thinking_level`, so a typo is worth catching here rather than at the far end
# of a request.
EFFORT_LEVELS = frozenset({"minimal", "low", "medium", "high"})

# A pass names a role, not a model, so that the same pass can be served by
# whichever provider still has quota. Effort is a property of the job rather
# than of the provider, so it is resolved here for all of them.
ROLE_EFFORT = {
    "extraction": EXTRACTION_EFFORT,
    "preflight": PREFLIGHT_EFFORT,
    "narrative": NARRATIVE_EFFORT,
}

# On Gemini 3 this is a combined thinking + output budget, not an output budget:
# a high-effort pass on a fifteen-room plan spends most of it on thinking.
MAX_TOKENS = 32000

# The crop refinement pass fans out one call per room. The free tier's
# requests-per-minute limit is the binding constraint on how wide it can go.
REFINE_WORKERS = int(os.environ.get("FPA_REFINE_WORKERS", "2"))

# Refinement is one request per room, so it is most of what a run costs: a
# fourteen-room plan is eighteen requests, and the free allowance for the
# extraction model is twenty a minute. Set FPA_REFINE=0 to skip it and spend
# four — preflight, and one for each of the three passes.
#
# On a photographed plan this is a bad trade — re-reading small dimension text
# at 2x is the single biggest accuracy lever there is, which is why it stays on
# by default. It is worth turning off when the sheet was rendered by
# `survey/render.py`, where type is drawn at a guaranteed minimum size and the
# full-page read has nothing left to recover.
REFINE_ENABLED = os.environ.get("FPA_REFINE", "1").strip().lower() not in {
    "0", "false", "no", "off",
}

# --- Ingest preconditions (spec section 0) ----------------------------------

MIN_LONG_EDGE_PX = 1200          # below this: reject
WARN_LONG_EDGE_PX = 2000         # 1200-2000: warn, dimension text may be unreadable
MAX_ASPECT_RATIO = 4.0           # above this: warn, likely a multi-level sheet

# The working ceiling for the long edge. Gemini tiles an image into 768x768
# patches at 258 tokens each, so this is a cost and legibility cap rather than a
# hard API limit: large enough that dimension text survives, small enough that a
# full-page read plus a dozen crops stays inside the free tier's token budget.
# (Inline image data caps the whole request at 20MB, which this is far under.)
MAX_LONG_EDGE_PX = 2576

# Room crops are rendered at this multiple of their native pixel size, capped at
# MAX_LONG_EDGE_PX. Small dimension text is the single biggest accuracy lever.
CROP_SCALE = 2.0
# Crops smaller than this fraction of the image are padded out before upscaling,
# so a tight bbox still carries enough surrounding context to read a label.
CROP_PAD_FRACTION = 0.02

# --- Scoring (spec section 3) -----------------------------------------------

SCORE_BASE = 65.0
SCORE_MIN = 30.0
SCORE_MAX = 95.0

# Below this fraction of resolved signals a category returns null rather than a
# number. "A partial report that admits its gaps beats a complete one that
# invents them."
COVERAGE_GATE = 0.60

# Space efficiency is capped here when dimension_coverage < 0.5.
LOW_DIMENSION_COVERAGE_CAP = 75.0
LOW_DIMENSION_COVERAGE_THRESHOLD = 0.5

BANDS = (
    (82.0, "قوی"),
    (68.0, "خوب"),
    (55.0, "متوسط"),
    (float("-inf"), "ضعیف"),
)

# --- Household fit (spec section 4) -----------------------------------------

# A fit score that diverges from the general score by more than this is a rule
# conflict, not an insight. We clamp and warn rather than shipping it.
MAX_FIT_DIVERGENCE = 15.0

# --- Eval harness (spec section 6) ------------------------------------------

STABILITY_SIGMA_TARGET = 2.0

# --- Paths ------------------------------------------------------------------

CACHE_DIR = Path(os.environ.get("FPA_CACHE_DIR", ".fpa-cache"))
