# Floor Plan Analysis — Extraction Schema & Scoring Rules

Target input: a single JPEG of one floor level. No vector data, no guaranteed scale.

> **This spec is the original, locale-neutral one, kept as written.** The
> implementation targets Iranian plans and Persian-speaking readers, and departs
> from the spec in the places where that matters: four extra space types
> (`reception`, `toilet`, `storage`, `balcony`), four extra signals
> (`south_facing_ratio`, `guest_route_privacy`, `kitchen_serves_reception`,
> `reception_and_living_separate`), one extra household sub-score
> (`guest_hosting`) with its `hosts_guests` profile field and `guests_often`
> weight row, a توالت counted as half a bathroom in `bathrooms_per_bedroom`, a
> covered-outdoor threshold of 6 m² instead of 12, Persian digit and unit
> handling in the normalizer, and Persian output throughout. Each departure is
> documented in the README, next to the rule it changes.

---

## 0. Ingest preconditions

Reject or warn before spending tokens:

| Check | Threshold | Action |
|---|---|---|
| Long edge resolution | < 1200 px | Reject: "image too low-resolution to read labels" |
| Long edge resolution | 1200–2000 px | Warn: dimension text may be unreadable |
| Aspect ratio | > 4:1 | Warn: likely a multi-level sheet, ask user to crop |
| Detected text regions | 0 | Reject: not a labelled floor plan |

Store `sha256(image)` as the cache key. Same bytes → same report, always.

**Tiling:** run one pass on the full image for topology, then crop each detected room region at 2x and run a label/dimension pass on the crop. Small dimension text is the single biggest accuracy lever.

---

## 1. Extraction schema

Three separate model calls, each with its own strict JSON schema. Do not ask for all of this in one call — accuracy drops sharply.

### Pass A — inventory

```json
{
  "plan": {
    "level": "main | upper | lower | unknown",
    "unit_system": "imperial | metric | mixed | unknown",
    "printed_overall_dimensions": ["64'-0\"", "49'-0\""],
    "stated_total_area": { "text": null, "value_sqm": null },
    "north_arrow_present": false,
    "label_legibility": "high | medium | low"
  },
  "spaces": [
    {
      "id": "s01",
      "label_verbatim": "MASTER SUITE",
      "type": "bedroom | bathroom | kitchen | dining | living | closet | pantry | laundry | foyer | hall | stair | garage | porch | terrace | utility | office | unlabelled | other",
      "dimension_text": "12'-4\" X 13'-0\"",
      "ceiling_note": "cathedral",
      "confidence": 0.0
    }
  ]
}
```

Rules given to the model:
- `label_verbatim` is transcription, not interpretation. If the room has no printed label, use `null` and set `type: "unlabelled"`.
- `dimension_text` is transcription. Never compute it, never round it, never infer it from a neighbouring room.
- If a dimension is partially illegible, return `null`, not a guess.

### Pass B — topology

```json
{
  "openings": [
    {
      "from": "s01",
      "to": "s04",
      "kind": "swing_door | sliding_door | pocket_door | cased_opening | open_boundary | exterior_door",
      "confidence": 0.0
    }
  ],
  "exterior_entries": [
    { "space_id": "s12", "role": "front | garage | service | outdoor" }
  ],
  "stairs": [
    {
      "id": "st1",
      "adjacent_space_id": "s12",
      "direction": "up | down | unknown",
      "enclosed": null
    }
  ],
  "level_changes": [
    { "location": "front porch", "step_count": null }
  ]
}
```

`open_boundary` means two zones flow together with no drawn wall — that's what makes a kitchen/dining/living zone read as one space. It matters for both layout flow and privacy, so keep it distinct from `cased_opening`.

### Pass C — envelope & fixtures

```json
{
  "spaces": [
    {
      "id": "s01",
      "exterior_walls": ["north", "west"],
      "openings_to_outside": [
        { "wall": "west", "kind": "window | sliding | door | unknown", "count": 1 }
      ],
      "fixtures": ["island", "fireplace", "built_in_seat", "desk", "wardrobe"]
    }
  ]
}
```

Walls are relative to the image (top = north) unless a north arrow was found. Record that assumption; never present orientation as fact without an arrow.

### Normalizer (deterministic code, not a model)

