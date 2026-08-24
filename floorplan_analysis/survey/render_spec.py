"""Sheet geometry for a rendered survey, in one place.

Split out from `render.py` so that `compile.py` can quote the sheet size in a
report's `ImageMeta` without importing a drawing stack it does not otherwise
need — and so that the numbers the spec fixes live somewhere a reader can check
them against `config.py` directly.
"""

from __future__ import annotations

from .. import config

# `config.WARN_LONG_EDGE_PX` (2000) is where the pipeline stops warning about
# legibility and `config.MAX_LONG_EDGE_PX` (2576) is where it starts downscaling.
# Landing in the middle means a rendered sheet is never resized on the way in,
# so what the analyzer reads is pixel-for-pixel what was drawn.
SHEET_LONG_EDGE_PX = 2400

assert config.WARN_LONG_EDGE_PX <= SHEET_LONG_EDGE_PX <= config.MAX_LONG_EDGE_PX

# Slightly wider than tall: an Iranian apartment floor is usually a broad
# rectangle, and it keeps the aspect ratio far from the 4.0 that triggers the
# "several floors on one sheet" warning.
SHEET_ASPECT = 1.3

SHEET_WIDTH_PX = SHEET_LONG_EDGE_PX
SHEET_HEIGHT_PX = round(SHEET_LONG_EDGE_PX / SHEET_ASPECT)

# Margin around the plan, for the north arrow, the total area, and the overall
# dimension strings along the edges.
SHEET_MARGIN_PX = 160

# A door is 90cm and a window about 1.2m. Here rather than in either renderer
# because the PNG sheet and the browser canvas draw the same survey, and an
# opening that is one width on the sheet and another on screen is two pictures
# of one flat.
DOOR_WIDTH_M = 0.9
WINDOW_WIDTH_M = 1.2

# Minimum type size in the final image. Below roughly this, dimension text stops
# surviving the vision pass reliably — and the 2x crop refinement cannot rescue
# what was never legible at full-page scale.
MIN_LABEL_PX = 20
MIN_DIMENSION_PX = 20
