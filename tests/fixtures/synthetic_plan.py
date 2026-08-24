"""The two hand-written plans the suite scores against, as extractor output.

Every deterministic test starts here rather than from an image: these are the
`PassA`/`PassB`/`PassC` a perfect extraction would have produced, so derivation,
the graph, all five scorers and household fit can be tested with no model, no
network and no fixture JSON to keep in sync.

`plan()` is a 14-space imperial house — the one the README's golden scores are
quoted from. `iranian_plan()` is its Persian counterpart and carries the
distinctions that only exist on an Iranian plan.

**Both are golden.** `tests/test_scoring.py` pins exact category scores against
them, so editing a room, an opening or a window count here will fail tests
somewhere else — which is the point. Add a space rather than repurposing one,
unless the change is what you are testing.

The helpers below are terse on purpose: a plan is 14 rooms and 13 openings, and
at one line each the shape of the house stays readable in the source.
"""

from floorplan_analysis.schemas import *

def sp(i, t, dim, bbox=(0,0,.1,.1), label=None, conf=0.9):
    return SpaceInventory(id=i, label_verbatim=label if label is not None else t.upper(),
                          type=t, dimension_text=dim, ceiling_note=None, confidence=conf,
                          bbox=BBox(x0=bbox[0],y0=bbox[1],x1=bbox[2],y1=bbox[3]))

def op(f,t,k): return Opening(**{'from':f,'to':t,'kind':k,'confidence':0.9})

def env(i, walls, opens, fx=None):
    return SpaceEnvelope(id=i, exterior_walls=walls,
        openings_to_outside=[ExteriorOpening(wall=w, kind='window', count=n) for w,n in opens],
        fixtures=fx or [])

def plan():
    """A 14-space imperial house: three bedrooms, an office, a garage.

    Built to exercise every scorer rather than to be typical. It has a split
    plan (the master off the foyer, the other two down a hall), an open
    kitchen–dining–living chain, an ensuite reachable only through the master,
    a garage entered through the laundry, and one interior bathroom with no
    exterior wall at all. Every room carries a printed dimension, so the
    coverage gate passes everywhere and a `null` category in a test means a real
    fault rather than missing evidence.

    No north arrow: the report has to say it took the top as north.
    """
    a = PassA(plan=PlanInfo(level='main', unit_system='imperial',
        printed_overall_dimensions=["64'-0\"", "49'-0\""],
        stated_total_area=StatedArea(text=None, value_sqm=None),
        north_arrow_present=False, label_legibility='high'),
      spaces=[
        sp('s01','bedroom','13\'-0" X 14\'-0"', label='MASTER SUITE'),
        sp('s02','bedroom','11\'-0" X 11\'-6"'),
        sp('s03','bedroom','10\'-6" X 11\'-0"'),
        sp('s04','bathroom','8\'-0" X 6\'-0"'),
        sp('s05','bathroom','9\'-0" X 6\'-0"'),
        sp('s06','kitchen','14\'-0" X 12\'-0"'),
        sp('s07','dining','12\'-0" X 11\'-0"'),
        sp('s08','living','18\'-0" X 15\'-0"'),
        sp('s09','foyer','8\'-0" X 6\'-0"'),
        sp('s10','hall','12\'-0" X 4\'-0"'),
        sp('s11','garage','20\'-0" X 20\'-0"'),
        sp('s12','laundry','7\'-0" X 6\'-0"'),
        sp('s13','closet','6\'-0" X 4\'-0"'),
        sp('s14','office','11\'-0" X 10\'-0"'),
      ])
    b = PassB(openings=[
        op('s09','s08','cased_opening'), op('s08','s07','open_boundary'), op('s07','s06','open_boundary'),
        op('s08','s10','cased_opening'), op('s10','s02','swing_door'), op('s10','s03','swing_door'),
        op('s10','s05','swing_door'), op('s09','s01','swing_door'), op('s01','s04','swing_door'),
        op('s01','s13','swing_door'), op('s06','s12','swing_door'), op('s12','s11','swing_door'),
        op('s09','s14','swing_door')],
      exterior_entries=[ExteriorEntry(space_id='s09', role='front'),
                        ExteriorEntry(space_id='s11', role='garage')],
      stairs=[], level_changes=[])
    c = PassC(spaces=[
        env('s01',['north','west'],[('north',2),('west',1)]), env('s02',['north'],[('north',1)]),
        env('s03',['east'],[('east',1)]), env('s04',[],[]), env('s05',['east'],[('east',1)]),
        env('s06',['south'],[('south',1)],['island']), env('s07',['south'],[('south',1)]),
        env('s08',['south','west'],[('south',2),('west',1)],['fireplace']), env('s09',['west'],[]),
        env('s10',[],[]), env('s11',['north'],[]), env('s12',[],[]), env('s13',[],[],['wardrobe']),
        env('s14',['east'],[('east',1)],['desk'])])
    return a, b, c


