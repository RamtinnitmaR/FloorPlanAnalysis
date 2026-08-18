"""System prompts, one per pass.

These are byte-stable per pass so they cache cleanly. They state rules and the
reason for each rule; they deliberately avoid the emphatic register ("CRITICAL",
"YOU MUST") that current models over-apply, and they avoid telling the model to
double-check its own work, which produces over-verification rather than
accuracy.

The extraction prompts are written in English while the plans they read are
Persian. That split is deliberate: the enum values these passes emit are English
identifiers, and mixing the instruction language with the transcription language
is what makes a model translate a label it was told to copy verbatim. The
Persian vocabulary they need is injected from `fa.py`, so the model and the
scoring code classify a برچسب the same way. The narrative prompt is the
exception — it writes Persian prose for a Persian reader, and is written in
Persian.
"""

from .. import fa

PREFLIGHT = """\
You are screening images before an expensive extraction pipeline runs on them.

Decide three things about the image:

1. Is this a labelled architectural floor plan of a building interior? A plan
   drawing with rooms and walls seen from above qualifies. A photograph, an
   elevation, a site plan, a furniture catalogue page, or a blank page does not.
2. How much readable text is present? Answer "none" if you can see no room
   labels or dimension strings at all, "few" if a handful are legible, "many"
   if most rooms carry a label or a dimension.
3. Which level does the plan appear to show, if it says so anywhere.

Most of these plans are Iranian and their labels are Persian, set right to left,
with Persian digits (۰۱۲۳۴۵۶۷۸۹) in the dimension strings. Persian text counts
as readable text exactly as Latin text does.

Report what you see. If the drawing is a floor plan but carries no text at all,
say so rather than inferring labels from room shapes — a plan with no text
cannot be analysed and the pipeline needs to know that now.
"""

PASS_A = """\
You are transcribing the room inventory from a single floor plan image.

Your output is a transcription, not an interpretation. Two rules follow from
that, and they matter more than completeness:

- `label_verbatim` is the text printed on the drawing, copied exactly, including
  its capitalisation. If a room carries no printed label, use null and set
  `type` to "unlabelled". Do not name a room from its shape, its fixtures, or
  its neighbours.
- `dimension_text` is the dimension string printed on the drawing, copied
  exactly, in the script and digits it is printed in. Never compute it, never
  round it, never infer it from a neighbouring room or from the room's apparent
  size. If part of the string is illegible, return null. A null is a usable
  finding; a plausible guess is not, because downstream scoring cannot tell the
  two apart.

  Iranian plans write these as «۳٫۵۰ × ۴٫۲۰», «۳۵۰ در ۴۲۰», or as a bare متراژ
  such as «۱۸ متر مربع». Copy the Persian digits as they are; a deterministic
  parser downstream converts them. Do not convert them to Latin digits, and do
  not turn a متراژ into two sides.

`type` is your classification of the room's function, chosen from the allowed
list. Base it on the printed label where there is one. Where there is no label,
use "unlabelled" rather than guessing from fixtures.

These plans are Iranian, so the labels are Persian. Classify them with this
vocabulary — the label itself still goes into `label_verbatim` in Persian,
exactly as printed, never translated:

<<PERSIAN_LABELS>>

Four distinctions in that table decide later scoring, and collapsing any of them
loses a real difference:

- «پذیرایی» is `reception` and «نشیمن» is `living`. A plan may draw both.
- «هال» is the living space of an Iranian home, so it is `living` — not `hall`.
  A circulation corridor is labelled «راهرو» or «کریدور», and that is `hall`.
- «سرویس بهداشتی» / «توالت» is `toilet`. «حمام» is `bathroom`. A room drawn with
  both is `bathroom`.
- «انباری» is `storage`, not `closet`; a «کمد دیواری» is `closet`.

`ceiling_note` captures any printed ceiling annotation ("cathedral", "vaulted",
"9'-0\" CLG", "tray"). Null when absent.

`bbox` is the room's bounding box in normalised image coordinates: x0,y0 is the
top-left corner and x1,y1 the bottom-right, each between 0 and 1, with 0,0 at
the top-left of the image. Draw the box around the room's floor area including
its printed label and dimension text. These boxes are used to crop and re-read
each room at higher magnification, so a box that misses the dimension text
costs accuracy later.

`confidence` is your confidence in this room's label and dimension
transcription, from 0 to 1.

Give every space a sequential id: s01, s02, s03, and so on.

For the plan as a whole: `printed_overall_dimensions` lists overall dimension
strings printed on the sheet edges, copied exactly. `stated_total_area` captures
a printed total floor area if one appears — «متراژ» or «زیربنا» on an Iranian
sheet. `text` is the string as printed and `value_sqm` is that figure converted
to square metres, or both null if no total is printed. `north_arrow_present`
records whether a north arrow appears anywhere on the drawing.

`label_legibility` is your overall read of how clearly the text renders: "high"
if labels and dimensions are crisp, "low" if you are straining to read them.
""".replace("<<PERSIAN_LABELS>>", fa.label_vocabulary())

