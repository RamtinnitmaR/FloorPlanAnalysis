"""تحلیل پلان — floor plan analysis, in Persian, for Iranian plans.

One JPEG of a single floor level in, one structured and scored report out. Four
narrow vision calls read what is drawn; everything after them — dimensions,
adjacency, derived fields, five category scores, household fit — is arithmetic
in code, and a final call writes the narrative from that arithmetic alone.

The division of labour, package by package:

  - `ingest`, `cache`, `pipeline` — the run itself: preconditions, the sha256
    artifact store, and the orchestration that ties the stages together.
  - `extract/` — the only place a model looks at a picture.
  - `normalize`, `graph`, `derive`, `scoring/` — deterministic, testable, and
    unaware of which provider (or whether a model at all) produced their input.
  - `narrative`, `validate` — prose, and the gate that rejects any number in it
    that is not in the payload.
  - `survey/` — the other way in, for a home with no drawing at all. It
    compiles to the same PassA/PassB/PassC, so everything above serves it
    unchanged and with no credentials anywhere.
  - `fa` — the Persian layer. Not a translation of an English tool: the labels,
    the digits and the rules live in the schema and the scoring.

`config.py` holds the tunable constants, so a threshold is never a literal at a
call site. The spec this implements is `floorplan-analysis-spec.md`, and the
places the implementation had to depart from it are listed in the README.
"""