```
parse_dimension("12'-4\" X 13'-0\"")
  → { width_mm: 3759, length_mm: 3962, area_sqm: 14.89, source: "printed" }
```

Handles: `12'-4"`, `12' 4"`, `3.75 x 4.0 m`, `3750 × 4000`, `12.33'`. On parse failure → `source: "absent"`, all values null. Log every failure; it's your OCR quality metric.

---

## 2. Derived fields

Computed in code from the three passes. These are the actual scoring inputs.

| Field | Definition |
|---|---|
| `habitable_spaces` | type ∈ {bedroom, kitchen, dining, living, office} |
| `daylit_ratio` | habitable spaces with ≥1 exterior opening ÷ habitable spaces |
| `dual_aspect_ratio` | habitable spaces with openings on ≥2 walls ÷ habitable spaces |
| `zone(space)` | private (bedroom, bath, closet) / social (living, dining, kitchen) / service (laundry, garage, utility, pantry) / circulation (foyer, hall, stair) |
| `graph_distance(a,b)` | shortest hop count over `openings` |
| `passes_through_social(a,b)` | true if every path from a to b crosses a social space |
| `pass_through_rooms` | non-circulation spaces on the shortest path between two other spaces |
| `dimension_coverage` | spaces with `source: "printed"` ÷ all spaces |
| `storage_per_bedroom` | (closets + wardrobes + pantry) ÷ bedroom count |
| `convertible_rooms` | spaces with a door, ≥1 exterior opening, area ≥ 7 m² (75 sq ft), not a bedroom in current use |

---

## 3. Scoring rules

Each category starts at a **base of 65** and applies signed deltas. Clamp to 30–95 — never output 0 or 100 from a raster plan; you don't have the evidence for either.

### Coverage gate (run first)

For each category, count how many of its signals resolved to a non-null value. If **< 60%** resolved, return `{ score: null, status: "insufficient_data" }` rather than a number, and say so in the report. A partial report that admits its gaps beats a complete one that invents them.

### Natural light

| Signal | Condition | Δ |
|---|---|---|
| `daylit_ratio` | ≥ 0.9 | +12 |
| | 0.7 – 0.89 | +5 |
| | < 0.5 | −15 |
| `dual_aspect_ratio` | ≥ 0.4 | +8 |
| Windowless bathroom | each | −4 (max −8) |
| Windowless kitchen | present | −10 |
| Open social zone with exterior openings on ≥2 walls | true | +6 |
| Bedroom with no exterior opening | each | −8 |

### Space efficiency

| Signal | Condition | Δ |
|---|---|---|
| Circulation spaces ÷ total spaces | ≤ 0.15 | +8 |
| | ≥ 0.30 | −10 |
| Smallest bedroom area | ≥ 11 m² (120 sq ft) | +6 |
| | < 8.5 m² (92 sq ft) | −10 |
| Bedroom area spread (largest ÷ smallest) | > 1.5 | −6 |
| `storage_per_bedroom` | ≥ 1.0 | +8 |
| | < 0.5 | −8 |
| Dead-end corridor serving 1 room | each | −5 |
| `dimension_coverage` | < 0.5 | cap score at 75 |

### Privacy

| Signal | Condition | Δ |
|---|---|---|
| `passes_through_social(master, secondary_bedrooms)` | true (split plan) | +15 |
| `graph_distance(master, nearest_other_bedroom)` | ≥ 3 | +8 |
| | = 1 (shared wall + adjacent doors) | −10 |
| Bathroom door opens directly onto living/dining | each | −8 |
| Bedroom door opens directly onto living/dining | each | −6 |
| Front entry has direct sightline to a private zone | true | −8 |
| Ensuite present for master | true | +6 |

Acoustic privacy is **not** assessable from a drawing. Every privacy finding must carry the caveat that performance depends on doors and wall construction.

### Layout flow

| Signal | Condition | Δ |
|---|---|---|
| Kitchen ↔ dining | `open_boundary` or `cased_opening` | +10 |
| | distance ≥ 3 | −10 |
| Entry buffered by foyer/hall before social zone | true | +8 |
| Entry opens directly into living | true | −10 |
| `graph_distance(garage_or_service_entry, kitchen)` | ≤ 2 | +8 |
| Shared bathroom reachable without entering a bedroom | true | +6 |
| | false | −12 |
| `pass_through_rooms` > 0 for any bedroom | each | −6 |
| Laundry adjacent to bedroom wing or service entry | true | +4 |

