# Floor Plan Analysis

Takes one JPEG of a single floor level and produces a structured, scored,
narrated report **in Persian, for Iranian plans**. Implements
`floorplan-analysis-spec.md`.

Persian is not a translation layer bolted on top: the labels («پذیرایی»، «هال»،
«سرویس بهداشتی»)، the digits (۳٫۵۰ × ۴٫۲۰)، and the questions worth asking of an
Iranian home (مسیر مهمان، واحد شمالی/جنوبی، انباری) are in the schema, the
parser, and the scoring rules. See **[راهنمای فارسی](#راهنمای-فارسی)** below.

The shape of the thing: four narrow vision calls extract what is drawn, then
everything else — dimensions, adjacency, derived fields, five category scores,
household fit — is computed deterministically in code. A final call writes the
narrative from the extracted JSON alone, and a validator rejects any sentence
containing a number that is not in that JSON.

## Install

```sh
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
export GEMINI_API_KEY=...           # free key: https://aistudio.google.com/apikey
```

One key is enough. Every model default is a free-tier Gemini model —
`gemini-3.6-flash` for the vision passes and the narrative, and
`FPA_PREFLIGHT_MODEL=gemini-3.5-flash-lite` if you want screening to cost less of
the daily quota. Pro variants work but are paid.

The free tier is rate-limited per minute and per day, which matters here because
a plan with a dozen rooms is a dozen crop calls on top of the four full-page
ones. Rate-limited requests are retried with backoff rather than failing the
run; `FPA_REFINE_WORKERS` (default 2) controls how wide the crop pass fans out.
Note also that free-tier content may be used to improve Google's products —
worth knowing before running client drawings through it.

## Providers

A day's free quota does not go far against four vision passes plus a crop per
room, so more than one key can be set and the pipeline will chain them:

```sh
export GEMINI_API_KEY=...           # https://aistudio.google.com/apikey
export OPENROUTER_API_KEY=...       # https://openrouter.ai/keys
export GROQ_API_KEY=...             # https://console.groq.com/keys

fpa providers                       # chain, keys, and the model each role resolves to
```

Every pass walks the chain in order and moves to the next key when one is out of
quota, refuses, or times out, so a single run can span providers. Order defaults
to whichever keys are set, Gemini first; `FPA_PROVIDERS=groq,gemini` fixes it
explicitly, and `--provider groq` (or `FPA_PROVIDER`) pins one for the whole run.
Pin it for anything comparative — `fpa eval` measures score stability, and a
sigma taken across two different vendors is measuring the wrong thing.

| Env var | What it does |
|---|---|
| `FPA_PROVIDERS` | comma-separated chain, tried in order |
| `FPA_PROVIDER` | pin every call to one provider (same as `--provider`) |
| `FPA_<PROVIDER>_<ROLE>_MODEL` | override one model, e.g. `FPA_GROQ_EXTRACTION_MODEL` |
| `FPA_GROQ_REASONING_EFFORT` | `none` (default) or `default`; see below |

Roles are `extraction`, `preflight`, and `narrative`; a pass names a role, and
the serving provider decides which of its models answers it.

**Groq's Qwen model has thinking turned off by default.** Left uncontrolled,
its own reasoning can spend the whole of Groq's tight `max_tokens` ceiling
before it ever writes the JSON answer — that is what truncated a topology pass
against a real key during testing. `FPA_GROQ_REASONING_EFFORT=default` restores
it, worth trying only with a bigger budget than the free tier's (Groq's Dev
Tier, or a smaller/simpler plan).

**Free model ids churn.** The registry defaults in `extract/providers.py` are a
starting point, not a promise — `fpa providers` prints what is actually
resolving, and any of them can be replaced with an env var. Two things a
substitute has to have for the extraction passes: vision, and a daily quota you
have not already spent.

**Only Gemini enforces the schema.** Its structured outputs are checked
server-side; everywhere else the schema is a strong request. So the OpenAI-
compatible backend negotiates downwards per model — strict `json_schema`, then
`json_object`, then the schema written into the system prompt — remembers what
worked, parses tolerantly (fences and "here is the JSON you asked for" are
normal), and allows exactly one repair round trip before calling the pass
failed. Expect worse dimension and label accuracy off Gemini; `fpa eval` is
there to tell you how much worse, and the cost table names the provider that
served each pass.

## Use

```sh
fpa analyze plan.jpg                                    # full pipeline
fpa analyze plan.jpg --profile profiles/example.json    # with household fit
fpa analyze plan.jpg --format json --out report.json
fpa analyze plan.jpg --no-cache                         # force fresh model calls
fpa analyze plan.jpg --provider groq                    # pin one provider (default: chain them)
fpa providers                                           # which keys are set, and what they resolve to

fpa rescore <sha>  --profile profiles/accessible.json   # re-score from cache, no vision calls
fpa parse-dim "۳٫۵۰ در ۴٫۲۰ متر"                        # debug the normalizer
fpa eval --corpus eval/labels --runs 3                  # metrics + score stability
```

`rescore` is the loop for tuning scoring rules: it replays everything downstream
of extraction from the cache, so it costs one cheap narrative call instead of
four vision calls — or nothing at all with `--no-narrative`.

## Surveying a home that has no plan

Most flats a buyer walks into have no drawing at all, or one nobody will hand
over. `fpa survey` is the other way in: a guided walk-through that a person with
no architectural training can complete while standing in the property.

```sh
fpa survey new --out visit.json         # the wizard: room by room, as you walk
fpa survey new --resume visit.json      # carry on an interrupted visit
fpa survey check visit.json             # what is still missing, and what it costs
fpa survey adjust visit.json            # pin a room to an outer wall when the schematic gets it wrong
fpa survey score visit.json             # the full report — no image, no API key
fpa survey render visit.json --out plan.png --check

fpa survey serve                        # the map-driven canvas in a browser, for a phone
```

Nothing in derivation or scoring reads geometry — no coordinates, no room
shapes, no wall positions, only room types, areas, the adjacency graph and the
window counts. So a survey compiles straight into the same `PassA`/`PassB`/
`PassC` an image would have produced, and `fpa survey score` runs the identical
scoring, null findings and report with **no model call anywhere in it**. The
wizard, the checklist and the score all work with no credentials at all.

`fpa survey check` is the part that earns the wizard over a form. It compiles
the draft, scores it, and reports gaps as consequences rather than as empty
fields — *"you have not said which bedroom is the master; without it the whole
privacy section is dropped"* — while the visitor is still there to go and look.
It exits non-zero when something is genuinely missing, so it works as a gate in
a script.

`fpa survey serve` (needs `pip install -e ".[web]"`) is the canvas: the plan and
its questions on one page, for someone standing in the flat with a phone. It
binds to all interfaces by default so the phone can reach it over the LAN, and
it is server-rendered HTML with no build step.

**The two frontends write the same file.** A canvas survey lands in `--store`
(default `.fpa-surveys/<id>.json`) and `/p/<id>/draft.json` hands it back as a
download; that file is byte-for-byte what `fpa survey new --out` produces. So a
visit captured on a phone can be scored, checked, re-rendered or resumed in the
terminal with no export step. It travels the other way too: pasting a draft's
JSON into the *«ادامه‌ی یک برداشت»* box on the home page starts a canvas session
from it under a fresh id. The id is `secrets.token_urlsafe(12)` and is the only thing
guarding a draft — the server has no accounts and no login, so treat the URL as
the credential and do not expose the port beyond the LAN.

The map is the interface. Tapping a room asks *that room's* outstanding
questions, in whatever order the visitor moves through the flat — you can go
back to a room three rooms ago and fill in what it still owes. That inverts the
terminal wizard, which walks a fixed route, so the two frontends genuinely
disagree about order. What keeps them honest is `survey/questions.py`: which
questions a room owes, and what an answer does to the draft, is defined there
once and read by both. The state is the draft and nothing else — every route is
stateless, there is no session to expire, and a half-answered size survives a
reload because `provenance` records which follow-up is owed.

The plan is SVG rather than the PNG, which buys three things: every room is a
link, so selection needs no JavaScript; the browser does the Persian bidi that
`survey/text.py` has to do by hand for the PNG, so the canvas needs none of the
shaping dependencies; and the selected room is a CSS class rather than a second
render. Corrections are clicks — pin a room to an outer wall, say which way a
door swings, say which corner of the building is missing — and they only move
rectangles: a test asserts no correction can change a category score.

**Dragging is the one place the project has JavaScript**, about a hundred and
fifty lines of it, inline, no bundler. Drag a room onto another to trade their
places, drag it past the edge of the plan to pin it to that wall, drag the wall
between two rooms to give one of them more floor. It is an enhancement and not a
requirement: a gesture stays a click until the pointer has travelled eight
pixels, so with the script absent every room is still an `<a>` and every
correction still has a form behind it. A browser-driven test asserts exactly
that — that a tap still selects a room and still changes nothing else.

A dragged wall is recorded as a *command*, not as coordinates. `_dissect` is a
binary tree of cuts, each node has a path like `0LR`, and an edit says "use this
fraction at that node". So the correction survives a rebuild, cannot drift, and
`compile.py` is still unable to see any of it. Editing a wall also **freezes the
arrangement**: a cut path only identifies a wall within one particular solution,
and left free to explore, the solver would quietly discard the correction it was
just given. Freezing has a pleasant side effect — the fifteen hundred restarts
stop, and the canvas goes from ~0.9s a page to instant. A button hands the
drawing back to the solver.

**The building's own corners are draggable too**, once there is a shape to
refine. The outline is a rectilinear polygon and it stays one: dragging a corner
takes its two walls with it, so every angle remains a right angle. That is not a
stylistic choice — `Rect`, `_dissect` and `_shared_segment` are all axis-aligned,
and a diagonal wall is a shape this cannot represent at all.

