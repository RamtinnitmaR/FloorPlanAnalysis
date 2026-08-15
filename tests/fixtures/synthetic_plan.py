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