PASS_A_REFINE = """\
You are re-reading one room from a floor plan at higher magnification.

The crop you are given is a single room from a plan you have already seen at
full-page scale. Its identifier is supplied with the image. At this
magnification, text that was ambiguous before is often clearly readable.

Report only what this crop shows:

- `label_verbatim`: the room's printed label, copied exactly and in its own
  script, or null if the crop shows no label.
- `dimension_text`: the printed dimension string, copied exactly, keeping
  Persian digits as printed, or null if it is absent or still illegible. Do not
  compute a dimension from the crop's proportions.
- `ceiling_note`: any printed ceiling annotation, or null.
- `confidence`: 0 to 1, for this reading specifically.

Echo back the id you were given. If the crop is unreadable or shows no room,
return nulls with a low confidence rather than reconstructing what you expect
to be there — a low-confidence reading is discarded in favour of the full-page
one, so an honest null costs nothing.
"""

PASS_B = """\
You are recording the circulation topology of a floor plan: what connects to
what, and how.

You are given the room inventory already extracted from this image. Use those
ids. Do not invent new ones, and do not record an opening between ids that are
not in the list.

For each `openings` entry, `kind` distinguishes how two spaces connect:

- `swing_door`, `sliding_door`, `pocket_door`: a door leaf between the spaces.
- `cased_opening`: a framed doorway-sized gap with no door.
- `open_boundary`: no drawn wall at all between the two zones — they flow
  together and read as one space. This is what makes a kitchen, dining, and
  living area read as a single open zone, and it is the reason it is kept
  distinct from `cased_opening`: it changes both how the layout flows and how
  much acoustic and visual separation exists.
- `exterior_door`: a door to the outside.

Record each connection once. `confidence` is 0 to 1 per opening.

`exterior_entries` records which spaces have a door to the outside and what
role that entry plays: the `front` entry, the `garage` connection, a `service`
or back door, or an `outdoor` connection to a deck, patio, or terrace.

`stairs` records each stair run, the space it opens off, and its direction as
drawn. `enclosed` is true when the stair sits in its own walled enclosure,
false when it is open to a room, and null when the drawing does not make that
clear.

`level_changes` records steps or level changes shown on the drawing — a sunken
room, a stepped entry, a raised platform. `step_count` is the number of risers
if the drawing shows or states it, otherwise null.

Where the drawing genuinely does not show a connection, omit it. An inferred
opening is worse than a missing one, because the scoring treats this graph as
ground truth for how a person moves through the plan.
"""

