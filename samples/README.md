# Sample plans

Scratch inputs for `fpa analyze`. Not the eval corpus — that is `eval/labels/`,
which pairs images with ground-truth JSON. Nothing here is labelled.

All six pass `check_preconditions`; the one warning is noted below. Ordered
easiest to hardest.

| File | Source px | What it exercises |
|---|---|---|
| `2bhk-bungalow.jpg` | 2160×2576 | The happy path. Single level, every room named and dimensioned as `14'0"X10'0"`, fixtures drawn, doors keyed D1/D2, windows keyed W/V. No north arrow — so the report should take the top as north and say it assumed that. |
| `3d-home-drawings.jpg` | 4962×3508 | Labels reached through a legend: rooms are lettered A–K on the plan and named in a key beside it, with dimensions as `12ft x 12ft`. Tests whether Pass A resolves the indirection or reports eleven unnamed spaces. |
| `cape-cod-nara.jpg` | 2504×3500 | A marketing sheet, not a drawing: perspective sketch on top, first-floor plan bottom-left, second-floor plan bottom-right, body copy between. Dimensions are abbreviated (`10'-3"X15'-9"`) and rooms use `BED RM.`, `L.R.`, `BR.NOOK`, `C.` for closet. Aspect ratio 1.4 does not trip the multi-level warn, so the multi-level and non-plan content have to be caught downstream. |
| `30by35-home.jpg` | 1600×1280 | Raw CAD export, `resolution_marginal` warn. Rooms are `R1`, `R2`, `R3`, `B`, `KIT`, `HALL`, `PARKING` — abbreviated past the point of certainty. No per-room dimensions at all; sizes exist only as perimeter dimension chains. Should produce explicit undimensioned-room nulls rather than guesses. |
| `54-queen-street.jpg` | 7985×5433 | HABS survey drawing. Two levels side by side on one sheet at ar 1.47, so ingest passes it. Has a real north arrow. Zero room labels — dimensions are chains only, in `16'-5¾"` with vulgar fractions, which is a normalizer case worth checking against `parse_dimension()`. |
| `bahay-nakpil.jpg` | 2718×1626 | Degraded input: a photograph of a printed board, sepia, low contrast, uneven lighting. Two levels, Spanish room names (`SALA`, `CUARTO`, `COCINA`, `ZAGUAN`), metric dimensions with no unit marks. The realistic worst case. |

## Provenance

All from Wikimedia Commons. Licenses as of 2026-08-12:

- `2bhk-bungalow.jpg` — CC BY-SA 4.0, Jithurad4539 — [2 bhk Bungalow floor plan.jpg](https://commons.wikimedia.org/wiki/File:2_bhk_Bungalow_floor_plan.jpg)
- `3d-home-drawings.jpg` — CC BY-SA 4.0, S2dgent — [3d home drawings.jpg](https://commons.wikimedia.org/wiki/File:3d_home_drawings.jpg)
- `cape-cod-nara.jpg` — public domain (NARA) — [Standard Floor Plans for a Cape Cod Cottage](https://commons.wikimedia.org/wiki/File:Standard_Floor_Plans_for_a_Cape_Cod_Cottage_-_NARA_-_5928284.jpg)
- `30by35-home.jpg` — CC0, Erayushtomar — [30BY35 home plan](https://commons.wikimedia.org/wiki/File:30BY35_home_plan_by_ER._AYUSH_TOMAR_9997233546.jpg)
- `54-queen-street.jpg` — public domain (US Govt, HABS) — [54 Queen Street floor plans.jpg](https://commons.wikimedia.org/wiki/File:54_Queen_Street_floor_plans.jpg)
- `bahay-nakpil.jpg` — CC BY-SA 3.0, Dasig.studio — [Bahay Nakpil-Bautista - Floor Plan.jpg](https://commons.wikimedia.org/wiki/File:Bahay_Nakpil-Bautista_-_Floor_Plan.jpg)

The two CC BY-SA files carry a share-alike condition on redistribution. That does
not affect running them through the pipeline locally, but it is a reason not to
paste generated reports from them into anything published without attribution.

Free-tier Gemini may retain content for product improvement, which is fine for
these and is not fine for client drawings — see the note in the top-level README.
