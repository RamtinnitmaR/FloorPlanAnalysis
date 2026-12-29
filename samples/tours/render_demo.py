"""The photographs in the sample tour, rendered rather than taken.

Nobody's home is in this repository, so the sample flat is built in Blender from
the same plan the tour uses and photographed with a 360° camera that does not
exist either. Needs `pip install bpy` (Blender as a module); nothing else in the
project does.

    python samples/tours/render_demo.py OUT_DIR [--only NAME ...] [--width 4096]
"""

from __future__ import annotations

import argparse
import math
import random
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bpy  # noqa: E402
import bmesh  # noqa: E402, I001 - only exists once bpy does
import demo_flat as flat  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter  # noqa: E402

from floorplan_analysis.survey.layout import free_spans, sub_segment  # noqa: E402

CEILING = 2.8
DOOR_H = 2.12
OUTER, INNER = 0.22, 0.10
TMP = Path(tempfile.mkdtemp(prefix="fpa-demo-"))
rng = random.Random(7)


# --- materials ---------------------------------------------------------------


def material(name, colour, rough=0.6, metal=0.0, emit=0.0, **extra):
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    mat = bpy.data.materials.new(name)
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*colour, 1)
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metal
    if emit:
        bsdf.inputs["Emission Color"].default_value = (*colour, 1)
        bsdf.inputs["Emission Strength"].default_value = emit
    for key, value in extra.items():
        bsdf.inputs[key.replace("_", " ")].default_value = value
    return mat


def image_material(name, picture, scale=(1, 1), rough=0.6, bump=0.0):
    """A picture laid on world x/y (floors, rugs) or on the object's own UVs."""
    path = TMP / f"{name}.png"
    picture.save(path)
    mat = material(name, (1, 1, 1), rough)
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(str(path))
    coord, mapping = nodes.new("ShaderNodeTexCoord"), nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (*scale, 1)
    links.new(coord.outputs["UV"], mapping.inputs["Vector"])
    links.new(mapping.outputs["Vector"], tex.inputs["Vector"])
    links.new(tex.outputs["Color"], nodes["Principled BSDF"].inputs["Base Color"])
    if bump:
        node = nodes.new("ShaderNodeBump")
        node.inputs["Strength"].default_value = bump
        node.inputs["Distance"].default_value = 0.004
        links.new(tex.outputs["Color"], node.inputs["Height"])
        links.new(node.outputs["Normal"], nodes["Principled BSDF"].inputs["Normal"])
    return mat