It is stored as a shape rather than a size, normalised to its own bounding box,
so pulling a corner never changes how many square metres the flat has: the
survey decides that and the site rectangle grows around it. Which is also why a
plain rectangle offers no corners to pull — moving the four corners of a
rectangle leaves a rectangle, and it would be scaled straight back. The shape
question is what puts the first step in the outline; dragging refines it. The
two are kept apart on purpose: an answer is a *description* ("the north-east
corner is missing, about medium"), which leaves the solver free to choose the
bite's proportions and is worth sixteen to thirty-one points of drawable doors.
A drag is a *specification*, and overrides it.

**Rotating a room** is offered as what it honestly is. A room's rectangle is a
leaf of the dissection whose proportions come from the chain of cuts above it,
so turning one on its own would either overlap its neighbour or leave a hole —
there is no such operation. Turning the *cut* that made it does the visible
thing exactly, and turns the room next to it at the same time, which the button
says out loud.

It is drawn in layers, and the order is load-bearing. The first version drew the
openings first and each room's outline over the top, so every door and every
window was in the file and none of them could be seen. Now the doorways are
subtracted from the walls before the walls are drawn — `layout.free_spans` does
both that and "which part of this wall faces outside", because they are the same
question — so a gap is a real gap rather than something painted over, and it
does not depend on matching any background colour. The symbols go on last, in a
layer with `pointer-events="none"` so they cannot swallow a tap meant for a room.

**Not every flat is a rectangle.** One question, from three rooms up and
skippable, asks whether a corner of the building is missing; one such corner
makes an L, two make a T or a U. The corner is carved out of the site rectangle
*before* the dissection runs, and what is left is handed to it as several
strips — putting the corner into the dissection as an item does not work, since
whatever is at the head of the item list gets a band across the full width, and
a band down one side is a smaller building rather than an L.

That changes what "exterior" means, which is the point: `on_envelope` used to
ask whether a wall was on the edge of the bounding box, and `exterior_runs` now
asks whether anything of the flat is behind it. The two agree exactly on a plain
rectangle. A notch costs one to three of the thirteen drawable doors on the
sample flat and buys back nine to eighteen points of window placement, because
rooms that reach an outside wall are rooms whose windows can be drawn at all.

Rooms are added one at a time and the whole dissection re-solves after each, so
`layout.build` takes the previous layout and pulls the answer toward it. Without
that, more than half the rooms moved noticeably on every step and tapping a room
meant nothing; with it, about one in seven does.

`fpa survey render` draws the plan. That part is optional in every sense: it
needs the extra dependencies (`pip install -e ".[render]"`, for Persian text
shaping — this Pillow has no libraqm), and the score does not depend on it. The
drawing is for the person, and for checking the analyser against itself: render
a survey, run `fpa analyze` on the result, and the gap between the two scores is
what a trip through an image costs. On the sample survey that is 82.6 direct
against 73.6 through the image.

The schematic cannot realise every adjacency, and a window whose room does not
reach the envelope cannot be drawn at all. Both are reported rather than
silently dropped — see `survey/layout.py`, which also documents why the layout
protects a room's real proportions instead of maximising round-trip fidelity.

## Where the survey code lives

| Module | Job |
|---|---|
| `survey/model.py` | the draft — the whole state. Every question and every page is a function of it |
| `survey/questions.py` | what a space still owes, and what an answer does to the draft. Both frontends read this one |
| `survey/session.py` | the terminal walk: a fixed route, written against a `Frontend` protocol rather than against `input()` |
| `survey/cliui.py` | the terminal implementation of that protocol — the only module that prints or reads stdin |
| `survey/script.py` | the Persian wizard text: questions, options, and the four disambiguation hints |
| `survey/measure.py` | the four ways to measure a room, and the rule that a derived number is offered rather than recorded |
| `survey/checklist.py` | what is still missing, stated as a consequence rather than as an empty field |
| `survey/compile.py` | draft → `PassA`/`PassB`/`PassC`. Sees no geometry at all |
| `survey/score.py` | the report, offline — no image, no model call, no credentials |
| `survey/layout.py` | rooms and adjacencies → rectangles: the dissection, the envelope notch, `free_spans`, `exterior_runs` |
| `survey/render_spec.py` | sheet geometry, in one place, so the PNG and the SVG cannot disagree |
| `survey/render.py` | the PNG the analyser can read back |
| `survey/text.py` | Persian joining and direction for the PNG — what the browser does for free and Pillow-without-libraqm does not |
| `survey/web/app.py` | the canvas routes: answers, corrections, the report, the PNG. Every route stateless |
| `survey/web/canvas.py` | the layout as clickable SVG — every room an `<a>`, the selection a CSS class |
| `survey/web/store.py` | drafts on disk under an unguessable id |
| `survey/web/templates/` | Jinja, Persian, RTL. `canvas.html` holds the survey's only JavaScript |

The dependency runs one way. The draft does carry the corrections — hints,
swaps, notches, cut fractions, the outline — but `compile.py` imports only
`measure` and `model` and reads none of those fields, and `layout.py` is
imported by the drawing and the canvas alone. That is what makes "a correction
cannot change a score" a structural fact rather than a promise, and it is the
reason the two are testable against each other: the same draft has to score
identically before and after any amount of dragging.

## A virtual tour of a home

A 360° photograph per room, arrows on the floor from room to room, and the floor
plan in the corner showing where you are and which way you are looking. The
buyer opens a link or sees it inside the listing; the agent builds it from a
phone, standing in the flat.

```sh
pip install -e ".[web]"

fpa tour serve --store samples/tours    # the sample: http://127.0.0.1:8001/v/Rrm0WUD3ZsebsOS6
fpa tour serve                          # your own, in .fpa-tours/
fpa survey serve --tours .fpa-tours     # survey and tour in one place
fpa tour list                           # every tour, with its edit link
fpa tour export <id> --out tour.html    # a whole tour in one file, no server
```

**Nobody needs a floor plan to start.** It is measured from the photographs. A
360° camera held level sees all of a room's floor at once, and a point on the
floor is exactly as far away as its angle below the horizon says, so the outline
of the floor in the picture is the room's plan. For each photograph the agent

1. names the room;
2. checks the outline drawn over it and pulls any corner that is off. When a sofa
   hides a corner on the floor, the same corner on the ceiling can be pulled
   instead;
3. puts the crosshair on each door and says where it goes.

A door marked from both sides is the same hole in the same wall, which is enough
to join the two rooms. The flat assembles itself from that, with dimensions, a
total area, and every arrow in every photograph.

**The first outline is a draft, and is shown as one.** It comes from fitting a box
to the lines in the picture, with no model, no key and no upload to anyone. The
direction of the walls is reliably right. On the nine rooms of the sample, where
the truth is known, 26 of 36 walls came within 30 cm once the ceiling height was
known from an earlier room, and 20 of 36 before that. Those rooms are rendered;
real ones are harder. Nothing is built on an outline until the agent accepts it.

**The scale is the height of the lens.** It is the one number no photograph
contains. Set it once per tour, and use a stand so it is the same in every room:
ten percent wrong there is ten percent wrong everywhere.

If the flat has been surveyed with `fpa survey`, the tour can start from that plan
instead, and the agent only aims at one known door per photograph.

**Ordinary photographs** of the listing can be attached to each room. A buyer opens
them from inside the room or from the plan, and goes from a photograph to the spot
in the tour.

**Three kinds of photograph.** A 360° camera gives a full sphere and the best
result. A photo-sphere app gives part of one. A phone's ordinary panorama mode
gives a sweep with no ceiling or floor. It is accepted because every agent
already has it, and makes a tour with arrows but no plan: there is no floor in it
to measure. A photo sphere taken with a phone does make a plan, as long as it goes
all the way round and at least 55° down. Everything is re-encoded on upload, which also drops the GPS
position phones write into the file: a tour is a public page.

### Putting it in another application

The tour runs as its own small service, so the application it goes into can be
written in anything. Create a tour when a property is created, and keep the two
addresses it answers with:

```sh
FPA_TOUR_TOKEN=... fpa tour serve --public-url https://tour.example.ir

curl -X POST https://tour.example.ir/api/tours \
  -H "Authorization: Bearer $FPA_TOUR_TOKEN" -H "Content-Type: application/json" \
  -d '{"property_id": "1042", "title": "آپارتمان ۱۱۳ متری"}'
# → {"view_url": ".../v/…", "edit_url": ".../e/…", "json_url": …, "cover_url": …, "published": false, …}
```

`edit_url` is for the agent and **is the password**: store it on the server and
never put it in a page a buyer sees. `view_url` is for buyers and answers 404
until the agent publishes. A tour needs nothing else to start. Pass a survey as
`"draft"` and it uses that plan instead of measuring one. `GET /api/tours?property_id=1042` finds a tour again.

```html
<iframe src="{{ property.tour_view_url }}" style="width:100%;height:70vh;border:0"
  allow="fullscreen; gyroscope; accelerometer; clipboard-write"></iframe>
<script>
addEventListener('message', function (e) {
  if (e.origin !== 'https://tour.example.ir' || e.data.type !== 'fpa:tour') return;
  // {event: 'enter' | 'leave', scene, room, name, seconds}
});
</script>
```

Those messages say which rooms a buyer lingers in, which is worth more to a
recommender than a page view. A native app shows `view_url` in a WebView. A
FastAPI application can skip the second service and include
`floorplan_analysis.tour.web.app.create_router(TourStore(...), token=...)`.

| Setting | What it does |
|---|---|
| `FPA_TOUR_TOKEN` | required to create or list tours. **Set it on the internet**: without it anyone who finds the server can fill its disk |
| `FPA_TOUR_URL` | the address buyers use, for the links it hands out. Needed behind a proxy |

Tours are folders of JPEGs and one JSON file under `--store`; back that folder
up. Run one process: the lock that keeps two uploads from overwriting each other
lives in memory.

| Module | Job |
|---|---|
| `tour/model.py` | the tour, and the three angles everything else is written in |
| `tour/shape.py` | the outline of a room, from its photograph: the geometry, and the first guess |
| `tour/photoplan.py` | rooms and the doors between them → the assembled, measured plan |
| `tour/plan.py` | survey draft → a plan, for a flat that was surveyed |
| `tour/geometry.py` | which way each arrow points, and which way a photograph faces |
| `tour/images.py` | any of the three kinds of photograph → one clean 2:1 image at several sizes |
| `tour/edit.py` | what the agent can do to a tour |
| `tour/checklist.py` | what is still missing before it goes to a buyer |
| `tour/view.py` | what a buyer receives, field by field, and the one-file export |
| `tour/store.py` | tours on disk, and the two ids |
| `tour/web/app.py` | the buyer's page, the agent's page and the API |
| `tour/web/static/viewer.js` | the viewer: raw WebGL, no library, no build step |
| `tour/web/static/shape.js` | the outline over the photograph, for the agent to pull into place |

---

<div dir="rtl">

# راهنمای فارسی

این سرویس یک تصویر از پلان یک طبقه را می‌گیرد و یک گزارش ساختاریافته، امتیازدار
و روایت‌شده **به فارسی** بیرون می‌دهد. همه‌ی خروجی‌های کاربرپسند — گزارش متنی،
یافته‌ها، هشدارها و پیام‌های خطا — فارسی‌اند.

## شروع سریع

```sh
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
export GEMINI_API_KEY=...        # کلید رایگان: https://aistudio.google.com/apikey

fpa analyze plan.jpg --profile profiles/khanevar-irani.json
```

## وقتی پلانی در کار نیست

بیشتر واحدهایی که آدم برای بازدید می‌رود یا اصلاً نقشه ندارند، یا نقشه‌ای دارند
که کسی تحویل نمی‌دهد. `fpa survey` راه دیگر است: یک برداشت گام‌به‌گام که آدم
عادی، بدون هیچ دانش معماری، **همان‌جا که ایستاده** پرش می‌کند.

```sh
fpa survey new --out visit.json          # ویزارد: اتاق به اتاق، همان‌طور که راه می‌روید
fpa survey new --resume visit.json       # ادامه‌ی بازدید نیمه‌کاره
fpa survey check visit.json              # چه چیزی جا مانده و نبودش چه چیزی را می‌کُشد
fpa survey adjust visit.json             # اصلاح دستی چیدمان، وقتی شماتیک اتاقی را جای بد گذاشته
fpa survey score visit.json              # گزارش کامل — بدون تصویر، بدون کلید
fpa survey render visit.json --out plan.png --check

fpa survey serve                         # بوم نقشه‌محور در مرورگر، برای گوشی
```

**کاربر هیچ چیزی نمی‌کشد.** جواب می‌دهد و ابزار می‌کشد. این ممکن است چون هیچ
سیگنالی هندسه نمی‌خواند — نه مختصات، نه شکل اتاق، نه موقعیت دیوار؛ فقط نوع فضا،
مساحت، گراف مجاورت و شمار بازشوها. پس برداشت مستقیم به همان
`PassA`/`PassB`/`PassC` کامپایل می‌شود و `fpa survey score` **بدون حتی یک
فراخوانی مدل** همان امتیازدهی و همان گزارش را می‌دهد. ویزارد، چک‌لیست و امتیاز،
هیچ‌کدام کلید نمی‌خواهند.

چند نکته که در طراحی ویزارد تعیین‌کننده بودند:

- **فهرست نوع فضا بسته است.** چهار تمایز خطرناک (هال↔راهرو، پذیرایی↔نشیمن،
  حمام↔سرویس، انباری↔کمد) هرکدام یک راهنمای کوتاه دارند، چون آدم عادی این‌ها را
  به‌جای هم به کار می‌برد و اشتباه‌شان مستقیماً امتیاز را عوض می‌کند.
- **«چطور وارد این فضا شدید؟»** یال گراف را با نوعش می‌سازد. تفکیک «درگاه بدون
  در» از «اصلاً دیواری نبود» همان چیزی است که آشپزخانه‌ی اپن را می‌سازد.
- **اتاق خواب اصلی قابل رد کردن نیست.** بدون آن `master_id` تهی می‌ماند، سه
  سیگنال حریم هم‌زمان می‌میرند و کل دسته از گیت پوشش رد نمی‌شود.
- **اندازه‌گیری چهار راه دارد** — قدم شمردن با کالیبراسیون قد، متر لیزری، تخمین
  چشمی، و تقسیم متراژ آگهی. عدد توزیع‌شده هرگز بی‌سروصدا ثبت نمی‌شود: پیشنهاد
  می‌شود و کاربر تأیید یا اصلاح می‌کند، و منشأ هر عدد در گزارش تبصره می‌گیرد.

`fpa survey check` همان چیزی است که ویزارد را از یک فرم ساده جدا می‌کند: خلأها را
به زبان **نتیجه** می‌گوید نه به زبان فیلد خالی — «نگفته‌اید کدام اتاق خواب اصلی
است؛ بدون آن کل بخش حریم خصوصی امتیاز نمی‌گیرد» — آن هم وقتی کاربر هنوز داخل
خانه است و می‌تواند برگردد و ببیند.

`fpa survey serve` (با `pip install -e ".[web]"`) بوم است: نقشه و پرسش‌ها در یک
صفحه، برای کسی که با گوشی داخل خانه ایستاده. پیش‌فرض روی همه‌ی رابط‌ها بالا
می‌آید تا گوشی در شبکه‌ی محلی بازش کند، و HTML سمت سرور است بدون build step.

**هر دو فرانت‌اند یک فایل می‌نویسند.** برداشتِ بوم در `--store` ذخیره می‌شود
(پیش‌فرض `.fpa-surveys/<id>.json`) و از مسیر `/p/<id>/draft.json` قابل دانلود
است؛ همان فایلی که `fpa survey new --out` می‌سازد. پس بازدیدی که با گوشی گرفته
شده را می‌شود بدون هیچ مرحله‌ی تبدیلی در ترمینال امتیاز داد، چک کرد، رندر کرد یا
ادامه داد. برعکسش هم هست: محتوای JSON یک برداشت را در کادر «ادامه‌ی یک برداشت»
در صفحه‌ی نخست بچسبانید تا با شناسه‌ی تازه روی بوم باز شود. شناسه‌ی برداشت `secrets.token_urlsafe(12)` است و تنها چیزی است که از آن محافظت
می‌کند: سرور نه حساب کاربری دارد نه ورود، پس URL را مثل رمز در نظر بگیرید و پورت
را بیرون از شبکه‌ی محلی باز نکنید.

**نقشه راننده است.** روی هر اتاقی بزنید، پرسش‌های همان اتاق می‌آید — می‌شود به
اتاقی که سه اتاق قبل بود برگشت و آنچه کم دارد را پر کرد. این ترتیب را وارونه
می‌کند نسبت به ویزارد ترمینال که مسیر ثابتی را می‌رود، پس دو فرانت‌اند واقعاً
سر ترتیب اختلاف دارند. آنچه صادق نگه‌شان می‌دارد `survey/questions.py` است: اینکه
هر اتاق چه چیزی کم دارد و هر پاسخ چه می‌کند، یک‌بار آنجا تعریف شده و هر دو از
همان می‌خوانند. حالت فقط draft است — هر مسیر بی‌حالت است، نشستی نیست که منقضی
شود، و اندازه‌ی نیمه‌تمام از بارگذاری مجدد جان به در می‌برد چون `provenance` خودش
ثبت می‌کند کدام پرسشِ بعدی مانده.

نقشه SVG است نه PNG، و سه چیز می‌دهد: هر اتاق یک لینک است پس انتخاب هیچ
جاوااسکریپتی نمی‌خواهد؛ مرورگر خودش کار دوجهته‌ی فارسی را انجام می‌دهد، پس بوم به
وابستگی‌های شکل‌دهی نیازی ندارد؛ و اتاق انتخاب‌شده یک کلاس CSS است نه یک رندر
دوم. اصلاح‌ها کلیکی‌اند — تثبیت اتاق روی یک جبهه، جهت باز شدن هر در، و اینکه کدام
گوشه‌ی ساختمان بریده است — و فقط مستطیل‌ها را جابه‌جا می‌کنند: یک تست الزام می‌کند
هیچ اصلاحی نتواند امتیاز دسته‌ای را عوض کند.

**کشیدن با انگشت، تنها جای جاوااسکریپت پروژه است** — حدود ۱۵۰ خط، inline، بدون
bundler. اتاق را روی اتاق دیگر بکشید تا جایشان عوض شود، از لبه‌ی نقشه بیرون
بکشید تا روی آن جبهه تثبیت شود، دیوار بین دو اتاق را بکشید تا یکی بزرگ‌تر شود.
این یک افزودنی است نه یک نیاز: تا وقتی اشاره‌گر هشت پیکسل جابه‌جا نشده، حرکت
همچنان یک کلیک است، پس بدون این اسکریپت هر اتاق باز هم یک `<a>` است و پشت هر
اصلاح باز هم یک فرم. یک تست که مرورگر واقعی را می‌راند دقیقاً همین را الزام
می‌کند: کلیک هنوز اتاق را انتخاب می‌کند و هیچ چیز دیگری را عوض نمی‌کند.

دیوارِ کشیده‌شده به‌صورت **دستور** ثبت می‌شود نه مختصات. `_dissect` یک درخت
دودویی از برش‌هاست، هر گره مسیری مثل `0LR` دارد، و ویرایش یعنی «در آن گره این
کسر را به کار ببر». پس اصلاح از rebuild جان به در می‌برد، جابه‌جا نمی‌شود، و
`compile.py` همچنان هیچ‌کدامشان را نمی‌بیند. ویرایش دیوار **چیدمان را هم قفل
می‌کند**: مسیر برش فقط داخل یک راه‌حل مشخص معنا دارد، و اگر حل‌کننده آزاد بماند
همان اصلاحی را که تازه گرفته بی‌صدا دور می‌اندازد. قفل شدن یک سود جانبی هم دارد —
۱۵۰۰ restart متوقف می‌شود و بوم از حدود ۰٫۹ ثانیه در هر صفحه به آنی می‌رسد. یک
دکمه نقشه را به حل‌کننده برمی‌گرداند.

**گوشه‌های خودِ ساختمان هم کشیدنی‌اند** — به شرطی که شکلی برای دقیق کردن باشد.
محیط یک چندضلعی قائم‌الزاویه است و همان می‌ماند: کشیدن یک گوشه، دو دیوارش را با
خودش می‌برد، پس همه‌ی زاویه‌ها قائمه باقی می‌مانند. این سلیقه نیست — `Rect` و
`_dissect` و `_shared_segment` همه محورمبنا هستند و دیوار مورب شکلی است که این
موتور اصلاً نمی‌تواند نمایش دهد.

محیط به‌صورت **شکل** ذخیره می‌شود نه اندازه، نسبت به جعبه‌ی خودش نرمال‌شده، پس
کشیدن گوشه هرگز متراژ خانه را عوض نمی‌کند: متراژ را برداشت تعیین می‌کند و زمین
دور آن بزرگ می‌شود. به همین دلیل هم روی مستطیل ساده هیچ گوشه‌ای برای کشیدن نشان
داده نمی‌شود — جابه‌جا کردن چهار گوشه‌ی یک مستطیل باز هم یک مستطیل می‌دهد و
بلافاصله به همان اندازه برمی‌گردد. پرسشِ شکل است که اولین پله را در محیط
می‌گذارد؛ کشیدن آن را دقیق می‌کند. این دو عمداً جدا مانده‌اند: پاسخِ پرسش یک
**توصیف** است («گوشه‌ی شمال‌شرقی بریده، حدوداً متوسط») که حل‌کننده را در انتخاب
تناسب بریدگی آزاد می‌گذارد و شانزده تا سی‌ویک واحد درِ قابل ترسیم می‌ارزد؛ کشیدن
یک **مشخصات دقیق** است و بر آن مقدم می‌شود.

**چرخاندن اتاق** همان‌طور که هست ارائه شده. مستطیل هر اتاق برگِ درخت برش است و
تناسبش از زنجیره‌ی برش‌های بالای سرش می‌آید، پس چرخاندن یکی به‌تنهایی یا با
همسایه هم‌پوشانی می‌کند یا جای خالی می‌گذارد — چنین عملی وجود ندارد. چرخاندنِ
*برشی* که آن اتاق را ساخته، دقیقاً همان اثر دیداری را می‌دهد و اتاق کناری را هم
با خودش می‌چرخاند، که دکمه صریح می‌گویدش.

**لایه‌بندی، و اینکه چرا ترتیبش مهم است.** نسخه‌ی اول بازشوها را اول می‌کشید و
خط دیوارِ هر اتاق را رویشان، پس هر در و هر پنجره در فایل بود و هیچ‌کدام دیده
نمی‌شد. حالا درگاه **از دیوار کم می‌شود** پیش از آنکه دیوار کشیده شود —
`layout.free_spans` هم این کار را می‌کند و هم «کدام تکه‌ی این دیوار رو به بیرون
است»، چون یک پرسش‌اند — پس شکاف واقعاً شکاف است و به هیچ رنگ پس‌زمینه‌ای وابسته
نیست. نمادها آخر از همه می‌آیند، در لایه‌ای با `pointer-events="none"` تا کلیکی
را که برای اتاق بوده نبلعند.

**همه‌ی خانه‌ها مستطیل نیستند.** یک پرسش — از سه اتاق به بالا، و قابل رد کردن —
می‌پرسد گوشه‌ای از ساختمان بریده است یا نه؛ یک گوشه «ال» می‌سازد، دو گوشه «تی» یا
«یو». گوشه **پیش از** مستطیل‌بندی از زمین بریده می‌شود و باقی‌مانده به‌صورت چند
نوار به آن داده می‌شود. گذاشتن گوشه به‌عنوان آیتمی در خود مستطیل‌بندی جواب
نمی‌دهد: هرچه سرِ فهرست باشد باندی به عرض کامل می‌گیرد، و باند کنارِ ساختمان یعنی
ساختمان کوچک‌تر، نه ال.

این تعریف «بیرونی» را عوض می‌کند، و نکته‌ی اصلی همین است: `on_envelope` می‌پرسید
دیوار روی لبه‌ی جعبه هست یا نه، و `exterior_runs` می‌پرسد پشتش چیزی از خانه هست
یا نه. روی مستطیل ساده دقیقاً یک جواب می‌دهند. بریدگی روی پلان نمونه یک تا سه در
از سیزده در قابل ترسیم را می‌گیرد و نه تا هجده واحد جایگذاری پنجره پس می‌دهد،
چون اتاقی که به دیوار بیرونی می‌رسد اتاقی است که اصلاً می‌شود پنجره‌اش را کشید.

اتاق‌ها یکی‌یکی اضافه می‌شوند و کل مستطیل‌بندی بعد از هرکدام دوباره حل می‌شود، پس
`layout.build` چیدمان قبلی را می‌گیرد و جواب را به سمتش می‌کشد. بدون آن بیش از
نیمی از اتاق‌ها در هر گام محسوس جابه‌جا می‌شدند و کلیک روی اتاق بی‌معنی بود؛ با
آن، حدود یکی از هفت‌تا.

`fpa survey render` نقشه را می‌کشد و از هر نظر اختیاری است: وابستگی جدا می‌خواهد
(`pip install -e ".[render]"`، برای شکل‌دهی متن فارسی) و امتیاز به آن وابسته
نیست. نقشه برای دیدن است، و برای سنجیدن خودِ آنالیزور: برداشت را رندر کنید،
`fpa analyze` را روی خروجی بزنید، و فاصله‌ی دو امتیاز همان هزینه‌ی عبور از تصویر
است — روی نمونه‌ی مخزن، ۸۲٫۶ مستقیم در برابر ۷۳٫۶ از راه تصویر.

## تور مجازی خانه

برای هر اتاق یک عکس ۳۶۰ درجه، روی زمین فلش‌هایی که از اتاقی به اتاق دیگر
می‌برند، و گوشه‌ی صفحه نقشه‌ی خانه که نشان می‌دهد کجا ایستاده‌اید و به کدام طرف
نگاه می‌کنید. خریدار یک لینک باز می‌کند یا تور را داخل خود آگهی می‌بیند؛ مشاور
آن را با گوشی و در خود ملک می‌سازد.

```sh
pip install -e ".[web]"

fpa tour serve --store samples/tours    # نمونه: http://127.0.0.1:8001/v/Rrm0WUD3ZsebsOS6
fpa tour serve                          # تورهای خودتان، در .fpa-tours/
fpa survey serve --tours .fpa-tours     # برداشت و تور در یک جا
```

**ساختن یک تور، برای مشاور:**

**نقشه‌ی خانه لازم نیست؛** از روی خود عکس‌های ۳۶۰ ساخته می‌شود.

۱. در صفحه‌ی `/tours` یک تور بسازید و از هر اتاق و راهرو یک عکس ۳۶۰ اضافه کنید.
دوربین را روی سه‌پایه و در همه‌ی اتاق‌ها به یک ارتفاع بگذارید.

۲. اسم اتاق‌ها را بنویسید.

۳. در هر عکس، خط‌های صورتی باید روی مرز دیوارها با سقف و کف باشند. برنامه جای
آن‌ها را حدس می‌زند؛ هر گوشه‌ای که جابه‌جاست بکشید و «شکل درست است» را بزنید.
اگر گوشه‌ی کف پشت مبل مانده، گوشه‌ی سقف را بکشید.

۴. علامت + را وسط هر در ببرید و بگویید به کجا می‌رود، از هر دو طرف در. از همین،
اتاق‌ها کنار هم چیده می‌شوند و نقشه، ابعاد، متراژ و همه‌ی فلش‌ها ساخته می‌شود.

۵. اگر خواستید عکس‌های معمولی آگهی را هم به هر اتاق اضافه کنید.

۶. «انتشار تور» را بزنید و لینک را بفرستید.

مقیاس نقشه از ارتفاع لنز می‌آید. آن را در بخش «نقشه» درست وارد کنید: ده درصد خطا
در آن، ده درصد خطا در همه‌ی اندازه‌هاست. با پانورامای گوشی هم می‌شود تور ساخت،
ولی چون کف اتاق در آن پیدا نیست نقشه ندارد. عکس کره‌ای کامل (Photo Sphere) که با
اپ گوشی گرفته شود نقشه هم می‌دهد. اگر خانه را قبلاً با `fpa survey`
برداشت کرده‌اید، دکمه‌ی «ساخت یا ادامه‌ی تور» در صفحه‌ی گزارش، تور را با همان نقشه
شروع می‌کند.

بخش «چه چیزی مانده» می‌گوید کدام اتاق عکس ندارد یا به جایی راه ندارد. موقعیت
مکانی‌ای که گوشی داخل عکس می‌نویسد هنگام بارگذاری پاک می‌شود.

**وصل کردن به اپلیکیشن دیگر:** تور یک سرویس کوچک جداست، پس اپلیکیشن شما با هر
زبانی نوشته شده باشد فرقی نمی‌کند. با `POST /api/tours` برای هر ملک یک تور بسازید
و دو نشانی‌ای را که برمی‌گرداند نگه دارید: `view_url` برای خریدار (در یک
`iframe` یا WebView) و `edit_url` برای مشاور. **`edit_url` حکم رمز را دارد** و
نباید در صفحه‌ای باشد که خریدار می‌بیند. نمونه‌ی کد و تنظیم‌ها در
[بخش انگلیسی](#putting-it-in-another-application) است. روی اینترنت حتماً
`FPA_TOUR_TOKEN` را تنظیم کنید؛ بدون آن هر کسی می‌تواند تور بسازد و دیسک را پر
کند.

## چه چیزی «ایرانی» است

فارسی بودن اینجا یک لایه‌ی ترجمه روی یک ابزار خارجی نیست؛ در خودِ schema، پارسر
و قواعد امتیازدهی نشسته است:

- **برچسب‌های فارسی.** جدول برچسب→نوع در `fa.PERSIAN_LABELS` است و همان جدول در
  پرامپت پاس A تزریق می‌شود، تا مدل و کد یک واژه‌نامه داشته باشند. برچسب اصلی
  دست‌نخورده و به فارسی در `label_verbatim` می‌ماند.
- **تفکیک‌هایی که در پلان ایرانی معنا دارند.** «پذیرایی» از «نشیمن» جداست،
  «سرویس بهداشتی» از «حمام»، «انباری» از «کمد»، و «بالکن» از «تراس». «هال» هم
  نشیمن است، نه راهرو — راهروی گردش «راهرو» یا «کریدور» نوشته می‌شود.
- **ابعاد فارسی.** ارقام فارسی و عربی، ممیز `٫`، واژه‌ی «در» به‌جای `×`، واحدهای
  «متر / سانتی‌متر / میلی‌متر»، و متراژِ چاپ‌شده («۱۸ متر مربع») که به‌عنوان
  مساحت نگه داشته می‌شود نه عرض. عدد بدون واحد از روی بزرگی‌اش خوانده می‌شود:
  `۳۵۰ × ۴۲۰` یعنی سانتی‌متر، `۳۵۰۰ × ۴۲۰۰` یعنی میلی‌متر، و `۴٫۲۰ × ۳٫۵۰` یعنی
  متر.
- **مسیر مهمان (حریم).** از در ورودی تا پذیرایی، بدون عبور از فضای خصوصی. یک
  سیگنال کامل زیر دسته‌ی حریم خصوصی.
- **سرویس‌دهی آشپزخانه به پذیرایی.** فاصله‌ی کوتاه امتیاز می‌گیرد، عبور از فضای
  خصوصی امتیاز منفی، و مسیرِ کاملاً باز (آشپزخانه → ناهارخوری → هال → پذیرایی)
  به‌عنوان یک فضای پیوسته حساب می‌شود، نه سه گام راهرو.
- **واحد شمالی/جنوبی.** سهم فضاهای اصلی با بازشوی رو به جنوب امتیاز می‌دهد. این
  نتیجه کاملاً به فرض جهت وابسته است، و وقتی فلش شمال روی نقشه نباشد گزارش همان
  جا این را می‌گوید و بررسی جهت واقعی — و قبله — را به‌عنوان کارِ لازم می‌نویسد.
- **سرویس بهداشتی نیم‌واحد است.** در نسبت سرویس به اتاق خواب، یک توالت مستقل
  ۰٫۵ شمرده می‌شود: مهمان را راه می‌اندازد ولی جای حمام را نمی‌گیرد.
- **انباری** در سرانه‌ی فضای نگهداری، هم‌ارز کمد شمرده می‌شود.
- **مهمان‌داری** یک زیرامتیاز مستقل است (`hosts_guests: "often"` در پروفایل)،
  جدا از «ظرفیت مهمان شب‌مان»: پذیرایی مستقل، اندازه‌ی کافی برای یک جمع، سرویسی
  که بدون رد شدن از اتاق خواب‌ها در دسترس باشد، و آشپزخانه‌ای که بشود از آن
  پذیرایی کرد.

## چه چیزی انگلیسی مانده و چرا

- **پرامپت‌های استخراج** (پاس‌های A، B، C و غربالگری) انگلیسی‌اند. مقادیر enum
  که این پاس‌ها تولید می‌کنند شناسه‌های انگلیسی‌اند، و یکی کردن زبانِ دستور با
  زبانِ رونویسی همان چیزی است که باعث می‌شود مدل برچسبی را که گفته‌ایم «عیناً
  کپی کن» ترجمه کند. واژگان فارسیِ لازم از `fa.py` به همان پرامپت تزریق می‌شود.
  پرامپت روایت استثناست: چون خروجی‌اش نثر فارسی است، خودش هم فارسی نوشته شده.
- **نام دستورها، پرچم‌ها و کلیدهای JSON** (`fpa analyze`، `--profile`،
  `bedroom`، `daylit_ratio`) انگلیسی‌اند، چون رابط برنامه‌نویسی‌اند نه متن
  کاربر.
- **جدول خروجی `fpa eval`** انگلیسی مانده: ابزار توسعه است و ستون‌بندی
  عرض‌ثابتش با متن فارسی به هم می‌ریزد.

## اعتبارسنجی روایت، به فارسی

همان قاعده‌ی سخت‌گیرانه سر جایش است: هر جمله‌ای که عددی داشته باشد که در داده‌ی
استخراج‌شده نیست، حذف می‌شود. ارقام فارسی هم پیش از بررسی به لاتین نرمال می‌شوند،
پس «۹۹٫۹» همان ادعای `99.9` است و از قلم نمی‌افتد. موضوع‌هایی که نقشه نمی‌تواند
درباره‌شان حکم بدهد — تهویه، عایق‌بندی، صدا، سازه، ضوابط — اگر به شکل حکم نوشته
شوند علامت می‌خورند؛ باید با «بررسی کنید» یا «از سازنده بپرسید» بیایند.

</div>

---

# The data pipeline

```
ingest ──► preflight ──► pass A ──► crop refinement ──► pass B ──► pass C
  │        (is this a    (inventory)  (re-read each      (topology) (envelope,
  │         floor plan?)              room at 2x)                    fixtures)
  │                                        │
  │                                        ▼
  └──► sha256 cache ◄────────────── normalizer ──► derived fields ──► scoring
                                    (pure code)     (pure code)       (pure code)
                                                                          │
                                              narrative ◄─── JSON only ───┘
                                                  │
                                                  ▼
                                          numeric validator
```

Everything left of the normalizer is a model reading a picture. Everything from
the normalizer rightwards is arithmetic on what those readings said, with one
exception — the narrative, which is a model reading that arithmetic and never
the picture.

## Stage by stage

| Stage | Code | In → out | Cached as | Failure |
|---|---|---|---|---|
| ingest | `ingest.ingest()` | image path → sha256, `ImageMeta`, findings, resized working copy | `image.json`, `ingest_findings.json` | `IngestRejection`, exit 2 |
| report lookup | `pipeline.analyze` | sha + profile key → `Report` | `report.json` / `report.<12-hex>.json` | — |
| preflight | `passes.run_preflight` | working image → `Preflight` | `preflight.json` | `PreflightRejection`, exit 2 |
| pass A | `passes.run_pass_a` | working image → `PassA` (plan header, spaces, bbox each) | `pass_a.json` | pass error aborts the run |
| crop refinement | `passes.refine_spaces` | one 2x crop per space → `SpaceRefinement` | folded into `pass_a.json` | a failed crop is swallowed |
| pass B | `passes.run_pass_b` | image + A's id list as text → `PassB` (topology) | `pass_b.json` | pass error aborts the run |
| pass C | `passes.run_pass_c` | image + A's id list as text → `PassC` (envelope, fixtures) | `pass_c.json` | pass error aborts the run |
| normalize | `normalize.DimensionLog` | `dimension_text` → `Dimension` | — | never: failure → `source: "absent"`, logged |
| derive | `derive.build` | A + B + C → `PlanContext` (`Derived` + `SpaceGraph`) | — | never: unknowns → `null` + a reason |
| score | `scoring/` | `Derived` → `CategoryScore[]`, `OverallScore`, `HouseholdFit` | — | never: gated → `null` |
| narrative | `narrative.generate` | payload JSON only → prose | — | one regeneration, then sentences dropped |
| assemble | `report.assemble` | all of the above → `Report` | `report[.<12-hex>].json` | — |

| Module | Job |
|---|---|
| `ingest.py` | sha256, precondition checks, resize to the vision ceiling, room crops |
| `extract/` | the four vision passes; `client.py` owns structured outputs, rate-limit retry, failover, and usage capture |
| `extract/providers.py` | the provider registry, chain resolution, and tolerant JSON parsing |
| `extract/backends.py` | the two wire formats: Google's Interactions API, and `/chat/completions` |
| `normalize.py` | `parse_dimension()` — printed strings to millimetres and area |
| `graph.py` | circulation graph: distance, split-plan detection, pass-through rooms |
| `derive.py` | the section 2 derived fields |
| `scoring/` | signals, coverage gate, five categories, overall band, household fit |
| `narrative.py` + `validate.py` | prose generation and the numeric-provenance gate |
| `evalharness.py` | section 6 metrics; `eval/labels/` holds the corpus |

## Ingest preconditions

Checked against the **original** pixel dimensions, before any model call. A
900px scan rejected here costs nothing; the same scan discovered after four
vision passes costs real money.

| Check | Threshold | Result |
|---|---|---|
| Long edge | `< 1200 px` | **reject** `resolution_too_low` |
| Long edge | `1200 – 1999 px` | warn `resolution_marginal` |
| Aspect ratio (long ÷ short) | `> 4.0 : 1` | warn `aspect_ratio_extreme` |
| Decodable by Pillow | no | **reject** `unreadable_image` |

A reject raises; a warning is carried into the report and repeated as a
`null_findings` line. Thresholds live in `config.py`, not at the call site.

The working copy is then capped at **2576 px** on the long edge (LANCZOS,
downscale only — upscaling adds no information). That ceiling is a token and
legibility trade, not an API limit: Gemini tiles an image into 768×768 patches
at 258 tokens each, and a full-page read plus a dozen crops has to stay inside a
free-tier daily budget.

## The four vision passes

Three passes is the spec's design — asking for inventory, topology and envelope
in one call drops accuracy sharply. The fourth is the pre-flight screen.

**Pre-flight** answers the spec's "detected text regions: 0" check. Local CV
text detection is unreliable on line art, so a cheap model call does it instead.
It rejects when `is_labelled_floor_plan` is false, **or** when
`visible_text_regions == "none"`.

**Pass A** transcribes the sheet header (level, unit system, printed overall
dimensions, stated total area, north arrow, label legibility) and one row per
space: id, verbatim label, type, dimension text, ceiling note, confidence, and a
bounding box. Transcription, never computation — a partially illegible dimension
comes back `null` rather than as a guess.

**Crop refinement** re-reads every space from its own bbox at 2x
(`CROP_SCALE 2.0`, padded by `CROP_PAD_FRACTION 0.02` so a tight box still
carries surrounding context), capped at the same 2576 px ceiling. Boxes that are
degenerate or resolve to under 8 px are skipped, and a crop call that throws is
swallowed — one bad room must not discard the other twelve. The re-read replaces
the full-page reading (label, dimension text, ceiling note, confidence together)
**only when it comes back strictly more confident**. Boxes are normalised 0–1,
so no scale correction is needed at any image size.

**Pass B** records topology: openings between spaces, exterior entries and their
role, stairs, level changes. **Pass C** records the envelope: exterior walls per
space, openings to the outside, fixtures. Both are handed Pass A's id list as
text, because they have to talk about the same spaces A named. The calls stay
separate and each schema stays narrow; only the id vocabulary is shared.

## Cache and reproducibility

The key is `sha256` of the **file bytes**. Artifacts land in
`.fpa-cache/<sha>/` (override with `--cache-dir` or `FPA_CACHE_DIR`):

```
.fpa-cache/<sha>/
  image.json            ingest_findings.json
  preflight.json        pass_a.json  pass_b.json  pass_c.json
  report.json           report.<12-hex>.json     # one per household profile
```

Things this buys, and things to know about it:

- Each pass is written as it completes, so a failure in pass C does not discard
  the inventory and topology you already paid for.
- The report lookup happens **before** the API client is constructed, so a cache
  hit costs no credentials at all.
- Reports are keyed by profile too — `report.<first 12 hex of sha256 of the
  sorted profile JSON>` — so changing the profile cannot return a stale fit.
- A cached extraction skips pre-flight along with everything else; the gate is
  a cost control, not a per-run assertion.
- A truncated or schema-stale artifact reads as a **miss**, not a crash.
- `rescore <sha>` re-enters the pipeline at the normalizer using cached
  `pass_a/b/c` + `image`, accepts a sha prefix, and needs no key at all with
  `--no-narrative`.

---

# Concepts

The vocabulary the rest of this document uses. All of it is closed — an
off-spec value fails at parse time rather than flowing into scoring and
producing a plausible-looking wrong number (`schemas.py`).

**Space and id.** Pass A owns the id vocabulary. Openings from Pass B that name
an id A never issued are dropped rather than inventing a node, as are
self-loops.

**Type** — one of 22: `bedroom bathroom toilet kitchen dining living
reception closet storage pantry laundry foyer hall stair garage porch terrace
balcony utility office unlabelled other`. A room with no printed label is
`unlabelled` with `label_verbatim: null`.

Four of those exist because an Iranian plan draws them separately and the
scoring rules below need them apart: `reception` (پذیرایی) beside `living`
(نشیمن), `toilet` (سرویس بهداشتی) beside `bathroom` (حمام), `storage` (انباری)
beside `closet` (کمد), and `balcony` (بالکن) beside `terrace`. Note that the
Persian «هال» maps to `living`, not to `hall` — a circulation corridor is
«راهرو». The full label→type table lives in `fa.PERSIAN_LABELS` and is injected
into the Pass A prompt, so the model and the scorer classify a label the same
way.

**Zone** — the grouping most signals reason about:

| Zone | Types |
|---|---|
| private | bedroom, bathroom, toilet, closet |
| social | living, dining, kitchen, reception |
| service | laundry, garage, utility, pantry, storage |
| circulation | foyer, hall, stair |

`office`, `porch`, `terrace`, `balcony`, `unlabelled` and `other` deliberately
have **no** zone — they come out as `zone: null` and are invisible to zone-based
signals.

**Habitable** — `bedroom, kitchen, dining, living, reception, office`. This set
is the denominator of all three daylight ratios.

**Opening kinds** — `swing_door sliding_door pocket_door cased_opening
open_boundary exterior_door`. Two subsets matter:

- *traversable* (all six) build the circulation graph;
- *doored* (`swing_door`, `sliding_door`, `pocket_door`, `exterior_door`) are
  what counts as "a door" for privacy signals and for a space's `has_door`.

`open_boundary` means two zones flow together with no drawn wall — that is what
makes a kitchen/dining/living zone read as one space. It connects the graph but
is never a door.

**Circulation graph** — undirected, unweighted, one hop per opening, built over
Pass A's ids. Every query returns `None` rather than a number when the answer is
genuinely unknown: a disconnected pair is not distance zero.

**Master / primary bedroom** — a label containing «مستر», «اصلی», «والدین»,
"master", "primary" or "principal" wins; failing that, the largest bedroom by
*printed* area; failing that, `None`. Every privacy signal keys off this, so
guessing here would propagate widely — a `None` sends three of the seven privacy
signals unresolved.

**Split plan** — `passes_through_social(a, b)`: delete every social space from
the graph and ask whether a route survives. If none does, every route must have
crossed one. Returns `None` when the two were never connected at all, which is
unknown rather than split.

**Pass-through room** — a non-circulation space in the interior of the shortest
path between two others. These are the rooms you walk *through* to get
somewhere else, which is what makes a bedroom feel like a corridor.

**Dead-end corridor** — a circulation space with exactly one non-circulation
neighbour, where that neighbour has degree 1: a corridor whose whole job is
reaching one room.

**Open social zone** — a connected component of social spaces joined *only* by
`open_boundary` edges, of size ≥ 2.

**Convertible room** — has a door **and** ≥ 1 exterior opening **and** a printed
area ≥ **7.0 m²** **and** is not currently a bedroom.

**Guest route** (مسیر مهمان) — the shortest path from the front entry to the
`reception` (or, failing one, the `living`). Whether it crosses a `private`
space is the حریم question, and it is scored under privacy.

**Serving path** (`signals.serving_path`) — the shortest kitchen→reception
route, described by hop count, whether it crosses a private space, and whether
*every* opening along it is an `open_boundary` or `cased_opening`. That last
flag is why آشپزخانه → ناهارخوری → هال → پذیرایی scores as one continuous space
rather than as three hops of corridor.

**`source: "printed" | "absent"`** — the only two dimension provenances.
"absent" covers both "nothing was printed" and "something was printed but could
not be parsed"; only the second is recorded as a parse failure.

**Resolved vs. false.** A signal that answers "no" is *resolved* and counts
toward coverage. A signal whose inputs were never extracted is *unresolved*,
contributes no delta, and counts against coverage. Conflating the two is exactly
what the coverage gate exists to prevent.

**Null is a finding.** Every gap — no north arrow, no printed total area, an
unlabelled room, an undimensioned bathroom, a gated-out category — becomes an
explicit line in `null_findings`, not a silent omission.

---

# Rates and how they are calculated

All of these are computed in `derive.py`, in code, from the three passes. They
are the actual scoring inputs.

One rule applies to every one of them: the ratio is `round(numerator /
denominator, 3)`, and it is **`null` — never `0.0` — when the denominator is
empty**. Each null also records a human-readable reason in
`derived.null_reasons`, which the coverage gate and the report both read.

| Rate | Numerator | Denominator |
|---|---|---|
| `daylit_ratio` | habitable spaces with `exterior_opening_count > 0` | habitable spaces |
| `dual_aspect_ratio` | habitable spaces with openings on ≥ 2 distinct walls | habitable spaces |
| `south_facing_ratio` | habitable spaces with an opening on the southern wall | habitable spaces |
| `dimension_coverage` | spaces with `source == "printed"` | all spaces |
| `storage_per_bedroom` | closets + `wardrobe` fixtures + pantries + انباری | bedrooms |
| `circulation_ratio` | spaces whose zone is `circulation` | all spaces |
| `bedroom_area_spread` | largest printed bedroom area | smallest printed bedroom area |
| bathrooms per bedroom | حمام count + ½ × سرویس count | bedroom count *(computed inside the adaptability signal)* |

Three things worth being explicit about:

- **`circulation_ratio` counts spaces, not floor area.** A raster plan gives no
  reliable area for a corridor, and most corridors carry no printed dimension at
  all. The spec's "circulation spaces ÷ total spaces" is read literally.
- **`exterior_opening_count` sums the `count` field** across a space's openings,
  while dual-aspect counts *distinct walls*. Three windows on one wall is a
  daylit room but not a dual-aspect one.
- **Areas come from the rounded millimetres.** `3759 × 3962 → 14.89 m²`, not
  14.90 from full precision — which is what the spec's own worked example says.

## The dimension normalizer

`parse_dimension()` turns a printed string into millimetres and area. No model
is involved, and a golden test pins the format table.

```sh
fpa parse-dim "۳٫۵۰ در ۴٫۲۰ متر" "۳۵۰ × ۴۲۰" "۱۸ متر مربع" "نامفهوم"
```

```
'۳٫۵۰ در ۴٫۲۰ متر' ← عرض=3500mm طول=4200mm مساحت=14.7m² منبع=printed
'۳۵۰ × ۴۲۰'        ← عرض=3500mm طول=4200mm مساحت=14.7m² منبع=printed
'۱۸ متر مربع'      ← مساحت=18.0m² منبع=printed
'نامفهوم'          ← خوانده نشد (قالب ابعاد 'نامفهوم' شناخته نشد)
```

What it handles:

- **Persian and Arabic digits** (`۰۱۲۳۴۵۶۷۸۹`, `٠١٢٣٤٥٦٧٨٩`), the Persian
  decimal `٫` and thousands `٬`, and `در` as a separator alongside `x × *`.
- Persian unit tokens `متر سانتی‌متر سانتیمتر میلی‌متر میلیمتر م.م س.م م`, with
  the ZWNJ inside them normalised away, plus the Latin
  `mm cm m ft in metres meters millimetres millimeters feet inches`.
- **A printed متراژ is kept as an area, not read as a width.** `«۱۸ متر مربع»`,
  `«مساحت: ۲۲ مترمربع»` and `«14.7 sqm»` yield `area_sqm` with both sides
  `null` — Iranian plans often print a room's area instead of its two sides, and
  reading 18 as a width would put an 18-metre wall in the data.
- Feet and inches in the forms `12'-4"`, `12' 4"`, `12'`, `18"`, `12.33'`;
  metric as `3.75 x 4.0 m`, `3750 × 4000`.
- Typographic noise: primes and curly quotes, `× ✕ ✖`, en/em dashes and minus,
  non-breaking spaces, RTL/LTR marks, parentheticals, and the hedges
  `approx / about / circa / ca. / حدود / تقریباً / ~ / ± / ≈`.
- A unit written once at the end applies to both components — `3.75 x 4.0 m` is
  two metric numbers, not one.
- **A bare unitless number is read by magnitude**: below 100 it is refused, from
  100 to 999 it is centimetres (`۳۵۰ × ۴۲۰` → 3.5 × 4.2 m — no room is 350 mm
  across), and from 1000 up it is millimetres.
- **A bare decimal from 1 to 30 is metres**, and one such component fixes the
  unit for the whole string: `«۴٫۲۰ × ۳٫۵۰»` and `«۲٫۵ × ۳»` both parse as
  metres.
- **A single component is real data with no area**: `12' 4"` returns
  `width_mm=3759`, `length_mm=null`, `area_sqm=null`, `source="printed"`. Only a
  string with an `x` separator yields two dimensions.
- More than two components, a zero or negative value, or anything unrecognised →
  `source: "absent"`, all values `null`, and a line in
  `meta.dimension_parse_failures`. That accumulated list is the OCR quality
  metric; a `dimension_text` of `null` is a genuine absence and is *not* logged
  as a failure.

---

# Scoring: thresholds and categories

Each of the five categories starts at a **base of 65**, applies signed deltas
from its signals, and is **clamped to 30–95** — never 0 or 100, because a raster
plan is not evidence for either extreme. The result is rounded to one decimal.

## The coverage gate runs first

For each category: `coverage = resolved signals ÷ total signals`. If coverage is
**below 0.60**, the category returns

```json
{ "score": null, "status": "insufficient_data", "coverage": 0.5, "capped_at": null }
```

with every signal still listed so you can see which ones were missing. A partial
report that admits its gaps beats a complete one that invents them.

Because the denominator is a fact about the code rather than a comment, the gate
is concrete:

| Category | Signals | Minimum resolved to score |
|---|---|---|
| natural_light | 7 | 5 |
| space_efficiency | 6 | 4 |
| privacy | 7 | 5 |
| layout_flow | 8 | 5 |
| adaptability | 6 | 4 |

The minimum is the first count that clears 0.60, not 60% rounded: 4 of 7 is
0.571 and 4 of 8 is 0.5, so both fall short.

## Natural light

| Signal | Condition | Δ |
|---|---|---|
| `daylit_ratio` | ≥ 0.9 | **+12** |
| | 0.7 – 0.89 | **+5** |
| | 0.5 – 0.69 | 0 |
| | < 0.5 | **−15** |
| `dual_aspect_ratio` | ≥ 0.4 | **+8** |
| `south_facing_ratio` | ≥ 0.5 of habitable rooms open south | **+8** |
| | 0 < r < 0.5 | 0 |
| | none open south | **−8** |
| `windowless_bathrooms` | each حمام **or** سرویس with no exterior opening | **−4**, floored at **−8** |
| `windowless_kitchen` | any kitchen with no exterior opening | **−10** |
| `open_social_zone_two_walls` | the open social zone draws light from ≥ 2 walls | **+6** |
| `bedrooms_without_exterior_opening` | each such bedroom | **−8** *(no floor)* |

The three room-count signals resolve to `0` when the level simply has no
bathroom / kitchen / bedroom, and go **unresolved** when the rooms exist but
Pass C returned no envelope data for any of them.

`south_facing_ratio` is the واحد شمالی/جنوبی question — winter sun in Iran comes
from the south, and it is the first thing a buyer asks. It leans entirely on the
orientation assumption, so when no north arrow was drawn, the report says so on
the same page.

## Space efficiency

| Signal | Condition | Δ |
|---|---|---|
| `circulation_ratio` | ≤ 0.15 | **+8** |
| | 0.16 – 0.29 | 0 |
| | ≥ 0.30 | **−10** |
| `smallest_bedroom_area` | ≥ 11 m² (120 sq ft) | **+6** |
| | 8.5 – 10.99 m² | 0 |
| | < 8.5 m² (92 sq ft) | **−10** |
| `bedroom_area_spread` | largest ÷ smallest > 1.5 | **−6** |
| `storage_per_bedroom` | ≥ 1.0 | **+8** |
| | 0.5 – 0.99 | 0 |
| | < 0.5 | **−8** |
| `dead_end_corridors` | each corridor serving one room | **−5** |
| `dimension_coverage` | < 0.5 | Δ 0, **caps the score at 75** |

The cap is applied *after* the clamp and surfaces as `capped_at: 75.0`. When a
score shows a cap, it is not base + deltas.

## Privacy

| Signal | Condition | Δ |
|---|---|---|
| `split_plan` | every route from master to every other bedroom crosses a social space | **+15** |
| `master_to_nearest_bedroom_distance` | ≥ 3 hops | **+8** |
| | = 2 hops | 0 |
| | = 1 hop | **−10** |
| `bathroom_door_onto_social` | each حمام/سرویس **door** onto living/dining/reception | **−8** |
| `bedroom_door_onto_social` | each bedroom **door** onto living/dining/reception | **−6** |
| `entry_sightline_to_private` | front entry has an unclosable opening onto a private space | **−8** |
| `guest_route_privacy` | entry→پذیرایی without crossing a private space | **+10** |
| | it crosses one | **−12** |
| `master_ensuite` | a حمام or سرویس opens off the master alone | **+6** |

Every privacy finding carries the caveat that **acoustic privacy is not
assessable from a drawing** — performance depends on door and wall
construction, and none of that is drawn.

## Layout flow

| Signal | Condition | Δ |
|---|---|---|
| `kitchen_to_dining` | joined by `open_boundary` or `cased_opening` | **+10** |
| | otherwise, distance ≥ 3 | **−10** |
| | otherwise | 0 |
| `kitchen_serves_reception` | ≤ 2 hops to the پذیرایی, no private space crossed | **+8** |
| | further, but every opening on the route is open | **+5** |
| | the route crosses a private space | **−8** |
| | otherwise | **−6** |
| `entry_buffered` | the front entry space is circulation (foyer/hall) | **+8** |
| `entry_opens_into_living` | the front entry space is the نشیمن **or** the پذیرایی | **−10** |
| `service_entry_to_kitchen` | garage or service entry ≤ 2 hops from a kitchen | **+8** |
| `shared_bathroom_reachable` | some حمام/سرویس is reachable without crossing a bedroom | **+6** |
| | no bathroom is | **−12** |
| `bedroom_pass_through_rooms` | each bedroom reached through another room | **−6** |
| `laundry_placement` | laundry beside the bedrooms or the service entry | **+4** |

## Adaptability

| Signal | Condition | Δ |
|---|---|---|
| `convertible_rooms` | ≥ 2 | **+12** |
| | = 1 | **+5** |
| | = 0 | **−12** |
| `bathrooms_per_bedroom` | ≥ 0.75 | **+6** |
| | 0.35 – 0.74 | 0 |
| | ≤ 0.34 | **−8** |
| `open_social_zone` | ≥ 2 social spaces joined by `open_boundary` | **+6** |
| `reception_and_living_separate` | the plan draws both a پذیرایی and a نشیمن | **+6** |
| `covered_outdoor_space` | a porch, terrace or بالکن ≥ 6 m² | **+6** |
| `bedroom_count` | ≥ 3 | **+5** |

`bathrooms_per_bedroom` counts a سرویس بهداشتی as **half** a bathroom: a
separate toilet serves a guest but does not replace a حمام, so neither ignoring
it nor counting it whole is right. The outdoor threshold is 6 m² rather than the
spec's 12, because an apartment بالکن is usable well below that.

## Overall livability

The **unweighted mean of the categories that actually scored**. Gated-out
categories are excluded from the mean, not counted as zero — treating "we could
not tell" as "bad" is exactly the invention the gate exists to prevent. When all
five are gated, `overall.score` is `null`. `categories_used` names the ones that
fed the mean.

| Range | Band |
|---|---|
| ≥ 82 | قوی |
| 68 – 81 | خوب |
| 55 – 67 | متوسط |
| < 55 | ضعیف |

## Reading a score backwards

The `signals` array is the audit trail: `65 + Σ (resolved deltas)`, clamped to
30–95, then capped, reproduces the category score. Taking the shipped test
fixture (`tests/fixtures/synthetic_plan.py`) and stripping every exterior
opening from it — a plan where Pass C found walls but no windows:

```
natural_light   65 − 15 − 8 − 8 − 10 − 24  =  0  →  clamped to 30.0
                     │    │   │    │    └── 3 bedrooms without an exterior opening
                     │    │   │    └─────── windowless kitchen
                     │    │   └──────────── 2 windowless bathrooms, floored at −8
                     │    └──────────────── no habitable room faces south
                     └───────────────────── daylit_ratio 0.0
```

Note that coverage is still 1.0 here: every signal *resolved*, and each answered
"no". That is the distinction the gate exists to hold — this plan scored badly,
it was not un-scoreable. The fixture as shipped scores 79.0 on the same
category, which `test_golden_scores` pins.

## Where the implementation had to decide

These are judgement calls the spec did not settle, not spec text:

- **`entry_sightline_to_private` is a proxy.** A drawing gives no true sightline,
  so the signal fires when the front entry connects to a private-zone space
  through an `open_boundary` or `cased_opening` — an opening with nothing that
  closes.
- **`master_ensuite` requires exclusivity.** The bathroom's *only* graph
  neighbour must be the master; a bathroom reachable from both the master and a
  hall is a shared bathroom.
- **Pass-through rooms are measured from an anchor**, not between arbitrary
  pairs: the front entry, else the first circulation space, else the first
  social space.
- **`convertible_rooms` goes unresolved rather than 0** when there is no
  topology at all, or no printed areas at all. "No convertible rooms" is never
  inferred from absence of evidence.
- **`bathrooms_per_bedroom` is a count ratio**, unaffected by area, and it goes
  unresolved when there are no bedrooms rather than dividing by zero.

---

# Household fit

`--profile` re-scores the same five categories against a household, and adds
sub-scores that only exist when the household asked for them.

```json
{
  "adults": 2,
  "children": [{ "age_band": "0-8" }],
  "works_from_home": "sometimes | always | never",
  "cooking": "daily | occasional | rare",
  "hosts_overnight": "often | rarely | never",
  "hosts_guests": "often | sometimes | rarely",
  "step_free_required": false,
  "aging_in_place": false
}
```

`hosts_guests` is مهمان‌داری — hosting that does not involve an overnight stay,
which is the common case in an Iranian household and asks different things of a
plan than a guest bedroom does.

Three examples ship: `profiles/example.json` (couple, young child, cooks daily,
hosts often), `profiles/accessible.json` (step-free and aging in place), and
`profiles/khanevar-irani.json` (two children, works from home, cooks daily,
hosts guests weekly). Defaults are `adults: 1`, no children, `never`,
`occasional`, `never`, `sometimes`, `false`, `false`.

## Weights

Five flags are derived from the profile: `children_present` (any child at all),
`wfh_always` (`works_from_home == "always"`), `hosts_often`, `guests_often`
(`hosts_guests == "often"`), and `step_free_required`.

| Flag | Natural light | Space eff. | Privacy | Layout flow | Adaptability |
|---|---|---|---|---|---|
| default | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| children_present | 0.8 | 1.2 | 1.0 | 1.3 | 1.1 |
| wfh_always | 1.3 | 1.0 | 1.4 | 0.9 | 1.2 |
| hosts_often | 0.9 | 1.1 | 1.2 | 1.3 | 1.2 |
| guests_often | 1.0 | 1.0 | 1.15 | 1.15 | 1.0 |
| step_free_required | 0.8 | 1.0 | 0.8 | 1.5 | 1.0 |

`guests_often` is deliberately the mildest row in the table. It can combine with
`hosts_often`, and a test sweeps every flag combination against the 30–95
category clamp to prove the pair cannot multiply their way past the ±15
divergence guard below.

**Active flags multiply.** Children plus WFH-always gives natural light
`0.8 × 1.3 = 1.04` and layout flow `1.3 × 0.9 = 1.17`. Results are rounded to 4
decimals and reported verbatim in `household_fit.weights`.

Note the asymmetry, because it surprises people: `cooking: "daily"`,
`works_from_home: "sometimes"` and `aging_in_place` unlock a sub-score but
change **no** weight. `adults`, and any `age_band` other than `0-8`, affect
nothing except how many bedrooms guest capacity considers spare.

## The fit score

A weighted mean of the same five category scores, over the categories that
scored. It introduces no new evidence, which is why it cannot legitimately land
far from the general score:

> if `|fit − overall| > 15`, the fit is **clamped** to exactly ±15 and
> `rule_conflict` explains it, naming the heaviest-weighted category.

The fit score is banded with the same table as overall livability.

## Sub-scores

Each is its own 0–100 rule set, surfaced only when its flag is on.

| Sub-score | Shown when | Rules |
|---|---|---|
| `child_safety` | a child in band `0-8` | stairs present −20, level changes −10 each, an outdoor space at a level change −10, a child bedroom ≥ 4 hops from the master −8 |
| `work_from_home` | `works_from_home ≠ never` | a convertible room with a door **and** a window +25, with a door but no window +10, no candidate −20; best candidate reachable only through an exterior door −15 |
| `kitchen_and_daily_meals` | `cooking == "daily"` | kitchen ≥ 12 m² +10, island +8, an آبدارخانه **or** انباری +10, open to dining +8, no exterior opening −12; no kitchen drawn at all scores **0** |
| `guest_capacity` | `hosts_overnight == "often"` | a spare bedroom +20, a second حمام/سرویس +15, a spare bedroom in the opposite wing from the master +8 |
| `guest_hosting` | `hosts_guests == "often"` | a پذیرایی separate from the نشیمن +15, its area ≥ 20 m² +10, a سرویس reachable from it without crossing a bedroom +12, a kitchen that can serve it +10, the guest route crossing a private space −15 |
| `step_free_access` | `step_free_required` **or** `aging_in_place` | any internal stair −25, all habitable spaces on one level +15, each stepped entry −10 |

"Spare" bedrooms are those beyond the master plus one per child.

**Each set is normalised against the range its own rules could reach on this
plan**, rather than starting from a fixed base:
`100 × (points − worst) ÷ (best − worst)`, clamped to 0–100, and 50.0 when that
span is empty. This matters for the priority list: with a fixed base, a rule set
whose bonuses cannot reach 100 always looks like a problem, and a plan with
nothing wrong on that axis outranks a plan with a real fault somewhere else.

Caveats are attached automatically and always survive to the report: door widths
and turning clearances for step-free, acoustic performance for guest privacy,
whether a level change is guarded, whether a second bathroom is a full bath,
mechanical extraction for a windowless kitchen, power and data in a work space.

## Priority ordering

```
priority = weight(category) × (100 − score) × severity
```

`severity` is **1.0** for a category and **1.25** for a sub-score — the
household said that axis matters to them, so a profile-specific finding outranks
a general one at an equal gap. Sub-scores are ranked under the category named in
`SUBSCORE_CATEGORY` (child safety, kitchen and step-free under layout flow; work
from home and guest capacity under adaptability; guest hosting under privacy).
Gated categories are excluded.
The top 3 are reported.

The text of a priority is drawn from a sub-score's `concerns`, never its
`findings`, so a priority line never reports good news; for a category it is the
most negative resolved signal's note.

---

# Outputs

## The report JSON

`--format json` emits `Report.model_dump()` with `indent=2` and sorted keys.
Top level:

| Field | Type | Notes |
|---|---|---|
| `sha256` | str | the cache key: sha256 of the file bytes |
| `image` | `ImageMeta` | see below |
| `ingest_findings` | `IngestFinding[]` | warnings only; a reject never produces a report |
| `plan` | `PlanInfo` | Pass A's sheet-level read, verbatim |
| `derived` | `Derived` | every rate, id list and per-space row |
| `categories` | `CategoryScore[]` | five entries, always all five |
| `overall` | `OverallScore` | mean, band, which categories fed it |
| `household_fit` | `HouseholdFit \| null` | `null` without `--profile` |
| `null_findings` | `str[]` | what the drawing does not tell us |
| `narrative` | `str \| null` | `null` under `--no-narrative` |
| `narrative_validation` | `object \| null` | `null` under `--no-narrative` |
| `meta` | `RunMeta` | cost, latency, parse failures, orientation |

**`image`** — `sha256`, `original_width`, `original_height`, `working_width`,
`working_height`, `long_edge_px`, `aspect_ratio`. Original and working differ
whenever the image was downscaled to the 2576 px ceiling. `long_edge_px` and
`aspect_ratio` describe the **original**, because that is what the preconditions
judged.

**`ingest_findings`** — `code`, `severity` (`"warn"` here by construction),
`message`. Each is repeated as a `null_findings` line.

**`plan`** — `level`, `unit_system`, `printed_overall_dimensions[]`,
`stated_total_area: {text, value_sqm}`, `north_arrow_present`,
`label_legibility`.

**`derived`** — `spaces[]` plus the aggregates:

- `spaces[]` (`SpaceDerived`): `id`, `label_verbatim`, `type`, `zone`,
  `dimension {width_mm, length_mm, area_sqm, source}`, `exterior_walls[]`,
  `exterior_opening_count`, `exterior_opening_walls[]`, `fixtures[]`,
  `has_door`, `is_habitable`.
- rates: `daylit_ratio`, `dual_aspect_ratio`, `south_facing_ratio`,
  `dimension_coverage`, `storage_per_bedroom`, `circulation_ratio`,
  `bedroom_area_spread` — each `null` when its denominator was empty.
- ids: `habitable_ids`, `bedroom_ids`, `bathroom_ids`, `toilet_ids`,
  `reception_ids`, `convertible_room_ids`, `open_social_group_ids`,
  `dead_end_corridor_ids`, `master_id`.
- areas: `smallest_bedroom_sqm`, `largest_bedroom_sqm`.
- `null_reasons`: a map from a null field's name to why it is null. This is the
  field to read first when a score is missing.

**`categories[]`** (`CategoryScore`): `category`, `score | null`, `status`
(`"scored"` or `"insufficient_data"`), `coverage`, `capped_at | null`, and
`signals[]`. Each `SignalResult` carries `name`, `value`, `resolved`, `delta`
and `note`; `delta` is forced to `0.0` for anything unresolved, so summing the
array is always safe.

**`overall`** (`OverallScore`): `score | null`, `band | null`,
`categories_used[]`.

**`household_fit`** (`HouseholdFit`): `score`, `band`, `weights` (the five
resolved multipliers), `sub_scores[]`, `priorities[]`, `rule_conflict | null`.

- `SubScore`: `name`, `score`, `findings[]`, `concerns[]`, `caveats[]`. Note
  that `findings` is the good news **followed by** the concerns, while
  `concerns` is the negatives alone — the priority list reads `concerns`.
- `PriorityFinding`: `rank`, `source` (a category or sub-score name),
  `priority` (the raw product, for auditing the ordering), `text`.

**`narrative_validation`** — `ok`, `rejected_sentences[{sentence, numbers}]`,
`unverifiable_assertions[]`, `unaddressed_null_findings[]`,
`allowed_number_count`.

**`meta`** (`RunMeta`):

- `passes[]` (`PassMeta`): `name`, `model`, `latency_s`, `input_tokens`,
  `output_tokens`, `cache_read_tokens`, `thinking_tokens` — one row per model
  call, including every `pass_a_refine::<space id>` and each narrative attempt.
  `model` is what actually served the call, which is how you tell that a chained
  run spanned two vendors.
- `dimension_parse_failures[]` — `"<space id>: <reason>"`, the OCR quality
  metric.
- `total_latency_s`, and `orientation_assumption` — one sentence stating whether
  a north arrow was found or the top of the sheet was assumed to be north.

`meta.passes` records **this run's** calls, not the ones that produced the data:
on a `rescore --no-narrative` it is empty, and on a cache hit the whole report
comes back as it was written.

## The text report

`--format text` (the default) renders, in this order:

1. `امتیاز کلی زیست‌پذیری: <score> (<band>)` — or a plain sentence when every
   category was gated out.
2. `تصویر: ضلع بزرگ <long edge> پیکسل · sha <first 12>`
3. **دسته‌ها** — score, coverage as a percentage, and `[سقف‌خورده در ۷۵]` where
   it applies. A gated category prints `— داده‌ی ناکافی (پوشش ۵۰٪)`.
4. **تناسب با خانوار** (only with `--profile`) — weighted score and band, a `⚠`
   line if `rule_conflict` fired, then each sub-score with `·` findings and `!`
   caveats, then the numbered priorities.
5. **آنچه نقشه به ما نمی‌گوید** — every `null_findings` line.
6. **یافته‌ها** — the narrative.
7. **اعتبارسنج** — only the sentences that were dropped, with the unsupported
   numbers named.
8. **هزینه و زمان** — one row per pass, then a total. Omitted when no calls
   were made this run.
9. **ابعادی که خوانده نشد**, if any.
10. The orientation assumption, always last.

Numbers are rendered in Persian digits; the sha prefix and model ids are left in
Latin so they stay copy-pasteable. There is no fixed-width column layout — a
Persian glyph's display width is not its character count, so padding would skew
every column.

## Things to know when reading a report

**A `null` score is a refusal, not a bug.** Coverage fell below 0.60; the
matching `null_findings` line names exactly which signals went unresolved, and
`derived.null_reasons` says why.

**`capped_at` means the number is not base + deltas.** Fewer than half the
spaces carried a printed dimension, so space efficiency was held at 75 no matter
what the deltas summed to.

**Only one of the validator's three checks is enforced.** Sentences with
unsupported numbers are regenerated once and then *dropped* from the prose.
`unverifiable_assertions` (ventilation, insulation, acoustics, construction,
legal status asserted rather than actioned) and `unaddressed_null_findings`
(gaps the narrative never mentioned) are reported and left in — and the text
renderer does not print them, so read them in the JSON. `ok: false` still ships
a report; a report one sentence short beats one with an invented dimension.

**The narrative never saw the image.** It is passed the payload and only the
payload — enforced by the function signature, not by convention.

**Two things make a rerun differ.** A cache *miss* (model calls are not
deterministic), and a mid-run provider switch when a quota runs out. Pin
`--provider` for anything comparative.

**Exit codes**: `0` success · `2` ingest or pre-flight rejection, or no cached
extraction for a `rescore` sha · `3` missing credentials or an unknown provider.

---

## Things worth knowing

**The cache is what makes reproducibility true.** "Same bytes → same report" holds
*through* the sha256 cache. Model calls are not deterministic, so a cache miss on
the same image can produce a different report. That residual is what the eval
harness measures as score stability (target σ < 2 points across 3 runs).

**A chained run is not one model's opinion.** With several keys set, a plan can
be inventoried by one vendor and have its topology read by another, because the
chain advances mid-run when a quota runs out. The report is still coherent —
everything downstream of extraction is deterministic code — but the residual the
eval harness measures gets much larger, which is why `--provider` exists.

**A null is a finding, not an omission.** Undimensioned rooms, missing north
arrows, unlabelled spaces, and gated-out categories all appear as explicit report
lines. The coverage gate returns `null` with a reason rather than a number when
fewer than 60% of a category's signals resolved.

**The narrative model never sees the image.** It is passed JSON and only JSON —
enforced by the function signature, not by convention. Every number it writes is
checked against the payload; unsupported sentences trigger one regeneration and
are then dropped.

**`max_output_tokens` is a combined thinking and output budget.** A high-effort
pass on a busy plan spends most of `config.MAX_TOKENS` thinking, so a truncated
pass raises a clear ceiling error rather than a JSON parse failure. The per-pass
`think` column in the cost table is how you tell whether the budget is tight.

**Orientation is an assumption unless a north arrow was found.** Walls are
recorded relative to the image with the top taken as north, and every report
states which of those two situations it is in.

## Departures from the spec

Places where the spec did not settle something, and what was done:

1. **Pass A carries a `bbox` per space.** The spec's own tiling strategy ("crop
   each detected room region at 2x") needs coordinates, and the published Pass A
   schema has none. A refinement sub-pass re-reads each crop and overwrites the
   full-page reading only when it comes back more confident.
2. **Passes B and C receive Pass A's id list as text.** They have to refer to the
   same spaces A named. The calls stay separate and each schema stays narrow;
   only the id vocabulary is shared.
3. **"Detected text regions: 0" is answered by a pre-flight model call.** Local
   CV text detection is unreliable on line-art plans. The model is configurable
   (`FPA_PREFLIGHT_MODEL=gemini-3.5-flash-lite` is the cheap setting).
4. **A fit score diverging by more than 15 points is clamped and flagged.** The
   spec says such a divergence is "a rule conflict, not an insight" but not what
   to emit. Worth noting: with the spec's own weight table and the 30–95 clamp,
   the worst achievable divergence is about 11.6 points, so this guard cannot
   currently fire — `test_spec_weight_table_cannot_trip_the_divergence_guard`
   pins that, and will fail if the weights are ever made more extreme.
5. **Six space types have no zone.** The spec's zone map covers 16 of the 22
   types; `office`, `porch`, `terrace`, `balcony`, `unlabelled` and `other` are
   left with `zone: null` rather than being forced into a bucket. `office` is
   still habitable, so it counts toward the daylight ratios.
6. **Sub-scores are normalised against their own reachable range**, not scored
   from a fixed base. A rule set whose bonuses cannot reach 100 would otherwise
   always look like a problem and outrank a real fault elsewhere in the
   priority list.
7. **Three signals are proxies for things a drawing cannot show**: the entry
   sightline (an opening with nothing that closes onto a private space), the
   ensuite (a bathroom whose only neighbour is the master), and pass-through
   rooms (measured from a single entry anchor).
8. **`circulation_ratio` counts spaces, not floor area**, because corridors are
   the spaces least likely to carry a printed dimension.
9. **The middle bands are explicit.** The spec's tables name only the conditions
   that move a score; each of those signals also has a resolved, Δ-0 middle case
   here, so "we checked and it was unremarkable" is distinguishable from "we
   could not check" in the coverage count.

10. **The Iranian departures.** The spec is locale-neutral; this
    implementation is not. Four space types were added (`reception`, `toilet`,
    `storage`, `balcony`), because an Iranian plan draws those separately and
    collapsing them loses a real distinction. Four signals were added
    (`south_facing_ratio`, `guest_route_privacy`, `kitchen_serves_reception`,
    `reception_and_living_separate`) and one household sub-score
    (`guest_hosting`, with its `hosts_guests` profile field and `guests_often`
    weight row). `bathrooms_per_bedroom` counts a توالت as half a bathroom, and
    the covered-outdoor threshold dropped from 12 m² to 6. The normalizer gained
    Persian digits, Persian units, «در», and the printed-متراژ form. All
    user-facing output is Persian. Each of these is documented next to the rule
    it changes, and the spec file carries a pointer here.

The eval harness lives at `floorplan_analysis/evalharness.py` rather than
`eval/harness.py` so `fpa eval` works from any directory; `eval/` holds the label
corpus.

## Tests

```sh
.venv/bin/pytest
```

488 tests, all offline — no API key needed. Model calls go through a fake client
returning fixture JSON, and the OpenAI-compatible backend through an httpx mock
transport, so the request bodies under test are the ones that would go out. The
suite covers the normalizer format table, graph queries, derived fields, all
five scorers, the coverage gate, household fit, the validator, ingest
thresholds, the full pipeline including cache behaviour, and — for the provider
layer — chain resolution, failover, the JSON-mode negotiation, and the whole
pipeline run end to end against a non-Gemini provider.

Almost everything deterministic starts from `tests/fixtures/synthetic_plan.py`
rather than from an image: two hand-written plans in the shape a perfect
extraction would have returned. They are golden — `test_scoring.py` pins exact
category scores against them, so changing a room there fails tests elsewhere.

| File | What it holds |
|---|---|
| `test_survey_compile.py` | phase 1 — a draft compiles to the passes a plan would have produced |
| `test_survey_wizard.py` | phases 2–3 — the checklist, the four measurement modes, the walk-through order |
| `test_survey_render.py` | phase 4 — Persian shaping, the dissection, the drawn sheet |
| `test_survey_web.py` | phase 6 — the canvas: the map drives the questions, and no correction moves a score |
| `test_survey_drag.py` | the gestures, driven by a real Chrome |
| `test_survey_roundtrip.py` | draft → sheet → vision → report, against a real model |
| `test_tour_photoplan.py` | a flat put back together from what is marked in its photographs, against where the cameras really stood |
| `test_tour.py` | arrows against directions worked out by hand, the three kinds of photograph, who may see what |
| `test_tour_web.py` | the agent's page, the buyer's page and the API |
| `test_tour_browser.py` | the viewer in a real Chrome: an arrow is drawn on the pixel it points at |

Three of those do not always run, and all say so rather than passing quietly.
`test_survey_drag.py` drives Chrome over the DevTools protocol — a pointer
gesture is the one thing `TestClient` cannot exercise — asserting on the draft
fetched over HTTP rather than on pixels, and skipping itself when there is no
browser installed. It needs nothing beyond `websockets`, which the `dev` extra
declares explicitly rather than inheriting from uvicorn by accident. Its third
test is the important one: every room is an `<a>`, so a drag implementation that
swallowed taps would be a bad trade, and a click has to stay a click.

`test_tour_browser.py` drives the same Chrome with WebGL in software. The shader
decides where a pixel of the photograph lands and separate code decides where an
arrow goes, and nothing outside a browser can say whether the two agree; so it
paints a dot into a photograph and reads the colour under the arrow.

`test_survey_roundtrip.py` is the only test that calls a real model, and it is
opt-in with `FPA_ROUNDTRIP=1`. Tests marked `live_provider` keep the ambient
provider keys and chain vars; for everything else `conftest.py` strips them, so
a developer with `GROQ_API_KEY` exported runs the same code path as CI instead
of quietly asserting something different. That has to be a fixture rather than a
module-level `skipif`: skips are evaluated at collection time, before fixtures
run, so a live test would clear its own guard and then have the key pulled out
from under it.

One test in `test_pipeline.py` guards a bug that actually happened rather than a
hypothetical one: a report cached under an older schema used to crash `analyze`
on its way out of the cache, instead of reading as a miss the way every other
artifact does.

`tests/test_persian.py` covers the Iranian path specifically, against a second
fixture (`iranian_plan()`) with Persian labels, metric dimensions, a printed
متراژ, a پذیرایی separate from the نشیمن, a سرویس separate from the حمام, an
انباری and a بالکن: the Persian dimension formats, the label→type distinctions,
the toilet-as-half-a-bathroom ratio, the guest-route and kitchen-serving
signals, the مهمان‌داری sub-score, and the validator's handling of Persian
digits and Persian unverifiable-topic phrasing.