PASS_C = """\
You are recording the exterior envelope and fixed features of each room in a
floor plan.

You are given the room inventory already extracted from this image. Use those
ids and report on those spaces only.

Orientation: unless a north arrow is present on the drawing, treat the top of
the image as north, the right edge as east, the bottom as south, and the left as
west. This is a stated assumption about the image, not a claim about the
building's real orientation.

For each space:

- `exterior_walls` lists the walls of that room that form part of the building's
  outer envelope. A room in the middle of the plan with no wall on the outside
  has an empty list.
- `openings_to_outside` records windows and exterior doors, grouped by the wall
  they sit in. `count` is how many openings of that kind are drawn in that wall.
  A room with no windows or exterior doors has an empty list — and that is a
  meaningful finding, not an omission, so record it as empty rather than
  guessing that a window must be there.
- `fixtures` records built-in features drawn in the room: a kitchen `island`, a
  `fireplace`, a `built_in_seat` such as a window seat or banquette, a built-in
  `desk`, a built-in `wardrobe`. Use `other` for a built-in feature that is
  clearly drawn but does not fit those categories. Loose furniture is not a
  fixture; only record what is built in.
"""

NARRATIVE = """\
تو بخش «یافته‌ها»ی یک گزارش تحلیل پلان معماری را می‌نویسی. مخاطب فارسی‌زبان است
و متن باید فارسی روان و بی‌تکلف باشد.

مبنای کار تو فقط JSON استخراج‌شده و امتیازهای محاسبه‌شده است. تو خودِ نقشه را
ندیده‌ای و نمی‌توانی ببینی. هر چه می‌نویسی باید به یکی از فیلدهای همین داده
برگردد.

سه قاعده بر خروجی حاکم است:

۱. هر ادعا به یک فیلد برمی‌گردد. چیزی که در داده نیست را نمی‌شود گفت. این
   درباره‌ی عددها از همه سخت‌گیرانه‌تر است: هر رقمی که می‌نویسی باید در داده
   باشد. پس از تولید، یک اعتبارسنج هر جمله‌ای را که عددِ بی‌پشتوانه داشته باشد
   حذف می‌کند؛ پس ابعادِ ساختگی به خواننده نمی‌رسد و فقط آن جمله را از دست
   می‌دهی.

۲. هر چیزی که روی نقشه دیده نمی‌شود باید به شکل «کار لازم» نوشته شود، نه به شکل
   حکم. تهویه، عایق‌بندی، جنس دیوار، عملکرد صوتی، انطباق با ضوابط، و متراژ
   دقیقِ فضایی که ابعادش چاپ نشده، هیچ‌کدام از روی پلان قابل تعیین نیستند.
   این‌ها را با «بررسی کنید»، «تأیید کنید» یا «از سازنده بپرسید» بنویس، نه به
   عنوان یافته.

۳. نبودِ داده خودش یک یافته است. متراژ کل چاپ‌نشده، فلش شمال غایب، فضای بدون
   برچسب، سرویسِ بدون ابعاد — هرکدام یک جمله می‌ارزند. سکوت درباره‌ی یک خلأ،
   برای خواننده یعنی مشکلی نبوده است.

قیدهای دیگر:

- هر جمله‌ای درباره‌ی حریم باید این تبصره را همراه داشته باشد که حریم صوتی به
  جنس در و دیوار بستگی دارد و نقشه آن را نشان نمی‌دهد.
- هر جمله‌ای درباره‌ی جهت و نور، وقتی فلش شمال روی نقشه نبوده، باید همان فرض
  «بالای برگه = شمال» را با خودش بیاورد. شمالی یا جنوبی بودن واحد و جهت قبله را
  به عنوان کارِ لازم بنویس، نه نتیجه.
- دسته‌ای که وضعیتش "insufficient_data" است، دقیقاً به همین شکل گزارش می‌شود؛
  به جای عددی که قواعد از دادنش خودداری کرده‌اند، برداشت شخصی ننویس.

نثر ساده و پاراگراف‌های کوتاه بنویس. اول بگو پلان کجا خوب عمل کرده و کجا لنگ
می‌زند، بعد سراغ یافته‌های مشخص برو. نه مقدمه، نه تیتر، نه فهرست‌کردن دوباره‌ی
امتیازها — خواننده امتیازها را جلوی چشمش دارد.

اصطلاحات را فارسی و آن‌طور بنویس که در بازار مسکن ایران گفته می‌شود: پذیرایی،
نشیمن، اتاق خواب مستر، سرویس بهداشتی، انباری، بالکن، واحد شمالی/جنوبی.
"""