def planks():
    """A parquet tile that repeats: 6 boards across, staggered."""
    w, h = 1200, 1600
    out = Image.new("RGB", (w, h))
    board = w // 6
    for i in range(6):
        offset = rng.randrange(h)
        for j in range(2):
            tone = rng.uniform(0.86, 1.1)
            base = tuple(int(c * tone) for c in (172, 128, 88))
            strip = Image.new("RGB", (board, h // 2), base)
            draw = ImageDraw.Draw(strip)
            for _ in range(70):
                x = rng.randrange(board)
                shade = rng.uniform(0.86, 1.06)
                line = [(x + rng.uniform(-3, 3) + 5 * math.sin(k / 3 + x), k * h / 32)
                        for k in range(17)]
                draw.line(line, fill=tuple(int(c * shade) for c in base), width=rng.choice((1, 2, 3)))
            strip = strip.filter(ImageFilter.GaussianBlur(1.1))
            draw = ImageDraw.Draw(strip)
            draw.rectangle([0, 0, board - 1, h // 2 - 1], outline=(96, 68, 44), width=2)
            for shift in (-h, 0, h):
                out.paste(strip, (i * board, offset + j * h // 2 + shift))
    return out


def tiles(colour, grout, nx, ny, size=1024, jitter=0.03):
    out = Image.new("RGB", (size, size), grout)
    draw = ImageDraw.Draw(out)
    w, h = size / nx, size / ny
    for i in range(nx):
        for j in range(ny):
            t = rng.uniform(1 - jitter, 1 + jitter)
            draw.rectangle([i * w + 3, j * h + 3, (i + 1) * w - 3, (j + 1) * h - 3],
                           fill=tuple(min(255, int(c * t)) for c in colour))
    return out


def persian_rug(field, border, accent, cream=(232, 218, 190), size=(900, 600)):
    """Borders, a medallion, corner pieces, and a scatter of flowers."""
    w, h = size
    out = Image.new("RGB", size, border)
    d = ImageDraw.Draw(out)
    for inset, colour in ((8, cream), (13, border), (24, accent), (62, cream), (66, field)):
        d.rectangle([inset, inset, w - inset - 1, h - inset - 1], fill=colour)

    def flower(x, y, r, petals, a, b):
        for k in range(petals):
            t = 2 * math.pi * k / petals
            px, py = x + r * math.cos(t), y + r * math.sin(t)
            d.ellipse([px - r * .5, py - r * .5, px + r * .5, py + r * .5], fill=a)
        d.ellipse([x - r * .45, y - r * .45, x + r * .45, y + r * .45], fill=b)

    for k in range(27):
        x = 43 + k * (w - 86) / 26
        for y in (43, h - 43):
            flower(x, y, 8, 6, cream if k % 2 else border, field)
    for k in range(1, 17):
        y = 43 + k * (h - 86) / 17
        for x in (43, w - 43):
            flower(x, y, 8, 6, cream if k % 2 else border, field)
    for i in range(19):
        for j in range(11):
            flower(104 + i * (w - 208) / 18, 104 + j * (h - 208) / 10 , 5, 5,
                   accent if (i + j) % 2 else cream, border)
    cx, cy = w / 2, h / 2

    def lobed(rx, ry, lobes, depth, colour):
        pts = []
        for k in range(360):
            t = math.radians(k)
            r = 1 - depth * abs(math.sin(lobes * t / 2))
            pts.append((cx + rx * r * math.cos(t), cy + ry * r * math.sin(t)))
        d.polygon(pts, fill=colour)

    lobed(218, 168, 16, .12, cream)
    lobed(210, 160, 16, .12, border)
    lobed(158, 118, 12, .16, accent)
    lobed(104, 78, 8, .2, cream)
    lobed(94, 70, 8, .2, field)
    for k in range(16):
        t = 2 * math.pi * k / 16
        flower(cx + 176 * math.cos(t), cy + 134 * math.sin(t), 9, 6, cream, accent)
    flower(cx, cy, 24, 8, cream, border)
    for sx in (0, 1):
        for sy in (0, 1):
            x, y = (66, w - 67)[sx], (66, h - 67)[sy]
            d.pieslice([x - 130, y - 100, x + 130, y + 100],
                       [[0, 270], [90, 180]][sx][sy], [[90, 360], [180, 270]][sx][sy],
                       fill=border, outline=cream, width=4)
    noise = Image.effect_noise(size, 26).convert("RGB")
    return Image.blend(out, noise, 0.08).filter(ImageFilter.GaussianBlur(0.7))


def abstract(palette, size=(600, 800)):
    out = Image.new("RGB", size, palette[0])
    d = ImageDraw.Draw(out)
    w, h = size
    for k, colour in enumerate(palette[1:]):
        base = h * (0.32 + 0.15 * k)
        pts = [(0, h)] + [
            (x, base + 60 * math.sin(x / 130 + k * 1.7) + 26 * math.sin(x / 47 + k))
            for x in range(0, w + 20, 20)
        ] + [(w, h)]
        d.polygon(pts, fill=colour)
    d.ellipse([w * .58, h * .1, w * .8, h * .1 + w * .22], fill=palette[-1])
    return out.filter(ImageFilter.GaussianBlur(1.5))


def city(size=2048):
    """Façade texture: rows of windows."""
    out = Image.new("RGB", (size, size), (214, 206, 192))
    d = ImageDraw.Draw(out)
    n = 16
    c = size / n
    for i in range(n):
        for j in range(n):
            tone = rng.choice([(92, 108, 122), (120, 134, 145), (74, 86, 98), (166, 160, 146)])
            d.rectangle([i * c + c * .24, j * c + c * .2, (i + 1) * c - c * .24, (j + 1) * c - c * .28], fill=tone)
            d.rectangle([i * c + c * .2, (j + 1) * c - c * .28, (i + 1) * c - c * .2, (j + 1) * c - c * .22], fill=(236, 230, 220))
    return out


# --- shapes ------------------------------------------------------------------
#
# Everything below is given in plan metres, y running south, and flipped once
# here: Blender's y runs north.


# Meshes are built directly: `bpy.ops` re-evaluates the whole scene on every
# call, which turns six hundred objects into a minute and a half of waiting.


def add(mesh, mat, location, smooth=False):
    mesh.materials.append(mat)
    if smooth:
        for poly in mesh.polygons:
            poly.use_smooth = True
    obj = bpy.data.objects.new(mesh.name, mesh)
    obj.location = location
    bpy.context.collection.objects.link(obj)
    return obj


CUBE = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]


def box(x0, y0, z0, x1, y1, z1, mat, bevel=0.0, uv=None, segments=3, turn=0.0):
    x0, x1 = sorted((x0, x1)); y0, y1 = sorted((y0, y1)); z0, z1 = sorted((z0, z1))
    w, d, h = x1 - x0, y1 - y0, z1 - z0
    centre = ((x0 + x1) / 2, -(y0 + y1) / 2, (z0 + z1) / 2)
    verts = [(i * w / 2, j * d / 2, k * h / 2) for i in (-1, 1) for j in (-1, 1) for k in (-1, 1)]
    mesh = bpy.data.meshes.new("box")
    mesh.from_pydata(verts, [], CUBE)
    layer = mesh.uv_layers.new().data
    for poly in mesh.polygons:
        n = poly.normal
        for loop in poly.loop_indices:
            v = mesh.vertices[mesh.loops[loop].vertex_index].co
            if uv == "top":
                layer[loop].uv = (v.x / w + .5, v.y / d + .5)
            else:
                # A metre of floor is a metre of texture wherever the box starts.
                x, y, z = v.x + centre[0], v.y + centre[1], v.z + centre[2]
                layer[loop].uv = (x, y) if abs(n.z) > .5 else (y, z) if abs(n.x) > .5 else (x, z)
    obj = add(mesh, mat, centre, smooth=bool(bevel))
    obj.rotation_euler[2] = -math.radians(turn)
    if bevel:
        mod = obj.modifiers.new("bevel", "BEVEL")
        mod.width = min(bevel, w / 2.05, d / 2.05, h / 2.05)
        mod.segments = segments
        obj.modifiers.new("normals", "WEIGHTED_NORMAL")
    return obj


def cylinder(x, y, z0, z1, r, mat, top=None):
    form = bmesh.new()
    bmesh.ops.create_cone(form, cap_ends=True, segments=40, radius1=r,
                          radius2=r if top is None else top, depth=z1 - z0)
    mesh = bpy.data.meshes.new("cylinder")
    form.to_mesh(mesh)
    form.free()
    for poly in mesh.polygons:
        poly.use_smooth = len(poly.vertices) == 4
    return add(mesh, mat, (x, -y, (z0 + z1) / 2))


def ball(x, y, z, r, mat, squash=1.0):
    form = bmesh.new()
    bmesh.ops.create_uvsphere(form, u_segments=28, v_segments=16, radius=r)
    mesh = bpy.data.meshes.new("ball")
    form.to_mesh(mesh)
    form.free()
    obj = add(mesh, mat, (x, -y, z), smooth=True)
    obj.scale[2] = squash
    return obj


def hang(x0, y0, x1, y1, z0, z1, mat, facing):
    """A picture on a wall: a plane with its own UVs, facing one way."""
    if facing in "ns":
        s = 1 if facing == "s" else -1
        pts = [(x0, y0), (x1, y0)] if s > 0 else [(x1, y0), (x0, y0)]
    else:
        s = 1 if facing == "w" else -1
        pts = [(x0, y0), (x0, y1)] if s > 0 else [(x0, y1), (x0, y0)]
    (ax, ay), (bx, by) = pts
    mesh = bpy.data.meshes.new("picture")
    mesh.from_pydata([(ax, -ay, z0), (bx, -by, z0), (bx, -by, z1), (ax, -ay, z1)], [], [(0, 1, 2, 3)])
    layer = mesh.uv_layers.new()
    for loop, uv in zip(layer.data, ((0, 0), (1, 0), (1, 1), (0, 1))):
        loop.uv = uv
    mesh.materials.append(mat)
    obj = bpy.data.objects.new("picture", mesh)
    bpy.context.collection.objects.link(obj)


def framed(mat, frame, facing, at, centre, z, w, h):
    """`at` is the wall's coordinate, `centre` the position along it."""
    t = 0.03
    out = {"s": 1, "n": -1, "e": 1, "w": -1}[facing]
    if facing in "ns":
        box(centre - w / 2 - .03, at, z - h / 2 - .03, centre + w / 2 + .03, at + out * t, z + h / 2 + .03, frame)
        hang(centre - w / 2, at + out * (t + .002), centre + w / 2, at, z - h / 2, z + h / 2, mat, facing)
    else:
        box(at, centre - w / 2 - .03, z - h / 2 - .03, at + out * t, centre + w / 2 + .03, z + h / 2 + .03, frame)
        hang(at + out * (t + .002), centre - w / 2, at, centre + w / 2, z - h / 2, z + h / 2, mat, facing)


def curtain(x0, x1, y, z0, z1, mat, vertical=False, folds=None):
    folds = folds or max(4, int(abs(x1 - x0) / 0.075))
    n = folds * 8
    verts, faces = [], []
    for k in range(n + 1):
        t = k / n
        a = x0 + (x1 - x0) * t
        b = y + 0.028 * math.sin(t * folds * 2 * math.pi)
        for z in (z0, z1):
            verts.append((b, -a, z) if vertical else (a, -b, z))
    for k in range(n):
        faces.append((2 * k, 2 * k + 2, 2 * k + 3, 2 * k + 1))
    mesh = bpy.data.meshes.new("curtain")
    mesh.from_pydata(verts, [], faces)
    mesh.materials.append(mat)
    obj = bpy.data.objects.new("curtain", mesh)
    for poly in mesh.polygons:
        poly.use_smooth = True
    bpy.context.collection.objects.link(obj)


def plant(x, y, z, size, pot, leaf):
    cylinder(x, y, z, z + size * .32, size * .13, pot, size * .17)
    for k in range(34):
        t = k * 2.4
        lean = 0.25 + 0.75 * (k / 34)
        length = size * rng.uniform(.5, .78)
        mesh = bpy.data.meshes.new("leaf")
        pts = [(0, 0), (.09, .25), (.12, .5), (.07, .8), (0, 1), (-.07, .8), (-.12, .5), (-.09, .25)]
        verts = []
        for across, along in pts:
            bend = lean * along ** 1.6
            verts.append((
                math.cos(t) * length * along * lean - math.sin(t) * across * length * .8,
                math.sin(t) * length * along * lean + math.cos(t) * across * length * .8,
                length * (along - bend * .55 * along),
            ))
        mesh.from_pydata(verts, [], [tuple(range(8))])
        mesh.materials.append(leaf)
        obj = bpy.data.objects.new("leaf", mesh)
        obj.location = (x, -y, z + size * .3)
        bpy.context.collection.objects.link(obj)


# --- the building ------------------------------------------------------------


def build_shell(m):
    layout = flat.layout()
    draft = flat.draft()
    from floorplan_analysis.survey.web.canvas import window_segments

    # (vertical, coordinate, outward sign or 0) -> intervals, and the holes in
    # them. Interior walls turn up twice, once from each room; merging the
    # intervals is what makes them one wall.
    runs, holes = {}, []
    for room_id, rect in layout.rooms.items():
        if room_id == "s09":
            continue
        for wall, seg in layout.wall_segments(room_id).items():
            lo, hi = sorted((seg.y0, seg.y1) if seg.vertical else (seg.x0, seg.x1))
            at = seg.x0 if seg.vertical else seg.y0
            outside = []
            for run in layout.exterior_runs(room_id, wall):
                outside.append(tuple(sorted((run.y0, run.y1) if run.vertical else (run.x0, run.x1))))
            if room_id == "s02" and wall == "south":
                outside = [(lo, hi)]  # the balcony is outdoors
            sign = {"north": -1, "south": 1, "west": -1, "east": 1}[wall]
            for span in outside:
                runs.setdefault((seg.vertical, round(at, 3), sign), []).append(span)
            for span in free_spans(lo, hi, outside):
                runs.setdefault((seg.vertical, round(at, 3), 0), []).append(span)

    def hole(seg, z0, z1, kind):
        lo, hi = sorted((seg.y0, seg.y1) if seg.vertical else (seg.x0, seg.x1))
        holes.append((seg.vertical, round(seg.x0 if seg.vertical else seg.y0, 3), lo, hi, z0, z1, kind))

    for adj in layout.realized:
        if adj.kind == "open_boundary":
            hole(adj.segment, 0, CEILING - .22, "open")
        elif adj.kind == "sliding_door":
            hole(sub_segment(adj.segment, .5, 2.5), 0, 2.35, "slider")
        else:
            wide = 1.3 if adj.kind == "cased_opening" else .9
            hole(sub_segment(adj.segment, .5, wide), 0, DOOR_H if adj.kind != "cased_opening" else 2.3, adj.kind)
    for room_id, wall, seg in window_segments(draft, layout):
        low = {"s03": 1.08, "s08": .95}.get(room_id, .5)
        hole(widen(seg, room_id), low, 2.35, "window")
    hole(sub_segment(layout.widest_exterior_run("s01", "north"), .5, 1.0), 0, DOOR_H, "front")

    for (vertical, at, sign), spans in runs.items():
        merged = []
        for lo, hi in sorted(spans):
            if merged and lo <= merged[-1][1] + 1e-6:
                merged[-1][1] = max(merged[-1][1], hi)
            else:
                merged.append([lo, hi])
        a, b = (at - INNER / 2, at + INNER / 2) if sign == 0 else sorted((at, at + sign * OUTER))

        def slab(lo, hi, z0, z1, mat):
            if hi - lo < 1e-4 or z1 - z0 < 1e-4:
                return
            if vertical:
                box(a, lo, z0, b, hi, z1, mat, uv="world")
            else:
                box(lo, a, z0, hi, b, z1, mat, uv="world")

        for lo, hi in merged:
            mine = [h for h in holes if h[0] == vertical and h[1] == at and lo - 1e-6 <= h[2] and h[3] <= hi + 1e-6]
            grow = 0.0 if sign == 0 else OUTER
            for x, y in free_spans(lo - grow, hi + grow, [(h[2], h[3]) for h in mine]):
                slab(x, y, 0, CEILING, m["wall"])
            for h in mine:
                slab(h[2], h[3], 0, h[4], m["wall"])
                slab(h[2], h[3], h[5], CEILING, m["wall"])
                trim(m, h, a, b)

    for room_id, rect in layout.rooms.items():
        floor = {"s04": m["bathfloor"], "s06": m["bathfloor"], "s03": m["kitchenfloor"],
                 "s09": m["terrace"]}.get(room_id, m["wood"])
        box(rect.x0, rect.y0, -.12, rect.x1, rect.y1, 0, floor, uv="world")
        if room_id != "s09":
            box(rect.x0, rect.y0, CEILING, rect.x1, rect.y1, CEILING + .12, m["ceiling"])
            skirting(m, layout, room_id, rect, holes)
        else:
            box(rect.x0, rect.y0 + .02, CEILING, rect.x1, rect.y1, CEILING + .12, m["ceiling"])
    return holes


def widen(seg, room_id):
    from floorplan_analysis.survey.layout import Segment

    half = {"s02": .8, "s07": .95, "s03": .7, "s08": .75}[room_id]
    x, y = seg.midpoint
    if seg.vertical:
        return Segment(x, y - half, x, y + half, vertical=True)
    return Segment(x - half, y, x + half, y, vertical=False)


def skirting(m, layout, room_id, rect, holes):
    if room_id in ("s04", "s06", "s03"):
        return
    h, t = .09, .014
    for wall, seg in layout.wall_segments(room_id).items():
        lo, hi = sorted((seg.y0, seg.y1) if seg.vertical else (seg.x0, seg.x1))
        at = round(seg.x0 if seg.vertical else seg.y0, 3)
        gaps = [(x[2] - .07, x[3] + .07) for x in holes
                if x[0] == seg.vertical and x[1] == at and x[4] == 0]
        into = 1 if wall in ("north", "west") else -1
        inner = 0 if layout.on_envelope(room_id, wall) else INNER / 2
        for a, b in free_spans(lo, hi, gaps):
            p, q = at + into * inner, at + into * (inner + t)
            if seg.vertical:
                box(p, a, 0, q, b, h, m["trim"])
            else:
                box(a, p, 0, b, q, h, m["trim"])


def trim(m, h, a, b):
    """Casings, leaves and window frames for one hole; `a`..`b` is the wall."""
    vertical, _, lo, hi, z0, z1, kind = h

    def put(l0, d0, z0_, l1, d1, z1_, mat, bevel=0.0):
        if vertical:
            return box(d0, l0, z0_, d1, l1, z1_, mat, bevel)
        return box(l0, d0, z0_, l1, d1, z1_, mat, bevel)

    if kind == "open":
        return
    mid = (a + b) / 2
    if kind in ("window", "slider"):
        f, w = m["pvc"], .055
        d0, d1 = mid - .035, mid + .035
        put(lo, d0, z0, hi, d1, z0 + w, f)
        put(lo, d0, z1 - w, hi, d1, z1, f)
        put(lo, d0, z0, lo + w, d1, z1, f)
        put(hi - w, d0, z0, hi, d1, z1, f)
        c = (lo + hi) / 2
        put(c - w / 2, d0, z0, c + w / 2, d1, z1, f)
        if kind == "window":
            put(lo - .04, min(a, b) - .03, z0 - .03, hi + .04, max(a, b) + .03, z0, m["stone"])
        return
    c = .07
    for d0, d1 in ((a - .016, a), (b, b + .016)):
        put(lo - c, d0, 0, lo, d1, z1 + c, m["trim"])
        put(hi, d0, 0, hi + c, d1, z1 + c, m["trim"])
        put(lo, d0, z1, hi, d1, z1 + c, m["trim"])
    if kind == "front":
        put(lo, mid - .03, 0, hi, mid + .03, z1, m["darkwood"])
        put(hi - .1, b - .06, .98, hi - .07, b + .02, 1.22, m["brass"], .008)
        return
    if kind == "swing_door":
        # The WC is the one room without a photograph, so its door is shut.
        shut = vertical and abs(h[1] - 6.0) < .01
        if shut:
            put(lo, mid - .02, .01, hi, mid + .02, z1, m["door"])
            put(lo + .08, a - .05, 1.0, lo + .2, a - .02, 1.02, m["brass"], .004)
            return
        into = 1
        # Folded back against the wall beside the opening.
        length = hi - lo
        edge = b if into > 0 else a
        put(hi - .002, edge + into * .02, .01, hi + .04, edge + into * length, z1 - .01, m["door"])
        put(hi - .05, edge + into * (length - .16), 1.0, hi - .02, edge + into * (length - .05), 1.02, m["brass"], .004)


# --- furniture ---------------------------------------------------------------


def lamp_panel(m, x0, y0, x1, y1, watts):
    """A recessed ceiling panel: something bright to see, and a light that lights."""
    box(x0 - .03, y0 - .03, CEILING - .012, x1 + .03, y1 + .03, CEILING, m["trim"])
    box(x0, y0, CEILING - .016, x1, y1, CEILING - .012, m["glow"])
    data = bpy.data.lights.new("panel", "AREA")
    data.shape, data.size, data.size_y = "RECTANGLE", x1 - x0, y1 - y0
    data.energy, data.color = watts, (1.0, .94, .86)
    obj = bpy.data.objects.new("panel", data)
    obj.location = ((x0 + x1) / 2, -(y0 + y1) / 2, CEILING - .03)
    obj.visible_camera = False
    bpy.context.collection.objects.link(obj)


def sofa(m, x0, y0, x1, y1, back, cloth, seats=3):
    """`back` is the side the backrest is on: n or s."""
    s = 1 if back == "n" else -1
    yb = y0 if back == "n" else y1
    yf = y1 if back == "n" else y0
    for x in (x0 + .08, x1 - .08):
        for y in (y0 + .08, y1 - .08):
            cylinder(x, y, 0, .13, .018, m["darkwood"])
    box(x0, y0, .12, x1, y1, .3, cloth, .04)
    box(x0, yb, .28, x1, yb + s * .2, .8, cloth, .07)
    for x in (x0, x1 - .16):
        box(x, y0 + .01, .28, x + .16, y1 - .01, .58, cloth, .06)
    w = (x1 - x0 - .34) / seats
    for k in range(seats):
        a = x0 + .17 + k * w
        box(a + .006, yb + s * .19, .29, a + w - .006, yf - s * .01, .45, cloth, .05)
        box(a + .02, yb + s * .14, .44, a + w - .02, yb + s * .32, .82, cloth, .08)
    for x, c in ((x0 + .36, m["mustard"]), (x1 - .36, m["teal"])):
        o = box(x - .2, yb + s * .3, .47, x + .2, yb + s * .42, .85, c, .06, turn=8 * s)
        o.rotation_euler[0] = math.radians(14) * (1 if back == "n" else -1)


def chair(m, x, y, facing, seat):
    """facing: which way the sitter looks, as a turn in degrees."""
    parts = [box(-.22, -.22, .43, .22, .22, .49, seat, .03),
             box(-.2, .19, .5, .2, .235, .92, seat, .03)]
    for sx in (-.18, .18):
        for sy in (-.18, .18):
            parts.append(cylinder(sx, sy, 0, .44, .014, m["darkwood"]))
    t = -math.radians(facing)
    for o in parts:
        px, py = o.location.x, o.location.y
        o.location.x = x + px * math.cos(t) - py * math.sin(t)
        o.location.y = -y + px * math.sin(t) + py * math.cos(t)
        o.rotation_euler[2] = t


def furnish(m):
    # پذیرایی: two sofas across a rug, dining at the east end
    box(.45, 4.75, 0, 3.35, 7.45, .012, m["rug_red"], uv="top")
    sofa(m, .75, 4.3, 3.05, 5.2, "n", m["linen"])
    sofa(m, .75, 6.95, 3.05, 7.85, "s", m["linen"])
    box(1.3, 5.72, .36, 2.5, 6.42, .4, m["walnut"], .012)
    box(1.42, 5.82, .16, 2.38, 6.32, .18, m["walnut"], .008)
    for x in (1.36, 2.44):
        for y in (5.78, 6.36):
            box(x - .015, y - .015, 0, x + .015, y + .015, .37, m["black"])
    cylinder(1.72, 6.02, .4, .47, .15, m["ceramic"], .19)
    for k in range(5):
        ball(1.72 + .07 * math.cos(k * 1.26), 6.02 + .07 * math.sin(k * 1.26), .5, .042, m["pomegranate"])
    box(2.05, 6.0, .4, 2.35, 6.22, .43, m["teal"], .004)
    box(2.08, 6.02, .43, 2.33, 6.2, .452, m["mustard"], .004)
    plant(.42, 8.0, 0, 1.45, m["ceramic"], m["leaf"])
    cylinder(.38, 4.2, 0, .03, .15, m["black"]); cylinder(.38, 4.2, .03, 1.5, .012, m["black"])
    cylinder(.38, 4.2, 1.42, 1.72, .19, m["shade"], .13)
    box(6.25, 3.87, .12, 8.0, 4.27, .82, m["walnut"], .01)
    for x in (6.68, 7.12, 7.56):
        box(x - .004, 4.27, .16, x + .004, 4.276, .78, m["black"])
    plant(7.78, 4.06, .82, .5, m["brass"], m["leaf"])
    cylinder(6.5, 4.06, .82, 1.08, .06, m["ceramic"], .035)
    cylinder(6.68, 4.1, .82, .98, .05, m["teal"], .03)
    framed(m["art1"], m["black"], "s", 3.85, 7.12, 1.62, .62, .82)
    framed(m["art2"], m["black"], "w", 8.15, 6.1, 1.6, 1.3, .86)
    box(6.42, 5.05, .72, 7.42, 7.15, .76, m["walnut"], .015)
    for x in (6.5, 7.34):
        for y in (5.15, 7.05):
            box(x - .03, y - .03, 0, x + .03, y + .03, .72, m["walnut"])
    for y in (5.45, 6.1, 6.75):
        chair(m, 6.2, y, 90, m["linen2"])
        chair(m, 7.66, y, -90, m["linen2"])
    cylinder(6.92, 6.1, .76, .8, .17, m["ceramic"], .22)
    for k in range(4):
        ball(6.92 + .08 * math.cos(k * 1.57), 6.1 + .08 * math.sin(k * 1.57), .84, .045, m["orange"])
    for y in (5.55, 6.1, 6.65):
        cylinder(6.92, y, 1.95, CEILING, .004, m["black"])
        cylinder(6.92, y, 1.78, 1.96, .12, m["brass"], .03)
        ball(6.92, y, 1.79, .045, m["glow"])
    for x0, x1 in ((.06, .3), (1.72, 1.96)):
        curtain(x0, x1, 8.3, .03, 2.62, m["curtain"])
    for x0, x1 in ((2.35, 2.9), (5.5, 6.05)):
        curtain(x0, x1, 8.28, .03, 2.62, m["curtain"])
    for y0, y1 in ((4.95, 5.27), (6.93, 7.25)):
        curtain(y0, y1, .1, .03, 2.62, m["curtain"], vertical=True)
    lamp_panel(m, 1.2, 5.95, 2.7, 6.25, 60); lamp_panel(m, 4.6, 5.4, 4.9, 6.8, 50)

    # آشپزخانه
    d = .6
    box(.02, .02, .1, 3.0, d, .88, m["cabinet"]); box(.02, d, .1, d, 3.2, .88, m["cabinet"])
    box(.02, .02, 0, 3.0, d - .06, .1, m["black"]); box(.02, d, 0, d - .06, 3.2, .1, m["black"])
    box(0, 0, .88, 3.0, d + .02, .92, m["stone"], .004); box(0, d, .88, d + .02, 3.22, .92, m["stone"], .004)
    for x in (1.2, 1.8, 2.4):
        box(x - .003, d, .12, x + .003, d + .002, .86, m["black"])
    for y in (1.2, 2.1, 2.65):
        box(d, y - .003, .12, d + .002, y + .003, .86, m["black"])
    for x in (.9, 1.5, 2.1, 2.7):
        box(x - .08, d, .8, x + .08, d + .02, .812, m["brass"])
    for y in (.95, 1.65, 2.4, 2.92):
        box(d, y - .08, .8, d + .02, y + .08, .812, m["brass"])
    hangtile(m)
    box(.02, .02, 1.45, 1.12, .36, 2.35, m["upper"], .004); box(2.66, .02, 1.45, 3.0, .36, 2.35, m["upper"], .004)
    box(.02, .36, 1.45, .36, 1.28, 2.35, m["upper"], .004); box(.02, 2.02, 1.45, .36, 3.2, 2.35, m["upper"], .004)
    for y in (.82, 2.42, 2.82):
        box(.36, y - .003, 1.47, .362, y + .003, 2.33, m["black"])
    box(.02, 1.3, 1.6, .46, 2.0, 1.68, m["steel"], .006); box(.02, 1.5, 1.68, .26, 1.8, 2.8, m["steel"], .006)
    box(.08, 1.32, .92, .54, 1.98, .93, m["black"])
    for x in (.2, .42):
        for y in (1.48, 1.82):
            cylinder(x, y, .93, .945, .07, m["steel"]); cylinder(x, y, .945, .955, .045, m["black"])
    cylinder(.42, 1.48, .955, 1.08, .1, m["mustard"], .11)
    box(1.55, .1, .925, 2.25, .5, .93, m["steel"]); box(1.6, .14, .93, 2.2, .46, .935, m["black"])
    cylinder(1.9, .09, .92, 1.2, .014, m["steel"]); box(1.888, .08, 1.19, 1.912, .28, 1.212, m["steel"], .008)
    box(3.04, .03, .02, 3.74, .7, 1.92, m["steel"], .02); box(3.385, .7, .06, 3.393, .703, 1.88, m["black"])
    for x in (3.33, 3.45):
        box(x - .01, .72, .7, x + .01, .745, 1.45, m["steel"], .005)
    for x in (.7, 2.55):
        cylinder(x, .25, .92, 1.1, .05, m["ceramic"]); cylinder(x + .14, .22, .92, 1.05, .045, m["teal"])
    plant(1.25, .2, .92, .38, m["ceramic"], m["leaf"])
    box(1.5, 2.62, .02, 3.2, 3.22, .88, m["island"]); box(1.44, 2.56, .88, 3.26, 3.4, .93, m["stone"], .006)
    for x in (1.95, 2.75):
        cylinder(x, 3.62, .64, .69, .17, m["linen2"]); cylinder(x, 3.62, .02, .64, .02, m["black"])
        cylinder(x, 3.62, 0, .02, .17, m["black"])
        cylinder(x, 2.98, 1.98, CEILING, .004, m["black"]); cylinder(x, 2.98, 1.8, 1.99, .13, m["black"], .04)
        ball(x, 2.98, 1.81, .045, m["glow"])
    cylinder(2.35, 2.95, .93, .97, .13, m["ceramic"], .17)
    for k in range(4):
        ball(2.35 + .06 * math.cos(k * 1.57), 2.95 + .06 * math.sin(k * 1.57), 1.0, .036, m["lemon"])
    lamp_panel(m, 1.3, 1.3, 2.7, 1.55, 45)

    # ورودی
    box(3.86, 1.0, .12, 4.18, 2.7, .84, m["cabinet"], .006)
    for y in (1.43, 1.85, 2.27):
        box(4.18, y - .003, .14, 4.182, y + .003, .82, m["black"])
    cylinder(4.02, 1.25, .84, 1.12, .07, m["teal"], .04)
    box(3.95, 2.2, .84, 4.12, 2.5, .87, m["walnut"], .006)
    bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=.4, depth=.02, location=(3.87, -1.85, 1.6), rotation=(0, math.pi / 2, 0))
    bpy.context.object.data.materials.append(m["mirror"])
    bpy.ops.mesh.primitive_torus_add(major_radius=.4, minor_radius=.014, location=(3.88, -1.85, 1.6), rotation=(0, math.pi / 2, 0))
    bpy.context.object.data.materials.append(m["brass"])
    box(4.45, .45, 0, 5.35, 3.1, .01, m["rug_navy"], uv="top")
    lamp_panel(m, 4.8, 1.2, 5.05, 2.4, 32)

    # راهرو
    box(6.35, 2.5, 0, 9.0, 3.2, .01, m["rug_red"], uv="top")
    framed(m["art3"], m["black"], "n", 3.75, 6.75, 1.6, .5, .68)
    framed(m["art1"], m["black"], "n", 3.75, 7.5, 1.6, .5, .68)
    box(6.4, 3.47, .74, 7.8, 3.74, .78, m["walnut"], .006)
    for x in (6.45, 7.75):
        box(x - .012, 3.5, 0, x + .012, 3.72, .74, m["black"])
    plant(7.6, 3.6, .78, .36, m["ceramic"], m["leaf"])
    lamp_panel(m, 7.0, 2.72, 8.4, 2.94, 30)

    # حمام
    box(7.65, .02, 0, 9.35, .78, .56, m["ceramic"], .03); box(7.75, .12, .5, 9.25, .68, .565, m["water"], .02)
    cylinder(9.2, .4, .56, .78, .015, m["steel"]); box(9.05, .39, .77, 9.21, .41, .79, m["steel"], .005)
    box(8.95, 1.0, .35, 9.35, 1.84, .8, m["walnut"], .006); box(8.92, .98, .8, 9.35, 1.86, .84, m["stone"], .004)
    cylinder(9.12, 1.42, .84, .95, .14, m["ceramic"], .19)
    cylinder(9.29, 1.42, .84, 1.08, .012, m["steel"]); box(9.16, 1.41, 1.07, 9.3, 1.43, 1.085, m["steel"], .004)
    box(9.33, 1.02, 1.1, 9.348, 1.82, 1.95, m["mirror"])
    box(9.325, 1.0, 1.96, 9.345, 1.84, 1.98, m["glow"])
    box(7.66, 1.16, .38, 7.82, 1.54, .8, m["ceramic"], .04); box(7.7, 1.22, .0, 8.06, 1.48, .36, m["ceramic"], .08)
    box(7.8, 1.16, .34, 8.17, 1.54, .41, m["ceramic"], .035, segments=5); box(7.8, 1.17, .41, 8.16, 1.53, .43, m["ceramic"], .01)
    box(7.68, .85, 1.35, 7.7, 1.02, 1.36, m["steel"]); box(7.69, .84, .95, 7.72, 1.03, 1.36, m["teal"], .01)
    lamp_panel(m, 8.2, .85, 8.8, 1.1, 24)

    # اتاق خواب اصلی
    box(9.0, 4.95, 0, 11.7, 7.3, .012, m["rug_navy"], uv="top")
    box(8.27, 5.1, .1, 8.36, 7.1, 1.15, m["linen"], .04)
    box(8.36, 5.2, .08, 10.42, 7.0, .3, m["walnut"], .01)
    box(8.38, 5.23, .3, 10.38, 6.97, .52, m["sheet"], .06)
    box(9.05, 5.19, .34, 10.41, 7.01, .575, m["duvet"], .06); box(9.8, 5.17, .4, 10.43, 7.03, .6, m["teal"], .04)
    for y in (5.66, 6.54):
        o = box(8.42, y - .34, .5, 8.86, y + .34, .68, m["sheet"], .08); o.rotation_euler[1] = math.radians(-18)
    for y in (4.78, 7.42):
        box(8.27, y - .22, .12, 8.67, y + .22, .5, m["walnut"], .008)
        cylinder(8.45, y, .5, .72, .035, m["ceramic"], .02); cylinder(8.45, y, .72, .94, .13, m["shade"], .09)
    box(10.1, 3.87, .06, 12.55, 4.45, 2.45, m["cabinet"], .004)
    for x in (10.71, 11.32, 11.94):
        box(x - .003, 4.45, .08, x + .003, 4.453, 2.43, m["black"])
        box(x - .05, 4.45, 1.0, x - .035, 4.475, 1.4, m["brass"], .004)
    chair(m, 11.95, 7.6, -40, m["mustard"])
    framed(m["art2"], m["black"], "e", 8.25, 6.1, 1.75, 1.2, .7)
    plant(12.2, 5.0, 0, .95, m["ceramic"], m["leaf"])
    for x0, x1 in ((9.05, 9.5), (11.3, 11.75)):
        curtain(x0, x1, 8.28, .03, 2.62, m["curtain"])
    for y0, y1 in ((4.75, 5.12), (7.08, 7.45)):
        curtain(y0, y1, 12.5, .03, 2.62, m["curtain"], vertical=True)
    lamp_panel(m, 10.6, 5.9, 11.9, 6.15, 45)

    # اتاق کودک
    box(10.0, 1.15, 0, 11.5, 3.35, .012, m["rug_kid"], uv="top")
    box(11.58, 1.55, .08, 12.55, 3.65, .28, m["pale"], .01); box(11.6, 1.6, .28, 12.52, 3.6, .48, m["sheet"], .05)
    box(11.57, 1.55, .3, 12.54, 2.9, .53, m["sky"], .05); box(11.56, 3.62, .08, 12.56, 3.7, .95, m["pale"], .03)
    o = box(11.75, 3.12, .47, 12.38, 3.55, .64, m["sheet"], .07); o.rotation_euler[0] = math.radians(14)
    ball(11.95, 3.0, .64, .11, m["mustard"]); ball(11.95, 3.0, .79, .075, m["mustard"])
    for s in (-.055, .055):
        ball(11.95 + s, 3.0, .855, .026, m["mustard"])
    box(10.1, .06, .7, 11.9, .62, .735, m["pale"], .008)
    for x in (10.14, 11.86):
        box(x - .02, .1, 0, x + .02, .58, .7, m["pale"])
    chair(m, 10.95, .95, 0, m["sky"])
    cylinder(11.6, .3, .735, .75, .07, m["mustard"]); cylinder(11.6, .3, .75, 1.05, .008, m["mustard"]); cylinder(11.6, .34, 1.02, 1.14, .09, m["mustard"], .04)
    for k, c in enumerate(("teal", "mustard", "sky", "pomegranate", "pale", "teal")):
        box(10.2 + k * .045, .2, .735, 10.24 + k * .045, .42, .98 - .02 * (k % 3), m[c])
    box(9.47, .05, .04, 10.02, 1.75, 2.3, m["pale"], .006); box(10.02, .897, .06, 10.023, .903, 2.28, m["black"])
    for y in (.84, .96):
        ball(10.04, y, 1.1, .018, m["brass"])
    for z in (1.25, 1.65):
        box(12.35, .75, z, 12.58, 1.5, z + .025, m["walnut"])
        for k in range(6):
            box(12.4, .8 + k * .05, z + .025, 12.56, .84 + k * .05, z + .22 - .02 * (k % 3), m[("teal", "sky", "mustard", "pomegranate", "linen", "orange")[k]])
    framed(m["art3"], m["pale"], "w", 12.55, 2.6, 1.6, .5, .66)
    for x0, x1 in ((9.95, 10.22), (11.78, 12.05)):
        curtain(x0, x1, .1, .78, 2.62, m["sky"])
    lamp_panel(m, 10.5, 1.9, 11.5, 2.12, 34)

    # بالکن
    for x in [2.05 + k * .11 for k in range(40)]:
        box(x - .006, 9.84, .08, x + .006, 9.852, 1.02, m["black"])
    for y in [8.7 + k * .11 for k in range(11)]:
        for x in (2.05, 6.35):
            box(x - .006, y - .006, .08, x + .006, y + .006, 1.02, m["black"])
    box(2.02, 9.82, 1.02, 6.38, 9.87, 1.06, m["black"]); box(2.02, 9.82, .06, 6.38, 9.87, .09, m["black"])
    for x in (2.05, 6.35):
        box(x - .025, 8.64, 1.02, x + .025, 9.87, 1.06, m["black"])
    cylinder(2.95, 9.3, .52, .55, .3, m["walnut"]); cylinder(2.95, 9.3, 0, .52, .02, m["black"]); cylinder(2.95, 9.3, 0, .02, .18, m["black"])
    chair(m, 2.45, 9.25, 100, m["teal"]); chair(m, 3.5, 9.3, -95, m["teal"])
    cylinder(2.9, 9.26, .55, .6, .045, m["ceramic"], .05); cylinder(3.02, 9.38, .55, .7, .05, m["brass"], .03)
    for x, s in ((6.05, 1.1), (5.65, .75), (6.1, .6)):
        plant(x, 9.5 if s > 1 else 9.55 if s > .7 else 8.95, 0, s, m["terracotta"], m["leaf"])


def hangtile(m):
    box(0.002, .001, .92, 3.0, .012, 1.45, m["zellige"], uv="world")
    box(1.12, .001, 1.45, 1.16, .012, 2.35, m["zellige"], uv="world")
    box(.001, .02, .92, .012, 3.2, 1.6, m["zellige"], uv="world")
    # Bathroom and WC, tiled to the ceiling on the inside of each wall.
    t = .006
    e = INNER / 2
    box(7.6 + e, 0, 0, 7.6 + e + t, 1.9 - e, CEILING, m["bathwall"], uv="world")
    box(9.4 - e - t, 0, 0, 9.4 - e, 1.9 - e, CEILING, m["bathwall"], uv="world")
    box(7.6 + e, 0, 0, 9.4 - e, t, CEILING, m["bathwall"], uv="world")
    for x0, x1, z0, z1 in ((7.6 + e, 7.98, 0, CEILING), (9.02, 9.4 - e, 0, CEILING), (7.98, 9.02, 2.2, CEILING)):
        box(x0, 1.9 - e - t, z0, x1, 1.9 - e, z1, m["bathwall"], uv="world")


def outside(m):
    box(-300, -300, -13.2, 300, 300, -13, m["ground"])
    for _ in range(170):
        a, r = rng.uniform(0, 2 * math.pi), rng.uniform(26, 150)
        x, y = 5 + r * math.cos(a), 5 + r * math.sin(a)
        w, d, h = rng.uniform(9, 17), rng.uniform(9, 17), rng.uniform(5, 15) + r * .035
        box(x, y, -13, x + w, y + d, -13 + h, rng.choice(m["city"]), uv="world")
    for _ in range(120):
        a, r = rng.uniform(0, 2 * math.pi), rng.uniform(17, 90)
        s = rng.uniform(1.4, 2.6)
        x, y = 5 + r * math.cos(a), 5 + r * math.sin(a)
        cylinder(x, y, -13, -13 + s * 1.4, .16, m["darkwood"])
        for _ in range(9):
            ball(x + rng.gauss(0, s * .42), y + rng.gauss(0, s * .42),
                 -13 + s * rng.uniform(1.2, 2.5), s * rng.uniform(.4, .66), m["tree"])


def make_materials():
    m = {
        "wall": material("wall", (.84, .81, .76), .9),
        "ceiling": material("ceiling", (.9, .89, .87), .95),
        "trim": material("trim", (.88, .87, .84), .45),
        "pvc": material("pvc", (.9, .9, .9), .35),
        "door": material("door", (.86, .84, .8), .4),
        "walnut": material("walnut", (.2, .105, .055), .42),
        "darkwood": material("darkwood", (.1, .052, .03), .4),
        "pale": material("pale", (.72, .55, .37), .5),
        "black": material("black", (.018, .018, .02), .4),
        "steel": material("steel", (.62, .63, .65), .28, 1.0),
        "brass": material("brass", (.75, .52, .22), .28, 1.0),
        "stone": material("stone", (.8, .78, .74), .18),
        "cabinet": material("cabinet", (.78, .75, .69), .45),
        "upper": material("upper", (.17, .26, .235), .45),
        "island": material("island", (.17, .26, .235), .45),
        "linen": material("linen", (.6, .55, .47), .95),
        "linen2": material("linen2", (.38, .33, .27), .95),
        "sheet": material("sheet", (.86, .85, .82), .95),
        "duvet": material("duvet", (.7, .66, .6), .95),
        "mustard": material("mustard", (.62, .36, .07), .85),
        "teal": material("teal", (.045, .19, .2), .8),
        "sky": material("sky", (.27, .45, .56), .85),
        "ceramic": material("ceramic", (.88, .87, .85), .12),
        "terracotta": material("terracotta", (.55, .22, .11), .8),
        "pomegranate": material("pomegranate", (.42, .03, .04), .35),
        "orange": material("orange", (.85, .3, .02), .5),
        "lemon": material("lemon", (.85, .62, .05), .45),
        "leaf": material("leaf", (.055, .17, .05), .5),
        "tree": material("tree", (.07, .13, .045), .95),
        "shade": material("shade", (1.0, .8, .56), .9, emit=2.2),
        "glow": material("glow", (1.0, .9, .76), .9, emit=9.0),
        "mirror": material("mirror", (.92, .93, .93), .01, 1.0),
        "water": material("water", (.8, .84, .84), .06),
        "ground": material("ground", (.26, .25, .23), .95),
        "curtain": material("curtain", (.86, .83, .76), .95, Transmission_Weight=.25),
        "wood": image_material("wood", planks(), (1 / 1.2, 1 / 1.6), .36),
        "kitchenfloor": image_material("kitchenfloor", tiles((196, 190, 180), (150, 145, 136), 2, 2), (1 / 1.2, 1 / 1.2), .3),
        "terrace": image_material("terrace", tiles((176, 160, 142), (120, 110, 98), 3, 3, jitter=.06), (1 / 1.2, 1 / 1.2), .7),
        "bathfloor": image_material("bathfloor", tiles((112, 118, 120), (90, 94, 96), 4, 4), (1 / 1.2, 1 / 1.2), .35),
        "bathwall": image_material("bathwall", tiles((226, 224, 218), (196, 194, 188), 3, 6), (1 / 1.8, 1 / 1.8), .16),
        "zellige": image_material("zellige", tiles((60, 128, 128), (206, 204, 196), 10, 10, jitter=.22), (1, 1), .14, .3),
        "rug_red": image_material("rug_red", persian_rug((128, 26, 28), (24, 34, 64), (170, 112, 60)), rough=.97),
        "rug_navy": image_material("rug_navy", persian_rug((30, 46, 82), (120, 34, 32), (176, 138, 88)), rough=.97),
        "rug_kid": image_material("rug_kid", tiles((214, 206, 188), (120, 160, 172), 6, 9), rough=.97),
        "art1": image_material("art1", abstract([(236, 224, 204), (206, 150, 96), (150, 74, 48), (52, 62, 72), (222, 184, 90)])),
        "art2": image_material("art2", abstract([(226, 230, 226), (150, 180, 178), (66, 110, 114), (30, 52, 62), (206, 120, 72)], (800, 520))),
        "art3": image_material("art3", abstract([(240, 232, 216), (226, 190, 132), (120, 150, 120), (60, 92, 84), (196, 88, 60)])),
    }
    facade = city()
    m["city"] = []
    for k, tint in enumerate(((1, 1, 1), (.92, .86, .76), (.84, .84, .86), (.96, .9, .84))):
        tinted = Image.merge("RGB", [c.point(lambda v, f=f: int(v * f)) for c, f in zip(facade.split(), tint)])
        m["city"].append(image_material(f"city{k}", tinted.resize((1024, 1024)), (1 / 48, 1 / 48), .8))
    return m


def world():
    w = bpy.data.worlds.new("sky")
    bpy.context.scene.world = w
    nodes, links = w.node_tree.nodes, w.node_tree.links
    sky = nodes.new("ShaderNodeTexSky")
    for kind in ("MULTIPLE_SCATTERING", "NISHITA", "SINGLE_SCATTERING"):
        try:
            sky.sky_type = kind
            break
        except TypeError:
            continue
    sky.sun_disc = False
    sky.sun_elevation = math.radians(38)
    sky.sun_rotation = math.radians(215)
    background = nodes["Background"]
    background.inputs["Strength"].default_value = .32
    links.new(sky.outputs["Color"], background.inputs["Color"])
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
    sun.data.energy, sun.data.angle, sun.data.color = 4.6, math.radians(1.0), (1.0, .92, .8)
    # From the south-west and above. A sun shines down its own -z.
    sun.rotation_euler = (math.radians(52), 0, math.radians(-35))
    bpy.context.collection.objects.link(sun)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--width", type=int, default=4096)
    parser.add_argument("--samples", type=int, default=12)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    world()
    m = make_materials()
    build_shell(m)
    furnish(m)
    outside(m)

    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    c = scene.cycles
    c.device, c.samples, c.use_denoising = "CPU", args.samples, True
    c.use_adaptive_sampling, c.adaptive_threshold = True, .03
    c.max_bounces, c.diffuse_bounces, c.glossy_bounces, c.transmission_bounces = 8, 5, 4, 4
    c.caustics_reflective = c.caustics_refractive = False
    c.sample_clamp_indirect = 6
    scene.render.use_persistent_data = True
    scene.render.resolution_x, scene.render.resolution_y = args.width, args.width // 2
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.render.image_settings.file_format = "JPEG"
    scene.render.image_settings.quality = 95

    data = bpy.data.cameras.new("360")
    data.type, data.panorama_type = "PANO", "EQUIRECTANGULAR"
    data.clip_start = .02
    camera = bpy.data.objects.new("360", data)
    bpy.context.collection.objects.link(camera)
    scene.camera = camera
    for name, (room, x, y, heading) in flat.CAMERAS.items():
        if args.only and name not in args.only:
            continue
        camera.location = (x, -y, 1.5)
        camera.rotation_euler = (math.pi / 2, 0, -math.radians(heading))
        scene.view_settings.exposure = {"balcony": -1.25, "bath": .5, "foyer": .45, "hall": .55}.get(name, .1)
        scene.render.filepath = str(args.out / f"{name}.jpg")
        bpy.ops.render.render(write_still=True)
        print("rendered", name, flush=True)


if __name__ == "__main__":
    main()
