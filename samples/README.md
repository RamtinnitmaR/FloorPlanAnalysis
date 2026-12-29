# Sample plans

Scratch inputs for `fpa analyze`. Not the eval corpus — that is `eval/labels/`,
which pairs images with ground-truth JSON. Nothing here is labelled.

All six pass `check_preconditions`; the one warning is noted below. Ordered
easiest to hardest.

**None of these is an Iranian plan.** They are English- and Spanish-labelled
imperial drawings, kept because they exercise the ingest and extraction edges
(legends, multi-level sheets, degraded scans, vulgar fractions) and because the
pipeline still has to handle a foreign plan. They do **not** exercise the
Persian path — Persian labels, Persian digits, «در» separators, پذیرایی/نشیمن,
سرویس/حمام. That coverage currently lives only in the `iranian_plan()` test
fixture and `eval/labels/example-plan-fa.json`. Real Persian sample images are
the gap worth filling first — see [Adding a Persian
sample](#adding-a-persian-sample) below.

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

## The sample tour

`tours/` is a virtual tour rather than a plan: `fpa tour serve --store
samples/tours` opens it, at `/v/Rrm0WUD3ZsebsOS6` for a buyer and
`/e/nemoone-tour-edit` for the agent. The edit id is fixed so the address never
changes, which also makes it public; every other tour gets a random one.

**The flat does not exist.** Its rooms are written by hand in
`tours/demo_flat.py` and its nine photographs are rendered from them by
`tours/render_demo.py`, with every texture generated in code. There is no
third-party material in it and nobody's home, so it can be published anywhere.

The tour is not given that plan. It gets the photographs and what an agent would
mark in them, an outline per room and the direction of each door, and measures
its own. Because every camera position is known exactly, comparing the two is the
honest test of the method (`tests/test_tour_photoplan.py`). The toilet has no
photograph and so is missing from the plan, as it would be for anyone.

Rebuilding the photographs needs Blender's Python module and about five minutes
a room on four cores:

```sh
pip install bpy
python samples/tours/render_demo.py renders --width 4096 --samples 12
python samples/tours/demo_flat.py renders
```

## Adding a Persian sample

### What makes one worth adding

Thresholds are `check_preconditions` in `floorplan_analysis/ingest.py`, reading
`config.py` — check against the code rather than against these numbers if they
ever disagree:

- **Long edge ≥ 1200 px**, or ingest rejects it outright. Under 2000 px it is
  accepted with a `resolution_marginal` warning, and Persian dimension text is
  usually the first thing to become unreadable at that size. Above 2576 px the
  image is downscaled for the model anyway, so more than that buys nothing.
- **Aspect ratio ≤ 4:1**, or it warns about a multi-level sheet.
- **One floor level per image.** Crop a two-level sheet into two files.
- **Persian room labels and printed dimension strings have to be legible.** A
  plan without them passes ingest and then tells us nothing: it exercises no
  part of the Persian path, and only adds weight to the repo.

A sample is most valuable when it carries the distinctions the schema gained for
Iranian plans and that nothing but the test fixture currently covers: a پذیرایی
drawn separately from a نشیمن, a سرویس بهداشتی separate from a حمام, an انباری,
a بالکن, and a متراژ printed instead of two sides («۱۸ متر مربع»).

### Checking one without spending API quota

Neither of these makes a model call or needs a key:

```sh
# Does it clear ingest, and with which warnings?
.venv/bin/python -c "from floorplan_analysis.ingest import ingest; \
i = ingest('samples/<file>.jpg'); print(i.meta); \
[print(f.severity, f.message) for f in i.findings]"

# Do the dimension strings you can see on the drawing actually parse?
.venv/bin/fpa parse-dim "۳٫۵۰ در ۴٫۲۰" "۳۵۰ × ۴۲۰" "۱۸ متر مربع"
```

If a printed format on the plan comes back as `خوانده نشد`, that is a normalizer
gap, not a bad sample — add the format to the table in `tests/test_persian.py`
and to `normalize.py`.

### What to write down

Each sample gets a row in the table above (file, source pixels, what it
exercises) and a line under Provenance naming the licence and the author. That
second part is not bookkeeping: this repo is public, so anything committed here
is republished. **Do not commit a client's drawing, or a plan from a listing,
without permission** — and note that the free-tier warning above applies to
running one through the pipeline at all, not just to committing it.

If you ever want a fallback source, Wikimedia Commons has
[Floor plans of houses in Iran](https://commons.wikimedia.org/wiki/Category:Floor_plans_of_houses_in_Iran).
Be warned that it is thin: most of its 15 files are under the 1200 px floor or
are not dwellings (a palace, a bathhouse, a city map), and the three that do
clear ingest — measured survey drawings of one unidentified house, 1264×1752,
CC BY-SA 4.0 by Alifz1980 — are a traditional courtyard house, so they carry
none of the پذیرایی / انباری / بالکن vocabulary a modern apartment plan would.