def iranian_plan():
    """آپارتمان سه‌خوابه‌ی ایرانی: برچسب فارسی، ابعاد متری، پذیرایی جدا از نشیمن.

    Everything a Persian plan brings that the imperial fixture above does not:
    Persian labels and digits, «در» as the separator, a متراژ printed instead of
    two sides (s08), a سرویس بهداشتی separate from the حمام, an انباری, and a
    بالکن. The guest route runs ورودی → پذیرایی without touching a bedroom.
    """
    a = PassA(plan=PlanInfo(level='main', unit_system='metric',
        printed_overall_dimensions=['۱۲٫۵۰ متر', '۹٫۸۰ متر'],
        stated_total_area=StatedArea(text='۱۲۲ متر مربع', value_sqm=122.0),
        north_arrow_present=True, label_legibility='high'),
      spaces=[
        sp('s01','bedroom','۳٫۸۰ در ۴٫۲۰', label='اتاق خواب مستر'),
        sp('s02','bedroom','۳٫۲۰ در ۳٫۵۰', label='اتاق خواب'),
        sp('s03','bedroom','۳٫۰۰ در ۳٫۴۰', label='اتاق خواب'),
        sp('s04','bathroom','۲٫۲۰ در ۱٫۸۰', label='حمام'),
        sp('s05','toilet','۱٫۵۰ در ۱٫۱۰', label='سرویس بهداشتی'),
        sp('s06','kitchen','۳٫۶۰ در ۳٫۲۰', label='آشپزخانه'),
        sp('s07','dining','۳٫۰۰ در ۳٫۰۰', label='ناهارخوری'),
        sp('s08','reception','۲۸ متر مربع', label='پذیرایی'),
        sp('s09','living','۴٫۲۰ در ۳٫۸۰', label='هال'),
        sp('s10','foyer','۲٫۰۰ در ۱٫۶۰', label='ورودی'),
        sp('s11','hall','۴٫۵۰ در ۱٫۲۰', label='راهرو'),
        sp('s12','storage','۱٫۸۰ در ۱٫۲۰', label='انباری'),
        sp('s13','balcony','۳٫۰۰ در ۱٫۶۰', label='بالکن'),
        sp('s14','closet','۱٫۶۰ در ۰٫۹۰', label='کمد دیواری'),
      ])
    b = PassB(openings=[
        op('s10','s08','cased_opening'), op('s08','s09','open_boundary'),
        op('s09','s07','open_boundary'), op('s07','s06','cased_opening'),
        op('s10','s05','swing_door'), op('s09','s11','cased_opening'),
        op('s11','s01','swing_door'), op('s11','s02','swing_door'),
        op('s11','s03','swing_door'), op('s11','s04','swing_door'),
        op('s01','s14','swing_door'), op('s06','s12','swing_door'),
        op('s08','s13','sliding_door')],
      exterior_entries=[ExteriorEntry(space_id='s10', role='front'),
                        ExteriorEntry(space_id='s13', role='outdoor')],
      stairs=[], level_changes=[])
    c = PassC(spaces=[
        env('s01',['south','west'],[('south',2)]), env('s02',['south'],[('south',1)]),
        env('s03',['west'],[('west',1)]), env('s04',[],[]),
        env('s05',[],[]), env('s06',['north'],[('north',1)],['island']),
        env('s07',['north'],[('north',1)]), env('s08',['south','east'],[('south',2),('east',1)]),
        env('s09',['east'],[('east',1)]), env('s10',[],[]), env('s11',[],[]),
        env('s12',[],[]), env('s13',['south'],[('south',1)]), env('s14',[],[],['wardrobe'])])
    return a, b, c