### Adaptability

| Signal | Condition | Δ |
|---|---|---|
| `convertible_rooms` | ≥ 2 | +12 |
| | = 1 | +5 |
| | = 0 | −12 |
| Bathrooms ÷ bedrooms | ≥ 0.75 | +6 |
| | ≤ 0.34 | −8 |
| Open social zone (≥2 spaces joined by `open_boundary`) | true | +6 |
| Covered outdoor space ≥ 12 m² | true | +6 |
| Bedroom count | ≥ 3 | +5 |

### Overall livability

Unweighted mean of available categories. Band it rather than presenting the number as precise:

| Range | Band |
|---|---|
| ≥ 82 | Strong |
| 68 – 81 | Solid |
| 55 – 67 | Mixed |
| < 55 | Compromised |

---

## 4. Household fit

Collect a short profile, map to weights, re-score. The fit score is a **weighted mean of the same five categories plus profile-specific sub-scores** — it must never contradict the general score by more than ~15 points; if it does, you have a rule conflict, not an insight.

### Profile inputs

```json
{
  "adults": 2,
  "children": [{ "age_band": "0-8" }],
  "works_from_home": "sometimes | always | never",
  "cooking": "daily | occasional | rare",
  "hosts_overnight": "often | rarely | never",
  "step_free_required": false,
  "aging_in_place": false
}
```

### Category weights

| Profile flag | Natural light | Space eff. | Privacy | Layout flow | Adaptability |
|---|---|---|---|---|---|
| default | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| children present | 0.8 | 1.2 | 1.0 | 1.3 | 1.1 |
| WFH always | 1.3 | 1.0 | 1.4 | 0.9 | 1.2 |
| hosts often | 0.9 | 1.1 | 1.2 | 1.3 | 1.2 |
| step_free_required | 0.8 | 1.0 | 0.8 | 1.5 | 1.0 |

### Profile sub-scores

Each is its own 0–100 rule set, surfaced only when the flag is on:

- **Child safety** (children 0–8) — stairs present −20, unguarded level changes −10 each, unenclosed elevated outdoor space −10, `graph_distance(master, child_bedroom)` ≥ 4 −8.
- **Working from home** (WFH ≠ never) — a `convertible_room` with a door and window +25, room with door but no window +10, no candidate −20, candidate reachable only via exterior door −15.
- **Kitchen and daily meals** (cooking = daily) — kitchen ≥ 12 m² +10, island +8, pantry +10, open to dining +8, kitchen with no exterior opening −12.
- **Guest capacity** (hosts often) — spare bedroom +20, second full bathroom +15, spare bedroom in the opposite wing from master +8.
- **Step-free access** (step_free_required or aging_in_place) — any internal stair −25, stepped exterior entry −10 each, all habitable spaces on one level +15. Always append: door widths and turning clearances cannot be verified from a drawing.

### Priority ordering

Rank findings by `(weight of category) × (100 − sub_score) × severity`. Show the top 3. That's what produces "highest priority / next priority" ordering rather than an undifferentiated list.

---

## 5. Output discipline

Three rules the narrative generator must follow. Enforce them with a post-generation validator, not just prompt instructions.

1. **Every claim traces to a JSON field.** The narrative model receives only the extracted JSON and computed scores — never the image. It cannot describe what it cannot cite.
2. **Anything not on the drawing becomes an action, not an assertion.** Ventilation, insulation, wall construction, acoustic performance, legal habitable status, exact areas without printed dimensions → "confirm", "verify", "check with the builder".
3. **Null is a finding.** No printed total area, no north arrow, unlabelled room, undimensioned bathroom — each is a report line, not a silent omission.

Validator: reject any generated sentence containing a number that does not appear in the JSON payload. This one check catches most hallucinated dimensions.

---

## 6. Eval harness

Build this before tuning prompts.

- 60–100 JPEGs, hand-labelled: room count, room types, printed dimensions, adjacency pairs.
- Metrics per run: room recall/precision, label accuracy, dimension string exact-match, adjacency F1, score stability across 3 runs of the same image (target: σ < 2 points).
- Cost and latency per report, tracked per pass.
- Fail the build if score stability regresses. Reproducibility is the product promise.
