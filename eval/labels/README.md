# Label corpus

One JSON file per image. The spec calls for 60–100 hand-labelled JPEGs; this
directory ships the format and a worked example, and the corpus itself is yours
to build.

## Format

```json
{
  "image": "../images/house-01.jpg",
  "rooms": [
    {"type": "bedroom", "label": "MASTER SUITE", "dimension_text": "12'-4\" X 13'-0\""},
    {"type": "kitchen", "label": "KITCHEN",      "dimension_text": null}
  ],
  "adjacencies": [["MASTER SUITE", "HALL"], ["KITCHEN", "DINING"]]
}
```

| Field | Meaning |
|---|---|
| `image` | Path to the JPEG, resolved relative to this label file. |
| `rooms[].type` | One of the `SpaceType` values in `floorplan_analysis/schemas.py`. |
| `rooms[].label` | The printed label, copied exactly. `null` if the room carries none. |
| `rooms[].dimension_text` | The printed dimension string, copied exactly. **`null` when the plan prints no dimension** — that is a real label, and the extractor is scored on returning `null` too, not on inventing a string. |
| `adjacencies` | Pairs of room labels that open onto each other. Order within a pair does not matter. |

## Labelling notes

- Transcribe, do not interpret. If the plan says `MSTR BDRM`, the label is
  `MSTR BDRM`, not `MASTER BEDROOM`.
- If a dimension is partly illegible to *you*, record `null`. The extractor is
  supposed to return `null` in exactly that case, so labelling a guess there
  penalises the correct behaviour.
- Adjacency means a person can walk directly between the two rooms — a door, a
  cased opening, or an open boundary. It does not mean "shares a wall".

## Running

```sh
fpa eval --corpus eval/labels --runs 3     # needs GEMINI_API_KEY
fpa eval --corpus eval/labels --runs 0     # offline: extraction metrics from cache only
```

`--runs 3` is what measures score stability (target σ < 2 points). Runs after
the first deliberately miss the cache, since otherwise "stability" would only be
measuring that the cache works. The harness exits non-zero when stability
regresses past the target, so it can gate a build.

## About the shipped example

`example-plan.json` labels a plan whose image does not exist in this repo — it
is the format worked through end to end, not a real corpus entry. Running it in
offline mode (`--runs 0`) scores it against whatever extraction happens to be in
the cache, so the numbers you see are meaningless as a quality measurement. They
demonstrate that the metrics compute, nothing more. Replace this file with real
labels against real images before drawing any conclusion from a run.
